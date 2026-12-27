# AgentBlind privacy policy

Last updated: 2026-12-27

AgentBlind runs on your computer. It has no account, no telemetry and no server of its own,
and its developer receives none of your data.

## What it stores, and where

Everything below stays on your computer. If you set `AGENTBLIND_HOME`, that folder is used
instead of `~/.agentblind`.

| Data | Where |
| --- | --- |
| Secret values you give it (API keys, tokens, passwords) | Your OS keychain. If there is no usable keychain, or you set `AGENTBLIND_STORE=file`, `~/.agentblind/vault.json`: plain text that only your user account can read |
| Secret names, descriptions and dates, the paths of files AgentBlind wrote secrets into, the variable names used there, and keyed fingerprints used to recognise a secret in text | `~/.agentblind/index.json`. It never holds a value |
| In Antigravity only: the ids of conversations a key was pasted into, and that key's name | `~/.agentblind/antigravity-locked.json`. Entries older than 30 days are dropped the next time one is added |
| In Claude Code only: session ids, and the path of each session's environment file | `~/.agentblind/sessions/`. Files older than 30 days are deleted when a session starts |

AgentBlind also reads, without keeping a copy: files you or the agent point it at, messages and
tool output its guards check, and screenshots its screen guard checks. The screenshot check runs
offline.

## Where secret values go

Only where you or your agent send them: a file, a command's environment or input, the clipboard,
or the field that has focus. After that, that file, program or website has the value, and this
policy doesn't cover what it does with it. A clipboard history tool may keep what AgentBlind
copies.

## What your AI agent sees

AgentBlind's tools answer your agent with secret names, descriptions, dates, file paths, and
command output and file contents with the secrets hidden. Your agent sends what it reads to its
AI provider, under that provider's privacy policy. Hiding is a strong safeguard but not a
guarantee: see the [security model](README.md#security-model-read-this).

## Network use

- Installing and updating downloads AgentBlind from GitHub or PyPI. uv, which runs it, downloads
  Python packages from PyPI and, if needed, Python from GitHub. `install.sh` can download uv from
  astral.sh if you agree. These services see your IP address, as with any download, and have
  their own privacy policies.
- `run_with_secrets` runs the command your agent gives it, and that command may use the network.
- AgentBlind sends nothing else.

## Keeping and deleting your data

Your data stays until you delete it, except the Antigravity entries and Claude Code session files above. Uninstalling AgentBlind leaves your stored secrets in place.
To remove everything:

1. Delete each secret: ask your agent to, or run `agentblind delete NAME`. This removes it from
   the keychain, or from `vault.json` if that is where it is stored. `agentblind list` shows the names and the files that hold them.
2. Delete the `~/.agentblind` folder, or the folder `AGENTBLIND_HOME` names if you set it.
3. Files AgentBlind wrote, such as `.env`, still hold the values. Delete those yourself if you no
   longer need them.

## Changes and questions

Changes to this policy are made in this file, and its
[history](https://github.com/shahabzebare/agentblind/commits/main/PRIVACY.md) shows them. For
questions, open an [issue](https://github.com/shahabzebare/agentblind/issues). Issues are public,
so never put a secret in one.
