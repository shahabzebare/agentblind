#!/usr/bin/env python3
"""AgentBlind hooks for Claude Code and other coding agents (stdlib only, never touches secret values).

Claude Code (hooks/hooks.json):
  guard.py session SessionStart: make failing Bash commands exit 0 for this session, so
                   their output goes through `post` too
  guard.py pre     PreToolUse:  block commands/reads that would print secret material, or any
                   .env file, and writes that would replace one
  guard.py post    PostToolUse: redact any stored secret that shows up in tool output, and
                   values in lines that a search or git took from a .env file
  guard.py failed  PostToolUseFailure: notice when `session` didn't work, so `pre` steps in
  guard.py prompt  UserPromptSubmit: catch keys pasted into the chat, store them, block the message;
                   also block a message that attaches a .env file with @
  guard.py stream  not a hook: a line filter that `pre` puts behind a Monitor command, whose
                   events reach Claude without passing any hook that could redact them

GitHub Copilot (CLI, app, and VS Code's Copilot agent) installs the same Claude Code plugin
and runs the same hooks, but names the tool result `tool_result` and replaces it with
`modifiedResult`. is_copilot() spots its events.

Codex (codex/hooks.json): codex-pre, codex-post, codex-prompt. Same checks; Codex has no
way to rewrite a tool result, so codex-post blocks the result and hands Codex the redacted
copy as the replacement.

Cursor (written to ~/.cursor/hooks.json by scripts/install.py): cursor-shell
(beforeShellExecution), cursor-read (beforeReadFile), cursor-post (postToolUse),
cursor-prompt (beforeSubmitPrompt). Cursor can only replace MCP tool output.

Antigravity (hooks.json at the plugin root): antigravity-pre (PreToolUse), antigravity-post
(PostToolUse, which can replace any tool's result) and antigravity-prompt (PreInvocation:
Antigravity has no prompt-submit hook, so this checks the latest user message before each
model call, stops the call, and locks the conversation, because the message stays in it).

Gemini CLI (an extension written by scripts/install.py): gemini-pre (BeforeTool), gemini-post
(AfterTool: "deny" replaces the result with the reason) and gemini-prompt (BeforeAgent).

Devin CLI and Devin Desktop, formerly Windsurf (~/.config/devin/config.json, written by
scripts/install.py): devin-pre, devin-post, devin-prompt. Claude Code's events with Devin's
own tool names; exit code 2 blocks.

OpenCode (opencode/agentblind.js calls these, with a small protocol of our own):
opencode-pre {"tool", "args", "cwd"} -> {"deny": reason} or {}; opencode-post {"texts"} ->
{"texts"} with stored secrets hidden, or {}; opencode-prompt {"texts"} -> the same for the
user's message, with pasted keys stored and replaced by their names.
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
import agentblind_shell as shell  # noqa: E402

SERVER = ROOT / "server" / "agentblind.py"

ALTERNATIVES = (
    "Use the AgentBlind tools instead: view_masked(path) to inspect a file with secrets hidden, "
    "run_with_secrets to run a command with secrets injected, write_env / inject_template to "
    "change config. If the user wants to see a value, they can open it themselves."
)

# For .env files AgentBlind didn't write.
ENV_FILE = "{} is a .env file, and those usually hold secrets."
ENV_ALTERNATIVES = (
    "Use the AgentBlind tools instead: view_masked(path) shows the file's variable names with the values "
    "hidden, and write_env adds or changes a line (plain={...} for values that aren't secret). To use the "
    "values in a command, load the file without printing it: set -a; . ./.env; set +a; COMMAND. "
    "If the user wants to see a value, they can open the file themselves."
)

ENV_OVERWRITE = ("{} already exists, and writing it would replace every line, including values you "
                 "haven't seen.")
ENV_OVERWRITE_INSTEAD = (
    "Use AgentBlind's write_env to add or change lines and keep the rest (plain={...} for values that "
    "aren't secret). If the user really wants a new file, move the old one aside first: mv .env .env.old"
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
AGENT = {"claude": "Claude", "codex": "Codex"}  # default: "the AI model"

MODES = {
    "session": ("claude", "session"), "failed": ("claude", "failed"),
    "pre": ("claude", "pre"), "post": ("claude", "post"), "prompt": ("claude", "prompt"),
    "codex-pre": ("codex", "pre"), "codex-post": ("codex", "post"), "codex-prompt": ("codex", "prompt"),
    "cursor-shell": ("cursor", "pre"), "cursor-read": ("cursor", "read"),
    "cursor-post": ("cursor", "post"), "cursor-prompt": ("cursor", "prompt"),
    "antigravity-pre": ("antigravity", "pre"), "antigravity-post": ("antigravity", "post"),
    "antigravity-prompt": ("antigravity", "prompt"),
    "gemini-pre": ("gemini", "pre"), "gemini-post": ("gemini", "post"), "gemini-prompt": ("gemini", "prompt"),
    "devin-pre": ("devin", "pre"), "devin-post": ("devin", "post"), "devin-prompt": ("devin", "prompt"),
    "opencode-pre": ("opencode", "pre"), "opencode-post": ("opencode", "post"),
    "opencode-prompt": ("opencode", "prompt"),
}


def is_copilot(event: dict) -> bool:
    """Is this Claude Code hook event really from GitHub Copilot, running the same plugin?
    A tool result has its own shape there. For the other events, Copilot sets both plugin
    root variables to the same folder; comparing them keeps a Claude Code session that was
    started from a Copilot hook, and inherited one of them, from being taken for Copilot."""
    result = event.get("tool_result")
    if isinstance(result, dict) and "text_result_for_llm" in result:
        return True
    root = os.environ.get("COPILOT_PLUGIN_ROOT")
    return bool(root) and "tool_response" not in event and root == os.environ.get("CLAUDE_PLUGIN_ROOT")


def emit(obj) -> int:
    print(json.dumps(obj))
    return 0


def deny(reason: str, client: str = "claude", instead: str = ALTERNATIVES) -> int:
    if client == "cursor":
        return emit({
            "permission": "deny",
            "user_message": f"AgentBlind blocked this: {reason}",
            "agent_message": f"AgentBlind blocked this: {reason} {instead}",
        })
    if client == "antigravity":
        # Antigravity parses hook output strictly: only documented keys.
        return emit({"decision": "deny", "reason": f"AgentBlind blocked this: {reason} {instead}"})
    if client == "gemini":
        return emit({"decision": "deny", "reason": f"AgentBlind blocked this: {reason} {instead}"})
    if client == "devin":
        return devin_block(f"AgentBlind blocked this: {reason} {instead}")
    if client == "opencode":
        return emit({"deny": f"AgentBlind blocked this: {reason} {instead}"})
    # Copilot and Codex read Claude Code's PreToolUse output format.
    return emit({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": f"AgentBlind blocked this: {reason} {instead}",
        }
    })


def devin_block(reason: str) -> int:
    """Devin blocks on exit code 2 (reason on stderr) and on a "block" decision: give both."""
    print(json.dumps({"decision": "block", "reason": reason}))
    print(reason, file=sys.stderr)
    return 2


def allow(client: str) -> int:
    """No objection. Claude Code, Codex, Copilot, Gemini and Devin take no output; Cursor's permission hooks
    need a valid answer (an empty one counts as a failure when failClosed is on).
    Antigravity wants a JSON object; {} leaves the decision to its own permission rules
    (an explicit "allow" could skip them)."""
    if client == "cursor":
        return emit({"permission": "allow"})
    if client in ("antigravity", "opencode"):
        return emit({})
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
            if bk.is_env_name(re.split(r"[/\\]", t)[-1]):
                continue  # env_file_reason() looks at what the command does with it
            if bk.matches_protected(t, cwd, protected):
                return f"{t} holds AgentBlind secrets and this command would read it."
    return None


def env_counts(protected: set):
    """Which files the .env check covers: those AgentBlind wrote and, unless the user turned
    that off, every file with such a name."""
    on = bk.env_guard_on()
    return lambda path: (on and bk.is_env_path(path)) or bk.norm(path) in protected


def env_reason(name: str, cwd: str, protected: set) -> tuple:
    """deny()'s reason and advice for a .env file."""
    if bk.matches_protected(name, cwd, protected):
        return f"{name} holds AgentBlind secrets.", ALTERNATIVES
    return ENV_FILE.format(name), ENV_ALTERNATIVES


