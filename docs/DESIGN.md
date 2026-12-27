# AgentBlind: design notes

Status as of 2026-12-27, v0.10.0. Author: Shahab Zebari.

## Problem

Coding agents (Claude Code, GitHub Copilot, Codex, Cursor, OpenCode, Antigravity) and computer-use agents stall at "paste your API
key here", or refuse to type a key, because anything pasted into the chat lands in the
model's context and transcript. AgentBlind lets the agent finish the configuration while
only ever handling a secret's **name**.

## Principles

1. No tool, hook, log or error message ever returns a secret value. Names only.
2. Values live in the OS keychain (service `agentblind`). Without a keychain, they go to
   `~/.agentblind/vault.json` with mode 600, and `doctor` says so.
3. Defence in depth against *accidents*, not a sandbox against a hostile agent: prevent
   (tools), block (PreToolUse), hide (PostToolUse, screen guard), intercept
   (UserPromptSubmit).
4. Fail closed: the prompt and read guards block when they fail (`onFailure: "block"`,
   plus an internal-error path that blocks), output redaction hides an output it can't
   check, and if the screen check can't run, the screenshot is replaced with a notice.
   Hook errors name only the exception type, never its text. A missing interpreter is a
   setup problem, not a broken guard, so it warns instead of blocking (see Decisions).

## Layout

