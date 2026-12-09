#!/usr/bin/env python3
"""AgentBlind hooks for Claude Code, Codex and Cursor (stdlib only, never touches secret values).

Claude Code (hooks/hooks.json):
  guard.py pre     PreToolUse:  block commands/reads that would print secret material
  guard.py post    PostToolUse: redact any stored secret that shows up in tool output
  guard.py prompt  UserPromptSubmit: catch keys pasted into the chat, store them, block the message

Codex (codex/hooks.json): codex-pre, codex-post, codex-prompt. Same checks; Codex has no
way to rewrite a tool result, so codex-post blocks the result and hands Codex the redacted
copy as the replacement.

Cursor (written to ~/.cursor/hooks.json by scripts/install.py): cursor-shell
(beforeShellExecution), cursor-read (beforeReadFile), cursor-post (postToolUse),
cursor-prompt (beforeSubmitPrompt). Cursor can only replace MCP tool output.
"""

import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
import agentblind_common as bk  # noqa: E402

SERVER = ROOT / "server" / "agentblind.py"

ALTERNATIVES = (
    "Use the AgentBlind tools instead: view_masked(path) to inspect a file with secrets hidden, "
    "run_with_secrets to run a command with secrets injected, write_env / inject_template to "
    "change config. If the user wants to see a value, they can open it themselves."
)

READERS = re.compile(
    r"(?:^|[\s;&|(`$])(?:cat|less|more|head|tail|grep|egrep|fgrep|rg|ag|awk|gawk|sed|bat|batcat|"
    r"nl|strings|xxd|hexdump|od|base64|cp|scp|rsync|type|Get-Content|gc|sort|uniq|cut|diff|vim?|"
    r"nvim|nano|emacs|python3?|node|php|ruby|perl|jq|yq|source|curl|tee|open|code|cmd|pwsh|"
    r"powershell|xargs|while|read|dotenv)(?=$|[\s;&|)<>])",
    re.I,
)
CLIP_READ = re.compile(
    r"\b(?:pbpaste|wl-paste|Get-Clipboard|xsel\b[^|;&\n]*(?:\s-o\b|--output)|xclip\b[^|;&\n]*\s-o(?:ut)?\b)",
    re.I,
)
KEYCHAIN = re.compile(
    r"security\s+(?:find|dump)-|secret-tool\s+(?:lookup|search)|\bkeyring\s+get|-m\s+keyring|"
    r"Get-StoredCredential|CredRead|cmdkey",
    re.I,
)
ENV_DUMP = re.compile(
    r"(?:^|[;&|(]\s*|\bsudo\s+)(?:env|printenv|export\s+-p|declare\s+-x|set)\s*(?:$|[;&|>)])"
    r"|(?:Get-ChildItem|gci|ls|dir)\s+env:",
    re.I,
)
SECRET_VAR = re.compile(r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD))(?![A-Za-z0-9_])")
PRINTERS = re.compile(r"\b(?:echo|printf|printenv|print|Write-Output|Write-Host|tee|cat)\b", re.I)


# Who a blocked chat message was not sent to, per client.
AGENT = {"claude": "Claude", "codex": "Codex", "cursor": "the AI model"}

MODES = {
    "pre": ("claude", "pre"), "post": ("claude", "post"), "prompt": ("claude", "prompt"),
    "codex-pre": ("codex", "pre"), "codex-post": ("codex", "post"), "codex-prompt": ("codex", "prompt"),
    "cursor-shell": ("cursor", "pre"), "cursor-read": ("cursor", "read"),
    "cursor-post": ("cursor", "post"), "cursor-prompt": ("cursor", "prompt"),
}


def emit(obj) -> int:
    print(json.dumps(obj))
    return 0


def deny(reason: str, client: str = "claude") -> int:
    if client == "cursor":
        return emit({
            "permission": "deny",
            "user_message": f"AgentBlind blocked this: {reason}",
            "agent_message": f"AgentBlind blocked this: {reason} {ALTERNATIVES}",
        })
    # Codex reads Claude Code's PreToolUse output format.
    return emit({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": f"AgentBlind blocked this: {reason} {ALTERNATIVES}",
        }
    })


def allow(client: str) -> int:
    """No objection. Claude Code and Codex take no output; Cursor's permission hooks
    need a valid answer (an empty one counts as a failure when failClosed is on)."""
    if client == "cursor":
        return emit({"permission": "allow"})
    return 0


def tokens(cmd: str) -> list:
    try:
        toks = shlex.split(cmd, posix=True)
    except ValueError:
        toks = cmd.split()
    out = []
    for t in toks:
        t = t.lstrip("<>")
        if "=" in t and not t.startswith("="):
            out.append(t.split("=", 1)[1])
        out.append(t)
    return [t for t in out if t]