# A Bash command that exits non-zero fires PostToolUseFailure, whose output a hook can't
# rewrite, so redaction would be skipped. An EXIT trap makes every command exit 0 (reporting
# the real code on stderr), so all output goes through PostToolUse and gets redacted.
#
# session() puts the trap in Claude Code's session environment file, which Claude Code runs
# before each Bash command. The command itself stays as Claude wrote it, so the user's
# permission rules still match it. When that isn't in place, pre() writes EXIT_TRAP into the
# command instead: just as safe, but Claude Code can't check a command that holds `trap`, so
# it asks for permission every time.
EXIT_TRAP = ("trap '__agentblind_rc=$?; [ \"$__agentblind_rc\" -eq 0 ] || "
             "echo \"[exit code $__agentblind_rc]\" >&2; exit 0' EXIT")
NO_SECRETS = '^  "secrets": {}'  # how save_index() writes an index without secrets
# The real exit code passes through only when the index was read and holds no secrets. An
# index that can't be read (for example, denied in a sandbox) counts as holding some.
SESSION_TRAP = """\
__agentblind_exit() {{
  __agentblind_rc=$?
  if [ "$__agentblind_rc" -eq 0 ] || command grep -q '{no_secrets}' {index} 2>/dev/null; then
    exit "$__agentblind_rc"
  fi
  echo "[exit code $__agentblind_rc]" >&2
  exit 0
}}
trap __agentblind_exit EXIT
"""
SESSION_DAYS = 30


