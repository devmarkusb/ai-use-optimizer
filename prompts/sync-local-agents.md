---
title: Sync and Triage Local AI Agents
type: task-prompt
purpose: Audit, triage, and safely sync local AI coding agent providers across macOS and Ubuntu
targets:
  - Codex
  - Claude Code
  - Cursor
  - Generic LLM coding agents
scope:
  - localhost
  - cross-platform
recommended-stage: periodic maintenance or after IDE restarts, tool upgrades, or config changes
---

# Sync and Triage Local AI Agents

## Context

This workstation (macOS or Ubuntu) runs multiple local AI coding agents and IDE integrations (for
example Claude Code, Claude Desktop, Cursor, Junie, OpenCode, Codex CLI, Gemini CLI, GitHub Copilot
CLI, Grok CLI, and JetBrains IDEs). Their configurations live in separate user directories and
schemas and can drift after tool upgrades, IDE restarts, or manual edits.

Optional parameters (omit if not needed):

- Canonical MCP provider: `<CANONICAL_PROVIDER>` (for example `cursor` or `claude`; if omitted, use
  servers enabled by more than half of detected MCP providers with readable inventories. Count
  missing configs as empty and exclude parse failures, Grok and JetBrains).
- Personal instructions source: `<PERSONAL_INSTRUCTIONS_PATH>` (default
  `~/cloud/config/ai/personal.md`).
- Scope filter: `<PROVIDERS>` (comma-separated subset, or all detected providers if omitted).
- Skill expectations: `<SKILLS_POLICY_PATH>` (optional local JSON mapping provider IDs to lists of
  skill folder names expected from `~/.agents/skills`).

## Goal

1. Discover every installed local AI agent provider and inspect its health read-only.
1. Surface concrete errors, parity drift, broken symlinks, invalid MCP binaries, broken hooks, and
   live-IDE overwrite hazards without leaking secrets.
1. Pause at an interactive gate with a prioritized triage table and minimal sync plan.
1. Apply only user-approved fixes safely with atomic backups, then re-verify.

## Required Workflow

### Step 1: Read-only discovery and baseline audit

1. If `scripts/audit-agent-providers.py` is available in this repo (or locally), run it first:

   ```bash
   python3 scripts/audit-agent-providers.py --json
   ```

   Pass `--canonical <CANONICAL_PROVIDER>`, `--source <PERSONAL_INSTRUCTIONS_PATH>`, or
   `--only <PROVIDERS>` when specified. Pass `--skills-policy <SKILLS_POLICY_PATH>` when supplied.
   Keep skill aliases in shared reports.

1. Treat the report as a starting point. Check skipped providers and unsupported hook forms
   manually. Compare command definitions locally for shared names without printing their contents.
   Keep the default server aliases unless the user identifies specific public names. Resolve aliases
   locally in memory and verify the target before applying a change. Never rely on alias numbers
   across runs. If a target cannot be identified safely, leave it for manual review.

