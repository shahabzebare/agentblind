#!/usr/bin/env python3
# /// script
# requires-python = ">=3.8"
# dependencies = []
# ///
"""Install AgentBlind for Cursor, Codex and/or Antigravity. Standard library only.

    install.sh cursor            # or: uv run --script scripts/install.py cursor
    install.sh codex
    install.sh antigravity
    install.sh cursor codex --uninstall

Cursor: copies AgentBlind to ~/.agentblind/app and adds it to ~/.cursor/mcp.json
(the MCP server) and ~/.cursor/hooks.json (the guards). Other entries in those files
are kept, and each file is backed up to FILE.agentblind.bak before the first change.

Codex: runs `codex plugin marketplace add shahabzebare/agentblind` and
`codex plugin add agentblind@agentblind`, the same two commands you could type yourself.

Antigravity: copies AgentBlind, as an Antigravity plugin, to ~/.gemini/config/plugins/agentblind,
the global plugin folder that the Antigravity app, IDE and CLI (agy) all load. This is what
`agy plugin install` does too, without needing the agy command.

Prints names and paths only, never a secret value. Never touches ~/.agentblind's index
or vault.
"""

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SRC / "lib"))
import agentblind_common as bk  # noqa: E402

REPO = "shahabzebare/agentblind"
WINDOWS = os.name == "nt"

# What the installed copy needs: the server, its launchers, the guards and the skill.
RUNTIME = [
    "server/agentblind.py", "server/run-server", "server/run-server.cmd",
    "lib/agentblind_common.py", "lib/find-uv.sh",
    "hooks/guard.py", "hooks/run-guard.sh", "hooks/screen_guard.py",
    "skills/agentblind/SKILL.md", ".claude-plugin/plugin.json", "LICENSE",
    # Antigravity loads these from the plugin root.
    ".antigravity-plugin/plugin.json", "hooks.json", "mcp_config.json", "docs/assets/logo-512.png",
]
EXECUTABLE = {"server/run-server", "hooks/run-guard.sh"}

# Cursor hook event -> (guard mode, timeout in seconds, fail closed)
CURSOR_HOOKS = {
    "beforeSubmitPrompt": ("cursor-prompt", 90, True),
    "beforeShellExecution": ("cursor-shell", 15, True),
    "beforeReadFile": ("cursor-read", 15, True),
    "postToolUse": ("cursor-post", 90, False),
}
OURS = re.compile(r"run-guard\.sh['\"]? cursor-(?:prompt|shell|read|post)\b")


class InstallError(Exception):
    pass


def say(msg: str = "") -> None:
    print(msg, flush=True)


def version() -> str:
    return json.loads((SRC / ".claude-plugin" / "plugin.json").read_text("utf-8"))["version"]


# ------------------------------------------------------------ installed copy
def app_dir() -> Path:
    return bk.home() / "app"


def install_runtime(dst: Path) -> None:
    """Copy the runtime to dst, replacing an older copy in one step."""
    if dst.resolve() == SRC:
        return  # running from the installed copy: nothing to copy
    bk.ensure_home()
    new = dst.with_name(dst.name + ".new")
    old = dst.with_name(dst.name + ".old")
    for d in (new, old):
        shutil.rmtree(d, ignore_errors=True)
    for rel in RUNTIME:
        src = SRC / rel
        if not src.exists():
            raise InstallError(f"{rel} is missing from {SRC}: download AgentBlind again.")
        out = new / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, out)
        if rel in EXECUTABLE:
            out.chmod(0o755)
    (new / "scripts").mkdir()
    shutil.copy2(Path(__file__), new / "scripts" / "install.py")
    if dst.exists():
        dst.rename(old)
    new.rename(dst)
    shutil.rmtree(old, ignore_errors=True)


def warm_up(app: Path) -> None:
    """Let uv fetch the server's Python packages now, so the first start in the agent
    doesn't time out."""
    uv = bk.find_uv()
    if not uv:
        say("  ! uv was not found, so the MCP server can't start yet. " + bk.UV_MISSING)
        return
    say("  Preparing the MCP server (the first time, uv downloads its Python packages)...")
    try:
        p = subprocess.run([uv, "run", "--quiet", "--script", str(app / "server" / "agentblind.py"),
                            "--help"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                           text=True, timeout=600)
        if p.returncode != 0:
            last = (p.stderr.strip().splitlines() or ["failed"])[-1][:200]
            say(f"  ! uv couldn't prepare the server yet ({last}). It will try again on first start.")
    except (OSError, subprocess.TimeoutExpired) as exc:
        say(f"  ! uv couldn't prepare the server yet ({exc.__class__.__name__}).")


# ------------------------------------------------------------ JSON config files
def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text("utf-8") or "{}")
    except ValueError:
        raise InstallError(f"{path} isn't valid JSON, so it was left alone. Fix it, or add "
                           "AgentBlind to it by hand (see the README), then run this again.")
    if not isinstance(data, dict):
        raise InstallError(f"{path} doesn't hold a JSON object, so it was left alone.")
    return data


