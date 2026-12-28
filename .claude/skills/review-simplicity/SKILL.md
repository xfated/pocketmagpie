---
name: review-simplicity
description: Find what can go or be plainer in a change to code, docs or config. Use after each build and after each round of fixes, together with review-logic, until it finds nothing.
argument-hint: "branch or pull request"
context: fork
background: false
model: sonnet
---

# Review for simplicity

**Goal:** the smallest change that a newcomer understands at once.

**Task:** $ARGUMENTS

You didn't write this change. Read the whole diff against `main` and the files round it. Change nothing.

Look for:

- code, settings, files and tests that nothing needs yet
- something new that the repo or a package we have already does
- names that don't say what a thing is or does. `door.ts` is too vague
- a long function, a clever line or a deep nest with a plainer form
- comments that the repo's `CLAUDE.md` doesn't allow
- the same fact in two places
- in docs and skills: sentences that aren't true any more. Check each against the code

Suggest only what makes the result smaller or clearer. A different taste is not a finding, and the behaviour stays the same.

## Report

For each finding: the file and line, what to change, and what gets simpler. If there is nothing, write only "No findings".
