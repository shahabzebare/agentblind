#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "mcp>=1.7.0,<2",
#   "keyring>=24",
#   "pyperclip>=1.8",
# ]
# ///
"""AgentBlind: let AI agents configure API keys without ever seeing them.

Run as an MCP server (`serve`) or as a CLI for the human (`set`, `list`, ...).
Secret values live in the OS keychain (macOS Keychain, Windows Credential
Manager, Linux Secret Service). Tools only ever return secret *names*.
"""

import argparse
import base64
import getpass
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import agentblind_common as bk  # noqa: E402

SERVICE = "agentblind"
SYSTEM = platform.system()  # Darwin | Windows | Linux
SCRIPT = Path(__file__).resolve()
# Plugin installs (Claude Code, Codex, Cursor, Antigravity, the .mcpb bundle) keep this file in
# server/ next to lib/ and hooks/. The PyPI package installs it as a plain module instead.
FROM_PYPI = not (SCRIPT.parent.parent / "lib" / "agentblind_common.py").is_file()
SCREEN_GUARD = SCRIPT.parent.parent / "hooks" / "screen_guard.py"
DIALOG_TIMEOUT = 300
MAX_OUTPUT = 20000


class AgentBlindError(Exception):
    """An error whose message is safe to show the agent (never contains a value)."""


def cli_hint(name: str) -> str:
    if FROM_PYPI:
        return f"agentblind set {name}" if shutil.which("agentblind") else f"uvx agentblind set {name}"
    return f'uv run --script "{SCRIPT}" set {name}'


# ================================================================ storage
class Store:
    def __init__(self):
        self._kr = None
        self._decided = False
        self.backend = "not checked yet"

    def _keyring(self):
        if self._decided:
            return self._kr
        self._decided = True
        if os.environ.get("AGENTBLIND_STORE", "").lower() == "file":
            self.backend = f"file {bk.vault_path()} (forced by AGENTBLIND_STORE=file)"
            return None
        try:
            import keyring
            from keyring.backends import fail

            kr = keyring.get_keyring()
            inner = getattr(kr, "backends", None)
            if isinstance(kr, fail.Keyring) or "null" in type(kr).__module__ or inner == []:
                raise RuntimeError("no keychain backend available")
            keyring.get_password(SERVICE, "__agentblind_probe__")
            self._kr = keyring
            self.backend = f"OS keychain ({type(kr).__module__}.{type(kr).__name__})"
        except Exception as exc:  # no Secret Service / D-Bus, etc.
            self._kr = None
            self.backend = (
                f"file {bk.vault_path()} (mode 600) because no OS keychain is usable: {exc}"
            )
        return self._kr

    def _file(self) -> dict:
        try:
            return json.loads(bk.vault_path().read_text("utf-8"))
        except (OSError, ValueError):
            return {}

    def get(self, name: str) -> Optional[str]:
        kr = self._keyring()
        if kr:
            return kr.get_password(SERVICE, name)
        return self._file().get(name)

    def set(self, name: str, value: str) -> None:
        kr = self._keyring()
        if kr:
            kr.set_password(SERVICE, name, value)
            return
        data = self._file()
        data[name] = value
        bk.ensure_home()
        bk.write_private(bk.vault_path(), json.dumps(data))

    def delete(self, name: str) -> None:
        kr = self._keyring()
        if kr:
            try:
                kr.delete_password(SERVICE, name)
            except Exception:
                pass
            return
        data = self._file()
        if data.pop(name, None) is not None:
            bk.write_private(bk.vault_path(), json.dumps(data))


STORE = Store()


def validate_name(name: str) -> str:
    if not isinstance(name, str) or not bk.NAME_RE.match(name):
        raise AgentBlindError(
            f"Invalid secret name {name!r}. Use letters, digits, '_', '.', '-' "
            "and start with a letter, e.g. OPENAI_API_KEY."
        )
    return name


def short_warning(name: str, value: str) -> str:
    if len(value) >= bk.MIN_REDACT_LEN:
        return ""
    return (f"Note: {name} is shorter than {bk.MIN_REDACT_LEN} characters, so the Claude Code "
            "hooks can't hide it in ordinary tool output. AgentBlind's own tools still do.")


def store_secret(name: str, value: str, description: str = "") -> str:
    """Store a value and its fingerprints. Returns a warning (never the value) or ""."""
    validate_name(name)
    value = value.strip()
    if not value:
        raise AgentBlindError("Empty value: nothing was stored.")
    STORE.set(name, value)
    data = bk.load_index()
    now = bk.now_stamp()
    meta = data["secrets"].get(name, {})
    meta["description"] = description or meta.get("description", "")
    meta.setdefault("created", now)
    meta["updated"] = now
    meta["fps"] = bk.fingerprints(data, value)
    meta["fp_version"] = bk.FP_VERSION
    meta["scannable"] = len(value) >= bk.MIN_REDACT_LEN  # list_secrets can find it in files
    data["secrets"][name] = meta
    bk.save_index(data)
    return short_warning(name, value)


