---
description: Store a secret in AgentBlind through a hidden-input dialog (the agent never sees it)
argument-hint: NAME [what it is for]
---

The user wants to store a secret in AgentBlind. Arguments: $ARGUMENTS

Take the first word as the secret NAME (convert it to UPPER_SNAKE_CASE if needed) and the
rest as its description. Call the agentblind `request_secret` tool with them and tell the user
to look for the AgentBlind dialog. Do not ask them to type the value in the chat. When the tool
returns, report the result in one line.