| Path | Role | Deps |
| --- | --- | --- |
| `server/agentblind.py` | MCP server (`serve`) + CLI (`set`, `list`, `copy`, `rename`, `delete`, `doctor`, `screen-test`) | uv script: `mcp>=1.7,<2` (the first version with tool annotations), `keyring`, `pyperclip` |
| `server/run-server`, `server/run-server.cmd` | What `plugin.json` starts: find uv (as below) and exec `uv run --script agentblind.py serve`; without uv, print `uv was not found` to stderr and exit 127 (stdout stays clean for MCP) | POSIX `sh` / Windows `cmd` |
| `lib/find-uv.sh` | The uv search shared by the two POSIX launchers: `AGENTBLIND_UV`, PATH, `UV_INSTALL_DIR`, `XDG_BIN_HOME`, `~/.local/bin`, `~/.cargo/bin`, `/opt/homebrew/bin`, `/usr/local/bin`, `/usr/bin`. `find_uv()` in `agentblind_common.py` and `run-server.cmd` mirror it | POSIX `sh` |
| `desktop/manifest.json` | Claude Desktop extension manifest (MCPB `manifest_version` 0.4, server type `uv`, platforms darwin and win32). Its version must equal `plugin.json`'s (a test checks), and its `tools` list must match the server's (a test checks) | — |
| `scripts/build_mcpb.py` | Builds `dist/agentblind.mcpb`: stages the manifest, `server/agentblind.py`, `lib/agentblind_common.py` and `LICENSE`, writes `pyproject.toml` from the script's inline metadata, pins `uv.lock`, then runs the pinned `@anthropic-ai/mcpb` CLI to validate and pack. `--smoke` starts the packed server and checks `tools/list` | stdlib; needs uv and npx |
| `scripts/build_pypi.py` | Builds the PyPI package in `dist/pypi/`: stages `server/agentblind.py` and `lib/agentblind_common.py` as the top-level modules `agentblind` and `agentblind_common`, `docs/pypi.md` as its README and `LICENSE`, writes `pyproject.toml` (hatchling; version from `plugin.json`, dependencies from the script's inline metadata, console script `agentblind = agentblind:main`), runs `uv build`. Checks that `server.json` agrees and that the PyPI README carries `mcp-name:`. `--smoke` installs the wheel in a fresh venv, runs `agentblind list` and checks `tools/list`. `--registry-json OUT --mcpb FILE` writes the `server.json` to publish, adding the release's `.mcpb` and its SHA-256 | stdlib; needs uv |
| `server.json` | The official MCP Registry entry, `io.github.shahabzebare/agentblind`: the PyPI package run with `uvx agentblind serve` over stdio. The release workflow adds the `.mcpb` package before publishing | — |
| `PRIVACY.md` | The privacy policy, linked from the README, `docs/pypi.md` and the Codex manifest. Update it when AgentBlind stores something new or uses the network in a new way | — |
| `glama.json` | Names the GitHub maintainer so the Glama listing can be claimed | — |
| `lib/agentblind_common.py` | Index, fingerprints, fingerprint redaction, masking, path helpers | stdlib only |
| `lib/agentblind_shell.py` | Splits a shell command into its simple commands and says whether one of them prints a `.env` file | stdlib only |
| `hooks/guard.py` | `session` / `pre` / `post` / `failed` / `prompt` hooks for Claude Code; `codex-pre` / `codex-post` / `codex-prompt`; `cursor-shell` / `cursor-read` / `cursor-post` / `cursor-prompt`; `antigravity-pre` / `antigravity-post` / `antigravity-prompt`; the same three for `gemini-*`, `devin-*` and `opencode-*`. GitHub Copilot uses the plain modes and is recognised by its event | stdlib only (fast: ~60 ms) |
| `hooks/screen_guard.py` | OCR screenshot redaction | uv script: `rapidocr-onnxruntime`, `pillow`, `rapidfuzz`, `keyring` (~500 MB once) |
| `hooks/hooks.json` | SessionStart, UserPromptSubmit, PreToolUse (Bash, PowerShell, Read, NotebookRead, Grep, Write, Monitor), PostToolUse (all tools), PostToolUseFailure (Bash) | shell form, `sh run-guard.sh MODE`; prompt and pre use `onFailure: "block"` (Claude Code ≥ 2.1.295) |
| `hooks/run-guard.sh` | Finds Python 3.8+ (PATH, Homebrew, `/usr/bin` unless it's the macOS CLT stub, Windows `py -3`) or uv (PATH, `~/.local/bin`, `~/.cargo/bin`, Homebrew) and execs `guard.py` | POSIX `sh` (Git Bash on Windows) |
| `.codex-plugin/plugin.json`, `codex/mcp.json`, `codex/hooks.json` | Codex plugin: Codex prefers `.codex-plugin/` over `.claude-plugin/`, and finds the marketplace in `.claude-plugin/marketplace.json`. The MCP entry runs `sh server/run-server serve` with `cwd: "./"` (Codex resolves `cwd` against the plugin root). Hooks call `run-guard.sh codex-*` through `$PLUGIN_ROOT` | — |
| `.antigravity-plugin/plugin.json`, `mcp_config.json`, `hooks.json` | Antigravity plugin. `.antigravity-plugin/` wins over a root `plugin.json`; without either, `agy plugin install` converts the Claude Code plugin, which drops the server (declared inline in `plugin.json`) and the prompt guard, and keeps Claude-format hooks that can't read Antigravity's events. Antigravity reads `mcp_config.json`, `hooks.json` and `skills/` only from the plugin root (it ignores `hooks/hooks.json` and `commands/`). The MCP entry runs `sh ${PLUGIN_ROOT}/server/run-server serve` with `cwd: ${PLUGIN_ROOT}` (the variable is expanded in `args`, `cwd` and `env`, not in `command`). Hooks run via `sh -c` in the plugin folder, so they call `sh ./hooks/run-guard.sh antigravity-*` | — |
| `opencode/agentblind.js` | OpenCode plugin for versions 1 and 2 (one default export with `id`, `server` for v1 and `setup` for v2): registers the MCP server and calls `run-guard.sh opencode-*` for prompts, tool calls, tool results and every list of messages sent to the model | Node or Bun built-ins only |
| `install.sh` | One-line installer (`curl ... \| sh -s -- cursor\|codex\|antigravity\|copilot\|opencode\|gemini\|devin\|kiro\|cline\|junie\|other`): finds uv or offers Astral's installer (`--yes` to skip the question), downloads the repo tarball (`AGENTBLIND_REF`, default `main`) unless run from a checkout, then runs `scripts/install.py` with uv | POSIX `sh`, curl or wget |
| `scripts/install.py` | Cursor: copies the runtime to `~/.agentblind/app` (one-step swap), warms uv's cache, merges `~/.cursor/mcp.json` and `~/.cursor/hooks.json` (keeps other entries, backs each file up once to `FILE.agentblind.bak`, refuses invalid JSON, replaces its own entries on a re-run). Codex: runs `codex plugin marketplace add` and `codex plugin add`. Antigravity: copies the runtime plus the Antigravity files straight to `~/.gemini/config/plugins/agentblind` (what `agy plugin install` does; the app, IDE and CLI load that folder), refusing a folder there that isn't AgentBlind's. Copilot: runs `copilot plugin marketplace add` and `copilot plugin install`. OpenCode: a one-line `~/.config/opencode/plugins/agentblind.js` that re-exports the app copy, plus the skill. Gemini CLI: writes an extension to `~/.agentblind/gemini-extension` and hands the terminal to `gemini extensions install`, so the user answers Gemini's own consent prompts. Devin: merges `~/.config/devin/mcp_config.json` and `config.json`. Kiro, Cline, Junie: the server entry in each app's MCP file. `other`: prints the entry. `--uninstall` removes only AgentBlind's entries | stdlib only |
| `tests/test_agentblind.py` | Unit tests for the server, lib and hooks | stdlib `unittest`; tests that need uv skip without it |
| `skills/agentblind/SKILL.md` | Teaches the agent the workflow | — |
| `commands/add.md` | `/agentblind:add NAME [purpose]` | — |
| `commands/list.md` | `/agentblind:list [filter]`: calls `list_secrets` and shows the result; `allowed-tools` pre-approves only `mcp__plugin_agentblind_agentblind__list_secrets` | — |

## Data (`~/.agentblind/index.json`, mode 600, never holds values)

- `secrets.NAME`: description, created, updated, `last_used` (the last time `write_env`,
  `inject_template`, `run_with_secrets`, `copy_secret` or `paste_secret` used it), `used_in`
  (file path to the variable names AgentBlind wrote it as), `scannable` (false for values
  under 8 characters, which have no raw-form fingerprint), `fps` (keyed BLAKE2b fingerprints: 6-char
  prefix and full value, for raw, base64, base64 with a trailing newline, URL-encoded,
  JSON-escaped, dotenv-escaped and shell-quoted forms; forms under 8 characters are skipped),
  `fp_version` (fingerprints from an older version are refreshed the next time the server
  reads the value)
- `salt`: per-install key for the fingerprints
- `files`: files AgentBlind wrote secrets into (protected from Read/cat)
- `env_vars`: variable names AgentBlind wrote (protected from echo/printenv)
- `exposures.NAME`: time of the last paste or copy (turns the screen guard on)

## MCP tools

`list_secrets` (optional `filter` on name or description; per secret: description,
created, updated, last used, and the files and variables that hold it; never touches the
keychain), `request_secret` (native hidden dialog: osascript, PowerShell
Get-Credential, or zenity/kdialog; otherwise it returns a CLI command for the user),
`write_env` (upserts lines, keeps CRLF and file mode, warns if not gitignored; `plain` sets
non-secret lines so the agent never edits the file), `inject_template`
(`{{agentblind:NAME}}`, optional JSON escaping; always to a separate output file:
`X.agentblind` goes to `X`, otherwise `output_path` is required), `run_with_secrets`
(env vars and/or a stdin secret, output redacted, stdin closed otherwise), `view_masked`
(redacts the whole file before truncating; in a `.env` file it hides every value it can't tell is harmless),
`copy_secret` (auto-clear), `paste_secret` (clipboard + Cmd/Ctrl+V, clipboard restored),
`delete_secret`.

### Tool hints

Every tool sends the four MCP hints (`ToolAnnotations`). Some agents use them to decide
whether to ask the user first, so each hint states the most a tool can do, never the usual
case. They are hints, not a guard: nothing in AgentBlind relies on them.

| Tool | Read-only | Destructive | Idempotent | Open world | Why |
| --- | :---: | :---: | :---: | :---: | --- |
| `list_secrets` | yes | no | yes | no | Reads the index and the files it names |
| `view_masked` | yes | no | yes | no | Reads one file. After an upgrade it may refresh fingerprints in `index.json` |
| `request_secret` | no | yes | no | no | `overwrite=true` replaces a stored value, and each call opens a dialog |
| `write_env` | no | yes | yes | no | Replaces the values of existing variables |
| `inject_template` | no | yes | yes | no | Replaces the output file |
| `run_with_secrets` | no | yes | no | yes | Runs any command |
| `copy_secret` | no | yes | no | no | Replaces what the user had on the clipboard and doesn't put it back |
| `paste_secret` | no | yes | no | yes | Types into whatever app or web page has focus, and can press Enter |
| `delete_secret` | no | yes | yes | no | The value can't be recovered |

Idempotent ignores the `last_used` date, which every use updates.

## Hooks

- **prompt:** catches keys pasted into the chat (provider patterns plus `NAME=value`
  assignments), stores them via the CLI, blocks the message with `suppressOriginalPrompt`,
  and tells the user the stored name. Opt out with `AGENTBLIND_PROMPT_GUARD=off`.
  In Claude Code it also stops a message that attaches an existing `.env` file with `@`, because an
  attachment passes no other hook.
- **`.env` files, in `pre` and `post`** (v0.10.0): `is_env_name()` decides by file name, looking
  through symlinks: `.env`, `.env.*`, `*.env`, `.envrc`, `.dev.vars`, but not names with `example`,
  `sample`, `template`, `tmpl`, `tpl`, `dist`, `schema` or `agentblind` in them. It works with an empty store.
  File readers and searches aimed at such a file are denied. For shell commands,
  `prints_env_file()` looks at what each simple command does with the file: readers (`cat`, `grep`,
  `awk`, `git show`, `< .env`, inline Python or Node that opens it, through `sudo`, `docker exec`,
  `ssh`, `xargs`, `find -exec`, loops and variables) are denied; loading (`source`, `--env-file`,
  `export $(cat .env | xargs)`), `grep -q`, `sed -i`, appending, `ls`, `rm` and copies that keep a
  protected name or go to `/dev/null` are not. A command that loads the file also gets the checks for printing the environment.
  A file writer aimed at an existing, non-empty `.env` is denied (it can't have read what it would
  replace). `post` hides values in lines that grep, rg, the agents' search tools or a git diff took from
  such a file (`mask_env_output()`). `AGENTBLIND_ENV_GUARD=off` leaves only the files AgentBlind wrote.
- **session** (SessionStart): appends an EXIT trap to the session's `CLAUDE_ENV_FILE`, which
  Claude Code runs before each Bash command in the same shell. While secrets are stored, the
  trap makes a failing command exit 0 and print `[exit code N]` on stderr, so its output goes
  through **post** (`AGENTBLIND_SAFE_EXIT=off` to disable). It checks `index.json` when the
  command ends, so a secret stored mid-session counts, and an index it can't read counts as
  holding secrets. The file's path is kept in `~/.agentblind/sessions/SESSION_ID` for **pre**.
- **pre:** denies reads of protected files (including a bare name after `cd`, and globs),
  clipboard reads, keychain reads, env dumps, and printing managed or secret-looking
  variables (`*_KEY|TOKEN|SECRET|PASSWORD`). While secrets are stored, it checks for every Bash
  command that the session trap is in place and that no other script in that folder sets a
  trap. If so, it leaves the command alone. If not (a session older than the install, or no
  environment file), it rewrites the command (`updatedInput`) to start with the trap, which
  is as safe but makes Claude Code ask. It never answers `allow`.
  It also rewrites a Monitor command to pipe its output through **stream**.
- **failed** (PostToolUseFailure, Bash): can't change the output. With the session trap in
  place, an ordinary failing command never gets here, so if one does, the trap isn't working:
  it drops the session's record, and **pre** rewrites commands from then on.
- **stream:** not a hook but a line filter (`run-guard.sh stream`). Claude Code delivers
  Monitor events as notifications, and `PostToolUse` sees only "started", so the output has
  to be redacted at the source. It flushes each line, holds text back only while it may be
  the first part of a stored value with line breaks, and hides a line it can't check.
  Seen live with Claude Code 2.1.358. Commands that Claude Code moves to the background
  need no such filter: Claude reads their output file with Read or Bash, which `post` covers.
- **post:** fingerprint-redacts every string in any tool result via `updatedToolOutput`.
  A string over 2 MB is replaced with a notice; if redaction crashes, every string of 8+
  characters is replaced, keeping the output's shape. When the result has images and the
  screen guard is active, it hands them to `screen_guard.py`.
- **Codex** (`codex-*`): the same checks. `codex-pre` doesn't add the exit trap (Codex runs
  PostToolUse for failed commands too). `codex-post` can't rewrite a result, so when output
  holds a stored secret it answers `decision: "block"`, which makes Codex replace the result
  with the reason, and the reason is the redacted output. Prompt blocks use only
  `decision`/`reason` (no `hookSpecificOutput`).
- **Cursor** (`cursor-*`): `cursor-shell` (beforeShellExecution) runs the Bash checks and
  answers `permission` allow/deny with `user_message`/`agent_message`; `cursor-read`
  (beforeReadFile) denies protected paths and any file whose `content` holds a stored
  secret's fingerprint; `cursor-post` (postToolUse) parses `tool_output`, and on a hit
  returns `updated_mcp_tool_output` (applied by Cursor to MCP tools only) plus
  `additional_context` telling the model not to repeat the value; `cursor-prompt`
  (beforeSubmitPrompt) answers `continue`. Permission hooks always answer, because
  `failClosed` treats an empty answer as a failure; `run-guard.sh` answers "allow" when it
  finds no interpreter, as it lets Claude Code's hooks through.
- **Antigravity** (`antigravity-*`, root `hooks.json`): the hook contract is strict
  camelCase protojson, so every answer carries only documented keys. `antigravity-pre`
  (PreToolUse on `run_command`, `shell_exec`, `read_file`, `view_file`, `view_code_item`,
  `read_notebook`, `grep_search`) maps `toolCall.args.CommandLine` onto the Bash checks and
  any `Path`/`AbsolutePath`/`SearchPath`-style argument onto the Read check, and answers
  `{"decision": "deny", "reason"}` or `{}` (not `"allow"`, which could skip Antigravity's
  own approval rules). `antigravity-post` (PostToolUse, all tools) redacts `result`, the
  text the model will see, and answers `overwriteResult` with a note plus the redacted
  text; PostToolUse also runs for failed commands, so no exit trap. `antigravity-prompt`
  runs on `PreInvocation`, because Antigravity has no prompt-submit event: it checks
  `lastUserInput` before every model call, and on a key stores it and answers
  `injectSteps: [{errorMessage: {userMessage}}]` with `terminationBehavior: "terminate"`
  (the user sees the error; the model call doesn't happen). The message is already in the
  trajectory, so the conversation id is written to `~/.agentblind/antigravity-locked.json`
  (ids and names only, kept 30 days) and every later call in that conversation (or a
  subagent whose `rootConversationId` is locked) is stopped the same way. User and plugin
  hooks fail open in Antigravity (crash, timeout, bad JSON), so the fail-closed answers
  only help when guard.py itself catches the error. Without any interpreter,
  `run-guard.sh` answers `{}`, still stops an obvious key, and warns once per turn
  (protojson omits `invocationNum` when it is 0).
- **GitHub Copilot** (plain `pre`/`post`/`prompt`): Copilot runs the Claude Code plugin's
  `hooks/hooks.json` and maps its tool names to Claude's, but sends the result as
  `tool_result: {result_type, text_result_for_llm}` and ignores `updatedToolOutput`. guard.py
  recognises it by that field, or by `COPILOT_PLUGIN_ROOT` equal to `CLAUDE_PLUGIN_ROOT` (a
  Claude Code started from a Copilot hook inherits only the first), and answers
  `modifiedResult`. File tools pass `path`. No exit trap: PostToolUse runs for failed shell
  commands too.
- **Gemini CLI** (`gemini-*`: BeforeTool, AfterTool, BeforeAgent): denies with
  `decision: "deny"` and a reason. AfterTool can't rewrite a result, but a deny replaces it
  with the reason, so the reason is the redacted output. A denied BeforeAgent drops the message.
- **Devin** (`devin-*`: PreToolUse, PostToolUse, UserPromptSubmit in `config.json`): a block is
  exit code 2 with the reason on stderr, plus the JSON decision on stdout. Redaction uses
  `updatedToolOutput` in the shape of `tool_response`. All three set `fail_closed`.
- **OpenCode** (`opencode-*`): a small protocol of our own with the plugin. `opencode-pre` takes
  `{tool, args, cwd}` and answers `{deny}` or `{}`; `opencode-post` and `opencode-prompt` take
  `{texts}` and answer `{texts}` with secrets hidden, `{}` when nothing changed, or `{block}`
  when the check failed. The plugin sends each distinct string once and remembers the answer
  until `index.json` changes. A failed check throws, which stops the tool call or the request;
  a failed prompt check replaces the message with a notice, because OpenCode shows a thrown
  prompt error only as "Unexpected server error".
- **AgentBlind's own tools** (`view_masked`, `run_with_secrets`) load every stored value and
  replace each form of it down to 4 characters, so short values are hidden there too.
- **screen guard:** RapidOCR reads each image. Wide or low-confidence lines are re-read in
  overlapping chunks, because the recogniser drops very wide lines. A line is covered when
  it fuzzily matches a watched secret (confusable-normalised: O/0, I/l/1, S/5...; partial
  match of ≥10 characters). In strict mode, lines that can't be read and random-looking
  tokens of 20+ characters are covered too. Active for 60 minutes after a paste or copy
  (`AGENTBLIND_SCREEN_GUARD=recent|always|off`).

## Decisions and why

- **Names, not values:** the agent never needs the value to configure something, only to
  say where it goes.
- **Keyed fingerprints in the index:** lets stdlib-only hooks redact without keychain
  access, and keeps hooks fast.
- **`mcp<2` pin:** mcp 2.x renamed FastMCP and broke the v1 API.
- **Linux clipboard via detached xclip/xsel/wl-copy:** pyperclip's xclip child inherited
  the MCP stdio pipe and hung the client.
- **RapidOCR:** pip-only and offline on all three OSes. macOS Vision would be lighter and
  better (see roadmap).
- **Whole-line covering:** simpler and safer than per-word boxes, and the label tells the
  agent why.
- **Exit trap on Bash commands (v0.3.0):** a command that exits non-zero fires
  `PostToolUseFailure`, which can't rewrite output, so its output would reach the model
  unredacted. Making every command exit 0 sends all output through `PostToolUse`. Plugin
  hooks may change Bash input without auto mode's "changed after review" denial. Cost: Claude
  sees `[exit code N]` instead of a failed call, and a failed command's `cd` now carries over.
- **Exit trap in the session environment, not in the command (v0.9.4):** Claude Code checks
  permission rules against the input a hook returns, and it can't check a command that holds
  `trap`. So with one secret stored, every Bash command asked for permission (or was refused
  with `-p`), even `ls` and commands the user had allowed. As of Claude Code 2.1.358 a plugin
  hook still can't rewrite failed output (only `PostToolUse` hooks from managed settings run
  after failed calls). `CLAUDE_ENV_FILE` is the documented way for a SessionStart hook to run
  shell code before each command, and it leaves the command as Claude wrote it.
  Not chosen: answering `permissionDecision: "allow"` for the rewritten command (it would
  approve commands the user never allowed), guessing which commands could print a secret (any
  script can), or leaving failed output unredacted. Cost: Claude Code passes `CLAUDE_ENV_FILE`
  variables to its PowerShell tool only when every line in it is a plain assignment, so with
  AgentBlind PowerShell commands don't get variables other hooks put there.
- **Hook launcher (v0.3.1):** v0.3.0 ran the hooks as `uv run` in exec form with
  `onFailure: "block"`. A Claude Code that couldn't find `uv` (common when started from
  the macOS Dock) then blocked every prompt and locked the user out. `guard.py` is
  stdlib-only, so `run-guard.sh` now runs it with any Python 3.8+ and falls back to uv,
  looking beyond `PATH`. If guard.py runs and fails, its exit code passes through and the
  action is blocked. If there is no interpreter at all, the prompt hook warns on every
  message (`systemMessage`) and blocks only messages that match an obvious key pattern
  (plain `grep`); pre and post let the call through. `lib.find_uv()` does the same uv
  search for the prompt guard's storing and the screen guard.
- **Server launcher (v0.3.2):** v0.3.1 still started the MCP server with a bare `uv`, so on
  the same Macs the server failed to connect. `plugin.json` now runs `server/run-server`,
  which uses the same uv search. A plugin MCP entry can't vary by OS, so the command is an
  extensionless path: POSIX runs the script by its shebang (git keeps the exec bit), and
  on Windows the path is expected to resolve to `run-server.cmd` the way Node's
  cross-spawn resolves `PATHEXT`. That Windows path is untested.
- **Claude Desktop extension (v0.4.0):** Desktop chat users shouldn't need a Terminal,
  uv or Python. MCPB's `uv` server type (manifest 0.4) has Claude Desktop run the server
  with its own uv, which fetches Python and the dependencies from `pyproject.toml`, so the
  bundle is ~90 KB and has no compiled code. The alternatives were worse: the `python` type
  needs the user's Python plus bundled wheels per OS (keyring pulls platform-specific
  packages), and a frozen binary would need a build per OS and signing. `mcp_config` runs
  `uv run --directory ${__dirname} python server/agentblind.py serve`: `python FILE` runs
  in the project environment Desktop synced, where `uv run FILE` would read the script's
  inline metadata and build a second environment. `pyproject.toml` is generated from that
  inline metadata so the dependencies have one source, and `uv.lock` is pinned at build
  time. `hooks/` is left out: chat has no hooks, so only the server's own guarantees apply
  (no tool returns a value; `run_with_secrets` and `view_masked` redact). The bundle shares
  the keychain service and `~/.agentblind` with the plugin. A release workflow attaches it
  to every published GitHub release as `agentblind.mcpb` (a stable "latest" URL) and fails
  if the tag doesn't match the version.