def refresh_fingerprints(values: dict) -> None:
    """Re-fingerprint secrets stored by an older version (new escaped forms)."""
    data = bk.load_index()
    stale = [n for n in values
             if n in data["secrets"] and data["secrets"][n].get("fp_version") != bk.FP_VERSION]
    if not stale:
        return
    for n in stale:
        data["secrets"][n]["fps"] = bk.fingerprints(data, values[n])
        data["secrets"][n]["fp_version"] = bk.FP_VERSION
    bk.save_index(data)


def require_value(name: str) -> str:
    validate_name(name)
    value = STORE.get(name)
    if value is None:
        raise AgentBlindError(
            f"No secret named {name}. Call request_secret to ask the user for it "
            "(list_secrets shows what exists)."
        )
    refresh_fingerprints({name: value})
    return value


def all_values() -> dict:
    """Every stored value, for exact redaction inside AgentBlind's own tools."""
    out = {}
    for name in bk.load_index()["secrets"]:
        try:
            value = STORE.get(name)
        except Exception:
            value = None
        if value:
            out[name] = value
    refresh_fingerprints(out)
    return out


def delete_secret(name: str) -> bool:
    validate_name(name)
    data = bk.load_index()
    existed = data["secrets"].pop(name, None) is not None or STORE.get(name) is not None
    STORE.delete(name)
    bk.save_index(data)
    return existed


EXACT_MIN = 4  # AgentBlind's own tools hide values down to this length (the hooks: 8)


def redact_known(text: str, values: dict) -> str:
    """Redact the secrets we hold in memory (every form, short ones too), then
    anything else the fingerprints know of."""
    if not text:
        return text
    pairs = []
    for name, value in values.items():
        for v in bk.forms(value):
            if len(v) >= EXACT_MIN:
                pairs.append((v, name))
    for v, name in sorted(pairs, key=lambda p: -len(p[0])):
        text = text.replace(v, bk.placeholder(name))
    text, _ = bk.redact(text, bk.load_index())
    return text


# ========================================================== hidden input
class DialogUnavailable(Exception):
    pass


def _one_line(s: str, limit: int = 300) -> str:
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", s or "").strip()
    return s[:limit]


def ask_hidden(name: str, description: str) -> Optional[str]:
    """Show a native hidden-input dialog. Returns the value, or None if cancelled."""
    msg = f"An AI agent needs the secret {name}."
    if description:
        msg += f"\nPurpose: {_one_line(description)}"
    msg += "\n\nPaste the value. It goes straight to your keychain; the agent never sees it."
    if SYSTEM == "Darwin":
        return _ask_mac(msg)
    if SYSTEM == "Windows":
        return _ask_windows(name, msg)
    return _ask_linux(msg)


def _applescript_str(s: str) -> str:
    parts = ['"' + p.replace("\\", "\\\\").replace('"', '\\"') + '"' for p in s.split("\n")]
    return " & return & ".join(parts)


def _ask_mac(msg: str) -> Optional[str]:
    script = f"""try
    activate
end try
set r to display dialog {_applescript_str(msg)} default answer "" with hidden answer with title "AgentBlind" buttons {{"Cancel", "Save"}} default button "Save" cancel button "Cancel" giving up after {DIALOG_TIMEOUT}
if gave up of r then error number -128
return text returned of r
"""
    p = subprocess.run(
        ["osascript", "-"], input=script, capture_output=True, text=True, timeout=DIALOG_TIMEOUT + 30
    )
    if p.returncode != 0:
        if "-128" in p.stderr:
            return None
        raise DialogUnavailable(_one_line(p.stderr, 200))
    return p.stdout[:-1] if p.stdout.endswith("\n") else p.stdout


def _ask_windows(name: str, msg: str) -> Optional[str]:
    ps = shutil.which("powershell.exe") or shutil.which("powershell")
    if not ps:
        raise DialogUnavailable("powershell.exe not found")

    def q(s):
        return "'" + s.replace("'", "''") + "'"

    script = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n"
        f"try {{ $c = Get-Credential -UserName {q(name)} -Message {q(msg)} }}\n"
        "catch { [Console]::Error.Write($_.Exception.Message); exit 4 }\n"
        "if ($null -eq $c) { exit 3 }\n"
        "[Console]::Out.Write($c.GetNetworkCredential().Password)\n"
    )
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    p = subprocess.run(
        [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
        capture_output=True, text=True, encoding="utf-8", timeout=DIALOG_TIMEOUT + 30,
    )
    if p.returncode == 3:
        return None
    if p.returncode != 0:
        raise DialogUnavailable(_one_line(p.stderr, 200) or f"exit code {p.returncode}")
    return p.stdout


def _ask_linux(msg: str) -> Optional[str]:
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        raise DialogUnavailable("no graphical display")
    if shutil.which("zenity"):
        # zenity reads "_" in --text as a mnemonic marker and hides it (STRIPE_KEY shows
        # as STRIPEKEY), so double it to show a literal underscore.
        text = msg.replace("_", "__")
        cmd = ["zenity", "--entry", "--hide-text", "--title=AgentBlind", f"--text={text}",
               f"--timeout={DIALOG_TIMEOUT}"]
    elif shutil.which("kdialog"):
        cmd = ["kdialog", "--title", "AgentBlind", "--password", msg]
    else:
        raise DialogUnavailable("install zenity or kdialog for the dialog")
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=DIALOG_TIMEOUT + 30)
    if p.returncode != 0:
        return None
    return p.stdout[:-1] if p.stdout.endswith("\n") else p.stdout


