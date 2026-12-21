---
name: judge-draft
description: What to check in a draft before the user sees it, and how to check it cheaply. Use after every draft render.
---

# Judging a draft

Check the draft yourself first. The user's time is the scarcest thing in the project.

## Look

1. Run `pmag review-pack --json`. It gives:
   - the draft and its warnings (a transition that fell back to a cut is named there);
   - the edit: shots, effects (text too), insets, mix and sounds with their times;
   - `cuts`: `at`, each cut's time on the draft frame it lands on, the step of a beat it
     falls on (`beat`, such as `12.25b`), `off_by`: the nearest step minus the cut, in
     seconds, so negative means the step came earlier, and `off_hit`: the nearest song hit
     minus the cut (null when the song has no hits). In a fast burst a cut is fine when
     either is within a frame;
   - the open comments, and `kept_comments`: the done ones that the user's sort says must
     hold in every draft;
   - two sheets to read: every shot once, and the moments that matter (the opening, each
     transition, each effect and inset, the ending).
2. `pmag watch --draft --json` lists the stretches of the draft that are black or frozen for
   half a second or more, with `at` and `until` in seconds of the reel. It costs no tokens.
   A freeze or a fade to black that the edit asks for is listed too, and so can be a photo or a
   very still tripod shot: look before you fix one.
   It does not judge anything else, so do the checks below.
3. `pmag watch --draft --story --json` lets the video model watch the draft cold: it never
   sees the brief or the pitch. For each part of up to 6 s it tells `what_happens`, `who`,
   `mood` and timed `events`, in seconds of the reel. It costs no tokens, but takes about
   11 s a part (measured on clips) and waits its turn behind other watching, so give the
   command a timeout of 10 minutes. Read `pmag health --json` first, and skip it if `room`
   is false. Parts of an unchanged draft are not watched again. Read the parts
   in order as one story.
4. `pmag frames --draft --start <s> --end <s> --count 6` only where something needs a closer
   look.

## Check

- Every kept comment in the pack still holds in this draft, and so do the taste notes
  (`pmag taste --json`).
- Everything the brief and the chosen pitch promised: the opening, the pacing, where cuts
  fall, the ending and the length.
- The chosen pitch's motifs (`pmag pitch show <id> --json`): each is used where the pitch
  said and no more often than its `budget`, a heavy transition (zoom, push, tiles) is not
  repeated within four bars, every heavy transition has a sound near its cut and every sound
  has a picture change, and a hold follows each burst. Read these from the edit and the
  draft's stills.
- The cold story matches the chosen pitch: the same people, the same order of what happens,
  and the moment the pitch builds to. Where it doesn't, the edit may not read to a new
  viewer: look at that stretch on frames before you change anything, because the model's
  words and times are hints, not facts. A part it tells wrongly on frames that show it
  clearly is the model's mistake; a part that shows something other than the pitch's
  moment, or cuts it off, is the edit's. A story the model can't tell at all is no fault
  of the draft on its own.
- No shot repeats by mistake.
- Transitions have no frozen, black or missing frames.
- The subject stays in frame in each format.
- No frame is clipped to white or crushed to black, unless it is meant to be.

## Then

- Fix what fails, render again and check only what changed.
- After two rounds, show the draft to the user with what you couldn't fix, and why.
- Tell the user what to look at first, in one or two lines.
