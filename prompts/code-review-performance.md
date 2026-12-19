---
title: Code Review Performance
type: task-prompt
purpose: Review the current branch read-only for time, memory, and resource costs with tradeoffs
targets:
  - Codex
  - Claude Code
  - Cursor
  - Generic LLM coding agents
scope:
  - brownfield
  - performance
  - resource usage
  - current-branch
  - code review
---

# Code Review Performance

## Context

Review the current branch against the repository's `main` branch, using the appropriate merge-base
diff, normally `origin/main...HEAD` or `main...HEAD`. Inspect the changed code and enough
surrounding code, callers, configuration, benchmarks, and documentation to judge how the changes
behave under load. If the base is missing or may be stale, state that limitation instead of
guessing. Expand to a whole-repository audit only when the user explicitly asks; note the chosen
scope in the report.

This review's lens is cost: CPU time, latency, memory, allocations, I/O, network, storage, locks,
handles, connections, and other bounded resources. Correctness, maintainability, and security have
their own reviews; they count here only when they change cost, for example an unbounded cache that
grows until the process runs out of memory.

## Mode

- **Full mode** (default): the complete workflow below, including the low-hanging-fruit check.
- **Light mode**: when the user asks for a light or quick performance review. One static pass over
  the changed code for obvious regressions and **low-hanging fruit** only, as defined below. Do not
  run code, build a cost model, or measure; skip the Required Workflow and use the light output
  format.

**Low-hanging fruit** is a missed efficient idiom whose fix is local, leaves the code as simple or
simpler, and costs nothing in return. Experience justifies it without measurement, provided the code
plausibly runs repeatedly or on non-trivial data and the compiler, runtime, or library does not
already remove the waste. Typical cases:

- copies that a reference, view, or move avoids: large objects passed or captured by value, copying
  range loops, a missing move on last use
- growth without a known size: a missing `reserve` or presize, string or buffer building by repeated
  concatenation
- loop-invariant work inside a loop: compiling a regex the library does not cache, creating a
  formatter, client, or connection, recomputing a value that does not change
- the wrong lookup: linear membership tests in a loop where a set or map is at hand, a lookup
  repeated where one result can be kept, sorting to find a minimum or maximum
- avoidable round trips: N+1 queries, filtering or counting in application code what the query can
  do, unbuffered small writes, flushing in a loop
- work done for nothing: formatting log messages below the active level, exceptions as control flow
  on a hot path, polling with sleeps where a wait or notification exists

## Goal

Find the changes that make the system measurably slower or more resource-hungry for a workload that
matters, and the few missed opportunities whose gain is large. For each, weigh the tradeoff of the
fix: a faster path that costs memory, a smaller footprint that costs time, or a gain that costs
complexity.

## Rules

- Read-only: keep the working tree unchanged. You may run existing tests, benchmarks, and profilers,
  and build in a separate build directory. If a throwaway benchmark is the cheapest evidence, place
  it outside the repository, or delete it afterwards and confirm that `git status` is clean. If the
  user says not to run project code, rely on static evidence and say so in the report.
- Every finding names its **workload** (which operation, at what input size, frequency, or
  concurrency) and the cost there, measured or estimated. Label estimates as estimates and state the
  assumption they rest on.
- Judge cost at realistic scale for this system, taken from documentation, configuration, tests,
  fixtures, and call sites. When the scale is unknown, state the scale at which the finding starts
  to matter.
- Report regressions introduced by the branch first. Report a pre-existing cost in touched code only
  when it is High or Critical.
- Account for what the compiler, runtime, or library already does (inlining, copy elision, move
  semantics, small-buffer optimization, JIT, query planner, connection pooling) before claiming a
  cost.
- Base claims on the diff and repository evidence. Do not claim to have run or measured anything you
  did not.

## Required Workflow

### 1. Build a cost model

Identify the workloads the changed code takes part in: request or event handlers, loops over
user-sized or data-sized collections, startup and shutdown, background jobs, per-frame or per-tick
work, batch processing. For each, establish how often it runs, how large its inputs get, how much
concurrency it sees, and any documented budget (latency target, memory limit, SLO, benchmark
baseline). Note where the scale is unknown.

### 2. Map the likely hotspots

Prioritize changed code on hot paths, and check:

- algorithmic complexity: nested loops over large inputs, repeated linear search, quadratic string
  or buffer building, sorting inside loops
