"""Stdlib-only helpers shared by the AgentBlind server, CLI and hooks.

Nothing in this module ever reads a secret value. The index file holds secret
names, descriptions, the files AgentBlind wrote secrets into, and keyed
fingerprints. The fingerprints let the hooks spot (and redact) a secret in tool
output without having access to the secret itself.
"""

import base64
import fnmatch
import hashlib
import json
import os
import re
import secrets as _secrets
import shlex
import shutil
import time
import urllib.parse
from pathlib import Path

NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
ENV_VAR_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
TEMPLATE_RE = re.compile(r"\{\{\s*agentblind:([A-Za-z_][A-Za-z0-9_.-]{0,63})\s*\}\}")
PREFIX_LEN = 6
MIN_REDACT_LEN = 8
FP_VERSION = 2  # bump when variants() changes, so old fingerprints get refreshed


def placeholder(name: str) -> str:
    return f"[REDACTED:agentblind:{name}]"


# ------------------------------------------------------------------ paths
def home() -> Path:
    env = os.environ.get("AGENTBLIND_HOME")
    return Path(env).expanduser() if env else Path.home() / ".agentblind"


def index_path() -> Path:
    return home() / "index.json"


def vault_path() -> Path:
    return home() / "vault.json"


def ensure_home() -> Path:
    h = home()
    h.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(h, 0o700)
    except OSError:
        pass
    return h


def find_uv():
    """Path to uv, or None. Looks beyond PATH: Claude Code started from the Dock or
    Start menu often has a PATH without ~/.local/bin, where uv installs. Keep in step
    with lib/find-uv.sh and server/run-server.cmd."""
    exe = "uv.exe" if os.name == "nt" else "uv"
    hm = Path.home()
    candidates = [os.environ.get("AGENTBLIND_UV"), shutil.which("uv")]
    for env in ("UV_INSTALL_DIR", "XDG_BIN_HOME"):
        if os.environ.get(env):
            candidates.append(os.path.join(os.environ[env], exe))
    candidates += [str(hm / ".local" / "bin" / exe), str(hm / ".cargo" / "bin" / exe),
                   "/opt/homebrew/bin/uv", "/usr/local/bin/uv", "/usr/bin/uv"]
    if os.environ.get("LOCALAPPDATA"):  # winget
        candidates.append(os.path.join(os.environ["LOCALAPPDATA"], "Microsoft", "WinGet", "Links", exe))
    for c in candidates:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


UV_MISSING = ("uv was not found. Install it (https://docs.astral.sh/uv/getting-started/"
              "installation/) and restart Claude Code.")


def norm(p) -> str:
    return os.path.normcase(os.path.realpath(os.path.expanduser(str(p))))


def resolve(p: str, base: str) -> str:
    p = os.path.expanduser(p)
    return p if os.path.isabs(p) else os.path.join(base, p)