def save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        backup = path.with_name(path.name + ".agentblind.bak")
        if not backup.exists():
            shutil.copy2(path, backup)
    tmp = path.with_name(f".{path.name}.agentblind.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", "utf-8")
    os.replace(tmp, path)


# ------------------------------------------------------------ Cursor
def cursor_dir() -> Path:
    return Path.home() / ".cursor"


def cursor_hook_command(app: Path, mode: str) -> str:
    return f"sh {shlex.quote(str(app / 'hooks' / 'run-guard.sh'))} {mode}"


def remove_our_hooks(hooks: dict) -> None:
    for event in list(hooks):
        entries = hooks[event]
        if not isinstance(entries, list):
            continue
        kept = [e for e in entries if not (isinstance(e, dict) and OURS.search(str(e.get("command", ""))))]
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]


def cursor_install(app: Path) -> None:
    base = cursor_dir()
    mcp_path = base / "mcp.json"
    mcp = load_json(mcp_path)
    servers = mcp.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise InstallError(f"{mcp_path}: mcpServers isn't an object, so it was left alone.")
    launcher = app / "server" / ("run-server.cmd" if WINDOWS else "run-server")
    servers["agentblind"] = {"command": str(launcher), "args": ["serve"]}

    hooks_path = base / "hooks.json"
    config = load_json(hooks_path)
    hooks = config.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise InstallError(f"{hooks_path}: hooks isn't an object, so it was left alone.")
    remove_our_hooks(hooks)
    config.setdefault("version", 1)
    if not WINDOWS:
        for event, (mode, timeout, fail_closed) in CURSOR_HOOKS.items():
            entry = {"command": cursor_hook_command(app, mode), "timeout": timeout}
            if fail_closed:
                entry["failClosed"] = True
            hooks.setdefault(event, []).append(entry)

    save_json(mcp_path, mcp)
    say(f"  Added the AgentBlind MCP server to {mcp_path}")
    if WINDOWS:
        if hooks_path.exists():
            save_json(hooks_path, config)
        say("  ! Hooks were not added: Cursor runs hooks through PowerShell on Windows, and "
            "AgentBlind's hooks need a POSIX shell. You get the MCP server only.")
    else:
        save_json(hooks_path, config)
        say(f"  Added AgentBlind's guards to {hooks_path}")
    say("  Restart Cursor (or reload the window) to load them.")


def cursor_uninstall() -> None:
    base = cursor_dir()
    mcp_path, hooks_path = base / "mcp.json", base / "hooks.json"
    mcp = load_json(mcp_path)
    if isinstance(mcp.get("mcpServers"), dict) and mcp["mcpServers"].pop("agentblind", None):
        save_json(mcp_path, mcp)
        say(f"  Removed the AgentBlind MCP server from {mcp_path}")
    config = load_json(hooks_path)
    if isinstance(config.get("hooks"), dict):
        before = json.dumps(config)
        remove_our_hooks(config["hooks"])
        if json.dumps(config) != before:
            save_json(hooks_path, config)
            say(f"  Removed AgentBlind's guards from {hooks_path}")


