<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
    <img alt="AgentBlind: let AI agents set up API keys without ever seeing them" src="docs/assets/banner-light.svg" width="100%">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/shahabzebare/agentblind/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/shahabzebare/agentblind/actions/workflows/tests.yml/badge.svg"></a>
  <img alt="MCP server" src="https://img.shields.io/badge/MCP-server-8B7CFF">
  <img alt="Claude Code, GitHub Copilot, Codex, Cursor, OpenCode, Antigravity, Claude Desktop" src="https://img.shields.io/badge/works%20with-Claude%20Code%20%C2%B7%20Copilot%20%C2%B7%20Codex%20%C2%B7%20Cursor%20%C2%B7%20OpenCode%20%C2%B7%20Antigravity%20%C2%B7%20Claude%20Desktop-3EE6D1">
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-lightgrey"></a>
  <a href="https://pypi.org/project/agentblind/"><img alt="PyPI" src="https://img.shields.io/pypi/v/agentblind"></a>
</p>

<p align="center">
  <a href="https://glama.ai/mcp/servers/shahabzebare/agentblind"><img width="380" height="200" src="https://glama.ai/mcp/servers/shahabzebare/agentblind/badge" alt="AgentBlind MCP server on Glama"></a>
</p>

<p align="center">
  <b>Your agent handles the name. AgentBlind handles the key.</b>
</p>

<!-- mcp-name: io.github.shahabzebare/agentblind -->

<p align="center">
  <a href="#install">Install</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#what-each-agent-gets">What each agent gets</a> ·
  <a href="#security-model-read-this">Security model</a> ·
  <a href="docs/DESIGN.md">Design notes</a>
</p>

---

Coding agents such as Claude Code, GitHub Copilot, Codex and Cursor often stop at *"paste your API key
here"*, or refuse to type a key during computer use, because anything you paste into the
chat goes into the model's context and transcript.

**AgentBlind removes that step.** You store each secret once, in a hidden dialog or your
own terminal, and it lands in your OS keychain. The agent works only with the secret's
**name**, and AgentBlind's tools put the real value where it needs to go.

|  | Without AgentBlind | With AgentBlind |
| --- | --- | --- |
| 🔑 **Adding a key** | "Paste your Stripe key here", and the key is now in the chat transcript | The agent calls `request_secret`, a hidden dialog pops up on your screen, the key goes to your keychain |
| 📄 **Writing `.env`** | The agent types the value into the file | `write_env` writes it; the agent only says `STRIPE_KEY` |
| 👀 **Checking the file** | `cat .env` prints every key into the context | Blocked, also for a `.env` you already had. `view_masked` shows the names with the values hidden |
| 🖱️ **Computer use** | The agent refuses to type the key, or a screenshot shows it | `paste_secret` fills the focused field, and offline OCR blacks the key out of the next screenshots |
| 💬 **A key pasted by mistake** | Sent to the model | Blocked before it's sent, saved to the keychain, and you're told its name |

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/how-it-works-dark.svg">
  <img alt="You type a secret into a hidden dialog and it goes to the OS keychain. The agent calls AgentBlind's MCP tools with the secret's name only. AgentBlind writes the value to a .env file, a config file, a command's environment or the focused field, and answers the agent with names only." src="docs/assets/how-it-works-light.svg" width="100%">
</picture>

1. **You store a secret once.** In a hidden dialog the agent opens with `request_secret`,
   or in your own terminal with `agentblind set`. The value goes straight to your OS
   keychain.
2. **The agent uses it by name.** It calls `write_env`, `inject_template`,
   `run_with_secrets` or `paste_secret` with names like `STRIPE_KEY`. AgentBlind reads
   the value from the keychain and puts it where it's needed.
3. **Nothing comes back but names.** No tool, hook, log or error ever returns a secret
   value. Hooks catch the accidents: a key pasted into the chat, `cat .env`, a secret in
   a command's output, a key on a screenshot.

## Install