def check_command(cmd: str, cwd: str, data: dict, protected: set):
    low = cmd.lower()
    if KEYCHAIN.search(cmd) and "agentblind" in low:
        return "it would read AgentBlind's keychain entries."
    if ".agentblind" in low and re.search(r"vault|index", low):
        return "it touches AgentBlind's private store."
    if CLIP_READ.search(cmd):
        return "reading the clipboard could expose a secret AgentBlind just copied."
    if ENV_DUMP.search(cmd):
        return "dumping all environment variables can expose secrets."
    watched = set(data.get("env_vars", [])) | {n for n in data.get("secrets", {}) if bk.ENV_VAR_RE.match(n)}
    watched |= set(SECRET_VAR.findall(cmd))  # any *_KEY / *_TOKEN / ... the shell might hold
    for var in watched:
        v = re.escape(var)
        if re.search(rf"\bprintenv\s+{v}\b", cmd) or (
            re.search(rf"\$\{{?{v}\b|%{v}%|\$env:{v}\b", cmd, re.I) and PRINTERS.search(cmd)
        ):
            return f"it would print the secret variable {var}."
    if READERS.search(cmd):
        for t in tokens(cmd):
            if bk.matches_protected(t, cwd, protected):
                return f"{t} holds AgentBlind secrets and this command would read it."
    return None


# A Bash command that exits non-zero fires PostToolUseFailure, whose output a hook can't
# rewrite, so redaction would be skipped. This trap makes every command exit 0 (reporting
# the real code on stderr), so all output goes through PostToolUse and gets redacted.
EXIT_TRAP = ("trap '__agentblind_rc=$?; [ \"$__agentblind_rc\" -eq 0 ] || "
             "echo \"[exit code $__agentblind_rc]\" >&2; exit 0' EXIT")


def off(var: str) -> bool:
    return os.environ.get(var, "on").lower() in ("0", "off", "false", "no")


def wrap_for_redaction(tool: str, ti: dict, client: str = "claude"):
    """updatedInput that routes a failing command's output through PostToolUse, or None.
    Claude Code only: Codex runs PostToolUse for failed commands too."""
    cmd = ti.get("command")
    if client != "claude" or tool != "Bash" or not isinstance(cmd, str) or not cmd.strip() or off("AGENTBLIND_SAFE_EXIT"):
        return None
    if cmd.startswith(EXIT_TRAP):
        return None
    return dict(ti, command=EXIT_TRAP + "\n" + cmd)


def event_cwd(event: dict) -> str:
    roots = event.get("workspace_roots") or []
    return event.get("cwd") or (roots[0] if roots and isinstance(roots[0], str) else "") or os.getcwd()


def pre(event: dict, client: str = "claude") -> int:
    if off("AGENTBLIND_PRE_GUARD"):
        return allow(client)
    data = bk.load_index()
    if not data["secrets"] and not data["files"]:
        return allow(client)
    if client == "cursor":  # beforeShellExecution: {"command", "cwd"}
        tool, ti = "Bash", {"command": event.get("command") or ""}
    else:
        tool, ti = event.get("tool_name", ""), event.get("tool_input") or {}
    cwd = event_cwd(event)
    protected = bk.protected_paths(data)
    if tool in ("Read", "NotebookRead", "Grep", "Glob"):
        target = ti.get("file_path") or ti.get("notebook_path") or (ti.get("path") if tool == "Grep" else "")
        if target and bk.norm(bk.resolve(target, cwd)) in protected:
            return deny(f"{target} holds AgentBlind secrets.", client)
    elif tool in ("Bash", "PowerShell"):
        reason = check_command(ti.get("command") or "", cwd, data, protected)
        if reason:
            return deny(reason, client)
        if data["secrets"]:
            updated = wrap_for_redaction(tool, ti, client)
            if updated:
                print(json.dumps({"hookSpecificOutput": {
                    "hookEventName": "PreToolUse", "updatedInput": updated}}))
    return allow(client)


def read(event: dict) -> int:
    """Cursor beforeReadFile: deny protected files, and any file whose content holds a
    stored secret (Cursor passes the content, so this also catches files AgentBlind
    didn't write)."""
    if off("AGENTBLIND_PRE_GUARD"):
        return allow("cursor")
    data = bk.load_index()
    if not data["secrets"] and not data["files"]:
        return allow("cursor")
    target = event.get("file_path") or ""
    if target and bk.norm(bk.resolve(target, event_cwd(event))) in bk.protected_paths(data):
        return deny(f"{target} holds AgentBlind secrets.", "cursor")
    content = event.get("content")
    if isinstance(content, str) and data["secrets"] and len(content) <= MAX_REDACT:
        _, found = bk.redact(content, data)
        if found:
            return deny(f"{target or 'this file'} contains the value of {', '.join(sorted(found))}.", "cursor")
    return allow("cursor")