- **Codex and Cursor (v0.5.0).** Checked against Codex CLI 0.174 with a local fake model
  server (so real Codex ran the hooks and the MCP server, and the requests it sent the model
  could be searched for the value):
  - Codex already installed the Claude Code plugin from this marketplace (it reads
    `.claude-plugin/marketplace.json` and `plugin.json`), but the MCP server failed with "No
    such file or directory": Codex doesn't expand `${CLAUDE_PLUGIN_ROOT}` in an MCP command,
    and it ran no hooks. A `.codex-plugin/plugin.json` takes precedence and fixes both.
  - In that manifest, a relative MCP `command` resolves against the session folder, and
    `${PLUGIN_ROOT}` isn't expanded, but `cwd: "./"` resolves to the plugin root. So the
    server is `sh server/run-server serve` with `cwd: "./"`. The cost: the server's working
    folder is the plugin, not the project, hence the relative-path check below. The portable
    root `plugin.json` + `mcp.json` format gave the server `PLUGIN_ROOT` but loaded no hooks
    in the CLI, and Claude Code's `hooks/hooks.json` must not load in Codex (its post output
    is Claude-only), so the manifest names `codex/hooks.json`, which replaces discovery.
  - Hooks get `PLUGIN_ROOT`. Codex skips plugin hooks until the user trusts them in
    `/hooks`, and a hook that crashes or times out lets the action through (no fail-closed
    option). Bash `tool_response` is a plain string. A blocked PostToolUse result is replaced
    by the reason.
  - Cursor: a one-click "Add to Cursor" link can add an MCP server but not hooks, and the
    server needs its files on disk, so a link would need a published package (PyPI) and
    would give the server only. Cursor plugins can carry hooks, but installing one from
    GitHub needs a team marketplace or a copy into `~/.cursor/plugins/local`, and couldn't
    be tested here. User-level `~/.cursor/mcp.json` and `~/.cursor/hooks.json` are the
    documented, stable route, so the installer writes those. Cursor runs hooks through
    PowerShell on Windows, so the installer adds no hooks there.
  - uv: the installer offers Astral's official installer when uv is missing rather than
    installing it silently, and needs `--yes` when it can't ask.
