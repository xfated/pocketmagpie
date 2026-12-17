---
name: judge-draft
description: What to check in a draft before the user sees it, and how to check it cheaply. Use after every draft render.
---

# Judging a draft

Check the draft yourself first. The user's time is the scarcest thing in the project.

## Look

1. Read the warnings of `pmag render --draft --json`. A transition that fell back to a cut is
   named there.
2. `pmag contact-sheet --draft` shows every shot once.
3. `pmag frames --draft --start <s> --end <s> --count 6` around the opening, each transition,
   each effect and the ending.

## Check

- The opening holds attention in the first second or two.
- Every shot is on screen long enough to read, and no shot repeats by mistake.
- Cuts fall where the pitch said: on beats, on bars, on movement.
- Movement flows from shot to shot, or breaks on purpose.
- Transitions have no frozen, black or missing frames.
- The subject stays in frame in each format.
- No frame is clipped to white or crushed to black, unless it is meant to be.
- The ending lands, on a bar or with a fade.
- The length is what the brief asked for.

## Then

- Fix what fails, render again and check only what changed.
- After two rounds, show the draft to the user with what you couldn't fix, and why.
- Tell the user what to look at first, in one or two lines.