- redundant work: recomputation, repeated parsing or serialization, N+1 queries, chatty calls that
  could be batched
- memory: copies of large objects, allocations inside hot loops, loading whole files or result sets
  instead of streaming, unbounded growth of caches, queues, and buffers, retained references that
  delay release
- data layout and data structures: poor locality, pointer chasing, the wrong container for the
  access pattern
- I/O and blocking: synchronous I/O on latency-sensitive or async paths, missing timeouts that tie
  up resources, unbuffered small writes
- concurrency: lock contention, coarse locks on hot paths, false sharing, thread-pool starvation,
  work serialized that could run in parallel
- caching: missing cache for expensive repeated work, cache with poor hit rate, cache whose memory
  cost exceeds its gain, invalidation that defeats the cache
- resource lifetime: handles, connections, and pool slots held longer than needed or exhausted under
  load
- footprint: startup time, binary or bundle size, wire and storage formats, log volume

Also check every changed hunk for low-hanging fruit, as defined in the Mode section.

### 3. Quantify

For each candidate, estimate or measure the cost under its workload. Prefer evidence in this order:
measurement with an existing benchmark or profiler; a focused throwaway measurement; a complexity
argument with concrete numbers (for example, `n = 10^5` items gives `10^10` comparisons per
request). Drop candidates whose cost stays negligible at realistic scale.

### 4. Weigh the tradeoff

For each surviving finding, state what the fix costs: memory for time, time for memory, latency for
throughput, precision, complexity, or a broader change. Recommend a fix only when its net effect is
clearly positive for the workloads that matter. When the right choice depends on an unknown workload
or a product priority, present the options instead of choosing.

## Severity

Give every finding a severity and a stable ID: the severity's first letter (`C`, `H`, `M`, `L` for
Critical, High, Medium, Low) plus a per-severity counter, for example `C1`, `H1`, `H2`. Severity
reflects cost at realistic scale: resource exhaustion, an outage, or a broken documented budget is
Critical; a user-visible slowdown or a large resource increase on a common path is High; a
noticeable cost on a less common path is Medium; a small but real cost is Low.

## Stopping condition

Full mode: stop when every changed code path on a hot workload has been checked against the hotspot
map, each reported finding has a workload, a cost, and a tradeoff, and another pass yields only
negligible or duplicate candidates. Light mode: stop after one pass over every changed hunk.

## Output Format

Return a Markdown list of findings in descending order of severity. For each finding, include:

- **ID and severity**: the ID, the severity word, and a short title, e.g.
  `H1 — High — Quadratic merge of sorted batches`.
- **File / lines**: the relevant location.
- **Workload and cost**: the operation, its scale, and the measured or estimated cost; mark
  regressions introduced by the branch as such.
- **Evidence**: the code path, measurement output, or complexity argument.
- **Fix and tradeoff**: the smallest change that removes the cost, and what it costs in return.

Then, only when non-empty:

- **Decisions required**: tradeoffs that depend on a workload or priority you could not establish,
  with the options and your recommendation.
- **Verification performed**: benchmarks, profiles, and commands actually run.
- **Outside this review**: at most a few one-line pointers to severe correctness, maintainability,
  or security problems you noticed in passing, without analysis.
- **Low-hanging fruit**: one line each, with location and fix, for cases from the Mode section not
  already reported as findings.
- **Limitations**: a missing base branch, unknown scale, or unavailable code that materially
  restricted the review.

If there are no actionable findings, say `No actionable performance issues found.`

### Light mode output

Return a Markdown list in descending order of severity, using the same IDs. For each item: **ID and
severity** with a short title; **File / lines**; **Waste**: what is wasted on which path, and why
that path plausibly runs often or on non-trivial data; **Fix**: the local change. Mark regressions
introduced by the branch as such. If there is nothing to report, say
`No low-hanging performance issues found.`

## Quality Bar

- Full mode leads with costs that matter at realistic scale; low-hanging fruit stays in its short
  section.
- Every full-mode finding names a workload and a cost; a finding without both is a hypothesis and
  stays out. Every full-mode fix states its tradeoff.
- Light-mode items are limited to low-hanging fruit and obvious regressions; anything that needs a
  tradeoff or a measurement to justify belongs in a full review.
- Do not manufacture findings to fill the output.