- **Antigravity (v0.7.0).** Checked against the Antigravity CLI (`agy`) 1.5.30, whose
  binary embeds its hooks reference; the docs site agrees except that the embedded copy
  still says PostToolUse gets no `result`, while the 1.5.30 hook arguments include it.
  - A native plugin instead of letting `agy plugin install` convert the Claude Code
    plugin: the conversion dropped the MCP server and the prompt guard, and its hooks ran
    Claude-mode guards on Antigravity events, which would have checked nothing.
  - No prompt-submit hook exists (events: SessionStart, PreToolUse, PostToolUse,
    PreInvocation, PostInvocation, Stop). PreInvocation with `terminate` keeps the key
    from the model, but can't remove the message, hence the per-conversation lock. The
    alternative, letting the conversation continue, would send the key on the next call.
  - The installer copies to the global plugin folder instead of running `agy`, so app and
    IDE users without the CLI can install too. `agy plugin list` shows a plugin copied
    there as enabled, the same as one `agy plugin install` put there.
  - Windows: Antigravity runs hooks with `cmd /c` and the server entry uses `sh`, so
    Windows isn't supported yet (same as Codex).
- **Distribution (v0.8.0).** Checked 2026-12-19 against each store's docs.
  - PyPI holds the server and CLI only. The hooks need the plugin folder layout and an
    agent's hook config, which a pip package can't set up, so `docs/pypi.md` sends agent
    users to the plugin installs. Installed from PyPI, `agentblind.py` sits in
    site-packages with no `lib/` beside it (`FROM_PYPI`): the "run this in your terminal"
    hint becomes `agentblind set NAME` (or `uvx agentblind set NAME`), and `screen-test`
    explains that the screen guard comes with the plugin.
  - No `pyproject.toml` in the repo: `run-guard.sh` falls back to `uv run --script
    hooks/guard.py`, and guard.py has no inline metadata, so uv treats a folder with a
    `pyproject.toml` as a project and installs its dependencies before every hook (a test
    caught this). The build script writes `pyproject.toml` into a staging folder instead.
    A test keeps it out of the repo.
  - Publishing is one GitHub release: `release.yml` attaches the `.mcpb`, publishes to PyPI
    with trusted publishing (OIDC, GitHub environment `pypi`, no token) and then publishes
    `server.json` to the MCP Registry with `mcp-publisher login github-oidc` (no secret;
    the `io.github.shahabzebare/` namespace comes from the repo owner). `mcp-publisher` is
    pinned by version and SHA-256. The registry checks PyPI ownership through the
    `mcp-name:` comment in the package README.
  - Anthropic's directory no longer accepts desktop extensions (`.mcpb`): a local MCP
    server is listed by submitting the plugin bundle from the developer portal
    (claude.ai/directory/manage), which serves Claude Code, Cowork and chat. The `.mcpb`
    stays as a GitHub release download and in the MCP Registry entry.
  - `claude plugin validate --profile directory` asked for a listing icon:
    `.claude-plugin/icon.png` (the 512 px logo). The `icon`, `network` and URL fields were
    left out of `plugin.json` because Claude Code before 2.1.76 rejects unknown keys; the
    README's "Privacy and network access" section discloses the hosts instead.
  - Rechecked 2026-12-26: Glama lists AgentBlind from the repo (README carries its badge,
    which awesome-mcp-servers requires). Anthropic's directory accepts local MCP servers,
    command hooks and scripts only from Verified organizations, so AgentBlind waits on
    verification; its secret scan also flagged the fake keys in `tests/`, now built from
    pieces. Smithery stopped working on Oct 31 and mcp.so now charges, so both are
    skipped. Details in `docs/PUBLISHING.md`.
