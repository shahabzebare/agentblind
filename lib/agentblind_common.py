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


# ------------------------------------------------------------ .env files
# Files that usually hold secrets, whoever wrote them, told apart by name only.
_ENV_NAME = re.compile(r"^(?:\.env(?:[.\-_].+)?|.+\.env|\.envrc(?:\..+)?|\.dev\.vars(?:\..+)?)$", re.I)
# .env.example and the like are made to be shared. ".agentblind" marks a template that holds names.
_ENV_TEMPLATE = re.compile(
    r"(?:^|[.\-_])(?:example|sample|template|tmpl|tpl|dist|schema|agentblind)(?=$|[.\-_])|\.d\.ts$", re.I)


def env_guard_on() -> bool:
    return os.environ.get("AGENTBLIND_ENV_GUARD", "on").lower() not in ("0", "off", "false", "no")


def is_env_name(name: str) -> bool:
    """Is this file name one that usually holds secrets (.env, .env.local, prod.env, ...)?"""
    return bool(_ENV_NAME.match(name)) and not _ENV_TEMPLATE.search(name)


def is_env_path(path: str) -> bool:
    """is_env_name() for a path, looking through symlinks too."""
    path = str(path)
    return is_env_name(re.split(r"[/\\]", path)[-1]) or is_env_name(os.path.basename(norm(path)))


_ENV_ASSIGN = re.compile(r"^(\s*(?:export\s+)?)([A-Za-z_][A-Za-z0-9_.\-]*)(\s*=[ \t]*|:[ \t]+)")
_PEM_BEGIN = re.compile(r"-----BEGIN [A-Z0-9 ]+-----")
_PEM_END = re.compile(r"-----END [A-Z0-9 ]+-----")


def _quote_end(text: str, quote: str) -> int:
    """Index of the first unescaped quote in text, or -1."""
    i = 0
    while i < len(text):
        if text[i] == "\\" and quote != "'":
            i += 2
            continue
        if text[i] == quote:
            return i
        i += 1
    return -1


def env_blocks(text: str) -> list:
    """Split a dotenv file into (match or None, [lines]). A quoted value with line breaks stays
    in one block with its variable; every other line is a block of its own. The match's groups
    are what comes before the name, the name, and the separator."""
    lines, out, i = text.splitlines(keepends=True), [], 0
    while i < len(lines):
        m, j = _ENV_ASSIGN.match(lines[i]), i + 1
        if m:
            value = lines[i][m.end():]
            quote = value[:1]
            if quote and quote in "\"'`" and _quote_end(value[1:], quote) < 0:
                for k in range(i + 1, len(lines)):
                    if _quote_end(lines[k], quote) >= 0:
                        j = k + 1
                        break
        out.append((m, lines[i:j]))
        i = j
    return out


# ------------------------------------------------- masking unknown secrets
# Provider key formats: (name to store it under, pattern).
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
HIDDEN = "[hidden]"
_SECRETY = r"(?:key|secret|token|passw(?:or)?d|pwd|pass|credential|dsn|private)"
_KV_RE = re.compile(
    rf"(?im)^(\s*(?:export\s+)?[\"']?[\w.\-]*{_SECRETY}[\w.\-]*[\"']?\s*[:=]\s*)(\S.*?)(\s*,?\s*)$"
)
_URL_CRED_RE = re.compile(r"(\b[a-zA-Z][a-zA-Z0-9+.\-]*://[^:/\s@]*:)([^@\s/]+)(@)")
_KEEP = {'""', "''", "null", "none", "~", "true", "false", "{", "[", "{}", "[]"}


def mask_secret_looking(text: str) -> str:
    """Hide values of keys that look like credentials, and known key formats (for view_masked
    on files other than .env files)."""

    def kv(m):
        val = m.group(2)
        if val.lower() in _KEEP or "[REDACTED:" in val or "{{" in val:
            return m.group(0)
        return m.group(1) + HIDDEN + m.group(3)

    for _, rx in PATTERNS:
        text = rx.sub(HIDDEN, text)
    text = _KV_RE.sub(kv, text)
    return _URL_CRED_RE.sub(lambda m: m.group(1) + HIDDEN + m.group(3), text)


