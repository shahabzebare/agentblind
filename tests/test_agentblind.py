"""AgentBlind tests (stdlib unittest).

    python3 -m unittest discover -s tests -v

Uses a throwaway AGENTBLIND_HOME and the file store, so no keychain is touched. Tests
that go through `uv run` (the prompt guard storing a value) are skipped without uv.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GUARD = ROOT / "hooks" / "guard.py"
sys.path.insert(0, str(ROOT / "lib"))

HOME = tempfile.mkdtemp(prefix="agentblind-test-")
os.environ["AGENTBLIND_HOME"] = HOME
os.environ["AGENTBLIND_STORE"] = "file"

import agentblind_common as bk  # noqa: E402

spec = importlib.util.spec_from_file_location("agentblind_server", ROOT / "server" / "agentblind.py")
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)

LONG = "sk-ant-api03-AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
WEIRD = "Pa$$w0rd!x\"q'z\\end"
SHORT = "hunter2"


def hook(mode: str, event, env=None) -> tuple:
    """Run guard.py like Claude Code does. Returns (exit code, parsed stdout or None, stderr)."""
    raw = event if isinstance(event, str) else json.dumps(event)
    p = subprocess.run([sys.executable, str(GUARD), mode], input=raw, capture_output=True,
                       text=True, encoding="utf-8", env={**os.environ, **(env or {})}, timeout=120)
    out = json.loads(p.stdout) if p.stdout.strip() else None
    return p.returncode, out, p.stderr


def bash_event(stdout: str) -> dict:
    return {"tool_name": "Bash", "tool_response": {
        "stdout": stdout, "stderr": "", "interrupted": False, "isImage": False}}


class Base(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(HOME, ignore_errors=True)
        os.makedirs(HOME)
        srv.STORE._decided = False
        self.dir = Path(tempfile.mkdtemp(prefix="agentblind-proj-"))
        srv.store_secret("LONG_KEY", LONG)
        srv.store_secret("WEIRD_PW", WEIRD)
        srv.store_secret("SHORT_PW", SHORT)

    def assertNoValues(self, text: str):
        for v in (LONG, WEIRD, SHORT):
            for f in bk.forms(v):
                if len(f) >= srv.EXACT_MIN:
                    self.assertNotIn(f, text)


class TestEscapedAndShortValues(Base):
    """H3: escaped forms that AgentBlind writes, and short values."""

    def test_forms_include_written_escapes(self):
        f = bk.forms(WEIRD)
        self.assertIn(json.dumps(WEIRD)[1:-1], f)
        self.assertIn(bk.dotenv_escape(WEIRD), f)

    def test_post_hook_redacts_dotenv_and_json_forms(self):
        for text in (f'DB="{bk.dotenv_escape(WEIRD)}"', '{"k": ' + json.dumps(WEIRD) + "}"):
            code, out, _ = hook("post", bash_event(text))
            self.assertEqual(code, 0)
            self.assertIsNotNone(out, text)
            self.assertNotIn(WEIRD[:8], out["hookSpecificOutput"]["updatedToolOutput"]["stdout"])

    def test_write_env_then_view_masked(self):
        env = self.dir / ".env"
        srv.op_write_env(str(env), {"DB_URL": "WEIRD_PW", "PIN": "SHORT_PW", "K": "LONG_KEY"},
                         plain={"APP_ENV": "local"})
        text = env.read_text()
        self.assertIn("APP_ENV=local", text)
        shown = srv.op_view_masked(str(env))
        self.assertNoValues(shown)
        self.assertIn("APP_ENV=local", shown)

    def test_inject_json_then_view_masked(self):
        tpl = self.dir / "c.json.agentblind"
        tpl.write_text('{"a": "{{agentblind:WEIRD_PW}}", "b": "{{agentblind:SHORT_PW}}"}')
        srv.op_inject(str(tpl), escape="json")
        out = self.dir / "c.json"
        self.assertEqual(json.loads(out.read_text()), {"a": WEIRD, "b": SHORT})
        self.assertNoValues(srv.op_view_masked(str(out)))

    def test_view_masked_redacts_before_truncating(self):
        f = self.dir / "big.txt"
        f.write_text("x" * 49990 + LONG)
        self.assertNotIn(LONG[:8], srv.op_view_masked(str(f)))

    def test_run_with_secrets_hides_short_and_escaped(self):
        out = srv.op_run('echo "$P"; echo "$W"; printf %s "$W" | python3 -c '
                         '"import json,sys; print(json.dumps(sys.stdin.read()))"',
                         {"P": "SHORT_PW", "W": "WEIRD_PW"})
        self.assertNoValues(out)
        self.assertIn("[REDACTED:agentblind:SHORT_PW]", out)

    def test_short_value_warns(self):
        self.assertIn("shorter than", srv.store_secret("TINY", "abc123"))
        self.assertEqual(srv.store_secret("LONG2", LONG + "x"), "")

    def test_old_fingerprints_are_refreshed(self):
        data = bk.load_index()
        data["secrets"]["WEIRD_PW"].pop("fp_version")
        data["secrets"]["WEIRD_PW"]["fps"] = data["secrets"]["WEIRD_PW"]["fps"][:1]
        bk.save_index(data)
        srv.require_value("WEIRD_PW")
        meta = bk.load_index()["secrets"]["WEIRD_PW"]
        self.assertEqual(meta["fp_version"], bk.FP_VERSION)
        self.assertGreater(len(meta["fps"]), 1)


class TestNoInPlaceInject(Base):
    """H4: never fill a file in place."""

    def test_refuses_in_place(self):
        tpl = self.dir / "config.json"
        tpl.write_text('{"k": "{{agentblind:LONG_KEY}}"}')
        with self.assertRaises(srv.AgentBlindError):
            srv.op_inject(str(tpl))
        with self.assertRaises(srv.AgentBlindError):
            srv.op_inject(str(tpl), str(tpl))
        self.assertIn("{{agentblind:LONG_KEY}}", tpl.read_text())

    def test_suffix_picks_output(self):
        tpl = self.dir / "config.yaml.agentblind"
        tpl.write_text("key: {{agentblind:LONG_KEY}}\n")
        msg = srv.op_inject(str(tpl))
        self.assertEqual((self.dir / "config.yaml").read_text(), f"key: {LONG}\n")
        self.assertNotIn(LONG, msg)
        self.assertIn("{{agentblind:LONG_KEY}}", tpl.read_text())

    def test_explicit_output(self):
        tpl = self.dir / "t.txt"
        tpl.write_text("{{agentblind:LONG_KEY}}")
        srv.op_inject(str(tpl), str(self.dir / "out.txt"))
        self.assertEqual((self.dir / "out.txt").read_text(), LONG)


class TestFailClosed(Base):
    """H2: the prompt and read guards block when they fail."""

    def test_hooks_json_blocks_on_failure(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]
        for ev in ("UserPromptSubmit", "PreToolUse"):
            for group in hooks[ev]:
                for h in group["hooks"]:
                    self.assertEqual(h.get("onFailure"), "block", ev)

    def test_prompt_blocks_when_index_is_broken(self):
        Path(HOME, "index.json").write_text('{"secrets": [], "salt": "zz"}')
        code, out, err = hook("prompt", {"prompt": f"my key {LONG}"})
        self.assertEqual(code, 0)
        self.assertEqual(out["decision"], "block")
        self.assertTrue(out["hookSpecificOutput"]["suppressOriginalPrompt"])
        self.assertNotIn(LONG, json.dumps(out) + err)

    def test_prompt_blocks_on_unreadable_input(self):
        code, out, _ = hook("prompt", "not json")
        self.assertEqual(out["decision"], "block")

    def test_prompt_opt_out_still_works(self):
        code, out, _ = hook("prompt", "not json", env={"AGENTBLIND_PROMPT_GUARD": "off"})
        self.assertIsNone(out)

    def test_pre_denies_on_unreadable_input(self):
        code, out, _ = hook("pre", "[1, 2]")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_post_hides_output_when_check_crashes(self):
        data = bk.load_index()
        data["salt"] = "zz"  # not hex: redact() raises
        bk.write_private(bk.index_path(), json.dumps(data))
        code, out, err = hook("post", bash_event(f"key {LONG}"))
        new = out["hookSpecificOutput"]["updatedToolOutput"]
        self.assertNotIn(LONG, json.dumps(out) + err)
        self.assertEqual(set(new), {"stdout", "stderr", "interrupted", "isImage"})

    def test_post_hides_huge_output(self):
        code, out, _ = hook("post", bash_event("y" * 2_000_001))
        self.assertIn("too large", out["hookSpecificOutput"]["updatedToolOutput"]["stdout"])

    @unittest.skipUnless(shutil.which("uv"), "needs uv")
    def test_prompt_stores_and_blocks(self):
        code, out, _ = hook("prompt", {"prompt": "OTHER_TOKEN=Zq9xV7mK2pL4wR8tY6uN"})
        self.assertEqual(out["decision"], "block")
        self.assertIn("OTHER_TOKEN", out["reason"])
        self.assertEqual(srv.STORE.get("OTHER_TOKEN"), "Zq9xV7mK2pL4wR8tY6uN")


class TestFailedCommandsAreRedacted(Base):
    """H1: Bash commands are wrapped so a failing one still goes through PostToolUse."""

    def wrapped(self, cmd: str) -> str:
        code, out, _ = hook("pre", {"tool_name": "Bash", "cwd": str(self.dir),
                                    "tool_input": {"command": cmd, "description": "d"}})
        upd = out["hookSpecificOutput"]["updatedInput"]
        self.assertEqual(upd["description"], "d")
        return upd["command"]

    def run_shell(self, shell: str, cmd: str):
        return subprocess.run([shell, "-c", cmd], capture_output=True, text=True, timeout=30)

    def test_wrapper_exits_zero_and_reports_code(self):
        for shell in ("bash", "zsh", "sh"):
            if not shutil.which(shell):
                continue
            for cmd, code in (("echo hi; exit 3", 3), ("false", 1), ("set -e; false; echo no", 1),
                              ("echo ok # trailing comment", 0), ("cat <<EOF\nx\nEOF", 0)):
                p = self.run_shell(shell, self.wrapped(cmd))
                self.assertEqual(p.returncode, 0, (shell, cmd, p.stderr))
                if code:
                    self.assertIn(f"[exit code {code}]", p.stderr, (shell, cmd))
                else:
                    self.assertNotIn("[exit code", p.stderr, (shell, cmd))

    def test_not_wrapped_twice_or_when_off(self):
        once = self.wrapped("ls")
        code, out, _ = hook("pre", {"tool_name": "Bash", "tool_input": {"command": once}})
        self.assertIsNone(out)
        code, out, _ = hook("pre", {"tool_name": "Bash", "tool_input": {"command": "ls"}},
                            env={"AGENTBLIND_SAFE_EXIT": "off"})
        self.assertIsNone(out)

    def test_not_wrapped_without_secrets(self):
        shutil.rmtree(HOME)
        code, out, _ = hook("pre", {"tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.assertIsNone(out)

    def test_denied_commands_stay_denied(self):
        code, out, _ = hook("pre", {"tool_name": "Bash", "tool_input": {"command": "printenv"}})
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")


LAUNCHER = ROOT / "hooks" / "run-guard.sh"


@unittest.skipUnless(shutil.which("sh"), "needs sh")
class TestLauncher(Base):
    """A missing uv must not lock the user out; a broken guard must still block."""

    def launch(self, mode: str, event, **env) -> tuple:
        fake_home = tempfile.mkdtemp(prefix="agentblind-home-")
        base = {"PATH": "/usr/bin:/bin", "HOME": fake_home, "AGENTBLIND_HOME": HOME,
                "AGENTBLIND_STORE": "file"}
        raw = event if isinstance(event, str) else json.dumps(event)
        p = subprocess.run(["sh", str(LAUNCHER), mode], input=raw, capture_output=True,
                           text=True, env={**base, **env}, timeout=120)
        out = json.loads(p.stdout) if p.stdout.strip() else None
        return p.returncode, out, p.stderr

    def test_hooks_use_the_launcher(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]
        for ev, groups in hooks.items():
            for group in groups:
                for h in group["hooks"]:
                    self.assertIn("run-guard.sh", h["command"], ev)
                    self.assertNotIn("args", h, ev)

    def test_runs_guard_with_python(self):
        code, out, _ = self.launch("pre", {"tool_name": "Bash", "tool_input": {"command": "printenv"}},
                                   AGENTBLIND_PYTHON=sys.executable)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_finds_uv_outside_path(self):
        uv = shutil.which("uv")
        if not uv:
            self.skipTest("needs uv")
        home = Path(tempfile.mkdtemp(prefix="agentblind-home-"))
        (home / ".local" / "bin").mkdir(parents=True)
        (home / ".local" / "bin" / "uv").symlink_to(uv)
        raw = json.dumps({"tool_name": "Bash", "tool_input": {"command": "printenv"}})
        p = subprocess.run(["sh", str(LAUNCHER), "pre"], input=raw, capture_output=True, text=True,
                           env={"PATH": "/usr/bin:/bin", "HOME": str(home), "AGENTBLIND_HOME": HOME,
                                "AGENTBLIND_PYTHON": "none"}, timeout=300)
        self.assertEqual(json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"], "deny",
                         p.stderr)

    def test_broken_guard_still_fails(self):
        fake = Path(tempfile.mkdtemp()) / "python3"
        fake.write_text('#!/bin/sh\ncase "$1" in -c) exit 0;; esac\ncat >/dev/null; exit 7\n')
        fake.chmod(0o755)
        code, out, _ = self.launch("prompt", {"prompt": "hi"}, AGENTBLIND_PYTHON=str(fake))
        self.assertEqual(code, 7)  # with onFailure "block", Claude Code blocks the prompt

    def test_no_interpreter_warns_instead_of_locking_out(self):
        code, out, _ = self.launch("prompt", {"prompt": "please fix the tests"}, AGENTBLIND_PYTHON="none")
        self.assertEqual(code, 0)
        self.assertNotIn("decision", out)
        self.assertIn("not protecting", out["systemMessage"])
        for mode in ("pre", "post"):
            code, out, _ = self.launch(mode, {"tool_name": "Bash", "tool_input": {"command": "env"}},
                                       AGENTBLIND_PYTHON="none")
            self.assertEqual((code, out), (0, None))

    def test_no_interpreter_still_blocks_obvious_keys(self):
        code, out, err = self.launch("prompt", {"prompt": f"my key is {LONG}"}, AGENTBLIND_PYTHON="none")
        self.assertEqual(out["decision"], "block")
        self.assertTrue(out["hookSpecificOutput"]["suppressOriginalPrompt"])
        self.assertNotIn(LONG, json.dumps(out) + err)

    def test_find_uv_looks_beyond_path(self):
        home = Path(tempfile.mkdtemp(prefix="agentblind-home-"))
        target = home / ".local" / "bin" / "uv"
        target.parent.mkdir(parents=True)
        target.write_text("#!/bin/sh\n")
        target.chmod(0o755)
        old = dict(os.environ)
        try:
            os.environ.update(HOME=str(home), PATH="/nonexistent")
            for var in ("AGENTBLIND_UV", "UV_INSTALL_DIR", "XDG_BIN_HOME"):
                os.environ.pop(var, None)
            self.assertEqual(bk.find_uv(), str(target))
        finally:
            os.environ.clear()
            os.environ.update(old)


RUN_SERVER = ROOT / "server" / "run-server"
FIXED_UV = ("/opt/homebrew/bin/uv", "/usr/local/bin/uv", "/usr/bin/uv")


@unittest.skipUnless(shutil.which("sh"), "needs sh")
class TestServerLauncher(unittest.TestCase):
    """The MCP server must start when uv isn't on Claude Code's PATH."""

    def env_without_uv_on_path(self, home: Path) -> dict:
        env = {k: v for k, v in os.environ.items()
               if k not in ("AGENTBLIND_UV", "UV_INSTALL_DIR", "XDG_BIN_HOME")}
        uv = shutil.which("uv")
        if uv and "UV_CACHE_DIR" not in env:  # reuse the real cache under the fake HOME
            env["UV_CACHE_DIR"] = subprocess.run([uv, "cache", "dir"], capture_output=True,
                                                 text=True).stdout.strip()
        env.update(PATH="/usr/bin:/bin", HOME=str(home), AGENTBLIND_HOME=HOME)
        return env

    def test_plugin_json_uses_the_launcher(self):
        manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
        server = manifest["mcpServers"]["agentblind"]
        self.assertEqual(server["command"], "${CLAUDE_PLUGIN_ROOT}/server/run-server")
        self.assertTrue(os.access(RUN_SERVER, os.X_OK), "run-server must be executable")
        self.assertTrue((ROOT / "server" / "run-server.cmd").exists())

    def test_finds_uv_outside_path(self):
        uv = shutil.which("uv")
        if not uv:
            self.skipTest("needs uv")
        home = Path(tempfile.mkdtemp(prefix="agentblind-home-"))
        (home / ".local" / "bin").mkdir(parents=True)
        (home / ".local" / "bin" / "uv").symlink_to(uv)
        p = subprocess.run([str(RUN_SERVER), "list"], capture_output=True, text=True,
                           env=self.env_without_uv_on_path(home), timeout=600)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("Storage:", p.stdout)

    def test_clear_error_without_uv(self):
        if any(os.path.exists(u) for u in FIXED_UV):
            self.skipTest("uv is installed in a fixed location on this machine")
        home = Path(tempfile.mkdtemp(prefix="agentblind-home-"))
        p = subprocess.run([str(RUN_SERVER), "serve"], capture_output=True, text=True,
                           env=self.env_without_uv_on_path(home), stdin=subprocess.DEVNULL, timeout=30)
        self.assertEqual(p.returncode, 127)
        self.assertIn("uv was not found", p.stderr)
        self.assertEqual(p.stdout, "")  # stdout is the MCP channel


DESKTOP_MANIFEST = ROOT / "desktop" / "manifest.json"
_bspec = importlib.util.spec_from_file_location("build_mcpb", ROOT / "scripts" / "build_mcpb.py")
build_mcpb = importlib.util.module_from_spec(_bspec)
_bspec.loader.exec_module(build_mcpb)


class TestDesktopExtension(unittest.TestCase):
    """The Claude Desktop bundle must stay in step with the plugin and the server."""

    def setUp(self):
        self.manifest = json.loads(DESKTOP_MANIFEST.read_text())

    def test_version_matches_plugin(self):
        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
        self.assertEqual(self.manifest["version"], plugin["version"])
        self.assertEqual(self.manifest["name"], "agentblind")

    def test_manifest_lists_every_server_tool(self):
        import re
        src = (ROOT / "server" / "agentblind.py").read_text(encoding="utf-8")
        server_tools = re.findall(r"@mcp\.tool\(\)\s+(?:async\s+)?def\s+(\w+)", src)
        self.assertEqual(len(server_tools), 9)
        self.assertEqual(sorted(t["name"] for t in self.manifest["tools"]), sorted(server_tools))

    def test_runs_the_server_with_desktops_uv(self):
        server = self.manifest["server"]
        self.assertEqual(server["type"], "uv")
        self.assertEqual(server["mcp_config"]["command"], "uv")
        args = server["mcp_config"]["args"]
        self.assertEqual(args[-3:], ["python", server["entry_point"], "serve"])
        self.assertIn("${__dirname}", args)

    def test_bundle_files_exist_and_skip_hooks(self):
        for src, rel in build_mcpb.FILES:
            self.assertTrue((ROOT / src).is_file(), src)
            self.assertFalse(rel.startswith("hooks/"), "Desktop chat has no hooks")
        self.assertIn(("server/agentblind.py", self.manifest["server"]["entry_point"]),
                      build_mcpb.FILES)

    def test_pyproject_matches_inline_metadata(self):
        text = build_mcpb.pyproject(self.manifest)
        for dep in ('"mcp>=1.2.0,<2"', '"keyring>=24"', '"pyperclip>=1.8"'):
            self.assertIn(dep, text)
        try:
            import tomllib
        except ImportError:
            self.skipTest("needs Python 3.11+ to parse TOML")
        project = tomllib.loads(text)["project"]
        self.assertEqual(project["version"], self.manifest["version"])
        self.assertEqual(project["requires-python"], ">=3.10")
        self.assertEqual(len(project["dependencies"]), 3)


@unittest.skipUnless(hasattr(sys, "stdlib_module_names"), "needs Python 3.10+")
class TestStdlibOnly(unittest.TestCase):
    """hooks/guard.py and lib/ run with plain python3, so they may import only the stdlib."""

    def test_guard_and_lib_import_only_stdlib(self):
        import ast
        allowed = set(sys.stdlib_module_names) | {p.stem for p in (ROOT / "lib").glob("*.py")}
        for path in [GUARD, *sorted((ROOT / "lib").glob("*.py"))]:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    names = [node.module]
                else:
                    continue
                for name in names:
                    self.assertIn(name.split(".")[0], allowed, f"{path.name} imports {name}")


if __name__ == "__main__":
    unittest.main()
