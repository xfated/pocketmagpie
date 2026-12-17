---
name: fix-comments
description: Turn the user's comments on a draft into changes, and say what changed. Use whenever the user comments on a draft.
---

# Fixing comments

## For each comment

1. Find the moment. `pmag build` prints the edit, and `pmag build '<that edit>' --dry-run --json`
   gives the `cuts` in seconds, so you can tell which shot plays at the user's time.
2. If the comment isn't clear from the edit, look at a frame sheet of the draft around it.
3. Make the smallest change that answers it:
   - another shot: `pmag edit swap <number> <shot>`;
   - longer or shorter: `pmag edit trim <number> --out <change>`;
   - order: `pmag edit move <number> --to <number>`;
   - speed: `pmag edit speed <number> <speed>`;
   - framing: `pmag edit crop <number> --format <format>`;
   - colour: `pmag edit look <name> --strength <0 to 1>`;
   - transitions, effects and sounds: `pmag build` with the whole `clips`, `effects` or
     `sounds` list, changed. A list replaces the old one, so a list of one shot makes a
     one-shot reel.
4. Say in one line what changed, such as "At 0:12, shot 4 ends a beat earlier."

## Rules

- When a comment can be read two ways that differ a lot, ask. Otherwise take the likely
  reading, and say which.
- When no tool can do what a comment asks, say so, and offer `pmag request-tool`.
- A change can be taken back with `pmag edit undo`.
- After all the comments, render one draft and judge it, then report.