- **Icons (v0.9.2).** Every format that takes an icon points at `docs/assets/logo-512.png`, so
  there is one picture to change: `desktop/manifest.json` (packed as `icon.png`),
  `.codex-plugin/plugin.json` (`interface.logo` and `composerIcon`), the Antigravity manifest
  and `server.json` (an https URL on `main`). `.claude-plugin/icon.png` is a copy, because
  Anthropic's directory looks for that name. Copilot and Gemini CLI manifests, OpenCode and
  the MCP settings files have no icon field. 0.9.1 was skipped: Glama has a build with that
  number that was never released here.
- **More agents (v0.9.0).** Checked 2026-12 against each app's docs and, where a CLI could run
  against a local fake model server, against the real CLI.
  - Which ones: GitHub Copilot was the most used agent AgentBlind didn't cover, then OpenCode
    (JetBrains developer survey, August 2026). Gemini CLI and Windsurf (renamed Devin Desktop in
    June 2026) have hooks that can block and hide. Kiro, Cline and Junie get the server only.
  - Copilot: no second plugin. It already installed the Claude Code one, and only output
    redaction was broken: `updatedToolOutput` is ignored, so a secret in a command's output
    reached the model. Fixing guard.py covers Copilot CLI, the app and VS Code together.
  - OpenCode: a JS plugin is the only way to hook it. It also filters every message list just
    before it is sent, which covers tool errors and anything no tool hook sees. The guards stay in
    guard.py, so there is one set of rules. A pasted key is replaced rather than blocked because
    neither version has a clean way to reject a message.
  - Gemini CLI skips an extension copied into its folder by hand (no install record), so the
    installer uses `gemini extensions install` and never passes `--consent`: that answer is the
    user's.
  - Devin: hooks written from the docs. `updatedToolOutput`'s exact shape isn't documented.
  - No guards are claimed where they don't run: the installer and README say "server only".
