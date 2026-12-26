# Publishing AgentBlind

Where AgentBlind is listed, what updates by itself, and the steps that need the maintainer's
own accounts. Store processes were checked on 2026-12-19 and again on 2026-12-26; they
change, so check the linked docs if a step doesn't match.

## Where it's listed

| Place | Name | How a new version gets there |
| --- | --- | --- |
| This repo as a plugin marketplace (Claude Code, Codex) | `agentblind@agentblind` | Automatic: users get `main` |
| GitHub release asset (Claude Desktop) | `agentblind.mcpb` | `release.yml`, on each published release |
| [PyPI](https://pypi.org/project/agentblind/) | `agentblind` | `release.yml` (trusted publishing) |
| [Official MCP Registry](https://registry.modelcontextprotocol.io/) | `io.github.shahabzebare/agentblind` | `release.yml` (GitHub OIDC) |
| [Anthropic's plugin directory](https://claude.ai/directory) (Claude Code, Cowork, chat) | `agentblind` | Not listed: needs a Verified organization (below) |
| [Glama](https://glama.ai/mcp/servers/shahabzebare/agentblind) | `shahabzebare/agentblind` | Listed and claimed; builds on each GitHub release |
| [M8ven](https://m8ven.ai/mcp/shahabzebare/agentblind) | `shahabzebare/agentblind` | Listed by M8ven itself; it grades the code on GitHub, so nothing is published there |
| Smithery | | Not available: Smithery's accounts, API keys and CLI stopped working on Oct 31 |
| mcp.so | | Not listed: submissions are paid ($69 or $99) as of 2026-12-26 |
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

Blocked for now. On 2026-12-26 the portal's **Validate** on `main` reported 8 blocking
findings. The main one: plugins with local MCP servers, command hooks or script files are
accepted only from **Verified** organizations, and AgentBlind needs all three. To ask for
that, open the [developer portal](https://claude.ai/directory/manage) > **Help and
appeals** > **Request verified** (needs a paid plan and a domain you can prove; an
Anthropic reviewer decides). Once verified, validate again and follow
[Submit your plugin](https://claude.com/docs/plugins/submit). Suggested answers for the
form's data-handling step:

- *Reads or stores personal data?* It stores secrets the user gives it (API keys, tokens,
  passwords) in the OS keychain on the user's machine, and their names, dates and the paths
  of files that use them in `~/.agentblind/index.json`. Nothing is sent to the developer or
  any AgentBlind server; there is none.
- *Sends data to services other than declared connectors?* No. uv downloads Python packages
  from PyPI (and a Python build from GitHub if needed). `run_with_secrets` runs the command
  the agent gives it, which the user approves.
- *How long is data kept?* On the user's machine until they delete it (`agentblind delete`
  or the `delete_secret` tool). The developer keeps nothing.
- *Intended for people under 18?* No, it's a developer tool.

The fake keys in `tests/` are built from pieces so the directory's secret scan doesn't
flag them.

### Glama

Glama already lists AgentBlind at
[glama.ai/mcp/servers/shahabzebare/agentblind](https://glama.ai/mcp/servers/shahabzebare/agentblind).
It is claimed: `glama.json` in the repo names `shahabzebare` as the maintainer, who manages it
by signing in to Glama with GitHub (keep that sign-in connected). The README shows Glama's badge, which
awesome-mcp-servers asks for.

### Smithery and mcp.so

Skipped: Smithery's accounts and CLI stopped working on Oct 31, and mcp.so now charges for
listings.

### Awesome lists

- [awesome-mcp-servers](https://github.com/punkpeye/awesome-mcp-servers): open a PR that
  adds this line under **Security** (keep the list's alphabetical order):

  ```
  - [shahabzebare/agentblind](https://github.com/shahabzebare/agentblind) 🐍 🏠 🍎 🪟 🐧 - Keeps secrets out of AI agent context: agents use secret names, the values stay in the OS keychain and are written to .env files, configs and commands for them. Hooks redact leaks in Claude Code, Codex, Cursor and Antigravity.
  ```

  PR title: `Add AgentBlind (secrets for agents without exposing values)`. The list asks
  for a Glama link or badge in the server's README, which this README has. Check its
  CONTRIBUTING.md for the current emoji legend first.
- [awesome-claude-code](https://github.com/hesreallyhim/awesome-claude-code): use the
  **Recommend a new resource** issue form on GitHub's website (the list doesn't take PRs).
  Category: *Hooks* (or *Tooling*). Description: the short description below.

## Icon

Use `docs/assets/logo-512.png` (512 x 512 PNG) wherever a store asks for a logo. The packages
and the MCP Registry entry carry it already. Two listings don't read it from the repo and
hold their own copy, uploaded on 2026-12-27, so upload it again there if the logo changes:

- cursor.directory: **Logo** on the listing's
  [edit page](https://grok-build.directory/plugins/agentblind/edit) (images up to 1 MB).
- Glama: **Admin > Listing > Thumbnail** on the server's page.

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
