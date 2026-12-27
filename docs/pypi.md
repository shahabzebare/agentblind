# AgentBlind

<!-- mcp-name: io.github.shahabzebare/agentblind -->

**Keep secrets out of AI agent context.** AgentBlind is an MCP server that lets AI agents set
up API keys, tokens and passwords without ever seeing them. You store each secret once, in a
hidden-input dialog or your own terminal, and it goes to your OS keychain (macOS Keychain,
Windows Credential Manager, Linux Secret Service). The agent works only with the secret's
**name**, and AgentBlind's tools put the real value where it needs to go: a `.env` file, a
config file, a command's environment, your clipboard, or the focused field during computer
use. No tool, log or error ever returns a secret value.

This package is the MCP server and the `agentblind` CLI. For Claude Code, GitHub Copilot, Codex,
Cursor, OpenCode and Antigravity, install the plugin instead: it adds guards (agent hooks) that block a key pasted
into the chat, block reading any `.env` file, and redact secrets from tool output. See the
[README](https://github.com/shahabzebare/agentblind#install).

## Use it as an MCP server

With [uv](https://docs.astral.sh/uv/), no install step is needed:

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

Or `pip install agentblind` and use `"command": "agentblind", "args": ["serve"]`.

Tools: `request_secret` (hidden dialog), `list_secrets`, `write_env`, `inject_template`,
`run_with_secrets`, `view_masked`, `copy_secret`, `paste_secret`, `delete_secret`. They take
and return secret names only. Give them full file paths: a server started by a generic MCP
client can't always tell which folder the agent works in, and it refuses a relative path
rather than write to the wrong place.

## The CLI

```bash
agentblind set OPENAI_API_KEY -d "chatbot"   # hidden prompt, value never echoed
agentblind list                              # names, dates and files that use each one
agentblind copy OPENAI_API_KEY               # clipboard, cleared after 30 s
agentblind delete OPENAI_API_KEY
agentblind doctor                            # checks keychain, dialog and clipboard
```

## Security model

AgentBlind keeps values out of what the agent reads, but it can't stop an agent that runs
arbitrary commands from finding a way to print a secret. Without the plugin's hooks, nothing
blocks a key you paste into the chat yourself. Read the
[security model](https://github.com/shahabzebare/agentblind#security-model-read-this) before
you rely on it.

No account and no telemetry: see the
[privacy policy](https://github.com/shahabzebare/agentblind/blob/main/PRIVACY.md).

MIT licensed. Source, issues and design notes:
[github.com/shahabzebare/agentblind](https://github.com/shahabzebare/agentblind).