# ------------------------------------------------------------ Codex
def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def run_codex(codex: str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run([codex, *args], capture_output=True, text=True)
    if check and p.returncode != 0:
        last = ((p.stderr or p.stdout).strip().splitlines() or ["failed"])[-1][:300]
        raise InstallError(f"`codex {' '.join(args)}` failed: {last}")
    return p


def codex_install(source: str) -> None:
    codex = shutil.which("codex")
    if not codex:
        raise InstallError("The codex command wasn't found. Install Codex, or type these two "
                           f"commands in Codex yourself:\n    codex plugin marketplace add {REPO}\n"
                           "    codex plugin add agentblind@agentblind")
    added = run_codex(codex, "plugin", "marketplace", "add", source, check=False)
    if added.returncode != 0:
        # Already added (e.g. a second run): refresh it instead.
        run_codex(codex, "plugin", "marketplace", "upgrade", "agentblind", check=False)
    run_codex(codex, "plugin", "add", "agentblind@agentblind")
    say("  Installed the agentblind plugin in Codex (MCP server, guards and skill).")
    config = codex_home() / "config.toml"
    if config.exists() and re.search(r"(?m)^\s*\[\s*mcp_servers\.\"?agentblind\"?\s*\]",
                                     config.read_text("utf-8", "replace")):
        say(f"  ! {config} still has an [mcp_servers.agentblind] entry from an older setup. "
            "Remove that section, so Codex doesn't start AgentBlind twice.")
    say("  Next: start Codex, type /hooks, and trust AgentBlind's hooks. Codex skips a plugin's")
    say("  hooks until you trust them, so the guards are off until you do.")


def codex_uninstall() -> None:
    codex = shutil.which("codex")
    if not codex:
        raise InstallError("The codex command wasn't found. In Codex, run: "
                           "codex plugin remove agentblind@agentblind")
    run_codex(codex, "plugin", "remove", "agentblind@agentblind", check=False)
    say("  Removed the agentblind plugin from Codex.")


# ------------------------------------------------------------ Antigravity
def antigravity_dir() -> Path:
    return Path.home() / ".gemini" / "config" / "plugins" / "agentblind"


def is_our_plugin(path: Path) -> bool:
    """AgentBlind's plugin, including one `agy plugin install` converted from the Claude
    Code plugin (which has its manifest at the root)."""
    for manifest in (path / ".antigravity-plugin" / "plugin.json", path / "plugin.json"):
        try:
            data = json.loads(manifest.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("name") == "agentblind":
            return True
    return False


def antigravity_install() -> Path:
    dst = antigravity_dir()
    if dst.exists() and not is_our_plugin(dst):
        raise InstallError(f"{dst} exists but isn't AgentBlind's plugin, so it was left alone. "
                           "Move it away, then run this again.")
    install_runtime(dst)
    say(f"  Installed the agentblind plugin to {dst}")
    config = dst.parent.parent
    for name in ("mcp_config.json", "hooks.json"):
        path = config / name
        if path.exists() and re.search(r'"agentblind"\s*:', path.read_text("utf-8", "replace")):
            say(f"  ! {path} also has an \"agentblind\" entry from an older setup. Remove it, so "
                "Antigravity doesn't run AgentBlind twice.")
    say("  Restart Antigravity (or start a new agy session) to load it. Check it in the CLI with")
    say("  `agy plugin list`, or under Customizations > Installed in the app.")
    return dst


def antigravity_uninstall() -> None:
    dst = antigravity_dir()
    if not dst.exists():
        return
    if not is_our_plugin(dst):
        raise InstallError(f"{dst} isn't AgentBlind's plugin, so it was left alone.")
    shutil.rmtree(dst)
    say(f"  Removed the agentblind plugin from {dst}")


# ------------------------------------------------------------ main
SUMMARY = {
    "cursor": ("Cursor gets: the MCP server; a key pasted into the chat is blocked and stored; "
               "commands and file reads that would show a secret are blocked (including any file "
               "whose content holds a stored secret); stored secrets are hidden in other MCP "
               "servers' output. Not covered: a secret printed by a shell command is not hidden "
               "(Cursor can't rewrite shell output), and there is no screen guard."),
    "codex": ("Codex gets: the MCP server; a key pasted into the chat is blocked and stored; "
              "commands that would print a secret are blocked; stored secrets are hidden in "
              "command and MCP output. Not covered: the guards fail open if they crash, and there "
              "is no screen guard."),
    "antigravity": ("Antigravity gets: the MCP server; a key pasted into the chat is stored and "
                    "the model call is stopped before the model sees it (the message stays in "
                    "that conversation, so AgentBlind locks it: start a new one); commands and "
                    "file reads that would show a secret are blocked; stored secrets are hidden "
                    "in every tool's output, shell commands included. Not covered: the guards "
                    "fail open if they crash or time out, files open in the editor that "
                    "Antigravity adds to the chat by itself are not checked, and there is no "
                    "screen guard."),
}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="install.sh",
                                 description="Install AgentBlind for Cursor, Codex and/or Antigravity.")
    ap.add_argument("clients", nargs="+", choices=["cursor", "codex", "antigravity"],
                    help="where to install it")
    ap.add_argument("--uninstall", action="store_true", help="remove AgentBlind from these clients")
    ap.add_argument("--no-warm", action="store_true", help="don't prepare the server's packages now")
    ap.add_argument("--codex-source", default=REPO, help=argparse.SUPPRESS)  # tests, forks
    ap.add_argument("-y", "--yes", action="store_true", help=argparse.SUPPRESS)  # used by install.sh
    a = ap.parse_args(argv)
    clients = list(dict.fromkeys(a.clients))
    try:
        if a.uninstall:
            for c in clients:
                say(f"{c.capitalize()}:")
                {"cursor": cursor_uninstall, "codex": codex_uninstall,
                 "antigravity": antigravity_uninstall}[c]()
            say(f"Your stored secrets are untouched. To remove AgentBlind's files too, delete {app_dir()}.")
            return 0
        say(f"AgentBlind {version()}")
        # Cursor runs AgentBlind from ~/.agentblind/app; Antigravity from its plugin folder.
        app = None
        if "cursor" in clients or "antigravity" not in clients:
            app = app_dir()
            install_runtime(app)
            say(f"  Installed to {app}")
        for c in clients:
            say(f"{c.capitalize()}:")
            if c == "cursor":
                cursor_install(app)
            elif c == "codex":
                codex_install(a.codex_source)
            else:
                plugin = antigravity_install()
                app = app or plugin
        if not a.no_warm:
            warm_up(app)
        say()
        for c in clients:
            say(SUMMARY[c])
            say()
        cli = app / "server" / ("run-server.cmd" if WINDOWS else "run-server")
        say("Store a secret yourself from a terminal with:")
        say(f"    {shlex.quote(str(cli))} set OPENAI_API_KEY")
        return 0
    except InstallError as exc:
        say(f"AgentBlind installer: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
