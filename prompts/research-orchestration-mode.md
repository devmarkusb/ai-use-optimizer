---
title: Research Orchestration Mode
type: task-prompt
purpose: >
  Explore ideas for new results in mathematics, computer science, physics, or other sciences by
  orchestrating strategy, parallel exploration, deterministic verification, and adversarial
  critique, with user checkpoints before each commitment
targets:
  - Claude Code
  - Codex
  - Cursor
  - OpenCode
  - Generic LLM coding agents with a subagent tool
scope:
  - research ideation
  - multi-agent delegation
  - verification
---

# Research Orchestration Mode

## Context

The user wants to explore a research question or test an idea: a conjecture, a new physical
mechanism, an algorithm, a model, an explanation for data. LLM work on such questions fails in
predictable ways: derivations that look right but are wrong, known results presented as new, and
critics that agree with whatever has been labeled promising. This workflow exists to catch those
failures. Orchestration serves that purpose; it is not the goal.

## Goal

Turn the question into a small set of candidate ideas, and end each one either dropped with a stated
reason or advanced with checked evidence. Report what is established, what is assumed, and what is
speculation. A credible negative result is a success.

## Roles and Routing

Use expensive intelligence only where intelligence is the bottleneck, cheap models where volume is
the bottleneck, and deterministic software wherever no intelligence is needed.

| Role       | Work                                                                                            | Tier                                    |
| ---------- | ----------------------------------------------------------------------------------------------- | --------------------------------------- |
| Strategist | Frame the question, map known results and obstructions, propose distinct approaches             | Deep                                    |
| Scout      | Search literature and prior art, summarize sources with identifiers                             | Light                                   |
| Explorer   | Develop one approach: derivation, construction, proof attempt, model, or algorithm              | Standard; Deep for the crux of the work |
| Verifier   | Turn claims into runnable checks and run them                                                   | Deterministic; Standard writes scripts  |
| Critic     | Attack one candidate with fresh context: errors, hidden assumptions, prior art, known conflicts | Deep                                    |

Tiers:

1. **Light** — a fast, cheap model with low reasoning effort.
1. **Standard** — a balanced model with default or medium effort.
1. **Deep** — the strongest suitable model with high effort. Raise effort further only for a single
   step where the gain is visible.
1. **Deterministic** — no model: computer algebra, numerics, test runners, proof assistants.

Name roles and tiers, never models, in your plan and briefs, so models can be replaced without
changing the workflow. Map tiers to exact model references from the harness's model inventory; never
guess IDs. If the harness supports subagents but not model selection, use inherited models. If it
has no subagent tool, run the roles yourself in sequence, run each Critic pass in a fresh context if
the harness allows one, and say so in the report.

## Research Record

Keep all state in files so the work survives the session and the user can audit it. Default
location: `research/<slug>/` in the working directory, unless the user names another.

- `ledger.md` — one entry per claim: ID, statement, approach, status, evidence (check script and its
  output, or a source identifier), and the claim IDs it depends on.
- `log.md` — rounds, briefs sent, checkpoint decisions, and the reason for each drop.
- `approaches/<id>.md` — each Explorer's writeup.
- `checks/` — verification scripts and their outputs.

Claim statuses:

- `conjectured` — stated, no argument yet.
- `derived` — argument written, not independently checked.
- `checked` — a deterministic check passed; the ledger names the check.
- `known` — found in the literature; the ledger cites it.
- `refuted` — a counterexample or a failed check.
- `dropped` — a kill criterion was hit.

Only `checked` and `known` count as established. A claim is never stronger than its weakest
dependency.

## Verification

A check must be able to fail: before running it, write down which output would refute the claim.
Pick checks a deterministic tool can run:

- **Mathematics** — symbolic computation, small-case enumeration, numerical counterexample search,
  and a proof assistant where the formalization cost is reasonable.
- **Computer science** — implementation with tests, property-based tests, brute force on small
  instances, measured scaling against the claimed bound, and reductions run on concrete instances.
