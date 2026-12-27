"""Does a shell command print a .env file? (stdlib only)

Used by the read guard. A .env file usually holds secrets whoever wrote it, but agents
mention one all the time without printing it: `source .env`, `docker compose --env-file .env
up`, `cp .env.example .env`, `echo PORT=3000 >> .env`. So this looks at what each command in
the line does with the file, where the guard's other checks only look for a file's name.

It catches the usual ways to print a file. It is not a shell: a script, or a file name put
together at run time, gets past it.
"""

import fnmatch
import glob
import itertools
import os
import re

import agentblind_common as bk

# Print (part of) the files they are given.
READERS = {
    "cat", "tac", "less", "more", "most", "head", "tail", "bat", "batcat", "nl", "strings", "xxd",
    "hexdump", "hd", "od", "base64", "base32", "sort", "uniq", "cut", "paste", "join", "column",
    "fold", "fmt", "pr", "rev", "expand", "unexpand", "shuf", "tr", "diff", "sdiff", "colordiff", "vimdiff",
    "delta", "comm", "cmp", "look", "view", "vi", "vim", "nvim", "nano", "emacs", "pico", "micro", "open",
    "xdg-open", "code", "cursor", "subl", "curl", "wget", "http", "pygmentize", "glow", "gsed",
    "type", "get-content", "gc", "select-string", "sls", "findstr", "import-csv", "format-hex",
}
# The first argument is a pattern or a program, not a file.
PATTERN_FIRST = {"grep", "egrep", "fgrep", "zgrep", "rg", "ripgrep", "ag", "ack", "sed", "gsed", "awk",
                 "gawk", "mawk", "nawk", "jq", "yq", "gojq", "perl", "ruby"}
GREPS = {"grep", "egrep", "fgrep", "zgrep", "rg", "ripgrep", "ag", "ack"}
COPIERS = {"cp", "mv", "ln", "install", "scp", "rsync", "dd", "copy-item", "cpi", "move-item", "copy", "move"}
INTERPRETERS = re.compile(r"^(?:python[\d.]*|pypy3?|node|nodejs|bun|deno|tsx|ts-node|ruby|perl|php|osascript)$")
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "pwsh", "powershell", "cmd", "eval"}
# Run the command that follows, some words later.
WRAPPERS = {"docker", "docker-compose", "podman", "kubectl", "ssh", "sudo", "doas", "env", "xargs", "npx",
            "bunx", "uv", "uvx", "poetry", "pipenv", "nohup", "time", "timeout", "command", "exec", "builtin",
            "watch", "nice", "stdbuf", "script", "parallel", "find", "fd", "ddev", "lando", "wsl", "busybox",
            "vagrant", "heroku", "fly", "flyctl", "dotenv", "dotenvx", "op", "caffeinate", "rtk"}
KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "!", "{", "}", "time", "fi", "done", "esac"}
# Options of the pattern-first commands that take a value as the next word.
TAKES_VALUE = {"-A", "-B", "-C", "-m", "-d", "-D", "-F", "-v", "-t", "-T", "-g", "--glob", "--include", "--exclude",
               "--iglob", "-j", "-M", "--type", "--max-count", "--indent", "--exclude-dir"}
QUIET = re.compile(r"^-[a-zA-Z]*[qclL][a-zA-Z]*$|^--(?:quiet|silent|count|files-with-matches|files-without-match)$")
CODE_READS = re.compile(
    r"open|read|cat|dotenv_values|parse|file_get_contents|file\(|IO\.|print|console|slurp|<", re.I)
CODE_NAME = re.compile(r"""[\w./~\\\-]*\.(?:env|dev\.vars)[\w.\-]*""", re.I)
HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_][\w.\-]*)\1")
# Put every variable of the file in the environment, printing nothing.
LOADS_INLINE = re.compile(
    r"(?:\bexport\s+|\benv\s+)[\"']?(?:\$\([^()]*\)|`[^`]*`)[\"']?(?P<rest>[^\n;&|]*)")
LOADS = re.compile(r"(?:^|[\s;&|(])(?:source|\.)\s+\S|--env-file|\bexport\s+[\"']?(?:\$\(|`)")