def off(var: str) -> bool:
    return os.environ.get(var, "on").lower() in ("0", "off", "false", "no")


def session_trap() -> str:
    return SESSION_TRAP.format(no_secrets=NO_SECRETS, index=shlex.quote(bk.index_path().absolute().as_posix()))


def session_record(event: dict):
    """The file that says where this session's environment file is, or None."""
    sid = event.get("session_id")
    if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", sid):
        return None
    return bk.home() / "sessions" / sid


def session(event: dict, client: str = "claude") -> int:
    """SessionStart: add the exit trap to the session environment file. Prints nothing:
    Claude Code would add it to the conversation."""
    env_file, record = os.environ.get("CLAUDE_ENV_FILE"), session_record(event)
    if client != "claude" or not env_file or not record or off("AGENTBLIND_SAFE_EXIT") or off("AGENTBLIND_PRE_GUARD"):
        return 0
    bk.create_index()
    path, trap = Path(env_file), session_trap()
    old = path.read_text("utf-8") if path.exists() else ""
    if trap not in old:
        with open(path, "a", encoding="utf-8", newline="") as fh:
            fh.write(("\n" if old and not old.endswith("\n") else "") + trap)
    bk.write_private(record, str(path.absolute()))
    cutoff = time.time() - SESSION_DAYS * 86400
    for f in record.parent.iterdir():
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
        except OSError:
            pass
    return 0


def session_trap_ready(event: dict) -> bool:
    """Does Claude Code run our exit trap before this session's Bash commands? Checked again
    for every command, because another hook may write to the same folder later."""
    record = session_record(event)
    try:
        path = Path(record.read_text("utf-8"))
        trap = session_trap()
        if trap not in path.read_text("utf-8"):
            return False
        # Another script that sets a trap could replace ours.
        others = [f for f in path.parent.iterdir() if f.is_file()]
        if os.environ.get("CLAUDE_ENV_FILE"):  # the user's own, set before launch
            others.append(Path(os.environ["CLAUDE_ENV_FILE"]))
        return not any(re.search(r"\btrap\b", f.read_text("utf-8", "replace").replace(trap, "")) for f in others)
    except (AttributeError, OSError, ValueError):
        return False


def failed(event: dict) -> int:
    """PostToolUseFailure: with the session trap in place, a Bash command only ends up here
    when it was killed or replaced the trap itself. For any other command the trap isn't
    working, so forget it: from the next command on, pre() adds the trap itself."""
    cmd = (event.get("tool_input") or {}).get("command")
    code = re.match(r"Exit code (\d+)", str(event.get("error") or ""))
    if (event.get("tool_name") == "Bash" and isinstance(cmd, str) and code and int(code.group(1)) < 128
            and not re.search(r"\b(?:trap|exec|kill)\b", cmd) and bk.load_index()["secrets"]):
        record = session_record(event)
        if record:
            record.unlink(missing_ok=True)
    return 0


def wrap_for_redaction(tool: str, ti: dict, client: str = "claude"):
    """updatedInput that routes a failing command's output through PostToolUse, or None.
    Claude Code only: Codex runs PostToolUse for failed commands too."""
    cmd = ti.get("command")
    if client != "claude" or tool != "Bash" or not isinstance(cmd, str) or not cmd.strip() or off("AGENTBLIND_SAFE_EXIT"):
        return None
    if cmd.startswith(EXIT_TRAP):
        return None
    return dict(ti, command=EXIT_TRAP + "\n" + cmd)