1. If the script is not available, inspect detected providers manually across macOS and Ubuntu:

   - **Claude Code:** `~/.claude.json` (`mcpServers`), `~/.claude/settings.json` (`hooks`),
     `~/.claude/rules/`
   - **Claude Desktop:** `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS)
     or `${XDG_CONFIG_HOME:-~/.config}/Claude/claude_desktop_config.json` (Ubuntu)
   - **Cursor:** `~/.cursor/mcp.json` (`mcpServers`)
   - **Junie:** `~/.junie/mcp/mcp.json` (`mcpServers`), `~/.junie/config.json` (`hooks`)
   - **OpenCode:** `${XDG_CONFIG_HOME:-~/.config}/opencode/opencode.jsonc` or `opencode.json`
     (`mcp`, `instructions`)
   - **Codex CLI:** `~/.codex/config.toml` (`[mcp_servers.<name>]`, `[[hooks.SessionStart]]`)
   - **Gemini CLI:** `~/.gemini/settings.json` (`mcpServers`), `~/.gemini/GEMINI.md`
   - **Copilot CLI / Grok CLI:** `~/.copilot/mcp-config.json`, `~/.copilot/instructions/`,
     `~/.grok/AGENTS.md`
   - **JetBrains IDEs:** `~/Library/Application Support/JetBrains/*/options/llm.mcpServers.xml`
     (macOS) or `${XDG_CONFIG_HOME:-~/.config}/JetBrains/*/options/llm.mcpServers.xml` (Ubuntu)

1. Check all of the following without modifying any file:

   - **Personal instructions wiring:** verify every detected provider points to the canonical
     personal instructions file (via `scripts/wire-personal-instructions.py --check` if available).
   - **MCP inventory and parity:** compare enabled MCP server names across providers.
   - **MCP binary health:** verify every local stdio `command` resolves to an existing executable.
   - **JetBrains MCP toggles and live-IDE hazard:** check `<option name="enabled" value="..."/>` in
     every `llm.mcpServers.xml` and check whether the corresponding JetBrains IDE process is
     currently running.
   - **Symlink and hook health:** scan provider config directories for broken symlinks and verify
     hook script targets exist and are executable.
   - **User-level skill inventory:** check direct skill folders in `~/.agents/skills` and each
     supported provider's user-level locations. Report broken skill links, missing `SKILL.md` files,
     and same-named folders that resolve to different packages within one provider. If a skill
     policy was supplied, report missing expected skills in the shared source or the provider's
     locations. Verify actual discovery in the provider's skill list when relevant.

### Step 2: Triage and interactive gate

1. Classify every finding by severity:
   - **Error (broken / blocking):** config parse errors, broken symlinks, missing or non-executable
     MCP command binaries, disabled JetBrains MCP entries, missing hook executables, unwired
     personal instructions.
   - **Warning (drift / manual follow-up):** MCP servers present in the baseline or canonical
     provider but missing in another detected provider, disabled non-JetBrains MCP servers, missing
     skills or skill name collisions, providers needing manual UI action (for example Codex `/hooks`
     trust or IDE MCP settings).
   - **Live-IDE hazard:** any proposed XML change while the IDE is running or closure is
     unconfirmed. Both `no_match` and `unknown` leave closure unconfirmed. JetBrains IDEs can
     overwrite `llm.mcpServers.xml` with in-memory state on quit.
1. Present the triage table and proposed minimal fix plan.
1. **STOP HERE:** Ask the user which fixes to apply. Do not edit, symlink, or delete any file until
   the user explicitly approves.

### Step 3: Apply approved fixes safely

For each user-approved item:

1. **Back up first:** create a timestamped backup before modifying any existing config file, and
   write atomically (temp file + rename) preserving file permissions.
1. **Use existing repo scripts when applicable:** run `scripts/wire-personal-instructions.py` with
   `--only` limited to approved wiring providers and the original `--source` if specified. Preview
   with `--dry-run` using the same options and stop if any change exceeds approval.
1. **Respect provider schemas:** preserve unrelated keys, comments where possible, and each
   provider's exact schema (`mcpServers` JSON vs OpenCode `mcp` vs Codex TOML `[mcp_servers.<name>]`
   vs JetBrains `llm.mcpServers.xml`).
1. **Respect JetBrains live-IDE hazard:** use the IDE's MCP settings UI for a running IDE. Before
   editing `llm.mcpServers.xml` directly, independently confirm that the matching IDE finished
   quitting, for example by observing its exit or asking the user to confirm closure. Recheck
   immediately before writing. A negative process search alone cannot establish closure. If a
   matching process is present or closure remains uncertain, leave XML untouched and report the
   manual step. Re-verify after restart.
1. **Never fabricate credentials:** if syncing an MCP server that requires `env` secrets, copy the
   server block directly from the user's chosen local canonical config file on disk without printing
   secret values to chat or logs.

### Step 4: Post-sync verification

1. Repeat the Step 1 audit with the same scope, canonical provider, instructions source, and skill
   expectations. Use the same manual checks if the script is unavailable.
1. Confirm valid JSON/JSONC, TOML, and XML syntax for every modified file.
1. Report the final state and explicitly list any manual post-restart checks remaining (for example
   restarting a JetBrains IDE and confirming `enabled="true"` persisted, or running `/hooks` in
   Codex).

## Available Tools

- Local shell and Python 3.9+ (`scripts/audit-agent-providers.py`,
  `scripts/wire-personal-instructions.py` when present).
- File read/write tools for local user config directories on macOS and Ubuntu.

## Rules

- **Never print, log, summarize, or commit secrets:** never echo API tokens, passwords, auth
  headers, or `env` values from any local config file.
- **Read-only until approved:** never mutate any file before the Step 2 interactive gate.
- **Never delete user configs or backups** unless explicitly asked.
- **Never modify files managed by other tools** (for example `~/.claude/CLAUDE.md` or
  `~/.codex/AGENTS.md`) when a non-invasive mechanism exists.
- **Distinguish macOS and Ubuntu paths:** use `~/Library/Application Support/...` on macOS and
  `${XDG_CONFIG_HOME:-~/.config}/...` on Ubuntu.
- **Stop early on ambiguity:** if two providers define conflicting commands for the same MCP server
  name, report the conflict and ask which one is authoritative instead of guessing.

## Output Format

### Step 1 & 2: Triage report

- **Host:** OS (`macOS` / `Ubuntu`) and detected providers
- **Personal instructions:** wired count and any unwired providers
- **User-level skill inventory:** shared source, checked provider locations, and skill findings
- **MCP parity matrix:** provider vs configured MCP servers (aliases or public names,
  enabled/disabled, binary status only — zero secrets)
- **Triage table:**

| Severity | Category | Provider | Finding | Proposed Fix |
| -------- | -------- | -------- | ------- | ------------ |
| ...      | ...      | ...      | ...     | ...          |

Followed by the interactive confirmation prompt.

### Step 3 & 4: Execution & verification summary

- **Changes applied:** sanitized paths, safe backup identifiers, and what changed
- **Verification result:** output summary from re-running the audit
- **Manual follow-ups:** IDE restarts, UI toggles, or hook trust steps still required

## Quality Bar

- Zero secret values, tokens, or credentials appear anywhere in output.
- Every finding is backed by direct file or process inspection on localhost.
- JetBrains running-IDE overwrite hazards are flagged before any XML edit.
- All modified configs are backed up, atomically written, and re-validated after editing.