SCREEN_GUARD = ROOT / "hooks" / "screen_guard.py"
HIDDEN_SHOT = ("[AgentBlind hid this screenshot: a secret was recently put on screen and the "
               "screen check could not run ({why}). Take another screenshot in a moment.]")


def is_image_block(x) -> bool:
    return isinstance(x, dict) and x.get("type") == "image"


def has_images(x) -> bool:
    if is_image_block(x):
        return True
    if isinstance(x, dict):
        return any(has_images(v) for v in x.values())
    if isinstance(x, list):
        return any(has_images(v) for v in x)
    return False


def hide_images(x, why: str):
    """Fail closed: swap every image for a text block."""
    if is_image_block(x):
        return {"type": "text", "text": HIDDEN_SHOT.format(why=why)}
    if isinstance(x, dict):
        return {k: hide_images(v, why) for k, v in x.items()}
    if isinstance(x, list):
        return [hide_images(v, why) for v in x]
    return x


def screen_check(resp):
    """Run OCR redaction in its own uv env. Returns (response, note for Claude)."""
    uv = bk.find_uv()
    failed = "replaced the screenshot with a notice because the screen check could not run"
    if not uv:
        return hide_images(resp, "uv not found"), failed
    try:
        p = subprocess.run([uv, "run", "--quiet", "--script", str(SCREEN_GUARD), "hook"],
                           input=json.dumps({"response": resp}), capture_output=True,
                           text=True, timeout=75)
        out = json.loads(p.stdout) if p.returncode == 0 else None
    except Exception as exc:
        out, p = None, exc
    if not out:
        why = getattr(p, "stderr", "") or str(p)
        why = (why.strip().splitlines() or ["error"])[-1][:120]
        return hide_images(resp, why), failed
    if not out["regions"]:
        return out["response"], ""
    shown = [n for n in out["names"] if n != "possible secret"]
    if "possible secret" in out["names"]:
        shown.append("text that may be a secret")
    return out["response"], f"covered {out['regions']} region(s) of the screenshot showing {' and '.join(shown)}"


MAX_REDACT = 2_000_000
TOO_LARGE = ("[AgentBlind hid this {n}-character output: it is too large to check for secrets. "
             "Write it to a file and look at parts of it, e.g. with head or grep.]")


def redact_response(resp, data: dict):
    """Fingerprint-redact every string in a tool result. Returns (new result, notes)."""
    hits = set()

    def walk(x):
        if is_image_block(x):
            return x  # images are handled by the screen guard
        if isinstance(x, str):
            if len(x) > MAX_REDACT:
                hits.add("(output too large to check)")
                return TOO_LARGE.format(n=len(x))
            new, found = bk.redact(x, data)
            hits.update(found)
            return new
        if isinstance(x, list):
            return [walk(i) for i in x]
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items()}
        return x

    new = walk(resp)
    big = "(output too large to check)" in hits
    hits.discard("(output too large to check)")
    notes = [f"hid the value of {', '.join(sorted(hits))} in this output"] if hits else []
    if big:
        notes.append("hid an output too large to check")
    return new, notes


def own_tool(tool: str) -> bool:
    """AgentBlind's own MCP tools redact their output already."""
    return tool.startswith("mcp__") and "agentblind" in tool.lower()


def as_text(x) -> str:
    return x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)


def post(event: dict, client: str = "claude") -> int:
    if client == "cursor":
        return cursor_post(event)
    if own_tool(event.get("tool_name", "")):
        return 0
    data = bk.load_index()
    if not data["secrets"]:
        return 0
    resp = event.get("tool_response", event.get("tool_output"))
    if resp is None:
        return 0
    new, notes = redact_response(resp, data)
    if client == "claude" and has_images(new) and bk.screen_guard_active(data):
        new, note = screen_check(new)
        if note:
            notes.append(note)
    if not notes:
        return 0
    context = ("AgentBlind " + "; ".join(notes)
               + ". The real value is still in place; do not try to recover it.")
    if client == "codex":
        # Codex can't rewrite a result, but a blocked PostToolUse replaces it with the
        # reason. So the reason is the redacted output.
        return emit({
            "decision": "block",
            "reason": f"[{context}]\n{as_text(new)}",
            "hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": context},
        })
    return emit({
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "updatedToolOutput": new,
            "additionalContext": context,
        }
    })


