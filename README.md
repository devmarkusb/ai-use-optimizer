# AI Use Optimizer

[![CI](https://github.com/devmarkusb/ai-use-optimizer/actions/workflows/ci.yml/badge.svg)](https://github.com/devmarkusb/ai-use-optimizer/actions/workflows/ci.yml)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit&logoColor=white)](https://github.com/devmarkusb/ai-use-optimizer/blob/main/.pre-commit-config.yaml)
[![Dependabot](https://img.shields.io/badge/dependabot-enabled-025e8c?logo=dependabot&logoColor=white)](https://github.com/devmarkusb/ai-use-optimizer/blob/main/.github/dependabot.yml)
[![Security](https://img.shields.io/badge/security-gitleaks%20%7C%20pip--audit%20%7C%20zizmor-6e4c7b)](https://github.com/devmarkusb/ai-use-optimizer/blob/main/.github/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)

Reusable prompts for working with LLMs. Top-level files under `prompts/` are meant to be pasted
as-is; archived research prompts live under `prompts/archived/`. This README adds chooser notes only
where helpful. Licensed under the [MIT License](./LICENSE).

## Contents

- [Introduction](#introduction)
- [Development](#development)
- [OpenCode Auto Model setup](#opencode-auto-model-setup)
- [Personal instructions wiring](#personal-instructions-wiring)
- [Local agent provider audit](#local-agent-provider-audit)
- [Tools](#tools)
- [Prompt style guide](#prompt-style-guide)
- [Prompt Style Fit](#prompt-style-fit)
- [Prompt Architect](#prompt-architect)
- [Interview Me](#interview-me)
- [Focused reviewers](#focused-reviewers)
- [Explain Code](#explain-code)
- [Explain Code Change to Public](#explain-code-change-to-public)
- [AI Repo Setup](#ai-repo-setup)

## Introduction

Practical helpers for ChatGPT, Claude, Cursor, Codex, Gemini, or your own automation—not one-off
viral tricks. New prompts can be added without rewriting the repo.

## Development

Markdown in `README.md`, `AGENTS.md`, `CLAUDE.md`, `promptfill/README.md`, and `prompts/**/*.md`
uses a **100-column** wrap and lint via [pre-commit](https://pre-commit.com) (local on commit and in
CI).

**Prerequisites:** [uv](https://docs.astral.sh/uv/) (`brew install uv` on macOS).

```bash
uv sync
uv run pre-commit install
uv run pre-commit run --all-files   # check or fix
```

`mdformat` reflows prose; `markdownlint-cli2` enforces `.markdownlint-cli2.jsonc`. See
`.pre-commit-config.yaml` and `.mdformat.toml`.

**CI** (`.github/workflows/ci.yml`): pre-commit (Markdown, gitleaks, actionlint), lychee link check,
README prompt index guard, **promptfill** pytest (`promptfill/`), pip-audit (root and promptfill),
zizmor. Dependabot (`.github/dependabot.yml`) proposes weekly GitHub Actions and uv dependency
updates (root dev tools and `promptfill/`). Required checks on `main`, and why CI does not
auto-merge those pull requests, are in [`.github/workflows/README.md`](.github/workflows/README.md).

**promptfill** (`promptfill/`): CLI to pick a prompt, fill `<PLACEHOLDER>` values, and copy the
rendered text to the clipboard (Espanso-friendly). See `promptfill/README.md`. From `promptfill/`:
`uv sync && uv run pytest`.

## OpenCode Auto Model setup

`scripts/setup-opencode-auto-model.py` configures the MIT-licensed
[`opencode-auto-model`](https://github.com/vimtor/opencode-plugins/tree/main/packages/opencode-auto-model)
plugin for OpenCode V2 2.0.31 or later. The virtual `router/auto` model chooses a model and
reasoning variant on a session's first prompt, then keeps that selection to preserve the prompt
cache. Routing adds one decision call per new session.

The default allowlist uses models available to the current OpenCode Go setup:

| Tier     | Model reference                  | Intended work                                                   |
| -------- | -------------------------------- | --------------------------------------------------------------- |
| Light    | `opencode-go/gpt-6-luna#low`     | Questions, search, explanations, and small mechanical edits     |
| Standard | `opencode-go/kimi-k3.1-pro#high` | Routine implementation, tests, focused refactors, and debugging |
| Deep     | `opencode-go/kimi-k3.1-pro#max`  | Architecture, subtle bugs, security-sensitive or ambiguous work |

Standard is the fallback, and GPT-6 Luna Low is the decider. Before running the script on another
Ubuntu or macOS machine, connect OpenCode Go and check that `/models` offers every reference. Python
3.9 or later is required only for setup.

```bash
python3 scripts/setup-opencode-auto-model.py --dry-run
python3 scripts/setup-opencode-auto-model.py
```

The script updates `${XDG_CONFIG_HOME:-~/.config}/opencode/opencode.jsonc` (or an existing
`opencode.json`). It preserves unrelated settings and plugin entries, normalizes JSONC formatting,
and creates a timestamped backup before changing an existing file. OpenCode watches the config and
loads new plugins automatically; do not restart OpenCode just to apply the change. New sessions
default to **Auto**. In an existing session, run `/models` and select **Auto**.

To use another provider, pass exact IDs and supported variants from `/models`:

```bash
python3 scripts/setup-opencode-auto-model.py \
  --light 'provider/fast-chat#low' \
  --standard 'provider/coding-model#medium' \
  --deep 'provider/reasoning-model#high' \
  --decider 'provider/fast-chat#low'
```

The fallback defaults to `--standard`; override it with `--fallback`. Add
`--config /path/to/opencode.jsonc` to update a nonstandard file. Use only chat models that support
the required agent tools.

Routing occurs once per session, not after every prompt. Re-select **Auto** to route the next prompt
again, at the cost of resetting the prompt cache. The first prompt and candidate descriptions go to
the decider provider, so review its data policy for sensitive work. Override the model manually for
known difficult tasks. `router/auto` is virtual: operations that run a session before its first
prompt need a concrete model instead. Subagents skip routing and inherit the parent model unless
their agent or subagent call selects another model.

## Personal instructions wiring

`scripts/wire-personal-instructions.py` makes `~/cloud/config/ai/personal.md` — a stable,
Nextcloud-synced path on macOS and Ubuntu — part of every detected AI agent's global instructions,
like a global `AGENTS.md`. It uses each provider's least invasive supported mechanism, so content is
never duplicated and files managed by other tools (for example `~/.claude/CLAUDE.md` or
`~/.codex/AGENTS.md`) are never modified:

| Provider          | Mechanism                                                              |
| ----------------- | ---------------------------------------------------------------------- |
| Claude Code       | Symlink `~/.claude/rules/personal.md`                                  |
| OpenCode          | `instructions` entry in `opencode.jsonc`                               |
| Codex CLI         | `SessionStart` hook in `~/.codex/config.toml` that reads the file live |
| Junie             | `UserPromptSubmit` hook (once per session) plus a small helper script  |
| Gemini CLI        | Symlink `~/.gemini/GEMINI.md`, or `@import` if the file already exists |
| Grok CLI / Cursor | Symlink `~/.grok/AGENTS.md`                                            |
| Copilot CLI       | Symlink `~/.copilot/instructions/personal.md`                          |

```bash
python3 scripts/wire-personal-instructions.py --dry-run # show the plan
python3 scripts/wire-personal-instructions.py             # apply (timestamped backups first)
python3 scripts/wire-personal-instructions.py --check     # exit non-zero if anything is unwired
python3 scripts/wire-personal-instructions.py --remove    # undo wiring done by this script
python3 scripts/wire-personal-instructions.py --copy      # copy for paste-only UIs
```

Detected providers (binary on `PATH` or config directory present) are wired; others are skipped.
JSON and TOML edits are atomic and backed up, and re-running the script is always safe. Codex needs
a one-time `/hooks` review to trust the new hook — Codex skips untrusted hooks. Junie's hook fires
in the interactive TUI only; batch tasks do not receive the file. Tools without a file mechanism
(Cursor IDE, JetBrains AI Assistant, desktop apps) can be fed the content via `--copy`.

Full runs also make `~/.ai`, `~/.agent`, and `~/.agents` resolve to the same directory. If any
already resolve to a directory, the script links the missing names to that directory. On a fresh
setup, it creates `~/.agents` as the real directory and links the other two names to it. If existing
paths point to different directories or a path is invalid, the script reports the conflict and
preserves the paths.

Full runs link each skill in `skills/` and `skills/vendor/<publisher>/` into `~/.agents/skills/`.
Duplicate names in the checkout are reported and skipped. Then they link the direct skill folders in
`~/.agents/skills/` into `~/.claude/skills/` and `~/.cursor/skills/`, including shared skills
installed outside this checkout. An entry that already resolves to the same skill counts as
installed. If a same-name file, directory, or different symlink is present, the script reports it
for review, preserves it, and continues linking the other skills. Conflicts produce a nonzero exit
status.

`--check` and `--dry-run` cover aliases and skill links. `--only` and `--remove` apply to provider
wiring.

## Local agent provider audit

`scripts/audit-agent-providers.py` is a read-only, cross-platform (macOS and Ubuntu) health check
for all detected local AI agent providers (Claude Code, Claude Desktop, Cursor, Junie, OpenCode,
Codex CLI, Gemini CLI, GitHub Copilot CLI, Grok CLI, and JetBrains IDEs). It uses only the Python
3.9+ standard library and never prints or emits secrets, tokens, or `env` values.

It checks:

- Personal instructions wiring (delegating to `scripts/wire-personal-instructions.py --check`)
- User-level skill inventory, optionally checked against per-provider expectations
- MCP server inventory, parity drift, disabled entries, and local stdio binary health
- JetBrains `options/llm.mcpServers.xml` toggles and live-IDE process warnings (flagging when a
  running IDE could overwrite XML edits on quit)
- Broken symlinks across provider config directories and hook executable health (Junie, Claude Code)

```bash
python3 scripts/audit-agent-providers.py                        # human-readable audit
python3 scripts/audit-agent-providers.py --canonical cursor     # check MCP parity against Cursor
python3 scripts/audit-agent-providers.py --strict               # exit non-zero on warnings too
python3 scripts/audit-agent-providers.py --check-upstream       # compare vendored pins with GitHub
python3 scripts/audit-agent-providers.py --json                 # machine-readable report (no secrets)
python3 -m unittest discover -s scripts                         # test scripts and verify vendored trees offline
```

Only `--check-upstream` contacts GitHub. It compares the
[vendored skill pins](skills/vendor/mattpocock/SOURCE.md) with the upstream default branch. Changed
or missing packages and failed checks produce warnings. The check never updates files or sends the
local skill inventory.

By default, the baseline includes servers enabled by more than half of detected MCP providers.
Missing configurations count as empty. Parse failures, Grok and JetBrains are excluded.

Reports use aliases such as `server-1` for MCP names. Each alias identifies the same name across
providers within one run. Aliases can change between runs. To display a known public name, pass
`--public-server jbcontext`. Repeat the flag for additional public names. Never pass a secret.
Reports omit hook event names, symlink paths and absolute config roots. The JSON `command` field is
always null.

JetBrains `ide_process_status` reports `running`, `no_match` or `unknown`. Only a match sets
`ide_running` to true. Otherwise it is null. A process snapshot cannot confirm that an IDE has
closed. Use the IDE settings UI or independently confirm closure before editing XML.

On Python 3.9 and 3.10 the Codex check reads simple MCP tables only. Use Python 3.11+ for full TOML
parsing.

Pair it with `prompts/sync-local-agents.md` when you want an agent to triage drift and safely apply
approved fixes. The [`sync-local-agents` skill](skills/sync-local-agents/SKILL.md) loads that same
prompt from this checkout when installed as a symlink.

The [`resolve-merge-conflicts` skill](skills/resolve-merge-conflicts/SKILL.md) loads the workflow
from `prompts/resolve-merge-conflicts.md` in the same way.

The [`interview-me` skill](skills/interview-me/SKILL.md), the
[`research-orchestration-mode` skill](skills/research-orchestration-mode/SKILL.md), and the
[focused reviewer skills](#focused-reviewers) use the same setup.

Prefer Anthropic's
[`skill-creator`](https://github.com/anthropics/skills/tree/main/skills/skill-creator) when creating
skills or when existing skills need fixes or optimization. It's especially useful for complex
workflows where you want to test realistic requests, compare outputs across revisions, or refine
when the skill triggers.

### User-level skill inventory

The audit lists direct skill folders containing a regular `SKILL.md` under `~/.agents/skills` and
the user-level locations for detected providers. To check for missing skills, pass a local JSON file
with provider IDs as keys and expected skill folder names as values. For example:

```json
{
  "codex": ["code-review", "tdd"],
  "claude": ["code-review"],
  "cursor": ["tdd"]
}
```

```bash
python3 scripts/audit-agent-providers.py --skills-policy /path/to/skills.json --show-skill-names
```

Each expected skill must exist in the shared source and be present by folder name in one of the
provider's checked locations. Policy entries also select providers whose installations weren't
detected. Use `--only` to limit the providers checked. The policy lists minimum expectations.
Providers that discover the shared directory can see additional skills there.

| Provider IDs                 | Checked user-level locations                                                                                |
| ---------------------------- | ----------------------------------------------------------------------------------------------------------- |
| `claude`, `cursor`           | `~/.claude/skills` and `~/.cursor/skills`, respectively                                                     |
| `codex`                      | `~/.agents/skills`                                                                                          |
| `copilot`, `gemini`, `junie` | The provider's own `~/.<provider>/skills` and `~/.agents/skills`                                            |
| `grok`                       | `~/.grok/skills`, `~/.claude/skills`, and `~/.agents/skills`                                                |
| `opencode`                   | `$XDG_CONFIG_HOME/opencode/skills` (defaults under `~/.config`), `~/.claude/skills`, and `~/.agents/skills` |

Broken directory or `SKILL.md` symlinks are errors. Missing expected skills, package folders without
a regular `SKILL.md`, and same-named folders pointing to different packages are warnings. Links to
the same package count as one for collision checks. The audit checks folder names and file presence.
Workspace, nested, plugin, built-in, synced, and custom locations and runtime enablement are outside
this check.

Both output formats alias skill names by default. Use `--show-skill-names` for local diagnosis. The
inventory omits skill contents, link targets, and absolute paths.

## Tools

Pick by goal; paste the prompt file. **More** links to short README notes when they exist (not a
second copy of the prompt).

| You want to…                                                                                                | Prompt                                                           | More                                                            |
| ----------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------- | --------------------------------------------------------------- |
| Improve wording before you send a request                                                                   | `prompts/prompt-architect.system.md`                             | [Prompt Architect](#prompt-architect)                           |
| Bring a raw new prompt into this repo's style without bloating it                                           | `prompts/prompt-style-fit.md`                                    | [Prompt Style Fit](#prompt-style-fit)                           |
| Pause an uncertain agent and run dependency-aware clarification rounds                                      | `prompts/interview-me.md`                                        | [Interview Me](#interview-me)                                   |
| Rethink a hard problem via multiple formal representations                                                  | `prompts/find-the-right-representation.md`                       | —                                                               |
| Solve a difficult problem systematically with Polya-style heuristics                                        | `prompts/how-to-solve-it.md`                                     | —                                                               |
| Shorten scoped prose or code (one file/selection) without changing meaning or behavior                      | `prompts/shorten-and-simplify.md`                                | —                                                               |
| Re-explain confusing material from the likely missing prerequisite idea                                     | `prompts/dont-understand.md`                                     | —                                                               |
| Build and verify a purpose-scoped mental model of unfamiliar material                                       | `prompts/help-me-learn.md`                                       | —                                                               |
| Audit an AI agent session's visible context, tools, and context boundaries                                  | `prompts/agent-info.md`                                          | —                                                               |
| Ground factual answers in cited sources, uncertainty, and contradicting evidence                            | `prompts/sources-please.md`                                      | —                                                               |
| Sanity-check a conversation for unsupported claims, contradictions, sycophancy, and overconfidence          | `prompts/verify.md`                                              | —                                                               |
| Check a stated model by solving independently, then naming its errors and gaps                              | `prompts/correct-me-if-i-am-wrong.md`                            | —                                                               |
| Review a branch read-only in one quick pass for concrete pre-merge risks                                    | `prompts/code-review-quick.md`                                   | [Focused reviewers](#focused-reviewers)                         |
| Audit a branch for real correctness bugs, read-only or fixing clear ones                                    | `prompts/code-review-correctness.md`                             | [Focused reviewers](#focused-reviewers)                         |
| Review a branch read-only for time, memory, and other resource costs with their tradeoffs                   | `prompts/code-review-performance.md`                             | [Focused reviewers](#focused-reviewers)                         |
| Review a branch read-only for tech debt that makes future changes harder                                    | `prompts/code-review-maintainability.md`                         | [Focused reviewers](#focused-reviewers)                         |
| Review a branch read-only for exploitable weaknesses, each with its attack path                             | `prompts/code-review-security.md`                                | [Focused reviewers](#focused-reviewers)                         |
| Understand unfamiliar code or a pull request: short overview, then answer my questions until I can judge it | `prompts/explain-code.md`                                        | [Explain Code](#explain-code)                                   |
| Write a public walkthrough of a branch and record simplifications found while explaining                    | `prompts/explain-code-change-to-public.md`                       | [Explain Code Change to Public](#explain-code-change-to-public) |
| Add or normalize agent config in an existing repo (`AGENTS.md`, Cursor rules, Claude Code, MCP)             | `prompts/ai-repo-setup.md`                                       | [AI Repo Setup](#ai-repo-setup)                                 |
| Audit, triage, and safely sync local AI agent providers (MCP, hooks, symlinks, instructions)                | `prompts/sync-local-agents.md`                                   | [Local agent provider audit](#local-agent-provider-audit)       |
| Bootstrap a new codebase from an empty or nearly empty repo                                                 | `prompts/project-start.md`                                       | —                                                               |
| Communicate through you as a neutral intermediary between two conflicting parties                           | `prompts/conflict-mediation.md`                                  | —                                                               |
| Sweep and merge green PRs, triage blockers, and update or fix selected PRs across repositories              | `prompts/maintain-my-ci-runs.md`                                 | —                                                               |
| Diagnose and fix failing CI runs on default branches across repositories                                    | `prompts/fix-my-failing-ci-runs.md`                              | —                                                               |
| Resolve an in-progress git merge or rebase conflict with minimal, verified changes                          | `prompts/resolve-merge-conflicts.md`                             | —                                                               |
| Trim a messy diff to the smallest coherent patch that still achieves the intended change                    | `prompts/cleanup-code-changes.md`                                | —                                                               |
| Diagnose whether a large implementation can be replaced by a smaller coherent design                        | `prompts/simplify-large-code-changes.md`                         | —                                                               |
| Find accidental complexity in a large repository or changeset by separating independent concerns            | `prompts/simplify-large-code-changes-inspired-by-6-questions.md` | —                                                               |
| Plan a large uncertain effort as a map of decision tickets before execution                                 | `prompts/wayfinder.md`                                           | —                                                               |
| Run an unattended overnight investigation and get a dense morning report                                    | `prompts/overnight-sleep.md`                                     | —                                                               |
| Act as orchestrator only: delegate subtasks to subagents and assemble their results                         | `prompts/orchestration-mode.md`                                  | —                                                               |
| Explore a research idea with orchestrated subagents, deterministic checks, critique, and checkpoints        | `prompts/research-orchestration-mode.md`                         | —                                                               |

Greenfield: run `prompts/project-start.md` first; use `prompts/ai-repo-setup.md` after the repo has
real tooling. Architect shapes *prompts*; Interview Me pauses an active agent to extract missing
intent or context; AI Repo Setup shapes *repo agent config*.

## Prompt style guide

Use when adding or updating prompts in `prompts/`.

- Files: `<slug>.md` (task) or `<slug>.system.md` (system/meta). No `.prompt.md` suffix.
- YAML front matter: `title`, `type`, `purpose`, `targets`, `scope`; optional `version`,
  `last-reviewed`, `recommended-stage` when useful.
- H1 matches `title`; prefer sections such as `Context`, `Goal`, `Task`, `Instructions`,
  `Required Workflow`, `Rules`, `Output Format`, `Deliverables`, and `Quality Bar`.
- Short, direct instructions; concrete `Use`, `Avoid`, `Do not` over persona language.
- Explicit constraints: inputs, outputs, limits, stop conditions, safety, success criteria,
  verification.
- Self-contained and pasteable—no README required to run a prompt.
- No generic boilerplate, unsupported claims, hidden chain-of-thought, or tricks without a real
  failure mode.
- On add/rename of a first-class prompt: add a row to **Tools** with literal `prompts/<slug>.md` (or
  `.system.md`). CI fails if a top-level prompt file is not indexed.
- README **More** sections only for chooser disambiguation or repo-specific notes—never duplicate
  the prompt body.

## Prompt Style Fit

`prompts/prompt-style-fit.md` normalizes a rough prompt file that already lives in this repo. It is
for repo fit, not for broad prompt redesign.

Use the [`prompt-style-fit` skill](.agents/skills/prompt-style-fit/SKILL.md) from this repository.
Its entry point lives in the project's `.agents/skills/`, with a project-local alias under
`.claude/skills/` for Claude Code. The global wiring script installs packages from `skills/`.

Use it after adding a raw file under `prompts/`:

```text
@prompts/<new-prompt>.md @prompts/prompt-style-fit.md
```

The workflow tells the agent to read the target file, this README's style guide, and a few nearby
prompts; keep the final prompt compact; update the Tools row; and run the focused Markdown and path
checks.

## Prompt Architect

`prompts/prompt-architect.system.md` improves the *prompt* you paste elsewhere, not the original
task. The file is self-contained (**Starter response**, **Intake behavior**, **Operating modes**).

**Use** when a prompt has a fuzzy goal, weak structure, or unclear success criteria. **Skip** when
the prompt is final and you want execution, or for repo agent layout
([AI Repo Setup](#ai-repo-setup)).

Paste or **@** the file (system or first message in Cursor); use the starter form or a rough
request. Optional: `.cursor/rules/prompt-architect.mdc`.

**Maintenance:** review the file every 1–3 months or after a major model release; prefer small
edits, `CHANGELOG.md`, and provider-backed changes—not viral prompt tricks.

## Interview Me

`prompts/interview-me.md` pauses an agent after a difficult task, confidence wobble, or circular
debugging session and makes it interview the user through dependency-aware clarification rounds.

**Use** when an agent says it is done but you suspect it misunderstood the goal, missed context,
made unverified assumptions, optimized for the wrong process or tradeoff, or needs user answers
before continuing. **Skip** when you want a separate transcript sanity check ([Verify](#tools)),
branch code review with adversarial defense ([Code Review](#tools)), or prompt rewriting
([Prompt Architect](#prompt-architect)).

Paste the file into the active agent session after your challenge, for example: "Are you really
confident? This took a long time. If you are missing context or have open questions, ask me now."
Answer each round until the agent says shared understanding is reached, then confirm before asking
it to continue.

## Focused reviewers

Four reviewers each examine the current branch through one lens, so their findings do not overlap:

| Lens            | Prompt                                   | Skills                                                     | Each finding names       |
| --------------- | ---------------------------------------- | ---------------------------------------------------------- | ------------------------ |
| Correctness     | `prompts/code-review-correctness.md`     | `code-review-correctness`, `fix-bugs`                      | a counterexample         |
| Performance     | `prompts/code-review-performance.md`     | `code-review-performance`, `code-review-performance-light` | a workload and its cost  |
| Maintainability | `prompts/code-review-maintainability.md` | `code-review-maintainability`                              | a future change scenario |
| Security        | `prompts/code-review-security.md`        | `code-review-security`                                     | an attack path           |

All four are read-only by default and use the same `C1`/`H1`/`M1`/`L1` finding IDs, so their reports
can be merged. They may run existing tests, builds, and benchmarks; tell them not to when the branch
must not be executed.

Two prompts have a second mode. The correctness prompt's fix mode edits code and adds regression
tests; the `fix-bugs` skill starts it. The performance prompt's light mode is a quick static pass
for obvious regressions and low-hanging fruit without measuring; the `code-review-performance-light`
skill starts it. When pasting a prompt, ask for the mode explicitly.

The maintainability reviewer proposes a redesign, with migration steps, when local fixes would only
treat symptoms of one root cause.

For a cheap first pass across all lenses, use `prompts/code-review-quick.md` (skill
`code-review-quick`). It never runs project code and returns findings from static evidence only; in
a test on a seeded branch it found the same correctness bugs as the correctness reviewer at about
half the time, but without reproducing them, and it underrated a security finding. Follow up with
the focused reviewers where depth matters.

The focused reviewers replace `prompts/archived/code-review.md` and
`prompts/archived/maintainability-review.md`.

## Explain Code

`prompts/explain-code.md` (skill `explain-code`) explains a file, directory, diff, branch, or pull
request to you. It starts with a short plain-language overview (what the code is for and, for a
change, why it exists, labeled as a guess when nothing states it; how it works; the one connection
that makes it make sense; what it could not check) and 4-7 numbered questions you might ask next.
Then it answers your questions, by number or in your own words, one gap at a time and with
`path:line` evidence, until you can judge the code: not needed, wrong, sufficient, or good.

**Use** when you need to understand code or a change well enough to decide about it. **Skip** for a
public walkthrough ([Explain Code Change to Public](#explain-code-change-to-public)), for a bug hunt
([Focused reviewers](#focused-reviewers)), or for non-code material ([Help Me Learn](#tools),
[Don't Understand](#tools)).

It replaces the archived `prompts/archived/explain-code-level-1.md` to
`prompts/archived/explain-code-level-4.md` and `prompts/archived/explain-pull-request.md`. Their
fixed formats made you pick a depth before you knew what you were missing; their lenses (lifecycle,
ownership, failure, and so on) now feed the suggested questions.

## Explain Code Change to Public

`prompts/explain-code-change-to-public.md` writes a public walkthrough of a branch **as it currently
exists**. Explaining is also a design review: record hard-to-explain implementation complexity
separately, and add planning docs for substantial High or Medium confidence findings. Do not
implement those simplifications in the same pass.

The difference from [Explain Code](#explain-code) is the output, not the reader. Both suit code you
did not write, including code an agent wrote. Explain Code is a conversation you steer and leaves
nothing behind; this prompt writes documents that someone, including you later, reads without the
agent.

**Use** when a branch needs a written walkthrough, and you want explanation to surface accidental
complexity. **Skip** for understanding code by asking questions ([Explain Code](#explain-code)), PR
review ([Code Review](#tools)), or a dedicated "is this overbuilt?" redesign diagnosis
([Simplify Large Code Changes](#tools)).

## AI Repo Setup

`prompts/ai-repo-setup.md` runs inside a target repo: inspect tree and tooling, then add minimal
justified agent files (`AGENTS.md`, thin adapters). Task, constraints, and deliverables are in the
prompt—not for arbitrary prompt wording ([Prompt Architect](#prompt-architect)).

**Use** on brownfield code or greenfield repos that already have build, tests, formatter, CI, and
README. **Skip** for empty dirs or idea-only bootstrap—use `prompts/project-start.md` first.

Open the target repo, attach `prompts/ai-repo-setup.md` (e.g. `@prompts/ai-repo-setup.md`),
optionally ask for assessment before large edits. One session with full tree access; review diffs.