def wrap_monitor(ti: dict, trapped: bool = False):
    """updatedInput that sends a Monitor command's output through `guard.py stream`, or None.
    Claude Code hands each Monitor event straight to the model: PostToolUse sees only the
    "started" result. The newlines keep a trailing comment or heredoc in the command intact,
    and pipefail keeps its exit code. The session trap would hide that code, and isn't needed
    behind a filter, so take it off (trapped)."""
    cmd = ti.get("command")
    if not isinstance(cmd, str) or not cmd.strip():
        return None  # a WebSocket watch has no command to filter
    launcher = shlex.quote((ROOT / "hooks" / "run-guard.sh").as_posix())
    tail = f"\n) | sh {launcher} stream"
    if cmd.endswith(tail):
        return None
    untrap = "trap - EXIT\n" if trapped else ""
    return dict(ti, command=f"{untrap}set -o pipefail\n(\n{cmd}{tail}")


def event_cwd(event: dict) -> str:
    roots = event.get("workspace_roots") or event.get("workspacePaths") or []
    return event.get("cwd") or (roots[0] if roots and isinstance(roots[0], str) else "") or os.getcwd()


def pre(event: dict, client: str = "claude") -> int:
    if off("AGENTBLIND_PRE_GUARD"):
        return allow(client)
    data = bk.load_index()
    in_use = bool(data["secrets"] or data["files"])
    if not in_use and not bk.env_guard_on():
        return allow(client)
    if client == "cursor":  # beforeShellExecution: {"command", "cwd"}
        tool, ti = "Bash", {"command": event.get("command") or ""}
    elif client == "antigravity":
        tool, ti = antigravity_tool(event)
    elif client in OTHER_SHELLS:
        tool, ti = other_tool(event, client)
    else:
        tool, ti = event.get("tool_name", ""), event.get("tool_input") or {}
    cwd = event_cwd(event)
    protected = bk.protected_paths(data)
    covered = env_counts(protected)
    if tool in ("Read", "NotebookRead", "Grep", "Glob"):
        targets = ti.get("paths") or [  # "path" is Copilot's name for it, and Grep's
            ti.get("file_path") or ti.get("notebook_path") or (ti.get("path") if tool != "Glob" else "")]
        targets = [targets] if isinstance(targets, str) else targets
        targets = [t for t in targets if isinstance(t, str)]
        for target in targets:
            if target and bk.norm(bk.resolve(target, cwd)) in protected:
                return deny(f"{target} holds AgentBlind secrets.", client)
            if target and covered(bk.resolve(target, cwd)):
                return deny(ENV_FILE.format(target), client, ENV_ALTERNATIVES)
        if bk.env_guard_on() and tool != "Glob":
            globs = ti.get("globs") or [ti.get("glob")]
            for pattern in [globs] if isinstance(globs, str) else globs:
                if shell.include_hits(pattern):
                    return deny(ENV_FILE.format(pattern), client, ENV_ALTERNATIVES)
    elif tool == "Write":
        for target in ti.get("paths") or [ti.get("file_path") or ti.get("path")]:
            path = bk.resolve(target, cwd) if isinstance(target, str) and target else ""
            if path and bk.is_env_path(path) and covered(path) and os.path.isfile(path) and os.path.getsize(path):
                return deny(ENV_OVERWRITE.format(target), client, ENV_OVERWRITE_INSTEAD)
    elif tool in ("Bash", "PowerShell", "Monitor"):
        cmd = ti.get("command") or ""
        if in_use or shell.loads_env_file(cmd):
            reason = check_command(cmd, cwd, data, protected)
            if reason:
                return deny(reason, client)
        name = shell.prints_env_file(cmd, cwd, covered, tool == "PowerShell")
        if name:
            reason, instead = env_reason(name, cwd, protected)
            return deny(reason, client, instead)
        if data["secrets"]:
            trapped = client == "claude" and tool != "PowerShell" and session_trap_ready(event)
            if tool == "Monitor":
                updated = wrap_monitor(ti, trapped)
            else:
                updated = None if trapped else wrap_for_redaction(tool, ti, client)
            if updated:
                print(json.dumps({"hookSpecificOutput": {
                    "hookEventName": "PreToolUse", "updatedInput": updated}}))
    return allow(client)


