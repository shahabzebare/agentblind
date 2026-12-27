---
name: agentblind
description: Use whenever a task needs an API key, token, password, private key or other credential - filling .env or config files, logging a CLI in, setting deploy secrets, or typing a key into an app or web form during computer use. Lets you wire up secrets without ever seeing their values.
---

# Handling secrets with AgentBlind

You never see secret values. You refer to each secret by NAME, and the AgentBlind
tools put the real value where it needs to go.

## Rules

- Never ask the user to paste a key, token or password into the chat, and never
  refuse a configuration task because it involves a secret: use AgentBlind.
- Never try to see a value. Don't Read or `cat` files AgentBlind wrote, don't print
  environment variables, don't read the keychain or the clipboard. Hooks block these.
- Treat every `.env` file as holding secrets, also one the project already had. Look at it with
  `view_masked` (names shown, values hidden) and change it with `write_env`, which keeps the other
  lines. Don't replace it with a new file. `.env.example` and other templates are fine to read.
- To run something with the values of a `.env` file, load it without printing it:
  `set -a; . ./.env; set +a; COMMAND`, `docker compose --env-file .env ...`, `node --env-file=.env ...`.
- `[hidden]` means AgentBlind hid a value it doesn't know. It may be harmless. If you need it, ask
  the user about that variable by name.
- `[REDACTED:agentblind:NAME]` in any output means a value was hidden from you. That
  is expected; the real value is in place. Don't try to recover it.
- Never create, Read, Edit or Write a file that holds (or will hold) a secret yourself.
  Let `write_env` or `inject_template` create it. Some agents (Claude Code) show you a
  file you have touched when it changes on disk, so touching it first would expose the value.
- Pass full file paths to AgentBlind's tools, and a `cwd` to `run_with_secrets`.

## Workflow

1. `list_secrets` to see what is stored.
2. If one is missing, `request_secret(name, description)`. A hidden-input dialog
   opens on the user's screen; tell them to look for it. If the tool says no
   dialog is available, give the user the terminal command it returns.
3. Put the secret where it is needed:

| Need | Tool |
| --- | --- |
| `.env` file | `write_env(file, {"ENV_VAR": "SECRET_NAME"}, plain={"APP_ENV": "local"})`: `plain` sets the non-secret lines, so you never edit the file |
| JSON / YAML / TOML / PHP / any config | write a template such as `config.json.agentblind` with `{{agentblind:NAME}}` placeholders, then `inject_template("config.json.agentblind")`: the output goes to `config.json`. To change it later, edit the template and inject again |
| CLI that reads env vars or stdin (gh, wrangler, docker login, vercel, curl, php artisan) | `run_with_secrets` |
| A GUI field during computer use | click the field, then `paste_secret(name)` |
| The user wants to paste it themselves | `copy_secret(name)` |

4. Check your work with `view_masked(path)` instead of reading the file.

## Naming

UPPER_SNAKE_CASE, provider plus purpose: `OPENAI_API_KEY`, `STRIPE_SECRET_KEY_LIVE`,
`DB_PASSWORD_PROD`. Reuse an existing name when it is the same credential.

## Computer use

- Click into the target field first and call `paste_secret` straight away, so focus
  doesn't move.
- After a paste or copy, AgentBlind's screen guard checks your screenshots and blacks out
  any line showing the secret (labelled "hidden by AgentBlind"). That is expected. Don't
  try to reveal it (no zooming in, selecting the text or toggling "show password").
- To confirm a paste worked, look for the black box where the field is, or check the
  app's own success state, rather than trying to read the value.

## Gotchas

- `run_with_secrets` uses cmd.exe on Windows: write `%VAR%`, not `$VAR`.
- Keep templates with placeholders committable; files holding real values must be
  gitignored. `write_env` and `inject_template` warn when they are not.
- `run_with_secrets` is not interactive. For a CLI that prompts, look for a flag
  that reads from stdin or an env var.
- While secrets are stored, a Bash command that fails still exits 0 and ends with
  `[exit code N]` on stderr. Treat that as the command failing. (This lets AgentBlind
  redact the output of failed commands too.)
- Values shorter than 8 characters are hidden by AgentBlind's own tools but not in other
  tool output. Use `view_masked` and `run_with_secrets` for those.