| Agent | How |
| --- | --- |
| **Claude Code** (CLI, or the Code tab of the desktop app) | `/plugin marketplace add shahabzebare/agentblind`, then `/plugin install agentblind@agentblind` |
| **GitHub Copilot** (CLI, app and VS Code) | `copilot plugin marketplace add shahabzebare/agentblind`, then `copilot plugin install agentblind@agentblind`, or [install in VS Code](https://vscode.dev/redirect?url=vscode%3A%2F%2Fchat-plugin%2Finstall%3Fsource%3Dshahabzebare%252Fagentblind%26plugin%3Dagentblind) |
| **Codex CLI** | `codex plugin marketplace add shahabzebare/agentblind`, then `codex plugin add agentblind@agentblind`, then trust the hooks in `/hooks` |
| **Cursor** | `curl -LsSf https://raw.githubusercontent.com/shahabzebare/agentblind/main/install.sh \| sh -s -- cursor` |
| **Antigravity** (app, IDE and CLI) | `agy plugin install https://github.com/shahabzebare/agentblind`, or without the CLI: `curl -LsSf https://raw.githubusercontent.com/shahabzebare/agentblind/main/install.sh \| sh -s -- antigravity` |
| **OpenCode** | `curl -LsSf https://raw.githubusercontent.com/shahabzebare/agentblind/main/install.sh \| sh -s -- opencode` |
| **Gemini CLI** | the same line, ending in `gemini` |
| **Devin Desktop** (formerly Windsurf) and Devin CLI | the same line, ending in `devin` |
| **Kiro, Cline, Junie** (server only, no guards) | the same line, ending in `kiro`, `cline` or `junie` |
| **Claude Desktop chat** | download [`agentblind.mcpb`](https://github.com/shahabzebare/agentblind/releases/latest/download/agentblind.mcpb) and double-click it |
| **Any other MCP app** (server only, no guards) | `uvx agentblind serve` from [PyPI](https://pypi.org/project/agentblind/), or find `io.github.shahabzebare/agentblind` in the [MCP Registry](https://registry.modelcontextprotocol.io/) ([below](#any-other-mcp-app)) |

> [!NOTE]
> **Requirement:** [uv](https://docs.astral.sh/uv/getting-started/installation/). It runs
> the server and installs its three Python dependencies (`mcp`, `keyring`, `pyperclip`)
> automatically. The installer (`install.sh`) offers to install it for you. The Claude Desktop extension doesn't need it. On Windows, the Claude Code hooks
> run in Git Bash, so install [Git for Windows](https://git-scm.com/downloads/win).

<details>
<summary><b>More on requirements</b>: how uv and Python are found, and what happens without them</summary>

<br>

uv runs the server and installs its three Python dependencies automatically. If you don't
have it, the installer (`install.sh`) offers to install it for you with Astral's official installer. The Claude Desktop extension doesn't need it: it uses
Claude Desktop's own uv. The hooks need only Python 3.8+ or uv.

The hooks and the MCP server find uv even when it isn't on the agent's `PATH` (an app
started from the Dock often doesn't see `~/.local/bin`, where uv installs): they also look
in `~/.local/bin`, `~/.cargo/bin`, `/opt/homebrew/bin` and `/usr/local/bin`. On Windows the
Claude Code hooks run in Git Bash, so install [Git for Windows](https://git-scm.com/downloads/win).

If neither Python 3 nor uv can be found, the hooks don't lock you out. Every message gets
a warning that AgentBlind isn't protecting the session, and a message that looks like it
holds a key is still blocked. If a guard is installed but fails or times out, it blocks
in Claude Code and Cursor (see the [security model](#security-model-read-this)). In
Antigravity, the warning shows once per turn.

</details>

### Claude Code

In Claude Code:

```
/plugin marketplace add shahabzebare/agentblind
/plugin install agentblind@agentblind
```

The Code tab of the Claude desktop app is Claude Code, so the same two commands install it
there, hooks included. To try it without publishing: `claude --plugin-dir /path/to/agentblind`

### Codex

In a terminal:

```bash
codex plugin marketplace add shahabzebare/agentblind
codex plugin add agentblind@agentblind
```

(or type `/plugins` inside Codex and install **agentblind** from there). Then start Codex,
type **`/hooks`** and trust AgentBlind's three hooks.

> [!IMPORTANT]
> **Codex skips a plugin's hooks until you trust them**, so until you do you get the MCP
> server and the skill, but no guards. **After every AgentBlind update, open `/hooks` again**:
> Codex skips a plugin's hooks until you re-trust them whenever an update changes a hook or a
> script it runs, and most AgentBlind updates change `hooks/guard.py`.

<details>
<summary>No uv yet? Updating, removing, and Windows</summary>

<br>

This one line installs uv (it asks first) and then runs the two commands above:

```bash
curl -LsSf https://raw.githubusercontent.com/shahabzebare/agentblind/main/install.sh | sh -s -- codex
```

To update: `codex plugin marketplace upgrade agentblind`. To remove:
`codex plugin remove agentblind@agentblind`. The plugin starts the server with `sh`, so it
works on macOS and Linux; Windows isn't supported yet. If you added AgentBlind to
`~/.codex/config.toml` by hand before, remove that `[mcp_servers.agentblind]` section.

</details>

### Cursor

In a terminal (macOS or Linux):

```bash
curl -LsSf https://raw.githubusercontent.com/shahabzebare/agentblind/main/install.sh | sh -s -- cursor
```

Then restart Cursor. Cursor is now called Grok Build. It still reads `~/.cursor`, so this
works there too.

<details>
<summary>What the installer does, updating, removing, and Windows</summary>

<br>

The installer:

1. installs uv if you don't have it (it asks first; add `--yes` to skip the question),
2. copies AgentBlind to `~/.agentblind/app` and prepares the server's Python packages,
3. adds the MCP server to `~/.cursor/mcp.json` and the guards to `~/.cursor/hooks.json`.
   Your other entries stay, and each file is backed up to `FILE.agentblind.bak` first.

Run the same line again to update. To remove it, add `--uninstall`
(`... | sh -s -- cursor --uninstall`); your stored secrets stay. From a clone, run
`./install.sh cursor` instead. You can install both at once: `sh -s -- cursor codex`.

**Windows:** the installer is a shell script, and Cursor runs hooks through PowerShell, so
for now add only the MCP server by hand: clone this repo and put
`"command": "C:\\path\\to\\agentblind\\server\\run-server.cmd", "args": ["serve"]` under
`mcpServers.agentblind` in `%USERPROFILE%\.cursor\mcp.json` (untested).

</details>

### Antigravity

AgentBlind is a native Antigravity plugin: the MCP server, the guards and the skill. In a
terminal, with the Antigravity CLI (`agy`):

```bash
agy plugin install https://github.com/shahabzebare/agentblind
```

No CLI? This line does the same (macOS or Linux; it installs uv first if you need it, and
asks):

```bash
curl -LsSf https://raw.githubusercontent.com/shahabzebare/agentblind/main/install.sh | sh -s -- antigravity
```

Both put the plugin in `~/.gemini/config/plugins/agentblind`, which the Antigravity app,
the IDE and the CLI all load. Restart Antigravity (or start a new `agy` session), then
check it with `agy plugin list` or under **Customizations > Installed** in the app.

> [!IMPORTANT]
> **Antigravity has no hook that runs when you send a message.** AgentBlind checks your
> latest message before every model call instead. If it holds a key, the key is stored and
> the call is stopped, so the model never sees it. But the message stays in that
> conversation, and every later model call would send it, so AgentBlind **locks the
> conversation**: start a new one and refer to the key by name.

<details>
<summary>Updating, removing, and Windows</summary>

<br>

Run the same install line again to update. To remove it: `agy plugin uninstall agentblind`,
or `... | sh -s -- antigravity --uninstall`. Your stored secrets stay. The plugin starts the
server and the guards with `sh`, so it works on macOS and Linux; on Windows, where
Antigravity runs hooks through `cmd`, it isn't supported yet.

If you added AgentBlind to `~/.gemini/config/mcp_config.json` by hand before, remove that
`agentblind` entry so it doesn't run twice. The plugin's server shows up in Antigravity as
`agentblind_agentblind`.

</details>

### Claude Desktop chat

Download [`agentblind.mcpb`](https://github.com/shahabzebare/agentblind/releases/latest/download/agentblind.mcpb)
from the latest release and double-click it (or drag it into the Claude window, or use
**Settings > Extensions > Advanced settings > Install Extension…**). Claude Desktop shows
what the extension does and installs it. No Terminal, config file, uv or Python is needed:
Claude Desktop runs the server with its own uv, which fetches Python and the three
dependencies on first start (this takes a little while, once).

> [!WARNING]
> Claude Desktop chat has no hooks, so you get the MCP tools but **none of the guards**.
> Let Claude call `request_secret` instead of pasting a key into the chat.

The extension uses the same keychain entries and `~/.agentblind` index as the other
installs, so a secret stored in one is available in the others. It's built for macOS and
Windows (Windows is untested). Updates aren't automatic: install the new `.mcpb` from a
later release to update.

### GitHub Copilot and VS Code

Copilot CLI, the Copilot app and VS Code's Copilot agent load the same plugin as Claude Code.
In a terminal:

```bash
copilot plugin marketplace add shahabzebare/agentblind
copilot plugin install agentblind@agentblind
```

VS Code lists plugins the CLI installed. Without the CLI, open
[**Install in VS Code**](https://vscode.dev/redirect?url=vscode%3A%2F%2Fchat-plugin%2Finstall%3Fsource%3Dshahabzebare%252Fagentblind%26plugin%3Dagentblind)
(it needs the `chat.plugins.enabled` setting). Then restart and check it with
`copilot plugin list`, or under **Agent Plugins** in VS Code's Extensions view.

> [!IMPORTANT]
> In VS Code, pick the **Copilot** agent. The older **Local** agent, which VS Code is
> retiring, wasn't tested with AgentBlind.

To update: `copilot plugin update agentblind`. To remove: `copilot plugin uninstall agentblind`.
`curl -LsSf https://raw.githubusercontent.com/shahabzebare/agentblind/main/install.sh | sh -s -- copilot` runs the two commands above for you, and installs uv first if you need it.

### OpenCode

In a terminal (macOS or Linux; works with OpenCode 1 and 2):

```bash
curl -LsSf https://raw.githubusercontent.com/shahabzebare/agentblind/main/install.sh | sh -s -- opencode
```

Then restart OpenCode (version 2 also needs `opencode service restart`). A key you paste into
the chat is stored and replaced by its name, and the message is sent without it.

The installer adds one plugin file, `~/.config/opencode/plugins/agentblind.js`, and the skill.
Run it again to update; add `--uninstall` to remove it.

### Gemini CLI

In a terminal (macOS or Linux):

```bash
curl -LsSf https://raw.githubusercontent.com/shahabzebare/agentblind/main/install.sh | sh -s -- gemini
```

Gemini CLI shows what the extension adds and asks you to accept it. Restart it afterwards, and
check with `gemini extensions list`. Google now offers Gemini CLI only to enterprise accounts and
paid API keys; everyone else has moved to [Antigravity](#antigravity).

### Devin Desktop (formerly Windsurf)

In a terminal (macOS or Linux; also covers Devin CLI):

```bash
curl -LsSf https://raw.githubusercontent.com/shahabzebare/agentblind/main/install.sh | sh -s -- devin
```

Then restart Devin Desktop. The installer adds the server to `~/.config/devin/mcp_config.json`
and the guards to `~/.config/devin/config.json`, and keeps your other entries.

> [!WARNING]
> These guards follow Devin's documentation but **haven't been tried in a live Devin session**.
> Hiding secrets in output needs Devin CLI 3000.11.205 or later. The older Cascade agent gets the
> server only.

### Kiro, Cline and Junie

```bash
curl -LsSf https://raw.githubusercontent.com/shahabzebare/agentblind/main/install.sh | sh -s -- kiro     # or: cline, junie
```

> [!WARNING]
> AgentBlind has no guards for these apps, so you get the MCP tools but **none of the
> guards**. A key pasted into the chat reaches the model, and so does a secret that a command
> prints. Let the agent call `request_secret` instead of pasting a key.

<a id="other-agents-windsurf-"></a>
### Any other MCP app

Register the MCP server from PyPI. The tools and the server's built-in instructions work
everywhere; the guards need the agent's hooks, so you get the server only.

```json
{
  "mcpServers": {
    "agentblind": {
      "command": "uvx",
      "args": ["agentblind", "serve"]
    }
  }
}
```

`uvx` fetches the [`agentblind` package](https://pypi.org/project/agentblind/) and its three
dependencies on first start. Or `pip install agentblind` and use `"command": "agentblind"`,
which also puts the [CLI](#the-cli-for-you-in-your-own-terminal) on your `PATH`. The server
is listed in the official [MCP Registry](https://registry.modelcontextprotocol.io/) as
`io.github.shahabzebare/agentblind`, so clients that read the registry can install it from
there. To run it from a clone of this repo instead, use
`"command": "/path/to/agentblind/server/run-server"` with the same `args`, or run
`install.sh other`, which installs AgentBlind and prints the entry with the path filled in.

Some apps use another key. In Zed's `settings.json`, for example:

```json
{
  "context_servers": {
    "agentblind": { "command": "uvx", "args": ["agentblind", "serve"] }
  }
}
```

Give the tools full file paths: AgentBlind can't always tell which folder the agent is
working in, and then it refuses a relative path rather than write to the wrong place.

## Using it

Just ask for the task. The agent handles the rest:

- 🔑 *"Add my Stripe key to the Laravel .env"*: the agent calls `request_secret`, a dialog
  pops up on your screen, and you paste the key there. Then `write_env` writes it.
- 🐙 *"Log the GitHub CLI in"*: `run_with_secrets("gh auth login --with-token", stdin_secret="GITHUB_TOKEN")`.
- 🧩 *"Fill in config/services.json"*: the agent writes `config/services.json.agentblind` with
  `{{agentblind:MAPS_API_KEY}}` placeholders, then calls `inject_template`, which writes
  `config/services.json`. Templates are never filled in place (see the security model).
- 🖱️ *Computer use, "paste my OpenAI key into the app's settings"*: the agent clicks the
  field, then calls `paste_secret`. The clipboard is restored right after, and the screen
  guard blacks out the key in the screenshots that follow, even if the field shows plain
  text.
- 💬 `/agentblind:add DB_PASSWORD production MySQL` stores a secret from the chat box, through
  the dialog.
- 💬 `/agentblind:list` (or `/agentblind:list stripe` to filter) shows what is stored. In
  other agents, ask *"list my AgentBlind secrets"*: the agent calls
  `list_secrets`. Either way you get names only, never values:

  ```
  Storage: OS keychain (keyring.backends.macOS.Keyring)
  2 secret(s) (values are never shown):

    OPENAI_API_KEY - chatbot
      created 2026-12-01 10:02, updated 2026-12-05 09:12, last used 2026-12-09 13:00
      in /Users/you/app/.env as OPENAI_API_KEY
      in /Users/you/app/config.json as api_key

    STRIPE_SECRET_KEY - Stripe test mode
      created 2026-12-03 16:40, updated 2026-12-03 16:40, not used by AgentBlind yet
      not in any file AgentBlind wrote
  ```

  "in" lines come from checking the files AgentBlind wrote against the secrets'
  fingerprints, so they follow the files as they are now (a file you deleted is marked
  `(missing)`). Values under 8 characters have no fingerprint, so for those the list shows
  where AgentBlind last wrote them.

## What's inside

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/guards-dark.svg">
  <img alt="Four guards: 1, the prompt guard on chat messages; 2, the read guard on tool calls; 3, output redaction and 4, the screen guard on tool output and screenshots." src="docs/assets/guards-light.svg" width="100%">
</picture>

| Part | What it does |
| --- | --- |
| 🧰 **MCP server** (`server/agentblind.py`) | 9 tools: `list_secrets`, `request_secret`, `write_env`, `inject_template`, `run_with_secrets`, `view_masked`, `copy_secret`, `paste_secret`, `delete_secret`. Works with any MCP agent. Each tool tells the agent whether it only reads or can change things (MCP tool hints), which some agents use to decide when to ask you first: only `list_secrets` and `view_masked` are marked read-only. |
| 💬 **Prompt guard** (hook) | If you paste a key into the chat by mistake, the message is blocked before it reaches the model. The key is saved to your keychain, and you're told its name. |
| 🚫 **Read guard** (hook) | Blocks reading any `.env` file, whether AgentBlind wrote it or it was already there ([details](#env-files-you-already-have)), and other files AgentBlind wrote. Once you store a secret, it also blocks `printenv`, clipboard reads and keychain reads. |
| 🕶️ **Output redaction** (hook) | If a stored secret shows up in any tool output (raw, base64, URL-encoded, or JSON-, dotenv- or shell-escaped), it's replaced with `[REDACTED:agentblind:NAME]` before the model sees it. This covers failing Bash commands too (see the security model). |
| 🖼️ **Screen guard** (Claude Code hook) | After `paste_secret` or `copy_secret`, every screenshot is read with offline OCR, and any line showing the secret is blacked out ("hidden by AgentBlind") before the model sees it. |
| 📘 **Skill + `/agentblind:add` and `/agentblind:list` commands** | Teach the agent the workflow so it uses AgentBlind instead of asking you for keys; store or list secrets from the chat box. |

### `.env` files you already have

Most projects have a `.env` before AgentBlind arrives, so the guards cover those too, from the
moment you install it and with nothing stored yet. Files count by name: `.env`, `.env.local`,
`.env.production`, `prod.env`, `.envrc`, `.dev.vars` and so on. Templates such as `.env.example`,
`.env.sample` and `.env.template` stay readable.

| The agent tries to | What happens |
| --- | --- |
| Read the file: `cat .env`, `grep KEY .env`, its own file reader | Blocked, and pointed to `view_masked`, which shows every variable name and hides every value that isn't clearly harmless (`APP_ENV=local` stays visible) |
| Search the whole project, or run `git diff` | Runs, with the values from `.env` lines hidden |
| Load the file: `source .env`, `docker compose --env-file .env up`, `node --env-file=.env` | Works as before |
| Add or change a line | `write_env` does it and keeps the other lines. `echo "PORT=3000" >> .env` works too |
| Replace the whole file with its file writer | Blocked, so values it never saw aren't lost |

In Claude Code, a message in which you attach the file with `@.env` is stopped as well: write
`.env` without the `@`. AgentBlind can't recognise a value it never stored, so if a program
prints one, it isn't hidden. Store your important keys to cover that too. To turn this off, set
`AGENTBLIND_ENV_GUARD=off`; files AgentBlind wrote stay protected.

Each agent lets a hook do different things, and some have no hooks at all, so the protection
differs:

### What each agent gets

| Protection | Claude Code | Codex | Cursor | Antigravity | Claude Desktop chat, Kiro, Cline, Junie, other MCP apps |
| --- | :---: | :---: | :---: | :---: | :---: |
| The 9 MCP tools (never return a value; `run_with_secrets` and `view_masked` redact) | ✅ | ✅ | ✅ | ✅ | ✅ |
| Skill (how to work with secrets) | ✅ | ✅ | ➖ server's built-in instructions only | ✅ | ➖ same |
| A key pasted into the chat is blocked and stored | ✅ | ✅ | ✅ | ⚠️ stopped before the model call and stored, but the message stays in the conversation, so that conversation is locked | ❌ |
| Commands that would print a secret are blocked (`cat .env`, `printenv`, clipboard, keychain) | ✅ | ✅ | ✅ | ✅ | ❌ |
| File reads of protected files (every `.env`, and files AgentBlind wrote) are blocked | ✅ `Read`, `Grep` | ⚠️ via the shell only (Codex reads files with shell commands) | ✅ and also any file whose content holds a stored secret | ✅ `read_file`, `grep_search` | ❌ |
| A stored secret in a tool's output is hidden | ✅ every tool, including failed commands | ✅ shell commands and MCP tools | ⚠️ **other MCP servers only**: Cursor can't rewrite shell output, so a secret a command prints is visible (Cursor is told not to repeat it) | ✅ every tool, including failed commands | ❌ |
| Screen guard for computer use | ✅ | ❌ | ❌ | ❌ | ❌ |
| A guard that crashes or times out blocks the action | ✅ | ❌ Codex lets the action through | ✅ `failClosed` | ❌ Antigravity lets the action through | n/a |

In Codex, the guards run only after you trust them in `/hooks`.

| Protection | GitHub Copilot, VS Code | OpenCode | Gemini CLI | Devin (from its docs, not tried live) |
| --- | :---: | :---: | :---: | :---: |
| The 9 MCP tools | ✅ | ✅ | ✅ | ✅ |
| Skill | ✅ | ✅ | ✅ | ➖ server's built-in instructions only |
| A key pasted into the chat never reaches the model, and is stored | ✅ blocked | ✅ replaced by its name, and the message is sent | ✅ blocked | ✅ blocked |
| Commands that would print a secret are blocked | ✅ | ✅ | ✅ | ✅ |
| File reads of protected files (every `.env`, and files AgentBlind wrote) are blocked | ✅ | ✅ | ✅ but not files you add with `@` | ✅ |
| A stored secret in a tool's output is hidden | ✅ including failed commands, but not the error text of a tool that fails outright | ✅ everything sent to the model, error text included | ✅ every tool, including failed commands | ✅ Devin CLI 3000.11.205 or later |
| Screen guard for computer use | ❌ | ❌ | ❌ | ❌ |
| A guard that crashes or times out blocks the action | ⚠️ a crash does before a tool runs; a timeout lets it through | ✅ | ❌ Gemini CLI lets the action through | ✅ `fail_closed` |

GitHub Copilot was tested with Copilot CLI. VS Code uses the same agent and plugin format, but
AgentBlind hasn't been tried inside VS Code itself yet.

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

<details>
<summary><b>Check it on your machine</b></summary>

<br>

```bash
agentblind screen-test ~/Desktop/some-screenshot.png   # writes some-screenshot.redacted.png
```

Then do a live check in Claude Code with computer use:
1. Store a dummy secret with `agentblind set TEST_KEY` (e.g. `test-9f8e7d6c5b4a3210`).
2. Ask Claude: *"Open TextEdit, paste TEST_KEY with AgentBlind, take a screenshot and tell me
   exactly what text is in the document."* It should describe a black "hidden by AgentBlind"
   box, not the value.

</details>

## The CLI (for you, in your own terminal)

With `pip install agentblind` (or `uv tool install agentblind`) the `agentblind` command is
on your `PATH`. With a plugin install, add an alias:

```bash
alias agentblind='/path/to/agentblind/server/run-server'   # after install.sh: ~/.agentblind/app/server/run-server
                                                            # Antigravity: ~/.gemini/config/plugins/agentblind/server/run-server

agentblind set OPENAI_API_KEY -d "chatbot"   # hidden prompt, value never echoed
agentblind list                              # names, dates, files that use each one (never values)
agentblind list stripe                       # only names or descriptions containing "stripe"
agentblind list --json                       # the same, as JSON
agentblind copy OPENAI_API_KEY               # clipboard, auto-cleared after 30s
agentblind rename OLD NEW
agentblind delete NAME
agentblind doctor                            # checks keychain, dialog, clipboard
agentblind screen-test shot.png              # test the screen guard on a screenshot
```

## Security model: read this

> [!CAUTION]
> AgentBlind keeps secret values out of the model's context **by default and against
> accidents**. It is not a sandbox against a deliberately hostile agent.

- An agent with unrestricted shell access could still work around the guards, for
  example with a script that sends a key somewhere. The guards are pattern-based. Keep
  Claude Code's permission prompts on for untrusted work.
- The prompt guard stops a pasted key from reaching the model. Per Claude Code's docs, the
  blocked message can still sit in local files such as the session transcript and prompt
  history. Rotate the key if that matters to you.
- The output-replacing hooks change only what the model sees. Per Claude Code's docs,
  telemetry such as OpenTelemetry spans records the tool's original output.
- **Fail closed.** The prompt and read guards set `onFailure: "block"` (Claude Code
  v2.1.295 or later): if the hook can't run, crashes or times out, the message or command
  is blocked rather than let through. If output redaction itself fails, the output is hidden.

<details>
<summary><b>The full list</b>: screen guard limits, clipboard history, storage, failing commands, files Claude touched, each agent's gaps, relative paths, short values</summary>

<br>

- The screen guard is OCR-based. It was tested on rendered and real (Linux/GTK)
  screenshots, including small, dark, JPEG, downscaled and truncated text. It is not yet
  tested inside a live macOS/Windows computer-use session, so run the live check above
  once. Text OCR can't detect at all (for example, a key rendered as an image or in an
  unusual font) can still get through.
- **`.env` files AgentBlind didn't write.** The guard goes by the file's name and by what a command
  does with it. It catches the usual ways to print a file, not every way: a script that opens the
  file, a file name put together at run time, or a `.env` copied or renamed by another program gets
  past it. AgentBlind has no fingerprint of values it never stored, so if your app, `docker compose
  config` or a failing `source` prints one, it reaches the model. In Claude Code, while nothing is
  stored, a folder search that ends with an error isn't covered either, because a failed command's
  output can't be changed. In Cursor, the results of a folder search in the shell can't be changed at
  all. Outside Claude Code, a message that attaches the file with `@` isn't stopped.
- **What `view_masked` shows of a `.env` file.** Variable names, plain-word comments, numbers up to
  5 digits, common settings (`local`, `true`, `smtp`) and the server part of a URL. Everything else is
  `[hidden]`, and so is every value whose name suggests a secret.
- Clipboard history tools (Windows clipboard history, Raycast, Alfred, ...) may record
  `copy_secret` and `paste_secret`.
- Without a usable OS keychain (for example on a headless Linux server), values are stored
  in `~/.agentblind/vault.json` with mode 600. That is plaintext on disk; `agentblind doctor`
  tells you which store is in use.
- `~/.agentblind/index.json` holds names and keyed fingerprints for redaction, never values.
  The fingerprint key is in the same file, so anyone who can read it could test guesses
  offline. That is harmless for random API keys but not for short, guessable passwords.
- **Failing commands.** Claude Code sends a failed command's output through a hook event
  that can't rewrite it. So while secrets are stored, a failing Bash command exits 0 and
  ends with `[exit code N]` on stderr. AgentBlind sets this up when a session starts and
  leaves each command as Claude wrote it, so your permission rules and "don't ask again"
  work as usual. **If Claude Code was open while you installed or updated AgentBlind,
  restart it**: until then AgentBlind has to change each command, and Claude Code asks about
  every one. The same happens if another hook or your `CLAUDE_ENV_FILE` sets a shell `trap`.
  A command that kills its own shell, or replaces it with `exec` or its own exit trap, and
  then fails is not covered.
  Turn this off with `AGENTBLIND_SAFE_EXIT=off` (failed output is then not redacted).
  PowerShell commands and other MCP servers' error results are not covered yet.
- **Monitor.** Claude Code gives what a command watched with its Monitor tool prints straight
  to the model, past every hook that could redact it. So while secrets are stored,
  AgentBlind sends that command's output through its own filter, line by line. Because the
  command is rewritten, a narrow permission rule such as `Bash(npm test)` may ask again.
  Monitor's WebSocket watches have no command to filter and are not redacted.
- **Files Claude touched.** Claude Code shows the model a file it wrote or read when that
  file changes on disk, and re-reads recent files after compaction. So AgentBlind never
  fills a template in place, and the skill tells the agent to let `write_env` and
  `inject_template` create the files that hold secrets. If the agent already opened or
  wrote a file, don't put secrets into that same file in the same session.
- **Claude Desktop chat.** The extension has no hooks, so none of the guards above run
  there: a pasted key reaches the model, and other extensions' output isn't redacted.
  In chat, let Claude call `request_secret` instead of pasting a key, and if you also use a
  filesystem or shell extension, don't approve reads of files that hold secrets.
- **Codex.** The guards run only after you trust them in `/hooks`. Codex skips them again
  after any update that changes a hook script, until you re-trust them. Codex lets an action
  through when a hook crashes or times out, so the guards there don't fail closed. Codex
  can't rewrite a tool result, so when output holds a stored secret AgentBlind blocks the
  result and hands Codex the redacted copy instead.
- **Cursor.** Cursor can replace only an MCP tool's output. A secret printed by a shell
  command reaches the model; the read guard blocks the usual ways to print one (`cat .env`,
  `printenv`, ...), and the hook tells the model not to repeat a value it saw. Whether
  Cursor's hook answer "allow" skips Cursor's own approval of a command is not documented;
  AgentBlind answers "allow" only when it has no objection.
- **Antigravity.** There is no hook when you send a message, so the prompt guard runs
  before each model call (`PreInvocation`) and checks your latest message. A message with
  a key is stored and the call is stopped before the model sees it, but the message stays
  in the conversation (and its local transcript), so AgentBlind locks that conversation:
  every later model call in it is stopped too. The lock list,
  `~/.agentblind/antigravity-locked.json`, holds conversation ids and secret names only;
  remove an entry to unlock that conversation (the model would then see the key).
  Antigravity lets an action through when a plugin hook crashes, times out or prints
  something it can't parse, so the guards there don't fail closed. Output redaction
  covers every tool, failed commands included. Content Antigravity adds to the chat on
  its own rather than through a tool (an open editor tab or an @-mentioned file) doesn't
  pass through a hook, so don't point it at files that hold secrets. Tested against the
  Antigravity CLI 1.5.30's plugin loader and hook contract; not yet tried live with a model.
- **GitHub Copilot.** Copilot lets an action through when a hook times out, and gives hooks no way
  to change the error text of a tool that fails outright. A failed shell command is covered. A
  blocked message can stay in Copilot's local session files.
- **OpenCode.** The plugin checks every message again just before it goes to the model, so a
  stored secret is hidden wherever it came from. If the check fails, the request is stopped.
  `opencode run "..."` can leave a pasted key in OpenCode's local logs, because the key is part
  of the command line.
- **Gemini CLI.** It lets an action through when a hook crashes or times out. Files you add to a
  message with `@` don't pass through a hook. A blocked message can stay in Gemini CLI's local
  chat files.
- **Devin.** The guards were written from Devin's documentation and tested only with events
  shaped like the documented ones. Check them with a dummy secret before you rely on them.
- **Kiro, Cline, Junie and other MCP apps.** Server only: the same gaps as Claude Desktop chat.
- **Relative paths.** Codex and Antigravity start a plugin's server in the plugin's folder, and other
  agents may start it in your home folder, so the server can't always tell which project
  you mean. Then it refuses relative paths (and a `run_with_secrets` without `cwd`) and
  asks for a full path, rather than write a `.env` somewhere else.
- **Short values.** Values under 8 characters are hidden by AgentBlind's own tools
  (`view_masked`, `run_with_secrets`) but the hooks can't match them in other output.
  `agentblind set` warns about them.

</details>

## Privacy and network access

AgentBlind has no account, no telemetry and no server of its own. Secret values stay in
your OS keychain (or the file vault described above) and go only where you or the agent
direct them: a file, a command's environment, the clipboard or the focused field. Names,
dates and fingerprints stay in `~/.agentblind`.

What reaches the network:

- **uv** downloads the server's Python packages (`mcp`, `keyring`, `pyperclip`) from PyPI,
  and the screen guard's (`rapidocr-onnxruntime`, `pillow`, `rapidfuzz`), and a Python build
  from GitHub if you have no suitable Python. This happens on first start and when versions
  change.
- **`install.sh`** downloads this repository from GitHub and, if you agree, uv's installer
  from astral.sh.
- **`run_with_secrets`** runs the command the agent gives it, which may itself use the
  network with the secret (that is usually the point, for example `npm publish` with a
  token). Claude Code's permission prompt shows you the command first.

The OCR for the screen guard runs offline.

[PRIVACY.md](PRIVACY.md) is the full privacy policy: what is stored where, what your agent
sees and how to delete it all.

## Platform notes

<details>
<summary><b>macOS, Claude Desktop extension, Windows, Linux</b></summary>

<br>

- **macOS:** if `/plugin` or `/mcp` shows the agentblind MCP server as failed, open its
  log (the path is shown there). `uv was not found` means uv isn't installed in any of the
  places above: install it, or set `AGENTBLIND_UV` to its full path. After a failure Claude
  Code waits 15 minutes before retrying; reconnect from `/mcp` or restart Claude Code to
  retry now. The first keychain access may prompt "python wants to use your keychain":
  choose *Always Allow*. `paste_secret` needs Accessibility permission for the app running
  the agent (System Settings > Privacy & Security > Accessibility).
- **Claude Desktop extension:** if AgentBlind shows an error in Settings > Extensions, the
  first start may still be downloading Python and the dependencies: wait a minute and
  toggle it off and on. The keychain prompt names the Python that Claude Desktop's uv
  installed, and `paste_secret` needs Accessibility permission for Claude.
- **Windows:** the dialog is Windows PowerShell's credential prompt. The user-name box is
  pre-filled with the secret name, and only the password box matters. `run_with_secrets`
  runs commands in `cmd.exe`, so use `%VAR%`.
- **Linux:** uses the Secret Service (GNOME Keyring or KWallet). The dialog needs `zenity`
  or `kdialog`, and clipboard and paste need `xclip`/`xsel`/`wl-clipboard` plus `xdotool`
  (X11) or `wtype` (Wayland).

</details>

## Settings (environment variables)

<details>
<summary><b>All settings</b></summary>

<br>

| Variable | Effect |
| --- | --- |
| `AGENTBLIND_HOME` | Where the index (and the fallback vault) live. Default `~/.agentblind` |
| `AGENTBLIND_STORE=file` | Force the file vault instead of the OS keychain |
| `AGENTBLIND_PROMPT_GUARD=off` | Disable the chat-message key catcher (in Antigravity, also the conversation lock) |
| `AGENTBLIND_PRE_GUARD=off` | Disable the read guard (blocking `cat .env`, `printenv`, ...) |
| `AGENTBLIND_ENV_GUARD=off` | Don't protect `.env` files AgentBlind didn't write |
| `AGENTBLIND_PYTHON` | The Python the hooks run with, if the usual search picks the wrong one (`none` makes them use uv) |
| `AGENTBLIND_SAFE_EXIT=off` | Don't make failing Bash commands exit 0 (failed commands' output is then not redacted). Restart Claude Code after changing it |
| `AGENTBLIND_SCREEN_GUARD` | `recent` (default: after a paste or copy), `always` (every screenshot, all secrets) or `off` |
| `AGENTBLIND_SCREEN_WINDOW_MIN` | How long the guard stays on after a paste or copy. Default `60` |
| `AGENTBLIND_SCREEN_STRICT=off` | Only cover lines that match a stored secret, not unreadable or random-looking text |

</details>

## Development

<details>
<summary><b>Repository layout, tests and building the extension</b></summary>

<br>

```
.claude-plugin/plugin.json       Claude Code plugin manifest (declares the MCP server)
.claude-plugin/marketplace.json  lets the repo be added as a marketplace (Codex reads it too)
.codex-plugin/plugin.json        Codex plugin manifest: codex/mcp.json, codex/hooks.json, skills/
.antigravity-plugin/plugin.json  Antigravity plugin manifest; Antigravity reads mcp_config.json,
hooks.json, mcp_config.json      hooks.json and skills/ from the repo root
install.sh                       one-line installer for Cursor, Codex and Antigravity (installs uv if needed)
scripts/install.py               what install.sh runs: Cursor config files, Codex plugin commands,
                                 the Antigravity plugin folder
server/agentblind.py               MCP server + CLI (single uv script)
server/run-server, run-server.cmd  find uv and start the server (POSIX / Windows)
desktop/manifest.json            Claude Desktop extension manifest (.mcpb)
scripts/build_mcpb.py            builds dist/agentblind.mcpb (stdlib; needs uv and npx)
scripts/build_pypi.py            builds the PyPI package in dist/pypi/ (stdlib; needs uv)
PRIVACY.md                       privacy policy
docs/pypi.md                     the PyPI package's page
server.json                      the official MCP Registry entry
glama.json                       lets the maintainer claim the Glama listing
.claude-plugin/icon.png          icon for the Claude plugin directory listing
docs/PUBLISHING.md               where AgentBlind is listed and how a release reaches each place
lib/find-uv.sh                   where the POSIX launchers look for uv
hooks/hooks.json, hooks/guard.py prompt guard, read guard, output redaction (guard.py also
                                 has a set of modes for each other agent)
opencode/agentblind.js           OpenCode plugin: the server and the guards, for OpenCode 1 and 2
hooks/run-guard.sh               finds Python 3 or uv and runs guard.py
hooks/screen_guard.py            OCR screenshot redaction (own uv env)
lib/agentblind_common.py           shared stdlib helpers (no secret access)
lib/agentblind_shell.py            does a shell command print a .env file? (for the read guard)
skills/agentblind/SKILL.md         how the agent should handle secrets
commands/add.md, commands/list.md /agentblind:add, /agentblind:list
docs/DESIGN.md                   architecture, decisions, test status, roadmap
docs/assets/                     logo, banners, diagrams and the social preview image
tests/                           unit tests: python3 -m unittest discover -s tests
.github/workflows/tests.yml      CI: tests on Linux and macOS, plugin validation, .mcpb build
.github/workflows/release.yml    on each published release: attaches agentblind.mcpb, publishes
                                 to PyPI and to the MCP Registry
```

GitHub Actions runs the tests on Ubuntu and macOS (Python 3.10 and 3.13) for every push
and pull request, using the file store so no keychain is touched, and runs
`claude plugin validate .`. It also builds the Claude Desktop extension and the PyPI
package, starts the server from each (the packed bundle, and the wheel installed in a fresh
venv) and checks that it lists all 9 tools, and validates `server.json` with the MCP
Registry's `mcp-publisher`.

To build the extension yourself: `python3 scripts/build_mcpb.py --smoke` (needs uv and
Node's `npx`). To build the PyPI package: `python3 scripts/build_pypi.py --smoke`. There is
no `pyproject.toml` in the repo on purpose: uv would treat the plugin folder as a project
when the hooks run `guard.py`, so the script writes one at build time.

Publishing a GitHub release whose tag matches the version in `plugin.json` (for example
`v0.10.0`) attaches `agentblind.mcpb` to it, publishes the package to PyPI and updates the
MCP Registry entry. [docs/PUBLISHING.md](docs/PUBLISHING.md) has the one-time setup and the
release checklist.

</details>

## License

[MIT](LICENSE)

<p align="center">
  <img alt="" src="docs/assets/logo.svg" width="48">
</p>