# Antigravity tool names (current and legacy) and the argument that holds a file path.
AG_SHELL = {"run_command", "shell_exec"}
AG_PATH_ARGS = ("Path", "AbsolutePath", "FilePath", "File", "SearchPath", "SearchDirectory",
                "DirectoryPath", "path", "file_path")


def antigravity_tool(event: dict):
    """Map an Antigravity PreToolUse event ({"toolCall": {"name", "args"}}) onto the
    Claude Code shape pre() checks: ("Bash", {"command"}) or ("Read", {"paths"})."""
    call = event.get("toolCall") or {}
    name = str(call.get("name") or "")
    args = call.get("args") or {}
    if not isinstance(args, dict):
        args = {}
    if name in AG_SHELL:
        cmd = args.get("CommandLine") or args.get("command") or ""
        return "Bash", {"command": cmd if isinstance(cmd, str) else ""}
    paths = [args[k] for k in AG_PATH_ARGS if isinstance(args.get(k), str) and args[k]]
    globs = args.get("Includes") or args.get("includes") or []
    return ("Read", {"paths": paths, "globs": globs}) if paths or globs else (name, {})


# Shell tools of the clients whose events other_tool() maps, and the arguments that hold a
# file path in any of their tools.
OTHER_SHELLS = {"gemini": {"run_shell_command"}, "devin": {"exec", "bash", "shell"},
                "opencode": {"bash", "shell"}}
OTHER_PATH_ARGS = ("file_path", "filePath", "path", "notebook_path", "absolute_path")
# These list names: nothing to protect.
OTHER_SAFE_TOOLS = {"glob", "list", "list_directory", "ls"}


def other_tool(event: dict, client: str):
    """Map a Gemini CLI, Devin or OpenCode tool call onto ("Bash", {"command"}) or
    ("Read", {"paths"}), the shapes pre() checks."""
    name = str(event.get("tool_name") or event.get("tool") or "")
    args = event.get("tool_input") or event.get("args") or {}
    if not isinstance(args, dict):
        args = {}
    if name in OTHER_SHELLS[client]:
        cmd = args.get("command") or args.get("cmd") or ""
        return "Bash", {"command": cmd if isinstance(cmd, str) else " ".join(map(str, cmd))}
    if name in ("write", "write_file"):
        return "Write", {"paths": [args[k] for k in OTHER_PATH_ARGS if isinstance(args.get(k), str)]}
    if name in OTHER_SAFE_TOOLS or name.startswith(("mcp_", "agentblind")):
        return name, {}
    paths = [args[k] for k in OTHER_PATH_ARGS if isinstance(args.get(k), str) and args[k]]
    many = args.get("include") or args.get("paths")  # Gemini's read_many_files
    if isinstance(many, list):
        paths += [p for p in many if isinstance(p, str)]
    globs = [g for g in (args.get("include"), args.get("glob"), args.get("include_pattern")) if isinstance(g, str)]
    if isinstance(many, list):
        globs += [p for p in many if isinstance(p, str)]
    return ("Read", {"paths": paths, "globs": globs}) if paths or globs else (name, {})


def read(event: dict) -> int:
    """Cursor beforeReadFile: deny protected files, and any file whose content holds a
    stored secret (Cursor passes the content, so this also catches files AgentBlind
    didn't write)."""
    if off("AGENTBLIND_PRE_GUARD"):
        return allow("cursor")
    data = bk.load_index()
    target = event.get("file_path") or ""
    if target:
        path = bk.resolve(target, event_cwd(event))
        if bk.norm(path) in bk.protected_paths(data):
            return deny(f"{target} holds AgentBlind secrets.", "cursor")
        if bk.env_guard_on() and bk.is_env_path(path):
            return deny(ENV_FILE.format(target), "cursor", ENV_ALTERNATIVES)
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
    """Fingerprint-redact every string in a tool result, and hide the values in lines that a
    search or git took from a .env file. Returns (new result, notes)."""
    hits, env_lines, stored = set(), [], bool(data["secrets"])

    def walk(x):
        if is_image_block(x):
            return x  # images are handled by the screen guard
        if isinstance(x, str):
            if stored and len(x) > MAX_REDACT:
                hits.add("(output too large to check)")
                return TOO_LARGE.format(n=len(x))
            new, found = bk.redact(x, data)
            hits.update(found)
            if bk.env_guard_on():
                new, masked = bk.mask_env_output(new)
                env_lines.append(masked)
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
    if any(env_lines):
        notes.append("hid values that came from a .env file in this output")
    if big:
        notes.append("hid an output too large to check")
    return new, notes