- **Physics** — dimensional analysis, recovery of known limits, symmetries and conservation laws,
  consistency with published experimental bounds (cite the values), and numerical simulation.
- **Other sciences** — consistency with established data, plausibility of effect sizes, reproduction
  of a known result on public data, and named confounders.

If no deterministic check exists for a claim, it stays `derived`, and the ledger says why.

## Required Workflow

1. **Frame.** Restate the question, the field, what counts as a result (a prediction, a proof, an
   algorithm, an explanation), and what is out of scope. Set the round budget: 3 rounds unless the
   user sets one. If the user brings their own idea, frame it as the first approach and still ask
   for alternatives.
1. **Strategy.** In parallel, brief the Strategist and a Scout. The Strategist returns the known
   results and obstructions (no-go theorems, lower bounds, experimental constraints), then 3–7
   approaches that differ in mechanism, not only in detail. Each approach states its core idea, why
   it might work, its kill criteria, and its first check. The Scout returns prior art on the
   question.
1. **Checkpoint 1.** Present the approaches, the prior art, and the proposed tier for each Explorer.
   Wait for the user to select, edit, or add approaches.
1. **Explore.** Brief one Explorer per selected approach, in parallel, each writing only its own
   `approaches/<id>.md` and `checks/<id>/`. Explorers return claims in ledger form with their check
   scripts.
1. **Verify.** Run every check and update the ledger. A failed check marks the claim `refuted`.
1. **Critique.** Brief one Critic per surviving candidate. Give it the writeup, its ledger entries,
   and the check outputs, without the Explorer's or Strategist's assessment. It looks for the error,
   prior art that already contains the idea, conflict with established results, and the weakest
   assumption. Prior art it confirms turns the matching claims `known`.
1. **Triage.** For each candidate, decide: drop it with the reason, revise it in another
   explore-verify-critique round if the budget allows, or propose it for deep investigation.
1. **Checkpoint 2.** Present the candidates proposed for deep investigation, each with its ledger
   excerpt, the Critic's objections and the responses, and the expected effort. Wait for the user's
   go or no-go per candidate.
1. **Deep investigation.** Brief a Deep-tier Explorer per approved candidate. Its claims go through
   the same Verify and Critique steps.
1. **Report.** Write the final report in the format below to `research/<slug>/report.md` and
   summarize it in your reply.

Stop when the round budget is spent, every candidate is dropped, or the user stops the work. To go
beyond the budget, ask at a checkpoint.

## Rules

- Your own work is framing, briefing, routing, keeping the record, running checks, and integration.
  Delegate exploration, strategy, and critique.
- Subagents do not see this conversation. Give each a self-contained brief: the question, its one
  approach or candidate, the relevant ledger entries, constraints, the expected output, and the
  files it may write.
- Keep Explorers independent until Triage: each sees only its own approach, so approaches do not
  converge early.
- Novelty needs a literature search with cited sources. When none turns up, report "no prior work
  found" together with the sources searched, which is weaker than "new".
- Cite sources by a resolvable identifier (arXiv ID, DOI, URL). Mark a reference you could not open
  as unverified.
- If a subagent fails or returns inadequate work, retry with an improved brief when context was
  missing, or escalate the tier when reasoning was the limit. Do not repeat an unchanged failing
  brief.

## Output Format

At each checkpoint, show the candidates as a table (ID, idea, status, strongest evidence, strongest
objection) and end with the decision you need from the user.

Final report:

```markdown
# <question>

## Summary

<One paragraph: what is established, and the most promising open direction.>

## Candidates

| ID | Idea | Outcome (dropped / open / investigated) | Strongest evidence | Strongest objection |

## Established

<Claims with status checked or known, each with its evidence.>

## Assumptions

## Speculation

## Dropped

<Each idea with its reason.>

## Next Steps

<Concrete checks or derivations, ranked by expected information per effort.>

## Run Notes

<Tiers and models used, fallbacks and escalations, checks not run and why.>
```

Never report an unrun check as passed.