# ============================================================= clipboard
def _pyperclip():
    try:
        import pyperclip
    except Exception as exc:
        raise AgentBlindError(f"Clipboard support is unavailable: {exc}")
    return pyperclip


def _linux_clip_cmds():
    """(copy_cmd, paste_cmd) for Linux. Run detached so the helper that keeps
    serving the clipboard never holds on to the MCP server's stdio pipes."""
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
        return ["wl-copy"], ["wl-paste", "-n"]
    if shutil.which("xclip"):
        return ["xclip", "-selection", "clipboard"], ["xclip", "-selection", "clipboard", "-o"]
    if shutil.which("xsel"):
        return ["xsel", "-b", "-i"], ["xsel", "-b", "-o"]
    return None


NO_CLIPBOARD = ("No clipboard available. On Linux, run inside a desktop session with xclip, "
                "xsel or wl-clipboard installed.")


def clip_write(text: str) -> None:
    if SYSTEM == "Linux":
        cmds = _linux_clip_cmds()
        if not cmds:
            raise AgentBlindError(NO_CLIPBOARD)
        try:
            p = subprocess.Popen(cmds[0], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
            p.communicate(text.encode("utf-8"), timeout=5)
        except Exception as exc:
            raise AgentBlindError(f"{NO_CLIPBOARD} ({exc.__class__.__name__})")
        return
    try:
        _pyperclip().copy(text)
    except AgentBlindError:
        raise
    except Exception as exc:
        raise AgentBlindError(f"No clipboard available ({exc.__class__.__name__}).")


def clip_read() -> Optional[str]:
    if SYSTEM == "Linux":
        cmds = _linux_clip_cmds()
        if not cmds:
            return None
        try:
            p = subprocess.run(cmds[1], capture_output=True, timeout=5, stdin=subprocess.DEVNULL)
        except Exception:
            return None
        return p.stdout.decode("utf-8", "replace") if p.returncode == 0 else ""
    try:
        return _pyperclip().paste()
    except Exception:
        return None


def clear_clipboard_later(value: str, seconds: float) -> None:
    def _clear():
        if clip_read() == value:
            try:
                clip_write("")
            except AgentBlindError:
                pass

    t = threading.Timer(seconds, _clear)
    t.daemon = True
    t.start()


def _run_quiet(cmd, script: Optional[str] = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, input=script, capture_output=True, text=True, timeout=20)


def send_paste_keystroke(press_enter: bool) -> None:
    if SYSTEM == "Darwin":
        script = 'tell application "System Events" to keystroke "v" using command down\n'
        if press_enter:
            script += 'delay 0.15\ntell application "System Events" to key code 36\n'
        p = _run_quiet(["osascript", "-"], script)
        if p.returncode != 0:
            raise AgentBlindError(
                "macOS blocked the paste keystroke. Allow the app running the agent "
                "(Terminal, iTerm, VS Code, Claude) in System Settings > Privacy & "
                f"Security > Accessibility. ({_one_line(p.stderr, 120)})"
            )
        return
    if SYSTEM == "Windows":
        keys = "^v" + ("{ENTER}" if press_enter else "")
        p = _run_quiet([
            "powershell.exe", "-NoProfile", "-Command",
            "Add-Type -AssemblyName System.Windows.Forms; "
            f"[System.Windows.Forms.SendKeys]::SendWait('{keys}')",
        ])
        if p.returncode != 0:
            raise AgentBlindError(f"Could not send Ctrl+V: {_one_line(p.stderr, 160)}")
        return
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wtype"):
        cmd = ["wtype", "-M", "ctrl", "-k", "v", "-m", "ctrl"] + (["-k", "Return"] if press_enter else [])
    elif shutil.which("xdotool"):
        cmd = ["xdotool", "key", "--clearmodifiers", "ctrl+v"] + (["Return"] if press_enter else [])
    else:
        raise AgentBlindError("No keystroke tool found. Install xdotool (X11) or wtype (Wayland).")
    p = _run_quiet(cmd)
    if p.returncode != 0:
        raise AgentBlindError(f"Could not send Ctrl+V: {_one_line(p.stderr, 160)}")


# ============================================================ file helpers
NO_PROJECT_DIR = ("AgentBlind doesn't know your project folder here (this agent starts it in "
                  "another folder), so a relative path would land in the wrong place. ")


def project_dir() -> Optional[str]:
    """The folder relative paths resolve against, or None when the server can't know it.
    Claude Code sets CLAUDE_PROJECT_DIR. Codex starts plugin servers in the plugin's own
    folder, and other clients may start them in the home folder or /."""
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return env
    cwd = os.path.realpath(os.getcwd())
    unknown = {os.path.realpath(str(SCRIPT.parent.parent)), os.path.realpath(str(Path.home())),
               os.path.realpath(os.sep)}
    return None if cwd in unknown else cwd


def resolve_path(p: str) -> Path:
    if not p:
        raise AgentBlindError("A file path is required.")
    expanded = os.path.expanduser(p)
    base = project_dir()
    if base is None and not os.path.isabs(expanded):
        raise AgentBlindError(NO_PROJECT_DIR + f"Pass the full path instead of {p!r}.")
    return Path(os.path.realpath(bk.resolve(p, base or os.getcwd())))


def write_file(path: Path, text: str) -> None:
    """Write text, keeping an existing file's permissions; new files get mode 600."""
    if path.exists():
        mode = stat.S_IMODE(path.stat().st_mode)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    else:
        bk.write_private(path, text)


def git_warning(path: Path) -> str:
    if not shutil.which("git"):
        return ""
    try:
        p = subprocess.run(["git", "-C", str(path.parent), "check-ignore", "-q", str(path)],
                           capture_output=True, timeout=10)
    except Exception:
        return ""
    if p.returncode == 1:
        return (f"\nWARNING: {path.name} is in a git repository and is NOT gitignored. "
                "Add it to .gitignore before committing.")
    return ""


# ============================================================== operations
SCAN_LIMIT = 256 * 1024  # bytes of each recorded file that list_secrets checks
# KEY=[REDACTED:...], "key": "[REDACTED:...]", key: [REDACTED:...] after redaction.
_REDACTED_KEY = re.compile(
    r"(?:^|(?<=[\s{,(\[]))[\"']?([A-Za-z_][\w.\-]*)[\"']?\s*[:=]\s*[\"']?"
    r"\[REDACTED:agentblind:([A-Za-z_][A-Za-z0-9_.-]{0,63})\]", re.M)


def scan_files(data: dict) -> tuple:
    """Which secrets each recorded file holds right now, worked out from fingerprints
    (no value is read from the store). Returns ({name: {path: set(vars)}}, missing paths)."""
    found, missing = {}, []
    for path in data["files"]:
        p = Path(path)
        try:
            with p.open("r", encoding="utf-8", errors="replace", newline="") as fh:
                text = fh.read(SCAN_LIMIT)
        except FileNotFoundError:
            missing.append(path)
            continue
        except OSError:
            continue
        masked, hits = bk.redact(text, data)
        for name in hits:
            found.setdefault(name, {}).setdefault(path, set())
        for var, name in _REDACTED_KEY.findall(masked):
            if name in hits:
                found[name][path].add(var)
    return found, missing


def collect_secrets(filter_text: str = "") -> dict:
    """Everything list_secrets shows, as data. Names, descriptions, dates and paths only:
    nothing in here is (or is derived from) a secret value."""
    data = bk.load_index()
    STORE._keyring()
    scanned, missing = scan_files(data)
    needle = (filter_text or "").strip().lower()
    rows = []
    for name in sorted(data["secrets"]):
        meta = data["secrets"][name]
        desc = meta.get("description", "")
        if needle and needle not in name.lower() and needle not in desc.lower():
            continue
        where = {p: set(v) for p, v in scanned.get(name, {}).items()}
        # A value too short to fingerprint can't be found by the scan: trust what
        # AgentBlind recorded when it wrote it, for files that still exist.
        if meta.get("scannable") is False or not meta.get("fps"):
            for path, vars_ in (meta.get("used_in") or {}).items():
                if path in data["files"] and path not in missing:
                    where.setdefault(path, set()).update(vars_)
        rows.append({
            "name": name,
            "description": desc,
            "created": meta.get("created", ""),
            "updated": meta.get("updated", ""),
            "last_used": meta.get("last_used", ""),
            "used_in": [{"file": p, "vars": sorted(v)} for p, v in sorted(where.items())],
        })
    return {
        "storage": STORE.backend,
        "total": len(data["secrets"]),
        "filter": needle,
        "secrets": rows,
        "files": list(data["files"]),
        "missing_files": missing,
    }


def op_list(filter_text: str = "") -> str:
    info = collect_secrets(filter_text)
    lines = [f"Storage: {info['storage']}"]
    rows = info["secrets"]
    if not info["total"]:
        lines.append("No secrets stored yet. Use request_secret to ask the user for one.")
    elif not rows:
        lines.append(f"No secret matches {info['filter']!r} ({info['total']} stored).")
    else:
        shown = (f"{len(rows)} of {info['total']} secret(s) match {info['filter']!r}"
                 if info["filter"] else f"{len(rows)} secret(s)")
        lines.append(f"{shown} (values are never shown):")
        for r in rows:
            lines.append("")
            lines.append(f"  {r['name']}" + (f" - {r['description']}" if r["description"] else ""))
            dates = [f"created {r['created'] or '?'}", f"updated {r['updated'] or '?'}",
                     f"last used {r['last_used']}" if r["last_used"] else "not used by AgentBlind yet"]
            lines.append("    " + ", ".join(dates))
            if r["used_in"]:
                for u in r["used_in"]:
                    as_vars = f" as {', '.join(u['vars'])}" if u["vars"] else ""
                    lines.append(f"    in {u['file']}{as_vars}")
            else:
                lines.append("    not in any file AgentBlind wrote")
    if info["files"]:
        lines.append("")
        lines.append("Files holding AgentBlind secrets (inspect with view_masked, never Read/cat):")
        lines += [f"  {f}" + (" (missing)" if f in info["missing_files"] else "")
                  for f in info["files"]]
    lines.append("")
    lines.append("Template placeholder syntax: {{agentblind:NAME}}")
    return "\n".join(lines)


def op_request(name: str, description: str = "", overwrite: bool = False) -> str:
    validate_name(name)
    if not overwrite and STORE.get(name) is not None:
        return (f"{name} is already stored, so nothing was asked. Use it as is, or call again "
                "with overwrite=true to ask the user for a new value.")
    try:
        value = ask_hidden(name, description)
    except DialogUnavailable as exc:
        return (f"Could not open a dialog on this machine ({exc}). Ask the user to run this "
                f"in their own terminal (not in the chat):\n  {cli_hint(name)}\n"
                "and tell you when it is done. Do not ask them to paste the value here.")
    if value is None:
        return f"The user cancelled the dialog; {name} was not stored."
    if not value.strip():
        return f"The user submitted an empty value; {name} was not stored."
    warn = store_secret(name, value, description)
    return (f"Stored {name} in {STORE.backend.split(' (')[0]}. You can now use it by name."
            + (f" {warn}" if warn else ""))


def op_write_env(file: str, mapping: dict, create: bool = True, plain: Optional[dict] = None) -> str:
    mapping = mapping or {}
    plain = plain or {}
    if not mapping and not plain:
        raise AgentBlindError("mapping is empty. Give {\"ENV_VAR\": \"SECRET_NAME\"}.")
    for var in list(mapping) + list(plain):
        if not bk.ENV_VAR_RE.match(var):
            raise AgentBlindError(f"Invalid environment variable name {var!r}.")
    both = set(mapping) & set(plain)
    if both:
        raise AgentBlindError(f"{', '.join(sorted(both))} is in both mapping and plain.")
    values = {var: require_value(name) for var, name in mapping.items()}
    for var, val in plain.items():
        if not isinstance(val, str) or "\n" in val or "\r" in val:
            raise AgentBlindError(f"plain value for {var} must be a single-line string.")
        values[var] = val
    path = resolve_path(file)
    if path.exists():
        with path.open("r", encoding="utf-8", newline="") as fh:
            text = fh.read()
    elif create:
        text = ""
    else:
        raise AgentBlindError(f"{path} does not exist (set create=true to create it).")

    lines, done = [], []
    for m, block in bk.env_blocks(text):  # a block is one variable, line breaks in its value included
        if m and m.group(2) in values and "=" in m.group(3):
            var = m.group(2)
            ending = block[-1][len(block[-1].rstrip("\r\n")):]
            block = [f"{m.group(1)}{var}={bk.dotenv_value(values[var])}{ending}"]
            if var not in done:
                done.append(var)
        lines += block
    added = [v for v in values if v not in done]
    if added:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines += [f"{var}={bk.dotenv_value(values[var])}\n" for var in added]
    write_file(path, "".join(lines))

    data = bk.load_index()
    bk.record_file(data, path)
    bk.record_env_vars(data, mapping.keys())
    for var, name in mapping.items():
        bk.record_use(data, name, path, var)
    bk.save_index(data)
    parts = [f"{var}={bk.placeholder(mapping[var])}" if var in mapping else f"{var}=(plain)"
             for var in values]
    summary = f"Wrote {path}: " + ", ".join(parts)
    summary += f" ({len(done)} updated, {len(added)} added)."
    return summary + git_warning(path)


TEMPLATE_SUFFIX = ".agentblind"
IN_PLACE = ("AgentBlind no longer fills a template in place: Claude Code shows the model files it "
            "wrote or read when they change on disk, which would expose the values. ")


def op_inject(template_path: str, output_path: str = "", escape: str = "none") -> str:
    src = resolve_path(template_path)
    if output_path:
        dst = resolve_path(output_path)
    elif src.name.endswith(TEMPLATE_SUFFIX) and len(src.name) > len(TEMPLATE_SUFFIX):
        dst = src.with_name(src.name[: -len(TEMPLATE_SUFFIX)])
    else:
        raise AgentBlindError(
            IN_PLACE + "Give output_path (a file you have not opened or written in this "
            f"session), or name the template like config.json{TEMPLATE_SUFFIX} so the output "
            "goes to config.json.")
    if dst == src:
        raise AgentBlindError(IN_PLACE + "output_path must be a different file from the template.")
    if not src.exists():
        raise AgentBlindError(f"Template {src} does not exist.")
    with src.open("r", encoding="utf-8", newline="") as fh:
        text = fh.read()
    names = sorted(set(bk.TEMPLATE_RE.findall(text)))
    if not names:
        raise AgentBlindError("No {{agentblind:NAME}} placeholders found in the template.")
    missing = [n for n in names if STORE.get(n) is None]
    if missing:
        raise AgentBlindError(f"Missing secrets: {', '.join(missing)}. Call request_secret first.")
    vals = {n: STORE.get(n) for n in names}
    if escape == "json":
        vals = {n: json.dumps(v)[1:-1] for n, v in vals.items()}
    elif escape != "none":
        raise AgentBlindError("escape must be 'none' or 'json'.")
    write_file(dst, bk.TEMPLATE_RE.sub(lambda m: vals[m.group(1)], text))
    data = bk.load_index()
    bk.record_file(data, dst)
    for n in names:
        bk.record_use(data, n, dst)
    bk.save_index(data)
    return (f"Injected {', '.join(names)} to {dst}. Don't open, edit or write that file yourself; "
            "change the template and inject again, and check it with view_masked."
            + git_warning(dst))


def op_run(command: str, env: Optional[dict] = None, stdin_secret: str = "",
           stdin_newline: bool = False, cwd: str = "", timeout_seconds: int = 120) -> str:
    env = env or {}
    for var in env:
        if not bk.ENV_VAR_RE.match(var):
            raise AgentBlindError(f"Invalid environment variable name {var!r}.")
    used = {name: require_value(name) for name in env.values()}
    injected = {var: used[name] for var, name in env.items()}
    stdin_value = None
    if stdin_secret:
        used[stdin_secret] = stdin_value = require_value(stdin_secret)
    full_env = os.environ.copy()
    full_env.update(injected)
    if cwd:
        workdir = str(resolve_path(cwd))
    else:
        workdir = project_dir()
        if workdir is None:
            raise AgentBlindError(NO_PROJECT_DIR + "Pass `cwd`: the full path of the folder to run in.")
    kwargs = dict(shell=True, cwd=workdir, env=full_env, capture_output=True, text=True,
                  errors="replace", timeout=max(1, min(int(timeout_seconds), 1800)))
    if stdin_value is None:
        kwargs["stdin"] = subprocess.DEVNULL
    else:
        kwargs["input"] = stdin_value + ("\n" if stdin_newline else "")
    try:
        p = subprocess.run(command, **kwargs)
        code, out, err = str(p.returncode), p.stdout, p.stderr
    except subprocess.TimeoutExpired as exc:
        def _s(b):
            return b.decode("utf-8", "replace") if isinstance(b, bytes) else (b or "")
        code, out, err = f"timeout after {timeout_seconds}s", _s(exc.stdout), _s(exc.stderr)

    data = bk.load_index()
    for name in used:
        bk.record_use(data, name)
    bk.save_index(data)

    known = {**all_values(), **used}

    def clip(s):
        s = redact_known(s, known)
        return s if len(s) <= MAX_OUTPUT else s[:MAX_OUTPUT] + f"\n... [{len(s) - MAX_OUTPUT} more chars]"

    return f"exit code: {code}\n--- stdout ---\n{clip(out)}\n--- stderr ---\n{clip(err)}"


def op_view_masked(path: str, max_chars: int = 50000) -> str:
    p = resolve_path(path)
    if not p.exists():
        raise AgentBlindError(f"{p} does not exist.")
    text = redact_known(p.read_text("utf-8", errors="replace"), all_values())
    env = bk.is_env_name(os.path.basename(path)) or bk.is_env_path(p)
    text = bk.mask_env_text(text) if env else bk.mask_secret_looking(text)
    truncated = len(text) > max_chars
    text = text[:max_chars]
    how = "every value hidden unless clearly harmless" if env else "secrets masked"
    return f"{p} ({how})\n" + text + ("\n... [truncated]" if truncated else "")


def note_exposure(name: str) -> None:
    """Turn on the screen guard for this secret and get its OCR model ready."""
    data = bk.load_index()
    bk.record_exposure(data, name)
    bk.record_use(data, name)
    bk.save_index(data)
    uv = bk.find_uv()
    guard = SCREEN_GUARD
    if uv and guard.exists() and bk.screen_guard_mode() != "off":
        try:
            subprocess.Popen([uv, "run", "--quiet", "--script", str(guard), "warmup"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            pass


def op_copy(name: str, clear_after_seconds: int = 30) -> str:
    value = require_value(name)
    note_exposure(name)
    clip_write(value)
    secs = max(5, min(int(clear_after_seconds), 600))
    clear_clipboard_later(value, secs)
    return (f"{name} is on the clipboard. The user can paste it now; it is cleared in {secs}s. "
            "Do not read the clipboard.")


def op_paste(name: str, press_enter: bool = False) -> str:
    value = require_value(name)
    note_exposure(name)
    previous = clip_read()
    clip_write(value)
    try:
        time.sleep(0.15)
        send_paste_keystroke(press_enter)
        time.sleep(0.6)
    finally:
        if clip_read() == value:
            try:
                clip_write(previous if previous is not None else "")
            except AgentBlindError:
                pass
    guard = ("Screenshots are now checked for it and any line showing it is blacked out "
             "before you see it." if bk.screen_guard_mode() != "off" else
             "The screen guard is off: if the field shows plain text, don't zoom a screenshot on it.")
    return (f"Pasted {name} into the focused field" + (" and pressed Enter" if press_enter else "")
            + f". The clipboard was restored. {guard}")


def op_delete(name: str) -> str:
    return f"Deleted {name}." if delete_secret(name) else f"No secret named {name}."


# ============================================================== MCP server
INSTRUCTIONS = """AgentBlind stores API keys, tokens and passwords so you can configure them
without ever seeing their values. Refer to secrets by NAME only.
- Never ask the user to paste a secret into the chat. If one is missing, call request_secret:
  the user types it into a hidden dialog on their own screen.
- Put secrets where they are needed with write_env (.env files), inject_template
  ({{agentblind:NAME}} placeholders in any config file), run_with_secrets (CLIs/commands),
  paste_secret (a focused GUI field during computer use) or copy_secret (user pastes).
- Never try to see a value: inspect files with view_masked instead of reading them, and do
  not print environment variables, read the keychain or read the clipboard.
- That goes for every .env file, also one that was there before: view_masked shows its variable
  names, and write_env changes a line (`plain` for values that aren't secret) and keeps the rest.
- Pass full (absolute) file paths, and give run_with_secrets a `cwd`.
- [REDACTED:agentblind:NAME] in any output means a secret was hidden from you; it is fine."""


def serve() -> None:
    import anyio
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    mcp = FastMCP("agentblind", instructions=INSTRUCTIONS, log_level="WARNING")

    async def threaded(fn, *args):
        return await anyio.to_thread.run_sync(lambda: fn(*args))

    # Clients may use these hints to decide when to ask the user, so each one states the most
    # a tool can do, not what it usually does. The reasons are in docs/DESIGN.md ("Tool hints").
    @mcp.tool(annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def list_secrets(filter: str = "") -> str:
        """List stored secrets: name, description, when each was created, updated and last
        used, and which files (and variables) hold it. Never returns values. `filter` keeps
        only secrets whose name or description contains it (case-insensitive)."""
        return op_list(filter)

    @mcp.tool(annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False))
    async def request_secret(name: str, description: str = "", overwrite: bool = False) -> str:
        """Ask the user for a secret through a hidden-input dialog on their screen and store it
        in the OS keychain. You never see the value. Use UPPER_SNAKE_CASE names such as
        OPENAI_API_KEY. `description` says what it is for (shown in the dialog). Tell the user
        to look for the AgentBlind dialog. Waits up to 5 minutes."""
        return await threaded(op_request, name, description, overwrite)

    @mcp.tool(annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False))
    def write_env(file: str, mapping: dict[str, str], create: bool = True,
                  plain: Optional[dict[str, str]] = None) -> str:
        """Set variables in a dotenv file (.env, .env.local, ...) from stored secrets.
        `mapping` is {"ENV_VAR": "SECRET_NAME"}, e.g. {"OPENAI_API_KEY": "OPENAI_API_KEY"}.
        `plain` sets ordinary non-secret values ({"APP_ENV": "local"}) in the same file, so
        you never need to Write or Edit a file that holds secrets. Existing lines are updated
        in place, others appended. Let this tool create the file. Prefer an absolute path."""
        return op_write_env(file, mapping, create, plain)

    @mcp.tool(annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False))
    def inject_template(template_path: str, output_path: str = "", escape: str = "none") -> str:
        """Fill {{agentblind:NAME}} placeholders from a template into a separate output file.
        Write the template yourself (any format: JSON, YAML, TOML, PHP...) as e.g.
        config.json.agentblind, then call this: the output goes to config.json. Or give
        output_path: a file you have not opened or written in this session. Never fills in
        place, and never Read/Edit/Write the output yourself. escape='json' escapes values
        for JSON strings."""
        return op_inject(template_path, output_path, escape)

    @mcp.tool(annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True))
    async def run_with_secrets(command: str, env: Optional[dict[str, str]] = None,
                               stdin_secret: str = "", stdin_newline: bool = False,
                               cwd: str = "", timeout_seconds: int = 120) -> str:
        """Run a shell command with secrets available, without seeing them. `env` maps
        {"ENV_VAR": "SECRET_NAME"}; reference them in the command as $ENV_VAR (%ENV_VAR% on
        Windows cmd). `stdin_secret` pipes a secret to stdin (e.g. `docker login
        --password-stdin`, `wrangler secret put X`, `gh auth login --with-token`). Secret values
        are redacted from the output. Not interactive: stdin is closed unless stdin_secret is set."""
        return await threaded(op_run, command, env, stdin_secret, stdin_newline, cwd, timeout_seconds)

    @mcp.tool(annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def view_masked(path: str) -> str:
        """Show a file with secrets masked. Use this instead of Read/cat for .env and config
        files, including ones AgentBlind didn't write. In a .env file every variable name is
        shown and every value is hidden unless it is clearly harmless (APP_ENV=local); in other
        files, stored secrets and credential-looking values are hidden."""
        return op_view_masked(path)

    @mcp.tool(annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False))
    def copy_secret(name: str, clear_after_seconds: int = 30) -> str:
        """Put a secret on the user's clipboard so they can paste it themselves. It is cleared
        automatically. Never read the clipboard afterwards."""
        return op_copy(name, clear_after_seconds)

    @mcp.tool(annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True))
    async def paste_secret(name: str, press_enter: bool = False) -> str:
        """For computer use: paste a secret into the field that currently has keyboard focus
        (clipboard + Cmd/Ctrl+V, then restores the clipboard). Click the target field first and
        call this right away. Prefer password-masked fields."""
        return await threaded(op_paste, name, press_enter)

    @mcp.tool(annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False))
    def delete_secret(name: str) -> str:
        """Delete a stored secret. Only when the user explicitly asks."""
        return op_delete(name)

    mcp.run()