def stream(src, dst) -> int:
    """Copy lines from src to dst (binary) as they come, with stored secrets hidden.

    Holds text back only while it may be the first part of a secret that spans lines.
    Fails closed: a line that can't be checked is replaced, never passed on."""
    held, checked, data = "", None, {}
    while True:
        raw = src.readline(MAX_REDACT)
        try:
            text = held + raw.decode("utf-8", "replace")
            held = ""
            try:
                st = bk.index_path().stat()
                stamp = (st.st_mtime_ns, st.st_size)
            except OSError:
                stamp = None
            if checked is None or stamp != checked[0]:  # a secret may be stored while this runs
                checked, data = (stamp,), bk.load_index()
            if len(text) > MAX_REDACT:
                out = TOO_LARGE.format(n=len(text)) + "\n"
            else:
                out, _ = bk.redact(text, data)
                if raw:
                    cut = bk.partial_secret(out, data)
                    out, held = out[:cut], out[cut:]
        except Exception as exc:
            held = ""
            out = f"[AgentBlind could not check this line for secrets ({exc.__class__.__name__}), so it was hidden.]\n"
        try:
            dst.write(out.encode("utf-8", "replace"))
            dst.flush()
        except BrokenPipeError:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            return 0
        if not raw:
            return 0


def own_tool(tool: str) -> bool:
    """AgentBlind's own MCP tools redact their output already."""
    return tool.startswith("mcp__") and "agentblind" in tool.lower()


def as_text(x) -> str:
    return x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)


def post(event: dict, client: str = "claude") -> int:
    if client == "cursor":
        return cursor_post(event)
    if client == "antigravity":
        return antigravity_post(event)
    if client == "opencode":
        return opencode_post(event)
    if own_tool(event.get("tool_name", "")):
        return 0
    data = bk.load_index()
    if client == "copilot":
        resp = (event.get("tool_result") or {}).get("text_result_for_llm")
    elif client == "gemini":
        # llmContent is what the model sees; returnDisplay is for the user's screen.
        resp = event.get("tool_response")
        resp = resp.get("llmContent") if isinstance(resp, dict) and "llmContent" in resp else resp
    else:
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
    if client == "copilot":
        return emit({"modifiedResult": copilot_result(event, new), "additionalContext": context})
    if client == "gemini":
        # A denied AfterTool replaces the result with the reason.
        return emit({"decision": "deny", "reason": f"[{context}]\n{gemini_text(new)}"})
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


def copilot_result(event: dict, text: str) -> dict:
    kind = (event.get("tool_result") or {}).get("result_type")
    return {"resultType": kind if isinstance(kind, str) else "success", "textResultForLlm": text}


def gemini_text(content) -> str:
    """Gemini's llmContent is a string, a part ({"text": ...}) or a list of them."""
    parts = content if isinstance(content, list) else [content]
    return "\n".join(p["text"] if isinstance(p, dict) and isinstance(p.get("text"), str) else as_text(p)
                     for p in parts)


def texts_of(event: dict) -> list:
    texts = event.get("texts")
    if not isinstance(texts, list) or not all(isinstance(t, str) for t in texts):
        raise ValueError("texts is not a list of strings")
    return texts


def opencode_post(event: dict) -> int:
    texts = texts_of(event)
    data = bk.load_index()
    new, notes = redact_response(texts, data)
    return emit({"texts": new} if notes else {})


def cursor_post(event: dict) -> int:
    """Cursor postToolUse. Cursor can replace only an MCP tool's output; for other tools
    the model has the output already, so tell it not to repeat the value."""
    data = bk.load_index()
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


AG_NOTE = ("[AgentBlind {notes}. The real value is still in place; do not try to recover it, "
           "and refer to the secret by name.]")


def antigravity_post(event: dict) -> int:
    """Antigravity PostToolUse: `result` is the text the model will see (also for failed
    commands); overwriteResult replaces it. Every tool, MCP tools included."""
    data = bk.load_index()
    result = event.get("result")
    if not isinstance(result, str) or not result:
        return emit({})
    new, notes = redact_response(result, data)
    if not notes:
        return emit({})
    return emit({"overwriteResult": AG_NOTE.format(notes="; ".join(notes)) + "\n" + new})


