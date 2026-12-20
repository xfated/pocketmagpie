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
4. Sort the comment before you fix it:
   - It is about this video only (a shot, a moment, a caption's words, this song): use
     `--keep` if it must hold in every later draft, such as "first caption on the lyric at
     about 11 s". Otherwise it is a one-off.
   - It says how the user likes videos in general (pacing, how long shots hold, fonts,
     effects, length): keep it with `pmag taste add --kind like|dislike "<their point,
     about the style>"`, then sort with `--taste <id>`. Examples: "cuts too fast, I can't
     focus on a scene", "that caption font looks cringe". A comment can be both.
   - If you are unsure that it is general, keep it for this video and ask once in the chat.
   - If the lesson is one that a skill of this kit should teach every session, not only
     this user's taste (such as "let an action finish before the cut" for craft), ask the
     user once whether to send it to the builder as a skill change. Only on their yes:
     `pmag request-tool "<what the skill should say>" --why "<comment number and the
     user's point>" --skill <skill>`.
   - Say in one line what was kept, such as "Kept as taste: holds long enough to follow a
     scene."
   - The sort is `pmag comments --sort <number>` with `--keep` and `--taste <id>` as above.
     When there is a `--done` call, put the sort in the same call. Sorting again replaces the
     old sort.
5. Make the smallest change that answers it:
   - another shot: `pmag edit swap <number> <shot>`;
   - longer or shorter: `pmag edit trim <number> --out <change>`;
   - order: `pmag edit move <number> --to <number>`;
   - speed: `pmag edit speed <number> <speed>`;
   - framing: `pmag edit crop <number> --format <format>`;
   - colour: `pmag edit look <name> --strength <0 to 1>`;
   - transitions, effects and sounds: `pmag build` with the whole `clips`, `effects` or
     `sounds` list, changed. A list replaces the old one, so a list of one shot makes a
     one-shot reel.
6. After the fix, `pmag comments --done <number> --note "<one line on what changed>"`,
   with the sort from step 4 in the same call. The note says what changed, never a place
   or coordinates. Write times like "1.5 s", with two decimals at most: two numbers with
   three or more decimals read as coordinates.
   Mark done only what really changed. `--done` is refused until a new revision has been made
   since the comment; undo, redo, restore and pick don't count. If no change is needed, or no
   tool can do it, leave the comment open and say why in the chat.
7. Say in one line what changed, such as "At 0:12, shot 4 ends a beat earlier."

## Rules

- When a comment can be read two ways that differ a lot, ask. Otherwise take the likely
  reading, and say which.
- When no tool can do what a comment asks, say so, and offer `pmag request-tool`.
- A change can be taken back with `pmag edit undo`.
- After all the comments, render one draft and judge it, then report.
