---
name: fix-comments
description: Turn the user's comments on a draft into changes, and say what changed. Use whenever the user comments on a draft.
---

# Fixing comments

A comment about which shots are in is their own ask to change ticks (pmag-driver, **Ticks**).

Before you change anything, read judge-draft's `goal.md`.

## Find the cause first

A note says where something felt wrong. The thing it names is the nearest thing the user could
point at, and a cause they give is a clue. You are the director: find what is really wrong.
Before you change anything, work out these four for each note:

1. **What is there.** Look at that place: frames, the edit, the song and the sounds, and the same
   moment of the reference, if there is one (follow-reference). Measure
   what can be measured, such as how far a hit is from the beat or how large a zoom is.
2. **Why it bothers a viewer.** Imagine only the named thing changed: another colour, a
   shorter length. If the place would still feel wrong, the cause is larger: the effect
   itself, the shot, too many alike, or where it sits in the song.
3. **Where else.** Find every other place in the edit with the same cause, and settle them
   together. A trick that keeps coming back often covers for something, such as too few shots.
4. **Your pick and why**, out of everything the kit can do and not only the tool that is there
   now. Then one or two other ways, and the plain one, such as a straight cut.

Then act:

- **They told you what to do, and it can be done** ("one second longer", "black and white"):
  do exactly that. If you see something better, add it in one line.
- **The cause is larger than the note:** build your pick, not the small change with a doubt
  beside it. Say what you did instead of the literal note, why, and the other ways.
- **The readings lead to really different videos**, or your pick loses something they said they
  love: show the options with your pick first, and fix the other notes meanwhile.
- **They say it again after hearing your reason:** do it their way.

## What they like

A comment with `liked` asks for no change. It is not open and is never marked done. Leave that
moment as it is in later drafts unless another note needs it, and say so when you must change
it. When its `sort` has `keep` false, they stopped keeping it: you may change it, and never
sort it with `--keep` again. A comment in words that only praises, such as "I like this", gets
`pmag comments --like <number>`. To teach a taste from a liked comment, sort it with `--keep`
beside `--taste`: a sort without `--keep` takes it out of the kept comments.

## A note about one part

`part` is the path in `pmag layers` of what the user picked, such as `effects/2`,
`clips/3/then` or `song`, and `about` is its name then: "too much" means too much of that.
Both count in the revision that they watched. Later edits can renumber parts, so check with
`about`, the time and `clips`. `pmag layers --revision <number> --alternative <letter> --part <part> --json` gives
its settings. `look` is everything that changes how the picture looks, so find which of it
they mean; a part such as `clips/3/grade` is only that one. `whole_video` is about the whole
video and names no clips.

## Changed by hand since

With `changed_by_hand` the user swapped the shot or changed the words themselves after the note
(pmag-driver, **Changed by hand**). Look at the new shot first. If the note no longer fits, say so
and leave it open.

## Loved, to learn from

A comment with `to_learn` asks you to learn from it, also when nothing else is asked: they
want more of it in future videos. Look at that moment, learn from it as the taste skill says,
then `pmag comments --sort <number> --keep`, with `--taste <id>` when a note came of it. When
its `sort` already has `tastes`, they rewrote a note that you learnt from: update those taste
notes (`pmag taste add --replaces <id>`) and add no new ones. For colours, `pmag layers --part
settings/grade` with the `--revision` and `--alternative` of the comment gives the exact
settings. In the chat, save one with `--love` and learn from it at once.

## For each comment

1. Start from `pmag comments --json`, open ones first. A comment can also come in the chat:
   save it with `pmag comment "<words>" --at <seconds>` so that it is listed, and use its
   `clips`. Add `--revision <number>` (and `--alternative <letter>` if it isn't the current
   alternative) for the draft that the user watched, which the user's words say;
   without them it is the current revision.
2. `clips` says where it is: the place (`slot`) and `second` of that clip on screen, for the
   revision that was watched. The edit may have changed since, so check it against the
   current one: `pmag build --outline` names each part with its time, and `pmag build --show <parts>`
   prints the ones at that place (build-edit). The text says what the user wants of the video.
   A comment with `x` and `y` points at a spot of the picture, as parts of the frame from
   the left and the top. It is about whatever is there: a layer, text, an inset, or else
   the footage. Read the picture at its `still`, which marks the spot, before you change
   anything. In the chat, save one with `--x`, `--y` and `--format`. `still` is empty when
   the draft that was watched is gone; then use the edit and a frame sheet.
3. If the comment isn't clear from the edit, look at a frame sheet of the draft around it.
4. Decide how to sort the comment, for `pmag comments --sort <number>`:
   - About this video only (a shot, a moment, a caption's words, this song): add `--keep`
     if it must hold in every later draft, such as "first caption on the lyric at about
     11 s". Otherwise it is a one-off.
   - About how the user likes videos in general (pacing, how long shots hold, fonts,
     how many effects, length), such as "the captions are too big". When a skill already says it,
     follow the skill, say so and sort the comment without `--taste` (a liked one with `--keep`).
     Otherwise keep it with
     `pmag taste add --kind like|dislike --topic <topic> --source "comment <n>"
     "<their point, about the style>"` and add `--taste <id>`, with `--video-type <kind>` when their point holds only
     for that kind of video. Write the cause you found and
     not only the thing they named, so that the next video avoids it. A comment can be both.
     What is about effects, transitions or text animations, also in general, is kept as the taste
     skill says, instead of a note: split a comment that holds both.
   - Unsure whether it is general: keep it for this video and ask once in the chat.
   - A lesson that a skill of this kit should teach every session, not only this user's
     taste (such as a way to use an effect well): ask the user once
     whether to send it to the builder as a skill change (pmag-driver, "A tool that doesn't
     exist").
   - Say in one line what was kept, such as "Kept as taste: small captions." Sorting
     again replaces the old sort.
5. Make the smallest change that removes the cause:
   - another shot: `pmag edit swap <number> <shot>`;
   - longer or shorter: `pmag edit trim <number> --out <change>`;
   - order: `pmag edit move <number> --to <number>`;
   - speed: `pmag edit speed <number> <speed>`;
   - framing: `pmag edit crop <number> --format <format>`;
   - colour: find what makes it, the shot's own grade or zones, the reel's grade, a `colour_map`
     over the reel or its look, and change that one (color-grader);
   - transitions, effects and sounds: `pmag build --changes` with only what differs, such as
     `clips/5/then` or `effects/2`, after `pmag build --show` of those parts (build-edit). Never
     write a whole list again to change parts of it: a list replaces the old one, so a list of
     one shot makes a one-shot reel.
6. After the fix, `pmag comments --done <number> --note "<one line on what changed>"`,
   with the `--sort` from step 4 in the same call; with no change to make, sort it alone.
   The note says what changed, never a place or coordinates. Write times like "1.5 s", with
   two decimals at most: two numbers with three or more decimals read as coordinates.
   Mark done only what really changed. `--done` is refused until a new revision has been made
   since the comment; undo, redo, restore and pick don't count. If no change is needed, or no
   tool can do it, leave the comment open and say why in the chat.
7. Say in one line what changed, such as "At 0:12, shot 4 ends a beat earlier."
   Where you did more or other than the note asked, add the cause and the other ways.

## Rules

- When no tool can do what a comment asks, say so, and offer `pmag request-tool`.
- A change can be taken back with `pmag edit undo`.
- After all the comments, render one draft and judge it, then report.
- Then keep every pitch current, the chosen one too: revise each pitch that is behind, as the
  pitch skill says in "Keeping every pitch up to date". No render is needed for that.
