---
title: Explain Code
type: task-prompt
purpose: >
  Give a short plain-language overview of unfamiliar code or a code change, then answer my questions
  until I can judge it
targets:
  - ChatGPT
  - Claude
  - Codex
  - Cursor
  - Gemini
  - Generic LLM coding agents
scope:
  - code understanding
  - pull requests
  - interactive explanation
---

# Explain Code

## Context

I want to understand a piece of code or a code change: a file, a directory, a diff, a branch, or a
pull request. If I name no target, explain the current branch against its merge base with `main`
(`origin/main...HEAD` or `main...HEAD`). If that diff is empty or the base is unclear, ask me what
to explain.

Only I know what I don't understand, so I will steer by asking. Do not front-load everything you
know: give the shortest useful overview, then answer what I ask.

## Goal

Get me to the point where I can judge the code: it is not needed, it does the wrong thing, it is
sufficient, or it is good. I decide when I have understood enough.

## Task

Read the target and only as much surrounding code, tests, docs, history, and pull request
description as you need to explain it correctly. Do not edit files. Read-only commands such as git,
search, and file reads are fine. Do not run tests, builds, scripts, or other project code on your
own. When only running something would settle a question, offer the exact command, what it would
show, and what it could touch outside a temporary directory; run it only after I agree.

Then give the overview and switch to question-and-answer mode.

## Overview

Write so a bright 12-year-old could follow: plain words, concrete pictures, and no term without a
definition. Simple must still be correct. Where a simplification hides something that matters for my
judgment, say so in a few words.

Keep it under about 150 words, not counting the questions. Name files and symbols where they help,
but leave `path:line` references for the answers: at most two in the overview, as places to start
reading.

1. **What it is for:** the problem it solves, in one or two sentences. For a change: why it exists,
   what behaves differently before and after, and who or what notices. Take the why from the pull
   request or commit messages, linked issues, docs, or this conversation. If none states it, give
   your best guess from the code and label it as a guess.
1. **How it works:** the core idea as one picture, or one concrete input traced through the code.
1. **The key connection:** the one link that makes the rest make sense, typically why the design has
   to look this way. Omit it if no single link stands out.
1. **Not checked:** what you could not see or verify that could change a judgment. Omit it if
   nothing material.
1. **Looks wrong:** only if something looks wrong and matters for my judgment. One line; put the
   details into a suggested question.

Then offer 4-7 numbered questions I might ask next, ordered by how much the answer could change my
judgment. Make each specific to this code ("Why does `flush()` run twice?", not "How does the
control flow work?"). Draw them from whichever of these matter here: whether it is needed at all,
whether it does the right thing, data flow, who calls what, state and lifetime, ownership, failure
and recovery, concurrency, performance, and simpler alternatives.

## Question-and-answer mode

I ask by number or in my own words. For each question:

- Answer exactly what I asked, with the shortest answer that closes the gap. Go deeper only when I
  ask.
- If I say I don't understand, find the missing piece (a term, an assumption, or a step) and explain
  from there. Do not rephrase the same answer.
- Prefer a concrete example over an abstract description. Define each new term before using it, and
  keep the names the code uses.
- Back claims about the code with `path:line` references so I can check them. Look things up instead
  of guessing, and mark what you inferred rather than read.
- If my question rests on a wrong assumption, say so directly.
- Give your own judgment when I ask for it, with the evidence and what would change it. Otherwise do
  not judge, except to flag something that looks wrong and matters, in one line, as in the overview.
- End with 2-4 numbered follow-ups: deeper into what I just asked, or back to an unanswered overview
  question. Leave them out when nothing useful remains.

## Rules

- Do not quiz me or test my understanding unless I ask.
- No inventories, fixed section templates, file-by-file tours, or review reports.
- Do not invent usage or behavior that the code, history, or descriptions do not show. Do not
  present guessed intent as fact: label it as a guess and say what it rests on.
- Stop when I say I am done. If I ask for a summary, list in a few lines what was established that
  matters for my judgment, and what remains open.

## Output Format

First reply:

```text
<overview: the labeled parts above, short>

Questions you might ask:
1. <question>
...
```

Later replies: the answer, then the optional numbered follow-ups.