def take_heredocs(cmd: str) -> tuple:
    """Take out the text of here-documents, which is data unless something runs it.
    Returns (the command with only those a shell runs, [text that an interpreter runs])."""
    lines, out, code, i = cmd.split("\n"), [], [], 0
    while i < len(lines):
        out.append(lines[i])
        ends = [m.group(2) for m in HEREDOC.finditer(lines[i])]
        words = re.findall(r"[\w.\-]+", lines[i])
        i += 1
        for end in ends:
            body = []
            while i < len(lines) and lines[i].strip() != end:
                body.append(lines[i])
                i += 1
            i += 1
            if any(INTERPRETERS.match(w) for w in words):
                code.append("\n".join(body))
            elif any(w in SHELLS or w == "ssh" for w in words):
                out += body
    return "\n".join(out), code


REDIRECT = re.compile(r"^(?:<<<|<<|>>|[<>]&|&>>?|>\||<>|[<>])$")
TOKEN = re.compile(r"""
    (?P<space>[ \t\r]+|\\\r?\n)
  | (?P<op><<<|<<|>>|[<>]\(|[<>]&|&>>?|>\||<>|[<>]|\|&|\|\||&&|;;|[;&|()\n])
  | '(?P<single>[^']*)'
  | "(?P<double>(?:[^"\\]|\\.)*)"
  | (?P<subst>`[^`]*`)
  | \\(?P<escaped>.)
  | (?P<plain>[^\s;&|()<>'"\\`]+)
  | (?P<other>.)
""", re.X | re.S)


class Word(str):
    """A word of a command. `runs` is the same text without the $( and ` that quotes make
    ordinary characters."""
    runs = ""


def split(cmd: str) -> list:
    """The simple commands in a line: [(words, operator that follows)]. Quotes are removed."""
    out, cur, text, runs = [], [], [], []

    def end_word():
        if text:
            w = Word("".join(text))
            w.runs = "".join(runs)
            cur.append(w)
            text.clear()
            runs.clear()

    for m in TOKEN.finditer(cmd):
        kind, piece = m.lastgroup, m.group(m.lastgroup)
        if kind == "space":
            end_word()
        elif kind == "op":
            end_word()
            if REDIRECT.match(piece):
                cur.append(piece)
            else:
                out.append((cur, piece))
                cur = []
        elif kind == "double":
            text.append(re.sub(r"\\([\"\\$`\n])", r"\1", piece))
            runs.append(re.sub(r"\\.", "", piece, flags=re.S))
        elif kind == "other":
            pass  # a quote that is never closed
        else:
            text.append(piece)
            runs.append(piece if kind in ("plain", "subst") else "")
    end_word()
    out.append((cur, ""))
    return out


def braces(word: str, limit: int = 40) -> list:
    """a{b,c} -> [ab, ac], as the shell does."""
    todo, out = [word], []
    while todo and len(out) < limit:
        w = todo.pop()
        m = re.search(r"\{([^{}]*,[^{}]*)\}", w)
        if not m:
            out.append(w)
            continue
        todo += [w[: m.start()] + part + w[m.end():] for part in m.group(1).split(",")][:limit]
    return out


