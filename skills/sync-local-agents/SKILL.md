---
name: sync-local-agents
description: Audit and triage local AI coding agent providers on macOS or Ubuntu. Use when asked to
  check provider health or sync MCP configuration, personal instructions, hooks, symlinks, or skills.
---

# Sync and Triage Local AI Agents

Resolve this skill directory to its real path before following the relative links. Read the
[canonical prompt](../../prompts/sync-local-agents.md) and follow its workflow, including the
approval gate before applying any fixes. Omit optional parameters the user hasn't supplied.

Use the [audit script](../../scripts/audit-agent-providers.py) from the same checkout, even when
invoked from a different project.
