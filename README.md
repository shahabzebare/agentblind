# AgentBlind

Let AI agents set up API keys without ever seeing them.

Coding agents such as Claude Code often stop at "paste your API key here", or refuse to
type a key during computer use, because anything you paste into the chat goes into the
model's context and transcript. AgentBlind removes that step. You store each secret once, in
a hidden dialog or your own terminal, and it lands in your OS keychain. The agent works
only with the secret's **name**, and AgentBlind's tools put the real value where it needs
to go.

```
 You ──(hidden dialog / your terminal)──▶ OS keychain
                                              │ value
 Agent ── write_env(OPENAI_API_KEY) ──▶ AgentBlind MCP ──▶ .env · config file · CLI · focused field
   ▲                                          │
   └────────── "done" (names only) ◀──────────┘
```

## What's inside

| Part | What it does |
| --- | --- |
| MCP server (`server/agentblind.py`) | 9 tools: `list_secrets`, `request_secret`, `write_env`, `inject_template`, `run_with_secrets`, `view_masked`, `copy_secret`, `paste_secret`, `delete_secret`. Works with any MCP agent. |
| Prompt guard (Claude Code hook) | If you paste a key into the chat by mistake, the message is blocked before it reaches the model. The key is saved to your keychain, and you're told its name. |
| Read guard (Claude Code hook) | Blocks `cat .env`, `Read` on files AgentBlind wrote, `printenv`, clipboard reads and keychain reads. |
| Output redaction (Claude Code hook) | If a stored secret shows up in any tool output (raw, base64 or URL-encoded), it's replaced with `[REDACTED:agentblind:NAME]` before the model sees it. |
| Screen guard (Claude Code hook) | After `paste_secret` or `copy_secret`, every screenshot is read with offline OCR, and any line showing the secret is blacked out ("hidden by AgentBlind") before the model sees it. |
| Skill + `/agentblind:add` command | Teach the agent the workflow so it uses AgentBlind instead of asking you for keys. |

## Install

