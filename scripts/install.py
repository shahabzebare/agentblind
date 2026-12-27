#!/usr/bin/env python3
# /// script
# requires-python = ">=3.8"
# dependencies = []
# ///
"""Install AgentBlind for one or more coding agents. Standard library only.

    install.sh cursor            # or: uv run --script scripts/install.py cursor
    install.sh copilot opencode  # several at once
    install.sh cursor codex --uninstall
    install.sh other             # print the MCP entry for any other app

Cursor: copies AgentBlind to ~/.agentblind/app and adds it to ~/.cursor/mcp.json
(the MCP server) and ~/.cursor/hooks.json (the guards). Other entries in those files
are kept, and each file is backed up to FILE.agentblind.bak before the first change.

Codex: runs `codex plugin marketplace add shahabzebare/agentblind` and
`codex plugin add agentblind@agentblind`, the same two commands you could type yourself.

Antigravity: copies AgentBlind, as an Antigravity plugin, to ~/.gemini/config/plugins/agentblind,
the global plugin folder that the Antigravity app, IDE and CLI (agy) all load. This is what
`agy plugin install` does too, without needing the agy command.

GitHub Copilot (CLI, app and VS Code; also `vscode`): runs `copilot plugin marketplace add
shahabzebare/agentblind` and `copilot plugin install agentblind@agentblind`. VS Code lists
plugins the CLI installed.

OpenCode: a one-line plugin file in ~/.config/opencode/plugins that loads
~/.agentblind/app/opencode/agentblind.js, and the skill in ~/.config/opencode/skills.

Gemini CLI: writes an extension (server, guards, skill) to ~/.agentblind/gemini-extension and
runs `gemini extensions install` on it. Gemini CLI asks you to accept what it adds.

Devin Desktop and Devin CLI (formerly Windsurf; also `windsurf`): the MCP server in
~/.config/devin/mcp_config.json and the guards in ~/.config/devin/config.json.

Kiro, Cline and Junie: the MCP server only, in each app's MCP settings file.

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
    "lib/agentblind_common.py", "lib/agentblind_shell.py", "lib/find-uv.sh",
    "hooks/guard.py", "hooks/run-guard.sh", "hooks/screen_guard.py",
    "skills/agentblind/SKILL.md", ".claude-plugin/plugin.json", "LICENSE",
    # Antigravity loads these from the plugin root.
    ".antigravity-plugin/plugin.json", "hooks.json", "mcp_config.json", "docs/assets/logo-512.png",
    "opencode/agentblind.js",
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
OURS_DEVIN = re.compile(r"run-guard\.sh['\"]? devin-(?:prompt|pre|post)\b")

# Apps whose MCP settings are {"mcpServers": {...}} in a file of their own, and that get the
# MCP server only: (name, settings file under the home folder).
SERVER_ONLY = {
    "kiro": ("Kiro", ".kiro/settings/mcp.json"),
    "cline": ("Cline", ".cline/data/settings/cline_mcp_settings.json"),
    "junie": ("Junie", ".junie/mcp/mcp.json"),
}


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


def server_entry(app: Path) -> dict:
    return {"command": str(app / "server" / ("run-server.cmd" if WINDOWS else "run-server")),
            "args": ["serve"]}


def add_server(path: Path, app: Path) -> dict:
    """The MCP settings in path with AgentBlind added (not saved yet)."""
    mcp = load_json(path)
    servers = mcp.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise InstallError(f"{path}: mcpServers isn't an object, so it was left alone.")
    servers["agentblind"] = server_entry(app)
    return mcp


def remove_server(path: Path) -> None:
    mcp = load_json(path)
    if isinstance(mcp.get("mcpServers"), dict) and mcp["mcpServers"].pop("agentblind", None):
        save_json(path, mcp)
        say(f"  Removed the AgentBlind MCP server from {path}")


def hook_command(app: Path, mode: str) -> str:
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
    mcp = add_server(mcp_path, app)

    hooks_path = base / "hooks.json"
    config = load_json(hooks_path)
    hooks = config.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise InstallError(f"{hooks_path}: hooks isn't an object, so it was left alone.")
    remove_our_hooks(hooks)
    config.setdefault("version", 1)
    if not WINDOWS:
        for event, (mode, timeout, fail_closed) in CURSOR_HOOKS.items():
            entry = {"command": hook_command(app, mode), "timeout": timeout}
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
    remove_server(mcp_path)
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


def run_agent(exe: str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    """Run a plugin or extension command of codex, copilot or gemini."""
    p = subprocess.run([exe, *args], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if check and p.returncode != 0:
        last = ((p.stderr or p.stdout).strip().splitlines() or ["failed"])[-1][:300]
        raise InstallError(f"`{Path(exe).stem} {' '.join(args)}` failed: {last}")
    return p


def codex_install(source: str) -> None:
    codex = shutil.which("codex")
    if not codex:
        raise InstallError("The codex command wasn't found. Install Codex, or type these two "
                           f"commands in Codex yourself:\n    codex plugin marketplace add {REPO}\n"
                           "    codex plugin add agentblind@agentblind")
    added = run_agent(codex, "plugin", "marketplace", "add", source, check=False)
    if added.returncode != 0:
        # Already added (e.g. a second run): refresh it instead.
        run_agent(codex, "plugin", "marketplace", "upgrade", "agentblind", check=False)
    run_agent(codex, "plugin", "add", "agentblind@agentblind")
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
    run_agent(codex, "plugin", "remove", "agentblind@agentblind", check=False)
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


# ------------------------------------------------------------ GitHub Copilot
VSCODE_LINK = ("https://vscode.dev/redirect?url=vscode%3A%2F%2Fchat-plugin%2Finstall%3Fsource%3D"
               "shahabzebare%252Fagentblind%26plugin%3Dagentblind")


def copilot_install(source: str) -> None:
    copilot = shutil.which("copilot")
    if not copilot:
        raise InstallError("The copilot command wasn't found. In VS Code, open this link instead:\n"
                           f"    {VSCODE_LINK}\nOr install the Copilot CLI and run this again.")
    added = run_agent(copilot, "plugin", "marketplace", "add", source, check=False)
    if added.returncode != 0:
        # Already added (e.g. a second run): refresh it instead.
        run_agent(copilot, "plugin", "marketplace", "update", "agentblind", check=False)
    run_agent(copilot, "plugin", "install", "agentblind@agentblind")
    say("  Installed the agentblind plugin in GitHub Copilot (MCP server, guards and skill).")
    say("  Start a new Copilot session to load it. VS Code lists it too, under Chat: Open")
    say("  Customizations > Plugins (reload the window first).")


def copilot_uninstall() -> None:
    copilot = shutil.which("copilot")
    if not copilot:
        raise InstallError("The copilot command wasn't found. In VS Code, remove the plugin under "
                           "Chat: Open Customizations > Plugins.")
    run_agent(copilot, "plugin", "uninstall", "agentblind@agentblind", check=False)
    say("  Removed the agentblind plugin from GitHub Copilot.")


# ------------------------------------------------------------ OpenCode
def config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def posix_only(name: str) -> None:
    if WINDOWS:
        raise InstallError(f"AgentBlind's guards need a POSIX shell, so the {name} install doesn't "
                           "support Windows yet. Use `other` to get the MCP server only.")


def opencode_files() -> tuple:
    base = config_home() / "opencode"
    return base / "plugins" / "agentblind.js", base / "skills" / "agentblind" / "SKILL.md"


def write_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, "utf-8")


def opencode_install(app: Path) -> None:
    posix_only("OpenCode")
    plugin, skill = opencode_files()
    target = json.dumps(str(app / "opencode" / "agentblind.js"))
    write_file(plugin, "// AgentBlind (https://github.com/shahabzebare/agentblind). Written by its installer.\n"
                       f"export {{ default }} from {target}\n")
    say(f"  Added the AgentBlind plugin (MCP server and guards): {plugin}")
    write_file(skill, (SRC / "skills" / "agentblind" / "SKILL.md").read_text("utf-8"))
    say(f"  Added the skill: {skill}")
    say("  Restart OpenCode to load them (OpenCode 2: also run `opencode service restart`).")


def opencode_uninstall() -> None:
    plugin, skill = opencode_files()
    if plugin.exists():
        plugin.unlink()
        say(f"  Removed {plugin}")
    if skill.exists():
        shutil.rmtree(skill.parent)
        say(f"  Removed {skill.parent}")


# ------------------------------------------------------------ Gemini CLI
def gemini_source() -> Path:
    return bk.home() / "gemini-extension"


def write_gemini_extension(app: Path) -> Path:
    def hook(mode: str, seconds: int) -> dict:
        return {"type": "command", "name": "agentblind", "command": hook_command(app, mode),
                "timeout": seconds * 1000}

    src = gemini_source()
    shutil.rmtree(src, ignore_errors=True)
    manifest = {"name": "agentblind", "version": version(),
                "description": "Let AI agents set up API keys without seeing them.",
                "mcpServers": {"agentblind": dict(server_entry(app), timeout=600000)}}
    hooks = {"hooks": {
        "BeforeAgent": [{"hooks": [hook("gemini-prompt", 90)]}],
        "BeforeTool": [{"hooks": [hook("gemini-pre", 15)]}],
        "AfterTool": [{"hooks": [hook("gemini-post", 90)]}],
    }}
    write_file(src / "gemini-extension.json", json.dumps(manifest, indent=2) + "\n")
    write_file(src / "hooks" / "hooks.json", json.dumps(hooks, indent=2) + "\n")
    write_file(src / "skills" / "agentblind" / "SKILL.md",
               (SRC / "skills" / "agentblind" / "SKILL.md").read_text("utf-8"))
    return src


def gemini_install(app: Path) -> None:
    posix_only("Gemini CLI")
    src = write_gemini_extension(app)
    command = f"gemini extensions install {shlex.quote(str(src))}"
    gemini = shutil.which("gemini")
    # Gemini CLI loads only extensions its own command installed, and asks the user to accept
    # what they add. That answer is the user's, so hand it the terminal (this script's stdin
    # may be a pipe from curl) and never pass --consent.
    try:
        tty = open("/dev/tty") if gemini else None
    except OSError:
        tty = None
    if not tty:
        say(f"  Prepared the agentblind extension in {src}")
        say("  ! One step left. Run this in a terminal, and accept what the extension adds:")
        say(f"    {command}")
        return
    with tty:
        # Installing over an old copy fails, so remove that first (a no-op the first time).
        run_agent(gemini, "extensions", "uninstall", "agentblind", check=False)
        say("  Gemini CLI now shows what the extension adds and asks you to accept it.")
        if subprocess.run([gemini, "extensions", "install", str(src)], stdin=tty).returncode != 0:
            raise InstallError(f"Gemini CLI didn't install the extension. To try again, run:\n    {command}")
    say("  Restart Gemini CLI to load it. Check it with `gemini extensions list`.")


def gemini_uninstall() -> None:
    shutil.rmtree(gemini_source(), ignore_errors=True)
    gemini = shutil.which("gemini")
    if not gemini:
        raise InstallError("The gemini command wasn't found. Run: gemini extensions uninstall agentblind")
    run_agent(gemini, "extensions", "uninstall", "agentblind", check=False)
    say("  Removed the agentblind extension from Gemini CLI.")


# ------------------------------------------------------------ Devin Desktop and CLI (was Windsurf)
# Event -> (guard mode, tool name pattern, timeout in seconds, fail closed)
DEVIN_HOOKS = {
    "UserPromptSubmit": ("devin-prompt", None, 90, True),
    "PreToolUse": ("devin-pre", "^(exec|read|notebook_read|grep)$", 15, True),
    "PostToolUse": ("devin-post", None, 90, True),
}


def devin_dir() -> Path:
    if WINDOWS and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "devin"
    return config_home() / "devin"


def remove_devin_hooks(hooks: dict) -> None:
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept = []
        for group in groups:
            inner = group.get("hooks") if isinstance(group, dict) else None
            if isinstance(inner, list):
                left = [h for h in inner if not (isinstance(h, dict)
                                                 and OURS_DEVIN.search(str(h.get("command", ""))))]
                if len(left) != len(inner):
                    if not left:
                        continue
                    group = dict(group, hooks=left)
            kept.append(group)
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]


def devin_install(app: Path) -> None:
    mcp_path, config_path = devin_dir() / "mcp_config.json", devin_dir() / "config.json"
    mcp = add_server(mcp_path, app)
    config = {} if WINDOWS else load_json(config_path)
    if not WINDOWS:
        hooks = config.setdefault("hooks", {})
        if not isinstance(hooks, dict):
            raise InstallError(f"{config_path}: hooks isn't an object, so it was left alone.")
        remove_devin_hooks(hooks)
        for event, (mode, matcher, timeout, fail_closed) in DEVIN_HOOKS.items():
            group = {"hooks": [{"type": "command", "command": hook_command(app, mode),
                                "timeout": timeout, "fail_closed": fail_closed}]}
            if matcher:
                group = {"matcher": matcher, **group}
            hooks.setdefault(event, []).append(group)
    save_json(mcp_path, mcp)
    say(f"  Added the AgentBlind MCP server to {mcp_path}")
    if WINDOWS:
        say("  ! Guards were not added: they need a POSIX shell. You get the MCP server only.")
    else:
        save_json(config_path, config)
        say(f"  Added AgentBlind's guards to {config_path}")
    say("  Restart Devin Desktop, or start a new devin session, to load them.")


def devin_uninstall() -> None:
    remove_server(devin_dir() / "mcp_config.json")
    config_path = devin_dir() / "config.json"
    config = load_json(config_path)
    if isinstance(config.get("hooks"), dict):
        before = json.dumps(config)
        remove_devin_hooks(config["hooks"])
        if json.dumps(config) != before:
            save_json(config_path, config)
            say(f"  Removed AgentBlind's guards from {config_path}")


# ------------------------------------------------------------ MCP server only
def server_only_install(client: str, app: Path) -> None:
    name, rel = SERVER_ONLY[client]
    path = Path.home() / rel
    save_json(path, add_server(path, app))
    say(f"  Added the AgentBlind MCP server to {path}")
    say(f"  Restart {name} to load it.")


def other_install(app: Path) -> None:
    say("  Add this to your app's MCP settings:")
    say()
    for line in json.dumps({"mcpServers": {"agentblind": server_entry(app)}}, indent=2).splitlines():
        say(f"    {line}")
    say()
    say("  Some apps use another key or shape: Zed has \"context_servers\" in settings.json, for")
    say("  example. The command and args stay the same.")


# ------------------------------------------------------------ main
NO_GUARDS = ("{name} gets the MCP server only, with no guards. A key pasted into the chat reaches the "
             "model, and so does a secret that a command or an opened file shows. Let the agent call "
             "request_secret instead of pasting a key.")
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
    "copilot": ("GitHub Copilot gets: the MCP server; a key pasted into the chat is blocked and "
                "stored; commands and file reads that would show a secret are blocked; stored "
                "secrets are hidden in tool output. Not covered: a guard that times out lets the "
                "action through, the error text of a tool that fails outright is not checked, "
                "and there is no screen guard. In VS Code, pick the Copilot agent, not the older "
                "Local one."),
    "opencode": ("OpenCode gets: the MCP server; a key pasted into the chat is stored and replaced "
                 "by its name before the message is sent; commands and file reads that would show "
                 "a secret are blocked; stored secrets are hidden in everything sent to the model. "
                 "Not covered: there is no screen guard."),
    "gemini": ("Gemini CLI gets: the MCP server; a key pasted into the chat is blocked and stored; "
               "commands and file reads that would show a secret are blocked; stored secrets are "
               "hidden in every tool's output. Not covered: a guard that crashes or times out lets "
               "the action through, files you add with @ are not checked, and there is no screen "
               "guard."),
    "devin": ("Devin gets: the MCP server; a key pasted into the chat is blocked and stored; "
              "commands and file reads that would show a secret are blocked; stored secrets are "
              "hidden in tool output (Devin CLI 3000.11.205 or later). These guards follow Devin's "
              "docs but have not been tried in a live Devin session yet. The older Cascade agent "
              "gets the MCP server only, and there is no screen guard."),
    "other": NO_GUARDS.format(name="Another app"),
    **{c: NO_GUARDS.format(name=name) for c, (name, _) in SERVER_ONLY.items()},
}
ALIASES = {"vscode": "copilot", "windsurf": "devin"}
TITLES = {"copilot": "GitHub Copilot", "opencode": "OpenCode", "gemini": "Gemini CLI",
          "devin": "Devin Desktop and CLI (formerly Windsurf)", "other": "Any other MCP app"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="install.sh",
                                 description="Install AgentBlind for one or more coding agents.")
    ap.add_argument("clients", nargs="+", choices=[*SUMMARY, *ALIASES], metavar="agent",
                    help=f"where to install it: {', '.join([*SUMMARY, *ALIASES])}")
    ap.add_argument("--uninstall", action="store_true", help="remove AgentBlind from these clients")
    ap.add_argument("--no-warm", action="store_true", help="don't prepare the server's packages now")
    ap.add_argument("--codex-source", default=REPO, help=argparse.SUPPRESS)  # tests, forks
    ap.add_argument("--copilot-source", default=REPO, help=argparse.SUPPRESS)  # tests, forks
    ap.add_argument("-y", "--yes", action="store_true", help=argparse.SUPPRESS)  # used by install.sh
    a = ap.parse_args(argv)
    clients = list(dict.fromkeys(ALIASES.get(c, c) for c in a.clients))
    uninstall = {"cursor": cursor_uninstall, "codex": codex_uninstall,
                 "antigravity": antigravity_uninstall, "copilot": copilot_uninstall,
                 "opencode": opencode_uninstall, "gemini": gemini_uninstall, "devin": devin_uninstall,
                 "other": lambda: say("  Remove the \"agentblind\" entry from your app's MCP settings.")}
    title = {**TITLES, **{c: name for c, (name, _) in SERVER_ONLY.items()}}
    try:
        if a.uninstall:
            for c in clients:
                say(f"{title.get(c, c.capitalize())}:")
                if c in SERVER_ONLY:
                    remove_server(Path.home() / SERVER_ONLY[c][1])
                else:
                    uninstall[c]()
            say(f"Your stored secrets are untouched. To remove AgentBlind's files too, delete {app_dir()}.")
            return 0
        say(f"AgentBlind {version()}")
        # Antigravity, Codex and Copilot run AgentBlind from their own plugin folders, the
        # others from ~/.agentblind/app (which also gives plugin users the terminal command).
        app = None
        if set(clients) - {"antigravity", "codex", "copilot"} or "antigravity" not in clients:
            app = app_dir()
            install_runtime(app)
            say(f"  Installed to {app}")
        for c in clients:
            say(f"{title.get(c, c.capitalize())}:")
            if c == "cursor":
                cursor_install(app)
            elif c == "codex":
                codex_install(a.codex_source)
            elif c == "copilot":
                copilot_install(a.copilot_source)
            elif c == "opencode":
                opencode_install(app)
            elif c == "gemini":
                gemini_install(app)
            elif c == "devin":
                devin_install(app)
            elif c in SERVER_ONLY:
                server_only_install(c, app)
            elif c == "other":
                other_install(app)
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