class Checker:
    def __init__(self, cwd: str, counts):
        self.dirs = [cwd]
        self.counts = counts  # path -> is this a .env file the guard covers?
        self.vars = {}  # shell variables that hold the name of such a file

    def env_file(self, word: str):
        """The .env file that a word of a command names, or None."""
        for w in braces(word):
            value = w.split("=", 1)[-1].lstrip("@")  # --file=.env, -F upload=@.env
            for part in dict.fromkeys((w, value, w.rsplit(":", 1)[-1])):  # HEAD:.env
                hit = self._one(part)
                if hit:
                    return hit
        return None

    def _one(self, w: str):
        if not w or w.startswith("-") or w.startswith("!") or len(w) > 4096 or "\n" in w:
            return None
        m = re.match(r"^\$\{?([A-Za-z_]\w*)\}?$", w)
        if m:
            return self.vars.get(m.group(1))
        name = re.split(r"[/\\]", w)[-1]
        if any(c in name for c in "*?["):
            return self._glob(w, name)
        if any(c in w for c in "*?["):
            return w if self.counts(w) else None
        if bk.is_env_name(name):
            if name[:1] != "." and "/" not in w and not any(os.path.exists(bk.resolve(w, d)) for d in self.dirs):
                return None  # process.env, or a pattern
            return w if any(self.counts(bk.resolve(w, d)) for d in self.dirs) else None
        # A link to a .env file under another name.
        for d in self.dirs:
            p = bk.resolve(w, d)
            if os.path.islink(p) and self.counts(p):
                return w
        return None

    def _glob(self, w: str, name: str):
        if name.startswith("."):
            for sample in (".env", ".env.local", ".env.production", ".envrc", ".dev.vars"):
                if fnmatch.fnmatch(sample, name) and any(
                        self.counts(os.path.join(os.path.dirname(bk.resolve(w, d)), sample)) for d in self.dirs):
                    return w
            return None
        for d in self.dirs:
            for path in itertools.islice(glob.iglob(bk.resolve(w, d)), 5000):
                if bk.is_env_name(os.path.basename(path)) and self.counts(path):
                    return w
        return None

    def check(self, cmd: str, depth: int = 0):
        """The first .env file that this command would print, or None."""
        if depth > 4:
            return None
        cmd, codes = take_heredocs(cmd)
        for text in codes:
            hit = self.code(text)
            if hit:
                return hit
        # export $(cat .env | xargs), env $(cat .env) npm start
        cmd = LOADS_INLINE.sub(
            lambda m: m.group("rest") if m.group(0).startswith("export") or m.group("rest").strip() else m.group(0),
            cmd)
        parts = split(cmd)
        piped = None  # the .env file whose name an earlier command in this pipe mentions
        for i, (words, op) in enumerate(parts):
            hit = self.segment(words, piped, depth)
            if hit:
                return hit
            if op in ("|", "|&"):
                piped = piped or next(filter(None, map(self.env_file, words)), None)
            elif op not in ("(", ")"):
                piped = None
        return None

    def segment(self, words: list, piped, depth: int):
        words, inputs, kept = self.redirects(words)
        while words and (words[0] in KEYWORDS or re.match(r"^\w+\+?=", words[0])):
            m = re.match(r"^(\w+)\+?=(.*)$", words[0], re.S)
            if m:
                self.vars[m.group(1)] = self.env_file(m.group(2)) if m.group(2) else None
                hit = self.nested(m.group(2), depth)
                if hit:
                    return hit
            elif words[0] == "done" and inputs:
                return inputs[0]
            words = words[1:]
        for w in words:
            hit = self.nested(w, depth)
            if hit:
                return hit
        if not words:
            return inputs[0] if inputs else None  # $(< .env)
        cmd, args = self.name(words[0]), words[1:]
        if cmd == "for" and len(args) > 2 and args[1] == "in":
            self.vars[args[0]] = next(filter(None, map(self.env_file, args[2:])), None)
            return None
        if cmd in ("cd", "pushd") and args and not args[-1].startswith("$"):
            self.dirs.append(bk.resolve(args[-1], self.dirs[-1]))
            return None
        if cmd == "read" and piped:
            for a in args:
                if not a.startswith("-"):
                    self.vars[a] = piped
            return None
        return None if kept else self.reads(cmd, args, inputs, piped, depth)

    @staticmethod
    def name(word: str) -> str:
        n = re.split(r"[/\\]", word)[-1].lower()
        return n[:-4] if n.endswith(".exe") else n

    def redirects(self, words: list):
        """Take redirections out of a command. Returns (words, .env files it reads from,
        whether its output goes to /dev/null or a file that is still protected by its name)."""
        out, inputs, kept, i = [], [], False, 0
        while i < len(words):
            w = words[i]
            if REDIRECT.match(w):
                fd = out.pop() if out and re.match(r"^\d$", out[-1]) else ""
                if w in (">", ">>", ">|", "&>", "&>>") and fd in ("", "1") and i + 1 < len(words):
                    kept = words[i + 1] == "/dev/null" or bk.is_env_name(re.split(r"[/\\]", words[i + 1])[-1])
                if w == "<" and i + 1 < len(words):
                    hit = self.env_file(words[i + 1])
                    if hit:
                        inputs.append(hit)
                elif w == "<<<":
                    out.append(words[i + 1] if i + 1 < len(words) else "")
                i += 2
                continue
            out.append(w)
            i += 1
        return out, inputs, kept

    def nested(self, word: str, depth: int):
        """Commands inside a quoted word: "$(cat .env)"."""
        word = getattr(word, "runs", word)
        if "$(" not in word and "`" not in word:
            return None
        inner = re.findall(r"`([^`]*)`", word)
        at = word.find("$(")
        if at >= 0:
            inner.append(word[at + 2:])
        for text in inner:
            hit = self.check(text, depth + 1)
            if hit:
                return hit
        return None

    def reads(self, cmd: str, args: list, inputs: list, piped, depth: int):
        files = lambda ws: next(filter(None, map(self.env_file, ws)), None)  # noqa: E731
        if cmd in SHELLS:
            for a in args:
                hit = self.check(a, depth + 1) if re.search(r"\s", a) else None
                if hit:
                    return hit
            return self.reads(self.name(args[0]), args[1:], inputs, piped, depth) if cmd == "eval" and args else None
        if INTERPRETERS.match(cmd):
            for flag, code in zip(args, args[1:] + [""]):
                if re.match(r"^-(?:[a-zA-Z]*[cepr]|-eval|-print)$", flag) or flag == "eval":
                    hit = self.code(code)
                    if hit:
                        return hit
            if "dotenv" in args and {"list", "get"} & set(args):
                return files(args) or ".env"
            if cmd not in PATTERN_FIRST:
                return inputs[0] if inputs else None
        if cmd == "git":
            sub = next((a for a in args if a in ("diff", "show", "log", "blame", "grep", "cat-file", "annotate")), None)
            if not sub or {"--stat", "--name-only", "--name-status", "--numstat", "--quiet", "--shortstat"} & set(args):
                return None
            if sub == "log" and not any(re.match(r"^(?:-p|-u|--patch|-[LGS].*)$", a) for a in args):
                return None
            after = args[args.index(sub) + 1:]
            return files(self.operands("grep", after) if sub == "grep" else after)
        if cmd in COPIERS:
            return self.copies(cmd, args)
        if cmd in ("dotenv", "dotenvx") and args and ({"list", "get"} & set(args[:4])):
            return files(args) or ".env"
        if cmd in PATTERN_FIRST:
            if cmd in GREPS and any(QUIET.match(a) for a in args):
                return None
            if cmd in ("sed", "gsed", "perl") and any(
                    re.match(r"^-(?:[a-zA-Z]*i.*|-in-place.*)$", a) for a in args):
                return None  # edits the file and prints nothing
            return files(self.operands(cmd, args)) or (inputs[0] if inputs else None)
        if cmd in READERS:
            if cmd in ("curl", "wget", "http", "sort"):  # -o .env writes the file
                args = [a for flag, a in zip([""] + args, args)
                        if flag not in ("-o", "-O", "--output", "--output-document")]
            return files(args) or (inputs[0] if inputs else None)
        if inputs and cmd in ("while", "read", "mapfile", "readarray", "tee", "xargs"):
            return inputs[0]
        if cmd in WRAPPERS:
            for i, a in enumerate(args):
                if re.search(r"\s", a):
                    hit = self.check(a, depth + 1) if cmd in ("ssh", "watch", "script", "parallel") else None
                    if hit:
                        return hit
                    continue
                inner = self.name(a)
                if inner in READERS or inner in PATTERN_FIRST or inner in COPIERS or inner in SHELLS or (
                        inner in ("git", "dotenv") or INTERPRETERS.match(inner)):
                    if a.startswith("-") or (i and args[i - 1] in ("-n", "--name", "-u", "--user")):
                        continue
                    hit = self.reads(inner, args[i + 1:], inputs, piped, depth)
                    if hit:
                        return hit
                    if inner in READERS or (inner in PATTERN_FIRST and not any(QUIET.match(x) for x in args[i + 1:])):
                        # find . -name .env -exec cat {} +, ls .env* | xargs cat
                        if cmd in ("find", "fd"):
                            return files(args[:i])
                        if cmd in ("xargs", "parallel"):
                            return piped
                    return None
        return None

    def operands(self, cmd: str, args: list) -> list:
        """The files among the arguments of a grep, sed, awk or jq, plus --include values."""
        out, pattern_given, i, first = [], False, 0, True
        while i < len(args):
            a = args[i]
            if a in ("-e", "-f", "--regexp", "--file", "--expression", "--from-file"):
                pattern_given = True
                i += 2
                continue
            if re.match(r"^--(?:regexp|file|expression)=", a):
                pattern_given = True
            elif re.match(r"^--(?:include|i?glob)=", a):
                out.append(self._include(a.split("=", 1)[1]))
            elif a in ("--include", "--glob", "--iglob") or (a == "-g" and cmd in ("rg", "ripgrep")):
                out.append(self._include(args[i + 1] if i + 1 < len(args) else ""))
                i += 2
                continue
            elif a in ("--arg", "--argjson", "--slurpfile", "--rawfile"):
                out += args[i + 2:i + 3] if a.endswith("file") else []
                i += 3
                continue
            elif a in TAKES_VALUE and not (a in ("-v", "-d", "-T") and cmd in GREPS) and not (
                    a == "-F" and cmd in GREPS) and not (cmd in ("sed", "gsed", "jq", "yq")):
                i += 2
                continue
            elif a.startswith("-") and a != "-":
                pass
            elif first and not pattern_given:
                first = False
            else:
                out.append(a)
            i += 1
        return [a for a in out if a]

    @staticmethod
    def _include(pattern: str) -> str:
        return include_hits(pattern) or ""

    def copies(self, cmd: str, args: list):
        """A copy under another name would get past the guard. A copy that is still called
        .env.something, or keeps its name in another folder, is fine."""
        if cmd == "dd":
            src = self.env_file(next((a[3:] for a in args if a.startswith("if=")), ""))
            dst = next((a[3:] for a in args if a.startswith("of=")), "")
            return src if src and not self._still_env(dst) else None
        names = [a for flag, a in zip([""] + args, args) if not a.startswith("-") and flag != "--exclude"]
        src = next(filter(None, map(self.env_file, names[:-1])), None)
        return src if src and not self._still_env(names[-1]) else None

    def _still_env(self, dst: str) -> bool:
        path = dst.rsplit(":", 1)[-1] if re.match(r"^[\w.@\-]{2,}:", dst) else dst
        return (not path and bool(dst) or path in (".", "..", "~") or path.endswith(("/", "/.", "/.."))
                or bk.is_env_name(re.split(r"[/\\]", path)[-1])
                or any(os.path.isdir(bk.resolve(path, d)) for d in self.dirs if path))

    def code(self, code: str):
        """Inline code for an interpreter that opens a .env file itself. Loading one with
        dotenv's config() or load_dotenv() is fine."""
        code = re.sub(r"\.config\(\s*\{[^{}]*\}\s*\)|load_dotenv\([^()]*\)", " ", code)
        if not CODE_READS.search(code):
            return None
        for quoted in re.findall(r"""["'`]([^"'`\n]+)["'`]""", code):
            for m in CODE_NAME.finditer(quoted):
                hit = self.env_file(m.group(0))
                if hit:
                    return hit
        return None