# In a .env file any value may be a secret, whatever its name (MAILCHIMP=..., DATABASE_URL=...).
# So hide every value except those known to be harmless, instead of looking for bad ones.
_HARMLESS_VALUES = {
    "", "true", "false", "null", "none", "yes", "no", "on", "off", "enabled", "disabled",
    "local", "localhost", "dev", "develop", "development", "test", "testing", "stage", "staging",
    "prod", "production", "preview", "sandbox", "live",
    "debug", "info", "notice", "warn", "warning", "error", "critical", "trace", "verbose", "silent",
    "stack", "single", "daily", "stderr", "stdout", "json", "text", "log", "array",
    "mysql", "mariadb", "pgsql", "postgres", "postgresql", "sqlite", "sqlsrv", "mongodb",
    "redis", "phpredis", "predis", "memcached", "database", "file", "cookie", "sync", "sqs", "null",
    "smtp", "sendmail", "mailgun", "ses", "postmark", "resend", "tls", "ssl", "starttls",
    "s3", "public", "private", "utc", "en", "en_us", "pusher", "reverb", "ably",
}
_SECRETY_NAME = re.compile(_SECRETY + r"|auth|cred|salt|seed|cert|sign|hash|otp|pin(?:$|_)|code|webhook", re.I)
_PLACEHOLDER = re.compile(r"\[REDACTED:agentblind:[A-Za-z0-9_.\-]+\]")
_URL = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.\-]*://)([^/?#\s]*)([/?#].*)?$")
_HOST = re.compile(r"^[A-Za-z0-9.\-]{1,100}(?::\d{1,5})?$")
_PLAIN_COMMENT = re.compile(r"^[A-Za-z][A-Za-z'\-]{0,14}$")


def _mask_env_value(name: str, raw: str) -> str:
    """What to show for a value in a .env file."""
    value = raw.strip()
    if value[:1] in ("'", '"', "`") and value:
        end = _quote_end(value[1:], value[0])
        value = value[1:end + 1] if end >= 0 else value[1:]
    else:
        value = re.split(r"(?:^|\s)#", value, maxsplit=1)[0].strip()
    known = _PLACEHOLDER.findall(raw)  # stored secrets, already replaced by their names
    if known:
        return known[0] if value == known[0] else " ".join([HIDDEN] + known)
    if not value:
        return ""
    if _SECRETY_NAME.search(name):
        return value if value.lower() in ("true", "false", "null", "none") else HIDDEN
    if value.lower() in _HARMLESS_VALUES or re.match(r"^\d{1,5}$", value) or value in ("127.0.0.1", "0.0.0.0", "::1"):
        return value
    m = _URL.match(value)
    if m:  # keep the server, hide the login, path and query
        login, at, host = m.group(2).rpartition("@")
        rest = m.group(3) or ""
        # An "@" further on means a password with "/", "?" or "#" in it: what looks like the
        # server is part of the login.
        if "@" not in rest and _HOST.match(host) and not re.search(r"[A-Za-z0-9\-]{24,}", host):
            return m.group(1) + (HIDDEN + "@" if at else "") + host + (rest if rest in ("", "/") else "/" + HIDDEN)
    return HIDDEN


def _env_name_ok(name: str) -> bool:
    """A piece of a key can look like NAME= too (base64 ends in "="), so show only names that
    look like names."""
    mixed = re.search(r"[a-z]", name) and re.search(r"[A-Z]", name)
    random = mixed and ((len(name) >= 16 and re.search(r"\d", name)) or (len(name) >= 20 and "_" not in name))
    return len(name) <= 64 and not random


def _mask_env_line(m, line: str) -> str:
    """One line, or the first of a value with line breaks, without its line ending."""
    if m:
        if not _env_name_ok(m.group(2)):
            return HIDDEN
        return m.group(1) + m.group(2) + m.group(3).rstrip() + (" " if m.group(3)[:1] == ":" else "") \
            + _mask_env_value(m.group(2), line[m.end():])
    body = line.strip()
    if not body:
        return line
    if body.startswith("#"):
        text = body.lstrip("#").strip()
        am = _ENV_ASSIGN.match(text)
        if am:  # a variable that is commented out
            return body[: len(body) - len(body.lstrip("#"))] + " " + _mask_env_line(am, text)
        words = re.sub(r"[-=*_#~]{3,}|[.,:;!?()/&\"]+(?=\s|$)|(?<!\S)[(\"]+", " ", text).split()
        if all(_PLAIN_COMMENT.match(w) for w in words) and not re.search(_SECRETY, text, re.I):
            return line
        return "# " + HIDDEN
    return HIDDEN