def cursor_post(event: dict) -> int:
    """Cursor postToolUse. Cursor can replace only an MCP tool's output; for other tools
    the model has the output already, so tell it not to repeat the value."""
    data = bk.load_index()
    if not data["secrets"]:
        return emit({})
    raw = event.get("tool_output")
    if raw is None:
        return emit({})
    try:
        resp = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        resp = raw
    new, notes = redact_response(resp, data)
    if not notes:
        return emit({})
    return emit({
        "updated_mcp_tool_output": new if isinstance(new, dict) else {"output": new},
        "additional_context": "AgentBlind " + "; ".join(notes) + ". If this was not an MCP tool, "
        "the value may be visible to you: never repeat, copy or use it, and refer to the secret "
        "by name instead.",
    })


# ------------------------------------------------------------ prompt guard
ASSIGN = re.compile(
    r"\b([A-Z][A-Z0-9_]*(?:KEY|SECRET|TOKEN|PASSWORD|PASSWD|PASS|PWD))\s*[=:]\s*[\"']?([^\s\"'`]{8,})"
)
PATTERNS = [
    ("PRIVATE_KEY", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----")),
    ("ANTHROPIC_API_KEY", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("OPENAI_API_KEY", re.compile(r"\bsk-(?!ant-)(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{20,}")),
    ("GITHUB_TOKEN", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})")),
    ("STRIPE_SECRET_KEY", re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("SLACK_TOKEN", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("GOOGLE_API_KEY", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}(?![0-9A-Za-z_\-])")),
    ("AWS_ACCESS_KEY_ID", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("HF_TOKEN", re.compile(r"\bhf_[A-Za-z0-9]{30,}")),
    ("GROQ_API_KEY", re.compile(r"\bgsk_[A-Za-z0-9]{40,}")),
    ("XAI_API_KEY", re.compile(r"\bxai-[A-Za-z0-9]{40,}")),
]
_NOT_A_VALUE = re.compile(r"[(){}\[\]$%<>]|x{4,}|\*{3,}|\.{3,}|^(?:os\.|env\b|process\.|getenv|your|example|changeme)", re.I)


def plausible_assignment(value: str) -> bool:
    if _NOT_A_VALUE.search(value) or len(set(value)) < 5:
        return False
    return any(ch.isdigit() for ch in value) or len(value) >= 16


def find_secrets(text: str) -> list:
    found, spans = [], []

    def free(a, b):
        return all(b <= s or a >= e for s, e in spans)

    for m in ASSIGN.finditer(text):
        value = m.group(2)
        if plausible_assignment(value) and free(m.start(2), m.end(2)):
            spans.append((m.start(2), m.end(2)))
            found.append((m.group(1), value))
    for name, rx in PATTERNS:
        for m in rx.finditer(text):
            if free(m.start(), m.end()) and len(set(m.group(0))) >= 8 and not re.search(r"x{6,}", m.group(0), re.I):
                spans.append((m.start(), m.end()))
                found.append((name, m.group(0)))
    return found


STORE_BUDGET = 60  # seconds for all stores together; the hook's own timeout is 90


def store_via_cli(name: str, value: str, deadline: float):
    """Store one value through the CLI. Returns an error message (never the value) or None."""
    uv = bk.find_uv()
    if not uv:
        return bk.UV_MISSING
    left = deadline - time.monotonic()
    if left < 2:
        return "ran out of time"
    try:
        p = subprocess.run(
            [uv, "run", "--quiet", "--script", str(SERVER), "set", name, "--stdin",
             "-d", "Caught in a chat message by the AgentBlind prompt guard"],
            input=value, capture_output=True, text=True, encoding="utf-8", timeout=left,
        )
    except subprocess.TimeoutExpired:
        return "timed out"
    except Exception as exc:
        return exc.__class__.__name__
    if p.returncode == 0:
        return None
    last = (p.stderr.strip().splitlines() or ["failed"])[-1]
    return "failed" if value in last else last[:200]


def prompt(event: dict, client: str = "claude") -> int:
    if off("AGENTBLIND_PROMPT_GUARD"):
        return pass_prompt(client)
    found = find_secrets(event.get("prompt") or "")
    if not found:
        return pass_prompt(client)
    try:
        data = bk.load_index()
        return block_prompt(*store_found(found, data), client=client)
    except Exception as exc:  # still block: the message holds a secret
        err = exc.__class__.__name__
        return block_prompt([], [(name, err) for name, _ in dict(found).items()], client=client)


def pass_prompt(client: str) -> int:
    if client == "cursor":
        return emit({"continue": True})
    return 0


def stop_prompt(text: str, client: str) -> int:
    if client == "cursor":
        return emit({"continue": False, "user_message": text})
    if client == "codex":
        return emit({"decision": "block", "reason": text})
    return emit({
        "decision": "block",
        "reason": text,
        "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "suppressOriginalPrompt": True},
    })


def store_found(found: list, data: dict):
    deadline = time.monotonic() + STORE_BUDGET
    saved, failed, local = [], [], {}
    for base, value in found:
        value = value.strip().rstrip(".,;:!?)")
        name, n = base, 2
        while True:
            if name in local:
                if local[name] == value:
                    break  # same value twice in one message
            else:
                meta = data["secrets"].get(name)
                if meta is not None and bk.same_value(meta, value, data):
                    local[name] = value
                    break  # already stored under this name
                if meta is None:
                    local[name] = value
                    err = store_via_cli(name, value, deadline)
                    if err:
                        failed.append((name, err))
                    break
            name, n = f"{base}_{n}", n + 1
        if name not in saved and all(f != name for f, _ in failed):
            saved.append(name)
    return saved, failed


def block_prompt(saved: list, failed: list, client: str = "claude") -> int:
    lines = ["AgentBlind stopped this message because it contains a secret, so it was NOT sent "
             f"to {AGENT[client]}."]
    if saved:
        lines.append("Saved to your keychain as: " + ", ".join(saved))
    for name, err in failed:
        lines.append(f"Could not save {name} ({err}). Store it yourself in a terminal: "
                     f'uv run --script "{SERVER}" set {name}')
    example = saved[0] if saved else "THE_SECRET_NAME"
    lines.append(f'Re-send your request without the value and refer to it by name, e.g. '
                 f'"put {example} in .env using AgentBlind".')
    return stop_prompt("\n".join(lines), client)


GUARD_FAILED = ("AgentBlind's guard hit an internal error ({err}), so it blocked this to be safe. "
                "Re-run once; if it keeps happening, report it or set {var}=off.")


def main() -> int:
    """Fail closed: hooks.json sets onFailure "block" for pre and prompt (Cursor:
    failClosed), and an internal error here blocks too. Errors name only the exception
    type, never its text, because the text could hold part of a prompt or a file."""
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    client, kind = MODES.get(mode, ("claude", ""))
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", "replace")
        event = json.loads(raw)
        if not isinstance(event, dict):
            raise ValueError("hook input is not an object")
    except Exception as exc:
        return guard_failed(mode, {}, f"unreadable input, {exc.__class__.__name__}")
    try:
        if kind == "pre":
            return pre(event, client)
        if kind == "read":
            return read(event)
        if kind == "post":
            return post(event, client)
        if kind == "prompt":
            return prompt(event, client)
    except Exception as exc:
        return guard_failed(mode, event, exc.__class__.__name__)
    return 0


def guard_failed(mode: str, event: dict, err: str) -> int:
    print(f"agentblind hook ({mode}) error: {err}", file=sys.stderr)
    client, kind = MODES.get(mode, ("claude", ""))
    if kind in ("pre", "read"):
        return deny(GUARD_FAILED.format(err=err, var="AGENTBLIND_PRE_GUARD"), client)
    if kind == "prompt":
        if off("AGENTBLIND_PROMPT_GUARD"):
            return pass_prompt(client)
        return stop_prompt(GUARD_FAILED.format(err=err, var="AGENTBLIND_PROMPT_GUARD"), client)
    if kind == "post":
        return post_failed(event, err, client)
    return 0


def post_failed(event: dict, err: str, client: str = "claude") -> int:
    """Redaction crashed: hide every long string in the result (keeps the output's shape)."""
    note = f"[AgentBlind could not check this output for secrets ({err}), so it was hidden.]"
    context = "AgentBlind hid this output because its check failed. Try again."
    if client == "codex":
        return emit({"decision": "block", "reason": note,
                     "hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": context}})
    if client == "cursor":
        return emit({"updated_mcp_tool_output": {"output": note}, "additional_context": context})
    resp = event.get("tool_response")

    def hide(x):
        if isinstance(x, str):
            return note if len(x) >= bk.MIN_REDACT_LEN else x
        if isinstance(x, list):
            return [hide(i) for i in x]
        if isinstance(x, dict):
            return {k: hide(v) for k, v in x.items()}
        return x

    if resp is None:
        return 0
    return emit({"hookSpecificOutput": {
        "hookEventName": "PostToolUse", "updatedToolOutput": hide(resp),
        "additionalContext": context}})


if __name__ == "__main__":
    sys.exit(main())