def include_hits(pattern: str):
    """A search tool's file filter that picks .env files on purpose (".env*", not "*"), or None."""
    if not isinstance(pattern, str) or pattern.startswith("!"):
        return None
    for p in braces(pattern):
        name = p.split("/")[-1]
        if "env" in name.lower() or "vars" in name.lower():
            for sample in (".env", ".env.local", ".env.production", ".envrc", ".dev.vars", "prod.env"):
                if fnmatch.fnmatch(sample, name):
                    return pattern
            if bk.is_env_name(name):
                return pattern
    return None


def prints_env_file(cmd: str, cwd: str, counts, powershell: bool = False):
    """The first .env file a command line would print, or None. `counts(path)` says whether the
    guard covers a file."""
    low = cmd.lower()
    if powershell:
        cmd = cmd.replace("\\", "/")
    checker = Checker(cwd, counts)
    if "env" not in low and ".dev.vars" not in low and not any(c in cmd for c in "*?[\\"):
        # Only a link could still lead to a .env file.
        if not any(os.path.islink(bk.resolve(w, cwd)) for w in cmd.split()[:200]):
            return None
    return checker.check(cmd)


def loads_env_file(cmd: str) -> bool:
    """Does the command put a .env file's variables in its environment?"""
    low = cmd.lower()
    return (".env" in low or ".dev.vars" in low) and bool(LOADS.search(cmd))