def mask_env_text(text: str) -> str:
    """A .env file with its variable names shown and every value hidden that isn't known to be
    harmless. Lines it can't read are hidden whole."""
    out, pem, unclosed = [], False, False
    for m, lines in env_blocks(text):
        line = lines[0].rstrip("\r\n")
        ending = lines[-1][len(lines[-1].rstrip("\r\n")):]
        if pem or unclosed:
            pem = pem and not any(_PEM_END.search(x) for x in lines)
            if out[-1].strip() != HIDDEN:
                out.append(HIDDEN + ending)
            continue
        out.append(_mask_env_line(m, line) + ending)
        joined = "".join(lines)
        pem = bool(_PEM_BEGIN.search(joined)) and not _PEM_END.search(joined)
        if m and len(lines) == 1:
            value = line[m.end():]
            unclosed = value[:1] in ('"', "'", "`") and value != "" and _quote_end(value[1:], value[0]) < 0
    return "".join(out)


# How search tools and git show lines of a file: PATH:12:TEXT, PATH-12-TEXT, PATH:TEXT, a PATH
# heading followed by numbered lines, or a diff.
_ENV_FILE = r"((?:[^\n:]*[/\\])?((?:\.env|\.envrc|\.dev\.vars)(?:[.\-_][\w.\-]*?)?|[\w.\-]+?\.env))"
_GREP_LINE = re.compile(rf"^(\s*)(?:[\w./^~\-]+:)??{_ENV_FILE}(:\d+[:\-]|-\d+-|:(?=\S))(.*)$", re.I)
_GREP_HEAD = re.compile(rf"^\s*(?:file:\s*|[#=\-]+\s*)?[\"'`]?{_ENV_FILE}[\"'`]?:?\s*$", re.I)
_GREP_NUMBERED = re.compile(r"^(\s*(?:Line\s+|L)?\d+\s*[:\-|]\s?)(.*)$", re.I)
_DIFF_HEAD = re.compile(r"^diff --(?:git|cc|combined) ")
_DIFF_FILE = re.compile(r"^(?:---|\+\+\+) (?:\"?[a-z]/)?(.*?)\"?\s*$")


def mask_env_output(text: str):
    """Hide values in lines that search tools or git took from a .env file.
    Returns (new text, whether anything changed)."""
    low = text.lower()
    if ".env" not in low and ".dev.vars" not in low:
        return text, False
    out, heading, diff = [], False, False
    for full in text.split("\n"):
        line = full.rstrip("\r")
        if _DIFF_HEAD.match(line):
            heading, diff = False, False
        f = _DIFF_FILE.match(line)
        if f and (line.startswith("--- ") or line.startswith("+++ ")):
            diff = (diff and line.startswith("+++ ")) or is_env_name(re.split(r"[/\\]", f.group(1))[-1])
            out.append(full)
            continue
        if diff and line[:1] in ("+", "-", " "):
            out.append(line[0] + mask_env_text(line[1:]))
            continue
        if diff and line[:1] not in ("@", "\\"):
            diff = False  # the diff is over: "commit ..." in git log -p
        if diff and line.startswith("@@"):  # git may add a line of the file after the second @@
            out.append(re.sub(r"^(@@+ .*? @@+).*$", r"\1", line))
            continue
        m = _GREP_LINE.match(line)
        if m and is_env_name(m.group(3)):
            out.append(line[: m.start(5)] + mask_env_text(m.group(5)))
            continue
        h = _GREP_HEAD.match(line)
        if h:
            heading = is_env_name(h.group(2))
        elif heading:
            n = _GREP_NUMBERED.match(line)
            if n:
                out.append(n.group(1) + mask_env_text(n.group(2)))
                continue
            heading = not line.strip() or line.strip() == "--"
        out.append(full)
    new = "\n".join(out)
    return new, new != text