**Requirement:** [uv](https://docs.astral.sh/uv/getting-started/installation/). It runs the
server and installs its three Python dependencies (`mcp`, `keyring`, `pyperclip`)
automatically.

### Claude Code

Push this folder to a GitHub repo, then in Claude Code:

```
/plugin marketplace add YOUR_GITHUB_USER/agentblind
/plugin install agentblind@agentblind
```

To try it without publishing: `claude --plugin-dir /path/to/agentblind`

### Other agents (Codex, Cursor, Claude Desktop, Windsurf, ...)

Register the MCP server. The hooks are Claude Code-only, but the tools and the server's
built-in instructions work everywhere.

```json
{
  "mcpServers": {
    "agentblind": {
      "command": "uv",
      "args": ["run", "--quiet", "--script", "/path/to/agentblind/server/agentblind.py", "serve"]
    }
  }
}
```

Codex (`~/.codex/config.toml`):

```toml
[mcp_servers.agentblind]
command = "uv"
args = ["run", "--quiet", "--script", "/path/to/agentblind/server/agentblind.py", "serve"]
```

### The CLI (for you, in your own terminal)

```bash
alias agentblind='uv run --quiet --script /path/to/agentblind/server/agentblind.py'

agentblind set OPENAI_API_KEY -d "chatbot"   # hidden prompt, value never echoed
agentblind list                              # names only
agentblind copy OPENAI_API_KEY               # clipboard, auto-cleared after 30s
agentblind rename OLD NEW
agentblind delete NAME
agentblind doctor                            # checks keychain, dialog, clipboard
agentblind screen-test shot.png              # test the screen guard on a screenshot
```

## Using it

Just ask for the task. The agent handles the rest:

- *"Add my Stripe key to the Laravel .env"*: the agent calls `request_secret`, a dialog
  pops up on your screen, and you paste the key there. Then `write_env` writes it.
- *"Log the GitHub CLI in"*: `run_with_secrets("gh auth login --with-token", stdin_secret="GITHUB_TOKEN")`.
- *"Fill in config/services.json"*: the agent writes `{{agentblind:MAPS_API_KEY}}`
  placeholders, then calls `inject_template`.
- *Computer use, "paste my OpenAI key into the app's settings"*: the agent clicks the
  field, then calls `paste_secret`. The clipboard is restored right after, and the screen
  guard blacks out the key in the screenshots that follow, even if the field shows plain
  text.
- `/agentblind:add DB_PASSWORD production MySQL` stores a secret from the chat box, through
  the dialog.

## Screen guard (computer use)

A pasted key can show in plain text if the app's field doesn't mask it, and computer use
sends screenshots to the model. The screen guard closes that gap:

1. `paste_secret` or `copy_secret` turns the guard on for that secret (60 minutes by
   default) and preloads the OCR model in the background.
2. Every tool result that contains an image (computer-use screenshots, zooms, browser
   screenshots) passes through a PostToolUse hook. The hook reads the image with
   [RapidOCR](https://github.com/RapidAI/RapidOCR), which runs offline.
3. A line is blacked out when it fuzzily matches the secret. The matching tolerates OCR
   mix-ups such as I/l/1 and O/0, a truncated field, and partly visible keys.
4. **Strict mode (on by default):** lines that OCR can't read, and long random-looking
   tokens (other keys, webhook tokens), are covered too.
5. **Fails closed:** if the check can't run, the screenshot is replaced with a short notice.

**Cost:** about 1.5–3 seconds per screenshot while the guard is active, and nothing
otherwise. The first run installs the OCR engine, a one-time ~500 MB download.

**Check it on your machine:**

```bash
agentblind screen-test ~/Desktop/some-screenshot.png   # writes some-screenshot.redacted.png
```

Then do a live check in Claude Code with computer use:
1. Store a dummy secret with `agentblind set TEST_KEY` (e.g. `test-9f8e7d6c5b4a3210`).
2. Ask Claude: *"Open TextEdit, paste TEST_KEY with AgentBlind, take a screenshot and tell me
   exactly what text is in the document."* It should describe a black "hidden by AgentBlind"
   box, not the value.

## Security model: read this

AgentBlind keeps secret values out of the model's context **by default and against
accidents**. It is not a sandbox against a deliberately hostile agent.

- An agent with unrestricted shell access could still work around the guards, for
  example with a script that sends a key somewhere. The guards are pattern-based. Keep
  Claude Code's permission prompts on for untrusted work.
- The prompt guard stops a pasted key from reaching the model. Per Claude Code's docs, the
  blocked message can still sit in local files such as the session transcript and prompt
  history. Rotate the key if that matters to you.
- The output-replacing hooks change only what the model sees. Per Claude Code's docs,
  telemetry such as OpenTelemetry spans records the tool's original output.
- The screen guard is OCR-based. It was tested on rendered and real (Linux/GTK)
  screenshots, including small, dark, JPEG, downscaled and truncated text. It is not yet
  tested inside a live macOS/Windows computer-use session, so run the live check above
  once. Text OCR can't detect at all (for example, a key rendered as an image or in an
  unusual font) can still get through.
- Clipboard history tools (Windows clipboard history, Raycast, Alfred, ...) may record
  `copy_secret` and `paste_secret`.
- Without a usable OS keychain (for example on a headless Linux server), values are stored
  in `~/.agentblind/vault.json` with mode 600. That is plaintext on disk; `agentblind doctor`
  tells you which store is in use.
- `~/.agentblind/index.json` holds names and keyed fingerprints for redaction, never values.

## Platform notes

- **macOS:** the first keychain access may prompt "python wants to use your keychain":
  choose *Always Allow*. `paste_secret` needs Accessibility permission for the app running
  the agent (System Settings > Privacy & Security > Accessibility).
- **Windows:** the dialog is Windows PowerShell's credential prompt. The user-name box is
  pre-filled with the secret name, and only the password box matters. `run_with_secrets`
  runs commands in `cmd.exe`, so use `%VAR%`.
- **Linux:** uses the Secret Service (GNOME Keyring or KWallet). The dialog needs `zenity`
  or `kdialog`, and clipboard and paste need `xclip`/`xsel`/`wl-clipboard` plus `xdotool`
  (X11) or `wtype` (Wayland).

## Settings (environment variables)

| Variable | Effect |
| --- | --- |
| `AGENTBLIND_HOME` | Where the index (and the fallback vault) live. Default `~/.agentblind` |
| `AGENTBLIND_STORE=file` | Force the file vault instead of the OS keychain |
| `AGENTBLIND_PROMPT_GUARD=off` | Disable the chat-message key catcher |
| `AGENTBLIND_SCREEN_GUARD` | `recent` (default: after a paste or copy), `always` (every screenshot, all secrets) or `off` |
| `AGENTBLIND_SCREEN_WINDOW_MIN` | How long the guard stays on after a paste or copy. Default `60` |
| `AGENTBLIND_SCREEN_STRICT=off` | Only cover lines that match a stored secret, not unreadable or random-looking text |

## Layout

```
.claude-plugin/plugin.json       plugin manifest (declares the MCP server)
.claude-plugin/marketplace.json  lets the repo be added as a marketplace
server/agentblind.py               MCP server + CLI (single uv script)
hooks/hooks.json, hooks/guard.py prompt guard, read guard, output redaction
hooks/screen_guard.py            OCR screenshot redaction (own uv env)
lib/agentblind_common.py           shared stdlib helpers (no secret access)
skills/agentblind/SKILL.md         how the agent should handle secrets
commands/add.md                  /agentblind:add
docs/DESIGN.md                   architecture, decisions, test status, roadmap
```

## License

MIT