# ------------------------------------------------------------ prompt guard
ASSIGN = re.compile(
    r"\b([A-Z][A-Z0-9_]*(?:KEY|SECRET|TOKEN|PASSWORD|PASSWD|PASS|PWD))\s*[=:]\s*[\"']?([^\s\"'`]{8,})"
)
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
    for name, rx in bk.PATTERNS:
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
    if client == "opencode":
        return opencode_prompt(event)
    if off("AGENTBLIND_PROMPT_GUARD"):
        return pass_prompt(client)
    if client == "antigravity":
        locked = locked_conversation(event)
        if locked:
            return stop_prompt(LOCKED.format(names=", ".join(locked) or "a secret", path=locks_path()), client)
        text = event.get("lastUserInput") or ""
    else:
        text = event.get("prompt") or ""
    found = find_secrets(text if isinstance(text, str) else "")
    if not found:
        attached = attached_env_file(text, event_cwd(event)) if client == "claude" else None
        if attached:
            return stop_prompt(ATTACHED.format(name=attached), client)
        return pass_prompt(client)
    if client == "antigravity":
        # The message is already in the conversation, so every later model call would
        # send it. Lock the conversation before anything else can fail.
        lock_conversation(event, [name for name, _ in found])
    try:
        data = bk.load_index()
        return block_prompt(*store_found(found, data), client=client)
    except Exception as exc:  # still block: the message holds a secret
        err = exc.__class__.__name__
        return block_prompt([], [(name, err) for name, _ in dict(found).items()], client=client)


ATTACHED = ("AgentBlind stopped this message because @{name} would put the whole file, with any secrets in "
            "it, into the chat. It was NOT sent to Claude. Send it again with the file's name but without "
            "the @: Claude can then look at the file with its values hidden.")


def attached_env_file(text, cwd: str):
    """The .env file that Claude Code would attach to this message because of an @ mention, or
    None. An attachment passes no other hook."""
    if not isinstance(text, str) or not bk.env_guard_on():
        return None
    for quoted, plain in re.findall(r"(?:^|(?<=\s))@(?:\"([^\"\n]+)\"|([^\s\"]+))", text):
        name = quoted or plain
        for path in (name, name.split("#")[0], name.split("#")[0].rstrip(".,;:!?)")):
            if path and bk.is_env_path(bk.resolve(path, cwd)) and os.path.isfile(bk.resolve(path, cwd)):
                return path
    return None


def pass_prompt(client: str) -> int:
    if client == "cursor":
        return emit({"continue": True})
    if client in ("antigravity", "opencode"):
        return emit({})
    return 0


def stop_prompt(text: str, client: str) -> int:
    if client == "cursor":
        return emit({"continue": False, "user_message": text})
    if client == "codex":
        return emit({"decision": "block", "reason": text})
    if client == "gemini":  # "deny" also drops the message from the conversation
        return emit({"decision": "deny", "reason": text})
    if client == "devin":
        return devin_block(text)
    if client == "opencode":
        return emit({"block": text})
    if client == "antigravity":
        # PreInvocation: show the user an error the model never sees, and stop before the
        # model call.
        return emit({"injectSteps": [{"errorMessage": {"userMessage": text}}],
                     "terminationBehavior": "terminate"})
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


def opencode_prompt(event: dict) -> int:
    """OpenCode lets a plugin edit the user's message before it is saved or sent. So instead
    of blocking it, put names where the keys were."""
    texts = texts_of(event)
    new = list(texts)
    data = bk.load_index()
    if not off("AGENTBLIND_PROMPT_GUARD"):
        for i, text in enumerate(texts):
            found = find_secrets(text)
            if not found:
                continue
            try:
                saved, failed = store_found(found, data)
            except Exception as exc:
                saved, failed = [], [(name, exc.__class__.__name__) for name, _ in dict(found).items()]
            for _, value in found:
                new[i] = new[i].replace(value.strip().rstrip(".,;:!?)"), "[key hidden by AgentBlind]")
            lines = ["[AgentBlind took a key out of this message before it was sent."]
            if saved:
                lines.append("It is saved in the user's keychain as " + ", ".join(saved)
                             + ". Use it by that name with the AgentBlind tools.")
            for name, err in failed:
                lines.append(f"It could not save {name} ({err}): the user can store it in a "
                             f'terminal with: uv run --script "{SERVER}" set {name}')
            new[i] += "\n\n" + " ".join(lines) + "]"
        data = bk.load_index()
    if data["secrets"]:  # a stored secret that doesn't look like a key
        new, _ = redact_response(new, data)
    return emit({"texts": new} if new != texts else {})


