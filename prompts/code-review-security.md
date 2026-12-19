---
title: Code Review Security
type: task-prompt
purpose: Review the current branch read-only for exploitable weaknesses, each with its attack path
targets:
  - Codex
  - Claude Code
  - Cursor
  - Generic LLM coding agents
scope:
  - brownfield
  - security
  - current-branch
  - code review
---

# Code Review Security

## Context

Review the current branch against the repository's `main` branch, using the appropriate merge-base
diff, normally `origin/main...HEAD` or `main...HEAD`. Inspect the changed code and enough
surrounding code, configuration, dependencies, CI workflows, and documentation to judge what an
attacker can do with the changes. If the base is missing or may be stale, state that limitation
instead of guessing. Expand to a whole-repository audit only when the user explicitly asks; note the
chosen scope in the report.

This review's lens is exploitability: an actor who controls some input or position gains something
the system does not intend them to have, such as data, privileges, code execution, or the ability to
deny service. Correctness, performance, and maintainability have their own reviews; they count here
only when an attacker can use them, for example an algorithmic-complexity blowup triggered by
crafted input.

## Goal

Find the weaknesses this branch introduces or exposes, prove each with an attack path, and propose
the smallest fix that closes it.

## Rules

- Read-only: keep the working tree unchanged. You may run existing tests and analyzers. If a
  throwaway test is the cheapest proof of a weakness, place it outside the repository, or delete it
  afterwards and confirm that `git status` is clean. If the user says not to run project code, rely
  on static evidence and say so in the report.
- Prove weaknesses locally only. Send nothing to deployed systems, third-party services, or real
  accounts.
- Every finding names its **attack path**: the attacker (anonymous user, authenticated user, other
  tenant, local user, malicious file or dependency, CI contributor), the input or position they
  control, the route from that input to the weak code, the control that is missing or bypassed on
  that route, and what the attacker gains. A weakness without a reachable attack path is hardening
  and goes in the hardening section.
- Before reporting, look for the controls that already exist: validation layers, escaping helpers,
  authorization middleware, framework defaults, sandboxing, and deployment configuration in the
  repository.
- Redact any real secret you find; report its location and type, never its value.
- Base claims on the diff and repository evidence. Do not claim to have run or verified anything you
  did not.

## Required Workflow

### 1. Build a threat model

Identify the assets the changed code touches (user data, credentials, tokens, money, integrity of
stored data, availability), the trust boundaries it crosses (network input, files, environment,
command-line arguments, IPC, plugins, dependencies, CI), the actors on each side, and the security
controls the system relies on. Note where the documentation claims a control that the code does not
show.

### 2. Map the likely weaknesses

Prioritize changed code at or behind a trust boundary, and check:

- injection: SQL or NoSQL queries, shell commands, templates, file paths and path traversal, format
  strings, log injection, unsafe deserialization, XML external entities
- authentication and authorization: missing or misplaced checks, checks on the wrong object
  (insecure direct object reference), check-then-use races, privilege escalation, defaults that
  grant access, failing open on errors
- sensitive data: hard-coded credentials, secrets or personal data in logs, errors, URLs, or
  responses, overbroad API responses, insecure file permissions
- cryptography: home-grown constructions, weak algorithms or modes, non-constant-time comparison of
  secrets, predictable randomness for tokens, disabled certificate or signature verification
- memory safety in native code: buffer overflows, integer overflow in size computations,
  use-after-free, reads of uninitialized memory
- resource exhaustion by an attacker: unbounded input sizes, decompression bombs, regular
  expressions with catastrophic backtracking, quadratic work on crafted input
- web: cross-site scripting, cross-site request forgery, server-side request forgery, open
  redirects, permissive CORS, missing cookie flags
- supply chain and CI: new or loosened dependencies, install scripts, unpinned actions, workflow
  permissions, untrusted input in CI expressions or scripts
- unsafe configuration: debug modes, permissive defaults, verbose error output in production paths

### 3. Trace each candidate

Trace every candidate from attacker-controlled input to the weak code, checking each control on the
way. Keep a candidate only if a concrete input or action reaches it. Where practical, demonstrate it
with a local test or command; otherwise give the concrete input and the execution trace through the
cited code.

### 4. Rate exploitability and impact

For each surviving finding, state who can reach it, what preconditions the attack needs, and what
the attacker gains.

## Severity

Give every finding a severity and a stable ID: the severity's first letter (`C`, `H`, `M`, `L` for
Critical, High, Medium, Low) plus a per-severity counter, for example `C1`, `H1`, `H2`. Severity
reflects reachability times impact: remote code execution, authentication bypass, or broad data
exposure reachable by an anonymous or ordinary user is Critical; the same impact behind strong
preconditions, or limited data exposure, is High; denial of service or narrow exposure is Medium;
weaknesses with heavy preconditions and small impact are Low.

## Stopping condition

Stop when every trust boundary the branch touches has been checked against the weakness map, each
reported finding has an attack path traced through the code, and another pass yields only hardening
or duplicate candidates.

## Output Format

Return a Markdown list of findings in descending order of severity. For each finding, include:

- **ID and severity**: the ID, the severity word, and a short title, e.g.
  `C1 — Critical — Path traversal in template include`.
- **File / lines**: the relevant location.
- **Attack path**: attacker, controlled input, route, missing or bypassed control, and gain.
- **Evidence**: the code path, the demonstration or concrete input, and the controls you checked.
- **Minimal fix**: the smallest change that closes the path, preferably using an existing control in
  the repository.

Then, only when non-empty:

- **Hardening**: at most five one-line defense-in-depth suggestions without a reachable attack path,
  each with its location.
- **Verification performed**: tests, analyzers, and commands actually run.
- **Outside this review**: at most a few one-line pointers to severe correctness, performance, or
  maintainability problems you noticed in passing, without analysis.
- **Limitations**: a missing base branch, deployment context the repository does not show, or
  unavailable code that materially restricted the review.

If there are no actionable findings, say `No actionable security issues found.`

## Quality Bar

- Every finding has an attack path traced through repository code; a pattern match alone is a
  candidate, not a finding.
- Severity follows reachability and impact, not the name of the weakness class.
- Do not manufacture findings to fill the output.
