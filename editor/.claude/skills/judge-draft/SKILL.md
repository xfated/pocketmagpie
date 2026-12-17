---
name: judge-draft
description: What to check in a draft before the user sees it, and how to check it cheaply. Use after every draft render.
---

# Judging a draft

Check the draft yourself first. The user's time is the scarcest thing in the project.

## Look

1. `pmag review-pack --json` renders the draft and gives its warnings (a transition that
   fell back to a cut is named there), the open comments, the edit with its beats, and two
   sheets. Read both sheets: one still of each shot, and stills at the opening, each
   transition, each effect and the ending.
2. `pmag frames --draft --start <s> --end <s> --count 6` only where something needs a closer
   look.

## Check

- Everything the brief and the chosen pitch promised: the opening, the pacing, where cuts
  fall, the ending and the length.
- No shot repeats by mistake.
- Transitions have no frozen, black or missing frames.
- The subject stays in frame in each format.
- No frame is clipped to white or crushed to black, unless it is meant to be.

## Then

- Fix what fails, render again and check only what changed.
- After two rounds, show the draft to the user with what you couldn't fix, and why.
- Tell the user what to look at first, in one or two lines.