- **Relative paths (v0.5.0):** Claude Code sets `CLAUDE_PROJECT_DIR`; Codex starts plugin
  servers in the plugin folder, and other clients may use the home folder or `/`. When the
  server's working folder is one of those, it refuses relative paths and a
  `run_with_secrets` without `cwd`, and asks for a full path, so a `.env` never lands
  inside the plugin. The server's instructions ask for full paths.
- **No in-place injection (v0.3.0):** Claude Code shows the model files it wrote or read
  when they change on disk, and re-reads up to five recent ones after compaction. Neither
  passes through PostToolUse, so a template Claude wrote must never become the file that
  holds the values.
- **Where a secret is used (v0.6.0):** `list_secrets` reads the first 256 KB of each file
  in `files` and runs the fingerprint redaction over it, so the list shows which secrets a
  file holds now, not just what was written once (a hand-edited or deleted file is
  reflected). The variable or key name comes from the redacted text (`KEY=[REDACTED...]`,
  `"key": "[REDACTED...]"`). It reads no value from the store, so listing never triggers a
  keychain prompt. Values under 8 characters have no raw fingerprint, so for those it falls
  back to `used_in`, recorded when `write_env` or `inject_template` wrote them. The CLI's
  `list --json` prints the same data for scripts.
- **Short values only in AgentBlind's own tools:** fingerprinting values under 8 characters
  would make them cheap to brute-force from `index.json` and would cause false matches in
  ordinary output. The server holds the real values, so it can match them exactly.

- **`.env` files AgentBlind didn't write (v0.10.0).** Until 0.9.4 the read guard knew only the files
  AgentBlind wrote, and did nothing with an empty store, so `cat .env` in a project that already had
  one printed every key, in every agent. A user reported it and suggested blocking by name.
  - By name, not by content: hooks must stay fast, and never need to open the file.
  - What the command does, not that it mentions the file: the older check denies any command with a
    reader's name and the file in it, which would now hit everyone's `source .env`,
    `cp .env.example .env` and `grep .env .gitignore`. The new check applies to `.env` files AgentBlind
    wrote as well, so those can now be loaded too; other files it wrote keep the older check.
  - `view_masked` had to change first. It hid values whose variable name looked secret, so
    `MAILCHIMP=...`, a commented-out key and the later lines of a private key were shown. In a `.env`
    file it now hides everything except values known to be harmless.
  - `write_env` replaced only the first line of a quoted value with line breaks. It now replaces all of it.
  - Folder searches run and are masked, rather than denied: agents search all the time, and denying
    would only teach users to turn the guard off.
  - Not chosen: importing every value into the keychain (AgentBlind would hold secrets nobody asked it
    to store), an allow list of file names (`view_masked` shows the harmless values), turning on the
    exit trap with an empty store (it changes how failing commands look, for everyone).

## Tested (Linux sandbox, Xvfb)

v0.10.0: 151 tests. The new ones run about 200 shell commands through the check, and each agent's
file, search and output events with a `.env` AgentBlind never saw. By hand, real CLIs ran against a fake
model server with an empty store and a `.env` with two dummy keys, and their requests were searched for them:

- Claude Code 2.1.358: `cat`, Read, Grep, a folder `grep`, `git diff --cached`, Edit, Write and an `@.env`
  mention sent no value, with an empty store and with another secret stored. The one exception is a
  known limit: with an empty store, a folder `grep` in a command that then failed sent the matching line
  (with a secret stored, it was masked). Without AgentBlind, and
  with v0.9.4, the same steps sent both keys. With only `npm test` allowed, the steps that ran, asked
  or were refused were the same as without AgentBlind, apart from the `.env` ones it blocks.
- GitHub Copilot CLI 1.0.129 and OpenCode 1.19.6: shell, file view, search, edit and overwrite sent no value.
- Codex, Cursor, Antigravity, Gemini CLI and Devin: only with events of their shape, in the tests.

v0.9.4: 133 tests, adding the session trap (bash and zsh). By hand, Claude Code 2.1.358 ran against
a fake model server with a dummy secret stored, and its requests were searched for the value:

