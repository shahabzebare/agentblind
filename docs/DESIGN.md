# AgentBlind: design notes

Status as of 2026-12-08, v0.2.0. Author: Shahab Zebari.

## Problem

Coding agents (Claude Code, Codex, Cursor) and computer-use agents stall at "paste your API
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
4. Fail closed where it's cheap: if the screen check can't run, the screenshot is replaced
   with a notice.

## Layout

| Path | Role | Deps |
| --- | --- | --- |
| `server/agentblind.py` | MCP server (`serve`) + CLI (`set`, `list`, `copy`, `rename`, `delete`, `doctor`, `screen-test`) | uv script: `mcp>=1.2,<2`, `keyring`, `pyperclip` |
| `lib/agentblind_common.py` | Index, fingerprints, fingerprint redaction, masking, path helpers | stdlib only |
| `hooks/guard.py` | `pre` / `post` / `prompt` hooks | stdlib only (fast: ~60 ms) |
| `hooks/screen_guard.py` | OCR screenshot redaction | uv script: `rapidocr-onnxruntime`, `pillow`, `rapidfuzz`, `keyring` (~500 MB once) |
| `hooks/hooks.json` | UserPromptSubmit, PreToolUse (Bash, PowerShell, Read, NotebookRead, Grep), PostToolUse (all tools) | exec form via `uv run --script` |
| `skills/agentblind/SKILL.md` | Teaches the agent the workflow | — |
| `commands/add.md` | `/agentblind:add NAME [purpose]` | — |

## Data (`~/.agentblind/index.json`, mode 600, never holds values)

- `secrets.NAME`: description, created, updated, `fps` (keyed BLAKE2b fingerprints: 6-char
  prefix and full value, for raw, base64, base64 with a trailing newline, and URL-encoded forms)
- `salt`: per-install key for the fingerprints
- `files`: files AgentBlind wrote secrets into (protected from Read/cat)
- `env_vars`: variable names AgentBlind wrote (protected from echo/printenv)
- `exposures.NAME`: time of the last paste or copy (turns the screen guard on)

## MCP tools

`list_secrets`, `request_secret` (native hidden dialog: osascript, PowerShell
Get-Credential, or zenity/kdialog; otherwise it returns a CLI command for the user),
`write_env` (upserts lines, keeps CRLF and file mode, warns if not gitignored),
`inject_template` (`{{agentblind:NAME}}`, optional JSON escaping), `run_with_secrets`
(env vars and/or a stdin secret, output redacted, stdin closed otherwise), `view_masked`,
`copy_secret` (auto-clear), `paste_secret` (clipboard + Cmd/Ctrl+V, clipboard restored),
`delete_secret`.

## Hooks

- **prompt:** catches keys pasted into the chat (provider patterns plus `NAME=value`
  assignments), stores them via the CLI, blocks the message with `suppressOriginalPrompt`,
  and tells the user the stored name. Opt out with `AGENTBLIND_PROMPT_GUARD=off`.
- **pre:** denies reads of protected files (including a bare name after `cd`, and globs),
  clipboard reads, keychain reads, env dumps, and printing managed or secret-looking
  variables (`*_KEY|TOKEN|SECRET|PASSWORD`).
- **post:** fingerprint-redacts every string in any tool result via `updatedToolOutput`.
  When the result has images and the screen guard is active, it hands them to
  `screen_guard.py`.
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

## Tested (Linux sandbox, Xvfb)

All 9 tools, with a check after each that no value leaked. Native dialog (zenity, typed by
xdotool). Clipboard copy and auto-clear. Paste into a real GTK app with the clipboard
restored. 22 pre-hook cases, 5 post-hook cases including 117 KB output, 6 prompt-guard
cases including false-positive checks. Screen guard on rendered screenshots (sans and mono,
13–30 px, dark mode, JPEG, Retina-downscaled, truncated field) and on a real app screen
grab. Fail-closed path. `claude plugin validate` passes.

## Not yet tested

macOS and Windows dialogs, keychain prompts and paste keystrokes. A live Claude Code
session, including whether `updatedToolOutput` replaces computer-use screenshot images.
Windows PowerShell credential-prompt edge cases.

## Known limits

A deliberately adversarial agent can bypass the pattern guards. Per Claude Code's docs,
blocked prompts may remain in local transcript/history files, and telemetry records
original tool output. OCR can miss text it can't detect. Clipboard-history apps may record
copies. The file fallback store is plaintext.

## Roadmap

1. Live test on macOS (CLI + Desktop Code tab); fix whatever breaks.
2. macOS Vision OCR engine (no 500 MB download, faster), keeping RapidOCR as the fallback.
3. Before `paste_secret`, detect whether the focused field is a secure field (macOS AX,
   Windows UIA) and tell the agent.
4. Portable test suite in `tests/` + GitHub Actions (Linux with Xvfb, macOS).
5. Publish: GitHub marketplace, MCP registry listing, optional PyPI package `agentblind`.
6. Windows live test and polish.
