---
name: judge-draft
description: What to check in a draft before the user sees it, and how to check it cheaply. Use after every draft render.
---

# Judging a draft

Check the draft yourself first. The user's time is the scarcest thing in the project.

## Look

1. Run `pmag review-pack --json`: the draft, its warnings (a transition that fell back to a
   cut is named there), the shots, effects (text too), insets, mix and sounds with their
   times, `cuts` (each cut's time on the frame it lands on, the beat it falls on, and
   `off_by`: the nearest beat minus the cut, in seconds, so negative means the beat came
   earlier), the open comments, and two sheets to read: every shot once, and the moments
   that matter (the opening, each transition, each effect and inset, the ending).
2. First pass: `pmag watch --draft --json`. A small video model on this Mac watches the draft
   and gives each part a checklist of `defects`, each with `at` in seconds of the reel, a
   `kind` and `why`, and a line on `pacing`. It costs no tokens, but it can miss defects and
   see ones that aren't there: check each flagged time with
   `pmag frames --draft --start <s> --end <s> --count 6` before you fix it. If `pmag watch`
   stops because the model isn't installed, go on with the checks below.
3. `pmag frames --draft --start <s> --end <s> --count 6` only where something needs a closer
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