- `ls`, an allowed `npm test`, `touch`, `rm`, `curl`, `exit 4` and `trap` got the same answer
  (run, ask or refuse) as without AgentBlind, with bash and with zsh. v0.9.3 refused even `ls`.
- Output of failing commands was redacted: plain, `set -e`, syntax errors, a broken `PATH`, in a
  subagent, after `--continue`, `--fork-session` and `/clear`, with the
  sandbox setting on, and for a secret stored in the middle of a session.
- With a second hook that removed the trap, the next failure brought the rewriting back.
- Monitor still reported a failed command's exit code.
- GitHub Copilot CLI 1.0.129, which loads the same hooks, behaved as before.

v0.9.3: 121 tests. The 12 new ones start the MCP server and call all 9 tools over stdio
as an agent does, search every reply and the server's stderr for the stored values, compare the
tool hints with the table above, and check the behaviour behind them (read-only tools change no
file, idempotent ones can be repeated). The dialog, clipboard and keystroke programs are
stand-ins on `PATH`, so this covers AgentBlind's side of them, not the real desktop.

v0.9.2: 109 tests, adding the icons (512 px PNG, present in the bundle and at each manifest's
path). Codex CLI 0.180.0 loaded the plugin and reported the logo; `mcpb validate` and
`mcp-publisher validate` accept the new fields. The icon was not looked at in the apps.

v0.9.0: 100 tests, adding the Copilot, Gemini, Devin and OpenCode modes, the OpenCode plugin
driven by Node with stand-ins for both versions, `run-guard.sh` without an interpreter, and
install and uninstall for each new app. By hand, the real CLIs ran against a fake model server
whose requests were searched for a stored dummy secret:

- GitHub Copilot CLI 1.0.129, plugin installed by `install.sh`: `cat`, a failing `cat`, file view,
  grep and base64 output redacted; `cat .env`, viewing `.env` and `echo $VAR` denied; a pasted key
  sent no request; a crashed guard hid the output. The plugin before this change leaked output.
- OpenCode 1.19.6 and 2.6.7: shell, failing shell, read, grep and tool error text redacted; a pasted
  key and a pasted stored secret replaced before sending; `.env` denied; v2's nested Code Mode
  calls covered; a crashed guard stopped the request. Version 1 stalled at startup twice in about
  25 runs, before any request, while installing its own plugin dependencies behind the sandbox's
  proxy; it did not recur in 9 later runs with the plugin.
- Gemini CLI 0.74.1, installed through its own consent prompts: shell, read and grep redacted,
  `cat .env` denied, a pasted key sent no request, a guard error hid the result.

v0.8.0: 78 tests, adding the PyPI and registry checks (versions agree across every
manifest, generated `pyproject.toml`, `server.json` with the `.mcpb` hash, no root
`pyproject.toml`). The wheel was built, passed `twine check --strict`, installed in a fresh
venv, ran `agentblind list` and listed all 9 tools over stdio; `server.json`, with and
without the `.mcpb` entry, passed `mcp-publisher validate` (1.8.41);
`claude plugin validate --profile directory --strict .` passes. Not yet run: the release
workflow itself (needs the PyPI trusted publisher and a release).

