---
title: Code Review Maintainability
type: task-prompt
purpose: Review the current branch read-only for tech debt that makes future changes harder
targets:
  - Codex
  - Claude Code
  - Cursor
  - Generic LLM coding agents
scope:
  - brownfield
  - maintainability
  - extensibility
  - tech debt
  - current-branch
  - code review
---

# Code Review Maintainability

## Context

Review the current branch against the repository's `main` branch, using the appropriate merge-base
diff, normally `origin/main...HEAD` or `main...HEAD`. Inspect the changed code and enough
surrounding code, call sites, tests, and design documentation to judge how the changes fit the
existing structure. If the base is missing or may be stale, state that limitation instead of
guessing. Expand to a whole-repository audit only when the user explicitly asks; note the chosen
scope in the report.

This review's lens is tech debt: structure that makes the next change harder, slower, or riskier
than it needs to be. Correctness, performance, and security have their own reviews; they count here
only through structure, for example two diverging copies of one rule that invite a future bug.

## Goal

Find the debt this branch introduces or deepens, judged against this repository's own architecture
and conventions, and propose the change that removes it: the smallest local fix where that is
enough, a redesign where local fixes would only treat symptoms of one root cause. Flag both
directions of failure: structure too rigid for the changes the system evidently needs, and
abstraction added for changes nobody needs.

## Rules

- Read-only: do not edit files.
- Every finding names a **change scenario**: a concrete, plausible future change, drawn from the
  repository's history, roadmap, TODOs, or the evident direction of the code, and how this branch
  makes that change harder or riskier (more places to edit, a hidden dependency to discover, a
  contract to break). A finding without a change scenario is taste and stays out.
- Judge against the repository's documented architecture, ADRs, and established patterns before
  general design principles. Where the repository is inconsistent, say which pattern you compared
  against.
- Leave formatting, linting, and naming style to the project's tools and conventions; report naming
  only when a name misstates what the code does or represents.
- Base claims on the diff and repository evidence; search the repository before claiming duplication
  or missing reuse.

## Required Workflow

### 1. Model the intended structure

From documentation, directory layout, and existing code, identify the main modules, their
responsibilities, the allowed dependency directions, the public interfaces and persistence formats
that are expensive to change, and the patterns the repository uses for errors, logging,
configuration, and tests. Note where the documentation and the code disagree.

### 2. Check the branch against that structure

For every new or substantially changed function, type, module, and interface, check:

- responsibility: one clear responsibility per unit; a unit that mixes concerns is split along the
  seam where changes would occur
- naming at abstraction boundaries: the name, signature, and comments describe what the unit does or
  represents, not who currently calls it; caller-specific or business terms belong at the call site
- duplication and reinvention: logic that copies or re-implements an existing utility, pattern, or
  sibling implementation, so that a future fix must land in several places
- coupling and boundaries: dependencies against the intended direction, cycles, internals leaking
  through public interfaces, hidden global or shared mutable state, layers bypassed
- extensibility: adding the evident next variant (a new type, format, backend, or rule) requires
  edits scattered across many files, such as repeated `switch` statements on the same tag
- speculative generality: interfaces with one implementation and no evident second, configuration
  nobody sets, extension points without a use, wrapper layers that only forward
- interface quality: APIs that are easy to misuse, such as boolean or positional parameter lists,
  unclear ownership, or ordering requirements the type system does not express
- disproportionate complexity: control flow or state far more intricate than the responsibility
  needs; dead or unreachable code; new functions without callers (note uncertainty for dynamic
  dispatch, plugins, or intentional public API)
- testability and tests: missing seams that force tests through slow or global dependencies; tests
  coupled to implementation details instead of observable behavior
- knowledge loss: magic constants, non-obvious invariants without a comment, comments or docs left
  stale by the change, workarounds without a reason or tracking reference

### 3. Test each finding against its strongest defense

For the findings that would change the merge decision, state the best argument for the current
design (simplicity now, no evidence of the next variant, consistency with nearby code) and keep the
finding only if it survives. Do not print the defense separately.

### 4. Look for the redesign

Group the surviving findings by root cause, such as a missing concept, an abstraction cut along the
wrong seam, a boundary in the wrong place, or one representation forced to serve two purposes.
Include pre-existing code the branch builds on, since the root cause often predates the branch.

For each group, ask whether local fixes remove the debt or only move it. Propose a redesign when
local fixes would leave the root cause in place, when the same kind of finding recurs across several
units, or when the evident next change would recreate the debt. For each redesign, work out:

- the target design: the concepts, responsibilities, and boundaries after the change
- which findings it removes, and which new costs it introduces
- a migration path in steps that can each be merged and tested on their own
- the effort and risk, and the cheapest point to do it: in this branch, in a follow-up, or not until
  a stated trigger, such as the second backend actually arriving

Keep a redesign proposal only if it survives the same strongest-defense test as single findings.

## Severity

Give every finding a severity and a stable ID: the severity's first letter (`C`, `H`, `M`, `L` for
Critical, High, Medium, Low) plus a per-severity counter, for example `C1`, `H1`, `H2`. Severity
reflects how much the debt costs over time and how hard it is to remove later: debt baked into
public APIs, persistence formats, or module boundaries that other code will build on is Critical or
High; debt contained in one module is Medium; local debt that is cheap to remove later is Low.

## Stopping condition

Stop when every new or substantially changed unit has been checked against the list above, each
reported finding has a change scenario and survived its strongest defense, every group of findings
sharing a root cause has been checked for a redesign, and another pass yields only taste or
duplicate findings.

## Output Format

Return a Markdown list of findings in descending order of severity. For each finding, include:

- **ID and severity**: the ID, the severity word, and a short title, e.g.
  `H1 — High — Export format hard-coded in three handlers`.
- **File / lines**: the relevant location.
- **Problem and change scenario**: what the structure does wrong, the future change it makes harder,
  and how.
- **Evidence**: the code, call sites, existing utility, or documented convention that supports the
  finding.
- **Minimal fix and timing**: the smallest change that removes or contains the debt, and whether it
  belongs before merge or in a follow-up.

Then, only when non-empty:

- **Redesign proposals**: per redesign, the root cause, the findings it removes (by ID), the target
  design, the migration steps, the effort and risk, and the recommended timing.
- **Outside this review**: at most a few one-line pointers to severe correctness, performance, or
  security problems you noticed in passing, without analysis.
- **Limitations**: a missing base branch or unavailable documentation that materially restricted the
  review.

If there are no actionable findings, say `No actionable maintainability issues found.`

## Quality Bar

- Every finding names a change scenario and cites repository evidence; generic clean-code advice
  stays out.
- Proposed fixes are proportional: a local fix where it removes the debt, a redesign where local
  fixes only treat symptoms of one root cause.
- If the change fits the repository well, say so in one sentence instead of inventing findings.
