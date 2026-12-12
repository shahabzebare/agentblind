---
description: List the secrets stored in AgentBlind, with dates and where each is used (never values)
argument-hint: "[filter]"
allowed-tools: mcp__plugin_agentblind_agentblind__list_secrets
---

The user wants to see which secrets AgentBlind holds. Arguments: $ARGUMENTS

Call the agentblind `list_secrets` tool once, passing the arguments (if any) as `filter`.
Show the user its result as it is, in a code block, then add one short line only if something
needs their attention (for example a file marked "missing"). Don't call any other tool, and
don't try to find or show a secret value: the list holds names, dates and file paths only.
