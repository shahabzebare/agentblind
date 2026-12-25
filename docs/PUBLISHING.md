# Publishing AgentBlind

Where AgentBlind is listed, what updates by itself, and the steps that need the maintainer's
own accounts. Store processes were checked on 2026-12-19; they change, so check the linked
docs if a step doesn't match.

## Where it's listed

| Place | Name | How a new version gets there |
| --- | --- | --- |
| This repo as a plugin marketplace (Claude Code, Codex) | `agentblind@agentblind` | Automatic: users get `main` |
| GitHub release asset (Claude Desktop) | `agentblind.mcpb` | `release.yml`, on each published release |
| [PyPI](https://pypi.org/project/agentblind/) | `agentblind` | `release.yml` (trusted publishing) |
| [Official MCP Registry](https://registry.modelcontextprotocol.io/) | `io.github.shahabzebare/agentblind` | `release.yml` (GitHub OIDC) |
| [Anthropic's plugin directory](https://claude.ai/directory) (Claude Code, Cowork, chat) | `agentblind` | Tracks `main` once submitted; the push webhook triggers a scan |
| [Smithery](https://smithery.ai/) | `shahabzebare/agentblind` | Manual: upload the new `.mcpb` |
| [Glama](https://glama.ai/mcp/servers) | from the GitHub repo | Reads the repo |
| [mcp.so](https://mcp.so/) | from the GitHub repo | Reads the repo |
| Awesome lists | links to the repo | Nothing to update |

Anthropic's directory no longer takes desktop extensions (`.mcpb`): a local MCP server is
listed by submitting the plugin bundle, which is what the directory steps below do.

## Each release

1. Raise the version in `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json`,
   `.antigravity-plugin/plugin.json`, `desktop/manifest.json` and `server.json` (twice: the
   top-level `version` and the PyPI package's). The tests fail until they all agree.
2. Merge to `main`.
3. On GitHub, **Releases > Draft a new release**, create tag `vX.Y.Z` on `main`, and
   **Publish release**. `release.yml` then attaches `agentblind.mcpb`, publishes to PyPI and
   updates the MCP Registry. Watch it under **Actions**.
4. Smithery: publish the new `.mcpb` (below).

`release.yml` can be re-run by hand (**Actions > Release > Run workflow**, with the tag):
files already on PyPI and an identical registry entry are skipped.

## One-time setup

### PyPI (before the first release)

1. Sign in at [pypi.org](https://pypi.org/) (create the account and turn on 2FA if needed).
2. Open [Your account > Publishing](https://pypi.org/manage/account/publishing/) and add a
   **pending publisher** under **GitHub**:
   - PyPI Project Name: `agentblind`
   - Owner: `shahabzebare`
   - Repository name: `agentblind`
   - Workflow name: `release.yml`
   - Environment name: `pypi`
3. Optional: in the repo's **Settings > Environments**, open `pypi` (it appears after the
   first run, or create it) and add yourself as a required reviewer, so each PyPI upload
   waits for your approval.

The first release creates the project on PyPI. No token is stored anywhere.

### MCP Registry

Nothing to set up: `release.yml` signs in with the workflow's GitHub OIDC token, which
proves the `io.github.shahabzebare/` namespace, and the registry checks the
`mcp-name: io.github.shahabzebare/agentblind` line in the PyPI README (`docs/pypi.md`).
To publish by hand instead: `mcp-publisher login github`, then `mcp-publisher publish`.

### Anthropic's plugin directory

Needs a Pro, Max, Team or Enterprise plan and your GitHub account connected on claude.ai.
Docs: [Submit your plugin](https://claude.com/docs/plugins/submit),
[pre-submission checklist](https://claude.com/docs/plugins/pre-submission-checklist).

1. Open the [developer portal](https://claude.ai/directory/manage), **Submit new >
   Plugin bundle**.
2. Source: repository `shahabzebare/agentblind`, plugin path empty, branch empty (`main`).
   **Validate**, and fix anything marked **Blocking**. Expect reviewer holds: the server and
   hooks start through shell scripts that run `uv`, which the validator can't follow.
3. Listing details come from `plugin.json`, `.claude-plugin/icon.png` and the README.
4. Data handling (suggested answers):
   - *Reads or stores personal data?* It stores secrets the user gives it (API keys,
     tokens, passwords) in the OS keychain on the user's machine, and their names, dates
     and the paths of files that use them in `~/.agentblind/index.json`. Nothing is sent to
     the developer or any AgentBlind server; there is none.
   - *Sends data to services other than declared connectors?* No. uv downloads Python
     packages from PyPI (and a Python build from GitHub if needed). `run_with_secrets` runs
     the command the agent gives it, which the user approves.
   - *How long is data kept?* On the user's machine until they delete it
     (`agentblind delete` or the `delete_secret` tool). The developer keeps nothing.
   - *Intended for people under 18?* No, it's a developer tool.
5. Compliance: check the contact email, tick the four acknowledgements.
6. Review and submit: keep **GitHub push webhook**, then **Set up push updates** on the
   next page (needs admin on the repo).

### Smithery

Smithery lists local servers from an uploaded `.mcpb`
([docs](https://smithery.ai/docs/build/publish)). Sign in at smithery.ai with GitHub, then
download `agentblind.mcpb` from the latest release and run:

```bash
npx -y @smithery/cli@latest login
npx -y @smithery/cli@latest mcp publish ./agentblind.mcpb -n shahabzebare/agentblind
```

(`npx -y @smithery/cli@latest --help` lists the commands if they've changed.)

### Glama

Open [glama.ai/mcp/servers](https://glama.ai/mcp/servers), sign in with GitHub, **Add
Server**, and give `https://github.com/shahabzebare/agentblind`. Then use **Claim** on the
listing: `glama.json` in the repo names `shahabzebare` as the maintainer.

### mcp.so

Open [mcp.so/submit](https://mcp.so/submit), enter `https://github.com/shahabzebare/agentblind`,
check the name, description and tools it reads, and submit. Listings go live after review.

### Awesome lists

- [awesome-mcp-servers](https://github.com/punkpeye/awesome-mcp-servers): open a PR that
  adds this line under **Security** (keep the list's alphabetical order):

  ```
  - [shahabzebare/agentblind](https://github.com/shahabzebare/agentblind) 🐍 🏠 🍎 🪟 🐧 - Keeps secrets out of AI agent context: agents use secret names, the values stay in the OS keychain and are written to .env files, configs and commands for them. Hooks redact leaks in Claude Code, Codex, Cursor and Antigravity.
  ```

  PR title: `Add AgentBlind (secrets for agents without exposing values)`. Check the list's
  CONTRIBUTING.md for the current emoji legend and any Glama requirement first.
- [awesome-claude-code](https://github.com/hesreallyhim/awesome-claude-code): use the
  **Recommend a new resource** issue form on GitHub's website (the list doesn't take PRs).
  Category: *Hooks* (or *Tooling*). Description: the short description below.

## Listing copy

**Short (100 characters max):** Keep secrets out of AI agent context: agents use secret
names, never values. OS keychain.

**One line:** Let AI agents set up API keys without ever seeing them.

**Long:** AgentBlind lets coding and computer-use agents (Claude Code, Codex, Cursor,
Antigravity, Claude Desktop and any MCP client) set up API keys, tokens and passwords
without the value entering the model's context. You store each secret once, in a
hidden-input dialog or your own terminal, and it goes to your OS keychain. The agent works
only with the secret's name: AgentBlind's tools write it to a `.env` file, fill a config
template, run a command with it, put it on the clipboard or paste it into the focused field.
No tool, hook, log or error ever returns a value. In agents with hooks, guards block a key
pasted into the chat, block `cat .env` and similar reads, redact stored secrets from any
tool output, and black secrets out of screenshots during computer use.

**Tags:** secrets, api-keys, security, keychain, env, mcp, claude-code, codex, cursor,
antigravity, computer-use, devtools.