v0.7.0: 71 tests, adding the Antigravity modes (deny on shell and file tools, `{}` when
allowed, `overwriteResult` redaction for shell, file and MCP results, failures answering
in Antigravity's format, the prompt guard stopping the call, storing the key and locking
only that conversation, the lock file holding no value), `run-guard.sh` answers without an
interpreter, the plugin files, and the installer (installs to the plugin folder, the
installed hook command runs from there, uninstalls, leaves another plugin alone). By hand
with the Antigravity CLI 1.5.30 in a temporary home: `agy plugin validate` passes (two
warnings: `commands/` and `hooks/hooks.json` aren't loaded, both meant for Claude Code),
the plugin installs from a local folder and from the GitHub branch, `agy plugin list`
shows 1 skill, 1 MCP server and 1 hook for both that and the `install.sh antigravity`
copy, and the agent's log shows the plugin's `hooks.json` loading. The server started
from the installed plugin folder listed all 9 tools and refused a relative `.env`. Not
run with a model: `agy` needs a Google sign-in, so the hooks have not yet fired inside a
real Antigravity session.

v0.6.0: 63 tests, adding `list_secrets` (no value in text or JSON output, files and
variables found by fingerprint, short values from the record, missing files, filter,
`last_used` and `rename` keeping metadata, `list --json`, the slash command's
`allowed-tools`). `/agentblind:list` passes `claude plugin validate .`; not yet run in a
live Claude Code session.

v0.5.0: 55 tests, adding the Codex and Cursor modes (deny, redaction and prompt formats,
fail-closed answers, `run-guard.sh` answers without an interpreter), the Codex plugin files,
the relative-path check, and the installer (Cursor files merged, idempotent, uninstalled,
broken JSON left alone; Codex commands run; the installed guard answers a Cursor event).
By hand with Codex CLI 0.174 and a fake model server: the plugin installs from a local
marketplace, the MCP server starts from the plugin cache and lists all 9 tools, a pasted key
is blocked before any request reaches the model and is stored, `printenv TEST_KEY` and
`cat .env` (written by `write_env`) are denied, a failing command's output is redacted,
and the stored value never appeared in any request Codex sent. The MCP server started from
the plugin folder refused `.env` and accepted the full path. `install.sh cursor` ran against
a temporary home, and the installed hooks answered Cursor-shaped events. Not run in a live
Cursor, or in Codex with a real model and the `/hooks` trust screen.

v0.4.0: 39 tests, adding the Desktop extension: manifest version equals the plugin's, its
tools equal the server's `@mcp.tool` functions, it runs the server through uv, the bundle
skips `hooks/`, and the generated `pyproject.toml` matches the inline metadata. By hand and
in CI: `mcpb validate` and `mcpb pack` (CLI 2.1.2) pass, and the server started from the
unpacked bundle with the manifest's own command answered `initialize` and listed all 9
tools. Not yet installed in a real Claude Desktop.

v0.3.2: 34 tests, adding the server launcher: `plugin.json` points at it, it starts the
server with uv only in a fake `~/.local/bin`, and without uv it exits 127 with a clear
stderr message and nothing on stdout. Also checked by hand: an MCP client connected through
the launcher with uv off `PATH` and listed all 9 tools.

v0.3.1: 31 tests, adding the launcher: runs guard.py with Python, finds uv outside
`PATH`, passes a broken guard's exit code through, warns without an interpreter and still
blocks obvious keys. Suite passes on Python 3.8, 3.9, 3.10 and 3.13 (the stdlib-only
check needs 3.10+). Not tested on macOS or Windows (Git Bash) by hand yet.

v0.3.0: `tests/test_agentblind.py` (24 tests: escaped and short values, no in-place
injection, fail-closed prompt/pre/post, the Bash exit trap under bash and dash).
`claude plugin validate` passes. A further test checks that `hooks/guard.py` and `lib/`
import only the standard library.

CI (`.github/workflows/tests.yml`): every push and pull request runs the tests on Ubuntu
and macOS with Python 3.10 and 3.13 (bash, zsh and sh for the exit trap), with
`AGENTBLIND_STORE=file` so no runner keychain is touched, and runs `claude plugin validate`.
No test needs a display, so there is no Xvfb: the dialog, clipboard and paste tools run against
stand-in programs, and the real ones and the screen guard are still tested by hand (see v0.2.0
below).

Not yet run in a live Claude Code session: `onFailure`, and what the changed-file note shows.

v0.2.0:

All 9 tools, with a check after each that no value leaked. Native dialog (zenity, typed by
xdotool). Clipboard copy and auto-clear. Paste into a real GTK app with the clipboard
restored. 22 pre-hook cases, 5 post-hook cases including 117 KB output, 6 prompt-guard
cases including false-positive checks. Screen guard on rendered screenshots (sans and mono,
13–30 px, dark mode, JPEG, Retina-downscaled, truncated field) and on a real app screen
grab. Fail-closed path. `claude plugin validate` passes.

## Not yet tested

A live Devin Desktop or Devin CLI session: every guard there follows the docs only. AgentBlind
inside VS Code and the Copilot app (only Copilot CLI ran). Kiro, Cline and Junie reading the entry
the installer writes. The new installers on macOS (CI runs the unit tests there).

A live Cursor (Grok Build) session: the hooks' answers, whether `permission: "allow"` skips
Cursor's own command approval, whether `updated_mcp_tool_output` takes the shape AgentBlind
sends, and the MCP server's working folder. Codex's `/hooks` trust screen and the Codex
app. `install.sh` downloading from GitHub on macOS. Codex and Cursor on Windows.

A live Antigravity session (app, IDE and CLI): the hooks firing with a real model, how
the `errorMessage` looks when the prompt guard stops a call, that `{}` from PreToolUse
leaves Antigravity's approval prompts as they were, what `result` holds for `read_file`
and for a command that went to the background (`command_status`), and whether a plugin's
hooks need a trust step.

Installing `agentblind.mcpb` in Claude Desktop on macOS and Windows: the first start (Desktop's
uv fetching Python and dependencies), the dialog, keychain prompt and `paste_secret` from
Desktop, and that a secret stored in Desktop is usable from Claude Code and back.

macOS and Windows dialogs, keychain prompts and paste keystrokes. A live Claude Code
session, including whether `updatedToolOutput` replaces computer-use screenshot images.
Windows PowerShell credential-prompt edge cases. The session trap on macOS and in Git Bash on
Windows, and in auto mode with the real classifier.

## Known limits

A deliberately adversarial agent can bypass the pattern guards. Failed PowerShell commands
and error results from other MCP servers still skip redaction (`PostToolUseFailure` can't
rewrite output). So does a failing Bash command that kills its own shell, or replaces it with
`exec` or its own EXIT trap. Monitor's WebSocket watches aren't redacted. Values under 8 characters are not redacted by the hooks.
The `.env` check is a list of the usual ways to print a file: a script, a file name built at run time or a
copy made by another program gets past it, and a value from a `.env` file that was never stored isn't
recognised when a program prints it. With an empty store there is no exit trap, so a folder search that
exits non-zero in Claude Code shows its `.env` lines unmasked. If the agent
wrote or read a file earlier in a session and a secret is later put into that same file,
Claude Code may show the model the change. Per Claude Code's docs,
blocked prompts may remain in local transcript/history files, and telemetry records
original tool output. In Claude Desktop chat there are no hooks at all: a pasted key
reaches the model, and other extensions' output is not redacted. In Cursor, shell output
isn't redacted (Cursor can replace only MCP output). In Codex, the guards fail open and run
only after the user trusts them. In Antigravity, the guards fail open, a pasted key stays
in the conversation (which is then locked), and content Antigravity attaches to the chat
without a tool call (an open editor tab, an @-mentioned file) isn't checked. In Copilot, a hook that
times out lets the action through and the error text of a tool that fails outright isn't checked. In
Gemini CLI, the guards fail open and files added with `@` aren't checked. In Kiro, Cline, Junie and
other MCP apps there are no guards at all. If `index.json` can't be parsed it counts as empty, so in
every agent the guards have nothing to match until it is repaired. OCR can miss text it can't detect. Clipboard-history apps may record
copies. The file fallback store is plaintext.

## Roadmap

1. Live test on macOS (CLI, Desktop Code tab, and the `.mcpb` in Desktop chat); fix whatever breaks.
2. macOS Vision OCR engine (no 500 MB download, faster), keeping RapidOCR as the fallback.
3. Before `paste_secret`, detect whether the focused field is a secure field (macOS AX,
   Windows UIA) and tell the agent.
4. Grow `tests/` (started in v0.3.0) to cover dialogs, clipboard and the screen guard,
   with Xvfb on Linux. GitHub Actions on Linux and macOS is in place.
5. Publish. Done in the repo (v0.8.0): PyPI package, MCP Registry entry and the release
   workflow that publishes both, plugin directory icon, `glama.json`. Live since
   2026-12-25 on PyPI and the MCP Registry; Glama lists it (claimed). Waiting:
   Anthropic directory (needs a Verified organization), awesome lists (see
   `docs/PUBLISHING.md`). Later:
   a one-click "Add to Cursor" link for the server (now possible with PyPI), Cursor
   marketplace plugin (`.cursor-plugin/`) and the Codex plugin directory.
6. Windows live test and polish.
7. Live test in Cursor, Codex, Antigravity, Devin and VS Code with a real model; Windows
   support beyond Claude Code. Antigravity: list the plugin in the Antigravity marketplace (partner intake form).
