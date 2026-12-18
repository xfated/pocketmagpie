---
name: fix-comments
description: Turn the user's comments on a draft into changes, and say what changed. Use whenever the user comments on a draft.
---

# Fixing comments

## For each comment

1. Start from `pmag comments --json`, open ones first. A comment can also come in the chat:
   save it with `pmag comment "<words>" --at <seconds>` so that it is listed, and use its
   `clips`. Add `--revision <number>` (and `--alternative <letter>` if it isn't the current
   alternative) for the draft that the user watched, which the user's words say;
   without them it is the current revision.
2. `clips` says where it is: the place (`slot`) and `second` of that clip on screen, for the
   revision that was watched. The edit may have changed since, so check it against the
   current one: `pmag build` prints the edit. The text says what the user wants of the video.
   A comment with `x` and `y` points at a spot of the picture, as parts of the frame from
   the left and the top. It is about whatever is there: a layer, text, an inset, or else
   the footage. Read the picture at its `still`, which marks the spot, before you change
   anything. In the chat, save one with `--x`, `--y` and `--format`. `still` is empty when
   the draft that was watched is gone; then use the edit and a frame sheet.
3. If the comment isn't clear from the edit, look at a frame sheet of the draft around it.
4. Make the smallest change that answers it:
   - another shot: `pmag edit swap <number> <shot>`;
   - longer or shorter: `pmag edit trim <number> --out <change>`;
   - order: `pmag edit move <number> --to <number>`;
   - speed: `pmag edit speed <number> <speed>`;
   - framing: `pmag edit crop <number> --format <format>`;
   - colour: `pmag edit look <name> --strength <0 to 1>`;
   - transitions, effects and sounds: `pmag build` with the whole `clips`, `effects` or
     `sounds` list, changed. A list replaces the old one, so a list of one shot makes a
     one-shot reel.
5. After the fix, `pmag comments --done <number> --note "<one line on what changed>"`. The
   note says what changed, never a place or coordinates. Write times like "1.5 s", with two
   decimals at most: two numbers with three or more decimals read as coordinates.
   Mark done only what really changed. `--done` is refused until the current revision
   differs from the one watched and from the one current when the comment was made. If no
   change is needed, or no tool can do it, leave the comment open and say why in the
   chat. Then say in one line what changed, such as "At 0:12,
   shot 4 ends a beat earlier."

## Rules

- When a comment can be read two ways that differ a lot, ask. Otherwise take the likely
  reading, and say which.
- When no tool can do what a comment asks, say so, and offer `pmag request-tool`.
- A change can be taken back with `pmag edit undo`.
- After all the comments, render one draft and judge it, then report.