# ===================================================================== CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="agentblind", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="run the MCP server (stdio)")
    s = sub.add_parser("set", help="store a secret (prompts with hidden input)")
    s.add_argument("name")
    s.add_argument("-d", "--description", default="")
    s.add_argument("--stdin", action="store_true", help="read the value from stdin")
    s.add_argument("--dialog", action="store_true", help="use the GUI dialog")
    ls = sub.add_parser("list", help="list secrets: names, dates and where they are used (never values)")
    ls.add_argument("filter", nargs="?", default="", help="only names or descriptions containing this")
    ls.add_argument("--json", action="store_true", help="print JSON (names, dates and paths only)")
    d = sub.add_parser("delete", help="delete a secret")
    d.add_argument("name")
    r = sub.add_parser("rename", help="rename a secret")
    r.add_argument("old")
    r.add_argument("new")
    c = sub.add_parser("copy", help="copy a secret to the clipboard, cleared after N seconds")
    c.add_argument("name")
    c.add_argument("--seconds", type=int, default=30)
    sub.add_parser("doctor", help="check storage, dialog and clipboard support")
    t = sub.add_parser("screen-test", help="black out secrets in a screenshot file, to check the screen guard")
    t.add_argument("image")
    a = ap.parse_args(argv)

    try:
        if a.cmd == "serve":
            serve()
        elif a.cmd == "set":
            if a.stdin:
                value = sys.stdin.buffer.read().decode("utf-8")
            elif a.dialog:
                value = ask_hidden(a.name, a.description)
                if value is None:
                    print("Cancelled.")
                    return 1
            else:
                value = getpass.getpass(f"Value for {a.name} (hidden): ")
            warn = store_secret(a.name, value, a.description)
            STORE._keyring()
            print(f"Stored {a.name} in {STORE.backend}.")
            if warn:
                print(warn, file=sys.stderr)
        elif a.cmd == "list":
            if a.json:
                print(json.dumps(collect_secrets(a.filter), indent=2))
            else:
                print(op_list(a.filter))
        elif a.cmd == "delete":
            print(op_delete(a.name))
        elif a.cmd == "rename":
            value = require_value(a.old)
            validate_name(a.new)
            old_meta = dict(bk.load_index()["secrets"].get(a.old, {}))
            store_secret(a.new, value, old_meta.get("description", ""))
            data = bk.load_index()
            for key in ("created", "last_used", "used_in"):
                if key in old_meta:
                    data["secrets"][a.new][key] = old_meta[key]
            bk.save_index(data)
            delete_secret(a.old)
            print(f"Renamed {a.old} -> {a.new}.")
        elif a.cmd == "copy":
            value = require_value(a.name)
            clip_write(value)
            print(f"{a.name} copied. Clearing the clipboard in {a.seconds}s (Ctrl+C clears now)...")
            try:
                time.sleep(a.seconds)
            except KeyboardInterrupt:
                pass
            if clip_read() == value:
                clip_write("")
            print("Clipboard cleared.")
        elif a.cmd == "doctor":
            STORE._keyring()
            print(f"Storage:   {STORE.backend}")
            print(f"Index:     {bk.index_path()}")
            if SYSTEM == "Darwin":
                dialog = "osascript" if shutil.which("osascript") else "missing osascript"
            elif SYSTEM == "Windows":
                dialog = "PowerShell Get-Credential" if shutil.which("powershell.exe") else "missing powershell"
            else:
                tool = shutil.which("zenity") or shutil.which("kdialog")
                has_display = os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
                dialog = tool if (tool and has_display) else "unavailable (use the CLI `set`)"
            print(f"Dialog:    {dialog}")
            ok = clip_read() is not None
            print(f"Clipboard: {'ok' if ok else 'unavailable'}")
            print(f"Secrets:   {len(bk.load_index()['secrets'])}")
            mode = bk.screen_guard_mode()
            window = os.environ.get("AGENTBLIND_SCREEN_WINDOW_MIN", "60")
            print("Screen:    " + {"recent": f"checks screenshots for {window} min after paste/copy",
                                   "always": "checks every screenshot",
                                   "off": "off"}[mode])
        elif a.cmd == "screen-test":
            guard = SCREEN_GUARD
            if not guard.is_file():
                raise AgentBlindError("The screen guard comes with the plugin installs, not the "
                                      "PyPI package. Install the plugin to use screen-test.")
            uv = bk.find_uv()
            if not uv:
                raise AgentBlindError(bk.UV_MISSING)
            return subprocess.call([uv, "run", "--quiet", "--script", str(guard), "test", a.image])
    except AgentBlindError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except DialogUnavailable as exc:
        print(f"No dialog available ({exc}). Run without --dialog.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