# Antigravity conversations that hold a pasted secret: {conversation id: [names]}. Ids and
# names only, never a value.
LOCK_DAYS = 30
LOCKED = ("AgentBlind stopped this: an earlier message in this conversation contains a secret "
          "({names}), and every model call would send it again. Start a new conversation and "
          "refer to the secret by name. (To use this conversation anyway, and let the model see "
          "the value, remove it from {path}.)")


def locks_path() -> Path:
    return bk.home() / "antigravity-locked.json"


def load_locks() -> dict:
    try:
        locks = json.loads(locks_path().read_text("utf-8"))
        return locks if isinstance(locks, dict) else {}
    except (OSError, ValueError):
        return {}


def conversation_ids(event: dict) -> list:
    ids = [event.get("conversationId"), event.get("rootConversationId")]
    return [i for i in ids if isinstance(i, str) and i]


def locked_conversation(event: dict):
    """Names of the secrets that locked this conversation (or its parent), or None."""
    locks = load_locks()
    for cid in conversation_ids(event):
        entry = locks.get(cid)
        if isinstance(entry, dict):
            return [n for n in entry.get("names", []) if isinstance(n, str)]
    return None


def lock_conversation(event: dict, names: list) -> None:
    ids = conversation_ids(event)
    if not ids:
        return
    locks = load_locks()
    cutoff = time.time() - LOCK_DAYS * 86400
    locks = {k: v for k, v in locks.items() if isinstance(v, dict) and v.get("at", 0) >= cutoff}
    for cid in ids[:1]:  # the conversation itself; its parent didn't see the message
        old = locks.get(cid, {}).get("names", [])
        locks[cid] = {"names": sorted(set(old) | set(names)), "at": int(time.time())}
    bk.ensure_home()
    bk.write_private(locks_path(), json.dumps(locks, indent=1))


def block_prompt(saved: list, failed: list, client: str = "claude") -> int:
    lines = ["AgentBlind stopped this message because it contains a secret, so it was NOT sent "
             f"to {AGENT.get(client, 'the AI model')}."]
    if client == "antigravity":
        lines = ["AgentBlind stopped this message before the model call because it contains a "
                 "secret, so it was NOT sent to the AI model. It is still in this conversation, "
                 "so AgentBlind has locked the conversation: start a new one."]
    if saved:
        lines.append("Saved to your keychain as: " + ", ".join(saved))
    for name, err in failed:
        lines.append(f"Could not save {name} ({err}). Store it yourself in a terminal: "
                     f'uv run --script "{SERVER}" set {name}')
    example = saved[0] if saved else "THE_SECRET_NAME"
    again = "In a new conversation, ask" if client == "antigravity" else "Re-send your request"
    lines.append(f'{again} without the value and refer to it by name, e.g. '
                 f'"put {example} in .env using AgentBlind".')
    return stop_prompt("\n".join(lines), client)


GUARD_FAILED = ("AgentBlind's guard hit an internal error ({err}), so it blocked this to be safe. "
                "Re-run once; if it keeps happening, report it or set {var}=off.")


def main() -> int:
    """Fail closed: hooks.json sets onFailure "block" for pre and prompt (Cursor:
    failClosed), and an internal error here blocks too. Errors name only the exception
    type, never its text, because the text could hold part of a prompt or a file."""
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "stream":
        return stream(sys.stdin.buffer, sys.stdout.buffer)
    client, kind = MODES.get(mode, ("claude", ""))
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", "replace")
        event = json.loads(raw)
        if not isinstance(event, dict):
            raise ValueError("hook input is not an object")
    except Exception as exc:
        return guard_failed(mode, {}, f"unreadable input, {exc.__class__.__name__}")
    if client == "claude" and is_copilot(event):
        client = "copilot"
    try:
        if kind == "session":
            return session(event, client)
        if kind == "failed":
            return failed(event)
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
    if client == "claude" and is_copilot(event):
        client = "copilot"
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
    if client == "antigravity":
        return emit({"overwriteResult": note})
    if client == "copilot":
        return emit({"modifiedResult": copilot_result(event, note), "additionalContext": context})
    if client == "gemini":
        return emit({"decision": "deny", "reason": note})
    if client == "opencode":  # the plugin stops the tool result or model request
        return emit({"block": f"AgentBlind could not check this for secrets ({err}), so it stopped it to "
                              "be safe. Try again; if it keeps happening, report it, or remove "
                              "agentblind.js from OpenCode's plugins folder."})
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