def write_private(path: Path, text: str) -> None:
    """Atomically write a file that only the current user can read."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    os.replace(tmp, path)


# ------------------------------------------------------------------ index
def load_index() -> dict:
    try:
        data = json.loads(index_path().read_text("utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data.setdefault("version", 1)
    data.setdefault("salt", "")
    data.setdefault("secrets", {})
    data.setdefault("files", [])
    data.setdefault("env_vars", [])
    data.setdefault("exposures", {})
    return data


def ensure_salt(data: dict) -> str:
    if not data.get("salt"):
        data["salt"] = _secrets.token_hex(16)
    return data["salt"]


def save_index(data: dict) -> None:
    ensure_home()
    ensure_salt(data)
    write_private(index_path(), json.dumps(data, indent=2, sort_keys=True))


def create_index() -> None:
    """Write an empty index if there is none. Never touches an existing one."""
    ensure_home()
    try:
        fd = os.open(index_path(), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
        fh.write(json.dumps({"salt": _secrets.token_hex(16), "secrets": {}}, indent=2, sort_keys=True))


def record_file(data: dict, path) -> None:
    p = norm(path)
    if p not in data["files"]:
        data["files"].append(p)


def record_env_vars(data: dict, names) -> None:
    for n in names:
        if n not in data["env_vars"]:
            data["env_vars"].append(n)


def now_stamp() -> str:
    return time.strftime("%Y-%m-%d %H:%M")


def record_use(data: dict, name: str, path=None, var: str = "") -> None:
    """Remember that AgentBlind used a secret (last_used) and, when it wrote it into a
    file, which file and variable. Names and paths only, never the value."""
    meta = data.get("secrets", {}).get(name)
    if meta is None:
        return
    meta["last_used"] = now_stamp()
    if path is not None:
        used = meta.setdefault("used_in", {})
        vars_ = used.setdefault(norm(path), [])
        if var and var not in vars_:
            vars_.append(var)
            vars_.sort()


def record_exposure(data: dict, name: str) -> None:
    """Remember that a secret was put on screen or clipboard (turns on the screen guard)."""
    data["exposures"][name] = int(time.time())


def screen_guard_mode() -> str:
    mode = os.environ.get("AGENTBLIND_SCREEN_GUARD", "recent").lower()
    return mode if mode in ("recent", "always", "off") else "recent"


def recent_exposures(data: dict) -> list:
    try:
        minutes = float(os.environ.get("AGENTBLIND_SCREEN_WINDOW_MIN", "60"))
    except ValueError:
        minutes = 60.0
    cutoff = time.time() - minutes * 60
    return sorted(n for n, t in data.get("exposures", {}).items()
                  if t >= cutoff and n in data.get("secrets", {}))


def screen_guard_active(data: dict) -> bool:
    mode = screen_guard_mode()
    if mode == "off" or not data.get("secrets"):
        return False
    return mode == "always" or bool(recent_exposures(data))


def protected_paths(data: dict) -> set:
    paths = {norm(p) for p in data.get("files", [])}
    paths.add(norm(vault_path()))
    paths.add(norm(index_path()))
    return paths


def matches_protected(token: str, base: str, protected: set) -> bool:
    """True if a path-like token (possibly a glob) points at a protected file."""
    if not token:
        return False
    if any(ch in token for ch in "*?["):
        pattern = norm(resolve(token, base))
        return any(fnmatch.fnmatch(p, pattern) for p in protected)
    if norm(resolve(token, base)) in protected:
        return True
    # A bare file name such as ".env" after a `cd` elsewhere: match on name.
    if os.sep not in token and "/" not in token:
        return any(os.path.basename(p) == os.path.normcase(token) for p in protected)
    return False


# ------------------------------------------------------------ fingerprints
def _mac(key: bytes, s: str) -> str:
    return hashlib.blake2b(s.encode("utf-8"), key=key, digest_size=16).hexdigest()


_SAFE_RAW = re.compile(r"^[A-Za-z0-9_\-./:+@%,~^]+$")


def dotenv_escape(value: str) -> str:
    """The inside of a double-quoted dotenv value, as write_env writes it."""
    return (value.replace("\\", "\\\\").replace('"', '\\"')
            .replace("$", "\\$").replace("\n", "\\n"))


def dotenv_value(value: str) -> str:
    """How write_env writes a value into a dotenv file."""
    if _SAFE_RAW.match(value):
        return value
    if "'" not in value and "\n" not in value:
        return f"'{value}'"
    return f'"{dotenv_escape(value)}"'


def forms(value: str) -> list:
    """Every form a secret commonly shows up in, including the escaped forms that
    AgentBlind itself writes (dotenv, JSON) and shell quoting."""
    out = []
    for v in (
        value,
        base64.b64encode(value.encode("utf-8")).decode("ascii"),
        base64.b64encode((value + "\n").encode("utf-8")).decode("ascii"),  # echo "$X" | base64
        urllib.parse.quote(value, safe=""),
        json.dumps(value)[1:-1],                      # inject_template escape="json"
        json.dumps(value, ensure_ascii=False)[1:-1],
        dotenv_escape(value),                         # write_env, double-quoted
        shlex.quote(value),
    ):
        if v and v not in out:
            out.append(v)
    return out


def variants(value: str) -> list:
    """The forms long enough to fingerprint (the hooks can't safely match shorter ones)."""
    return [v for v in forms(value) if len(v) >= MIN_REDACT_LEN]


def fingerprints(data: dict, value: str) -> list:
    key = bytes.fromhex(ensure_salt(data))
    return [
        {"len": len(v), "prefix": _mac(key, v[:PREFIX_LEN]), "full": _mac(key, v)}
        for v in variants(value)
    ]


def same_value(meta: dict, value: str, data: dict) -> bool:
    salt = data.get("salt")
    fps = meta.get("fps") or []
    if not salt or not fps:
        return False
    return fps[0]["len"] == len(value) and fps[0]["full"] == _mac(bytes.fromhex(salt), value)


def redact(text: str, data: dict):
    """Replace any stored secret found in text with a placeholder.

    Works from fingerprints only, so callers never need the secret values.
    Returns (new_text, sorted list of secret names that were found).
    """
    salt = data.get("salt")
    if not salt or not isinstance(text, str) or len(text) < MIN_REDACT_LEN:
        return text, []
    by_prefix = {}
    for name, meta in data.get("secrets", {}).items():
        for fp in meta.get("fps") or []:
            by_prefix.setdefault(fp["prefix"], []).append((fp["len"], fp["full"], name))
    if not by_prefix:
        return text, []
    for cands in by_prefix.values():
        cands.sort(reverse=True)  # longest first
    key = bytes.fromhex(salt)
    out, hits, last, i, n = [], set(), 0, 0, len(text)
    while i <= n - PREFIX_LEN:
        cands = by_prefix.get(_mac(key, text[i : i + PREFIX_LEN]))
        if cands:
            for length, full, name in cands:
                if i + length <= n and _mac(key, text[i : i + length]) == full:
                    out.append(text[last:i])
                    out.append(placeholder(name))
                    i += length
                    last = i
                    hits.add(name)
                    break
            else:
                i += 1
            continue
        i += 1
    if not hits:
        return text, []
    out.append(text[last:])
    return "".join(out), sorted(hits)


def partial_secret(text: str, data: dict) -> int:
    """Where a stored secret may start in text and run past its end (len(text) if nowhere).
    For streams: a value with line breaks arrives in pieces."""
    n = len(text)
    lengths = {}
    for meta in data.get("secrets", {}).values():
        for fp in meta.get("fps") or []:
            lengths[fp["prefix"]] = max(fp["len"], lengths.get(fp["prefix"], 0))
    if not data.get("salt") or not lengths:
        return n
    key = bytes.fromhex(data["salt"])
    for i in range(max(0, n - max(lengths.values()) + 1), n - PREFIX_LEN + 1):
        if i + lengths.get(_mac(key, text[i : i + PREFIX_LEN]), 0) > n:
            return i
    return n


# ------------------------------------------------- masking unknown secrets
_SECRETY = r"(?:key|secret|token|passw(?:or)?d|pwd|pass|credential|dsn|private)"
_KV_RE = re.compile(
    rf"(?im)^(\s*(?:export\s+)?[\"']?[\w.\-]*{_SECRETY}[\w.\-]*[\"']?\s*[:=]\s*)(\S.*?)(\s*,?\s*)$"
)
_URL_CRED_RE = re.compile(r"(\b[a-zA-Z][a-zA-Z0-9+.\-]*://[^:/\s@]+:)([^@\s/]+)(@)")
_KEEP = {'""', "''", "null", "none", "~", "true", "false", "{", "[", "{}", "[]"}


def mask_secret_looking(text: str) -> str:
    """Hide values of keys that look like credentials (for view_masked)."""

    def kv(m):
        val = m.group(2)
        if val.lower() in _KEEP or "[REDACTED:" in val or "{{" in val:
            return m.group(0)
        return m.group(1) + "[hidden]" + m.group(3)

    text = _KV_RE.sub(kv, text)
    return _URL_CRED_RE.sub(lambda m: m.group(1) + "[hidden]" + m.group(3), text)
