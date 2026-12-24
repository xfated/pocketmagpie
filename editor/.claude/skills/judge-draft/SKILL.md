---
name: judge-draft
description: What to check in a draft before the user sees it, and how to check it cheaply. Use after every draft render.
---

# Judging a draft

Check the draft yourself first. The user's time is the scarcest thing in the project.

## The plan first

Read the pitch's plan again (`pmag plan show <id>`) and go through it move by move on the sheets
below: is the move there, does it show what turns into what, and would a stranger get it? A move
that is missing or can't be understood comes before everything below. When a check below disagrees
with the plan, the plan wins, unless the picture is really broken. The user's comments, the brief
and the taste notes win over the plan: a move they ruled out isn't missing.

## Look

`pmag draft --json` renders the draft and gives steps 1 and 2 in one answer: `review` and `vet`.
With `--changes` or an edit it builds that first (build-edit). When the answer has `pages`, ask for
all the others in one call (`pmag draft --json --page 2; pmag draft --json --page 3`), without the
edit. Each cut-out in `cutouts` was just made and nobody has looked at it: read its sheet and judge
it with `pmag check-cutout` (effects, `cut-outs.md`), because `pmag render` refuses it until then.
Then look at the whole draft, before any sheet of `vet`:

**Someone will pause this video anywhere.** Run `pmag frames --draft --whole --json` and start one
fresh `viewer` with only the `files` in its prompt: no word about the plan, and don't read those
stills yourself. A picture on its list that the plan asks for, such as the blur in the middle of a
whip, stays. Fix every other 6 and up, by making it well and not by taking a main move out. Look
closer at a 3 to 5, and fix it or have a reason that a stranger would
accept. To overrule the viewer, look at that place and name what the plan asks for there: "it looks
fine to me" is no reason. Open stills (`pmag frames --draft --start <s> --end <s> --count <n>`) only
of the times it names, or where a check below asks for them. The draft is not finished while a 6 or
more is open, unless three viewers are used up.

After rendering fixes, start a new `viewer` on the new draft, at most three for one video, not counting those
for the hard moves (build-edit). Tell the user what is still rough after the third. For a small change the user asked for, and the rough drafts of explore, start
none: look at the changed times yourself.

When `vet` has `left` above 0, not every place has a sheet yet: judge what it gave and fix what
is wrong with `pmag draft --changes`, which puts the other places off. When nothing is left to fix,
run `pmag vet --json` until `left` is 0.

1. `review` is what `pmag review-pack --json` gives, without the edit:
   - the draft and its warnings (a transition that fell back to a cut is named there);
   - `to_fix`: what a count shows to be wrong, with `what`, `at`, the `shots` and a `detail`.
     It has the open comments, the warnings, cuts, words and lettering that differ from
     the reference's (`reference_...`), a song change with nothing on it, a run of shots with nothing
     that leads from one to the next (`plain_run`: compare it with the plan), an even pace, a reel
     with no look of its own, a draft that its grading made darker (`darker`: lift the reel, or say
     why this video should be dark), actions cut short, a clip that keeps coming back (put another
     clip there; in a loop that the reference has too, only when the user minds repeats),
     repeated footage, unused moments, more kinds of transition than
     `checks.transition_kinds`, one kind used with different lengths or angles, and sound
     effects lost under the rest or far louder than it (`sound_buried`, `sound_loud`;
     `pmag sound-levels --json` measures every effect again with no render). Fix each one or
     have a reason for it, such as the plan's own choice;
   - for the edit itself, `pmag build --outline` gives each part with its
     time, and `pmag build --show <parts>` the ones you need (build-edit);
   - `cuts`: `at`, each cut's time on the draft frame it lands on, the step of a beat it
     falls on (`beat`, such as `12.25b`), `off_by`: the nearest step minus the cut, in
     seconds, so negative means the step came earlier, and `off_hit`: the nearest song hit
     minus the cut (null when the song has no hits). In a fast burst a cut is fine when
     either is within a frame;
   - `cut_short`: each shot that ends before a saved moment or a timed event of its clip
     has played out, with the action, its `start` and `end` in the clip, where the shot
     `ends`, `missing`: the seconds of the reel the rest would take, and `people`: whether
     the moment names people or a person was seen during the action (null when that can't
     be told). Events from the
     notes are hints: when one has `sure: false`, check it on frames before you act on it;
   - `reference`: the draft against the brief's reference, shot by shot and word by word, with
     its `sheets` to read (follow-reference). It is null when the brief names none;
   - `song_parts`: the reel split where a listener hears the song change. For each part, the
     `change` that starts it, `cut` (the nearest cut minus the change, in seconds),
     `on_screen` (what else starts there), and how many `shots` start in it, the `shortest`
     and the `longest`;
   - `clips_used` of `usable_clips`, and `unused_moments`: the checked moments the draft leaves
     out;
   - the open comments, and `kept_comments`: what must hold in every draft, which is the
     done ones that the user's sort keeps and the liked moments;
   - two sheets to read: every shot once, and the moments that matter (the opening, each
     transition, each effect and inset, the ending).
2. `vet` is what `pmag vet --json` gives, without `sheets`: every place that has no verdict yet, on
   sheets. They show the frames around each cut and through each transition, the cells of a collage as they land, each inset, and
   for a drawn or masked part the same crop without it beside with it. With formats of
   different shapes, each has its own places (`c3@square`). Judge places from the viewer's list:
   one where it names no 6 or more is `good`. It sees
   only the first format, so read the sheets of places in the others. Read a place's `sheet` when you have a
   doubt, when it is over too fast for stills, as many transitions, landings and masked parts are,
   or when there is no viewer. Read those sheets in one go, and never look at a place twice in the same draft. Ask the same
   question of every sheet: what is the worst thing here, from 0 to 10? A 6 or more that
   the plan doesn't ask for is `bad`. Look for:
   - a cut: the eye has to jump, because the main subject is at another place on the screen before
     and after it (craft, "Keep the eye in one place"), two frames so alike that it looks like a
     jump, a flash of a wrong shot, a subject cut off. A late landing does not show in stills:
     judge it by `off_hit`, and by `off_by` only where the song has no hit nearby, because a late
     cut can still sit on a small step;
   - a transition: black edges or gaps, a repeated or stretched edge, a frozen or missing
     frame, a panel or piece that hides the footage for no reason;
   - a masked or drawn part: letters over what they should stand behind or behind what they
     should stand over, a subject with a part missing, boxy or stepped edges, an edge that
     jumps from frame to frame, words that can't be read against the picture;
   - what the recipe in effects says to look for.

   Give each place a verdict: `pmag vet <ids> good --seen "<what the frames show>"` (ids with
   commas between), or `bad`. Say what you or the viewer saw and not what was meant. A place changes its look
   with the edit, and then it comes back. Fix a bad one, or do the same job another way, and
   vet it again. The user never sees a draft with a place that is bad or not vetted.
3. `pmag watch --draft --json` lists the stretches of the draft that are black or frozen for
   half a second or more, with `at` and `until` in seconds of the reel. It costs no tokens.
   A freeze or a fade to black that the edit asks for is listed too, and so can be a photo or a
   very still tripod shot: look before you fix one.
   It does not judge anything else.
4. `pmag watch --draft --story --json` lets the video model watch the draft cold, without the
   brief or the pitch. For each part of about 6 s it gives `what_happens`, `who`, `mood` and
   timed `events`, in seconds of the reel. It costs no tokens but takes about 11 s a part
   (measured on clips) and waits while the model watches clips, so give it a timeout of 10
   minutes. Read `pmag health --json` first and skip this step if `room` is false. Parts of
   an unchanged draft are not watched again. Read the parts in order as one story.

## Check

- Every kept comment in the pack still holds in this draft, and so do the taste notes
  (`pmag taste --json`).
- It follows the reference, if there is one, as closely as the brief's `follow` says. With `exactly`:
  every point of follow-reference, "After every render", and no cut or caption off its time without a reason.
- Everything the brief and the chosen pitch promised: the opening, the pacing, where cuts
  fall, the ending and the length.
- The chosen pitch's motifs (`pmag pitch show <id> --json`): each is used where the pitch
  said and no more often than its `budget`, a heavy transition (zoom, push, tiles) that comes
  back soon is part of a chain or has a reason, every heavy transition has a sound near its cut unless it was
  left silent on purpose, every sound goes with something seen (effects), and a hold follows each burst. Read these from the edit and the
  sheets of `review`.
- Each change in `song_parts` is seen as well as heard: a cut on it, or something in
  `on_screen`, and on the sheets the picture turns there. A shot held through a change on
  purpose is fine when the pitch says so.
- The rhythm differs from part to part: compare `shots` for the length of each part,
  `shortest` and `longest`. When they are much the same, recut (craft, "Pacing"), unless the
  pitch chose an even pace.
- Each shot follows from the one before, as its `link` in the pitch says.
- The thread (craft) can be followed on the sheet of shots alone, from the opening to the ending.
- Each strong moment in `unused_moments` has a reason you can tell the user.
- Every `cut_short` entry: let the shot run to the action's end, or end it before the
  action starts. Leave one only for a reason you can tell the user, such as their ask for
  pace. An entry with `people: false` is usually scenery (mist, water, a tilt), which may
  end anywhere: leave it, with no comment to the user, unless a frame shows an action that
  hasn't finished, such as hands or an animal.
- The cold story matches the chosen pitch: the same people, the same order, the moment it
  builds to. Where it doesn't, look at that stretch on frames first, because the model's words
  and times are hints. A part told wrongly on clear frames is the model's mistake; a part that
  shows another moment than the pitch's, or cuts it off, is the edit's. A story the model
  can't tell is no fault of the draft.
- Every shot the chosen pitch gave a `sound` has it in the edit, with the song lowered
  (`mix`), unless the user agreed to drop it. You can't listen: ask the user how it sounds.
  A sound that `to_fix` doesn't name is only neither lost nor far too loud. Whether it
  feels right is the user's call.
- Every J and L cut (`sound_before`, `sound_after` in `pmag build --json`): the song is low
  while the sound is heard without its picture, no line in `pmag captions` starts or
  ends exactly where that sound does (it is probably cut off), and no other shot's speech is
  under it.
- The look the pitch chose is there in every shot on the sheet of shots, as strong as it was
  meant, and no shot is too dark or falls out of it. When the video still looks like it came
  from a phone and the brief didn't ask for that, grade again (grade, "The look").
- It meets the standard (craft): imagine it posted now, as it is. Name what looks like a
  template, dated, unfinished or too safe, and fix it. Plain cuts are too safe where nothing links
  them and neither the mode nor the reference asks for them.
- A line, grid or caption leaves when its job is done and never covers the best picture. Check
  that a caption which stays can be read over its busiest shot.
- Each transition, zoom and effect does something for its shot that you can name. A trick
  used in many shots needs a reason too (fix-comments, "Find the cause first").
- No shot repeats by mistake.
- The subject stays in frame in each format.
- A cut-out that snaps in shows the whole object and nothing else, and its edge does not
  flicker. If not, judge it bad (`pmag check-cutout`) and repair it (effects, `cut-outs.md`).
  Look at `pmag frames --draft` where each piece lands: it does not land on a face of the
  shot before or slice across a person. If it does, move the landing or choose another piece.
- No frame is clipped to white or crushed to black, unless it is meant to be.

## A reviewer who didn't make it

You made this draft, so you see what you meant. Before the user gets it, once your own checks pass and no 6 or more of
the last `viewer` is open or three are used up, start one `reviewer` with the user's own words and the plan's id, plus the
workflow's id when you work with `--workflow`. Don't tell it what you think of the draft. Skip it for the rough drafts of explore, and for a
small change the user asked for.

- Look at each fault it reports on the frames. Fix it, or write why it stays.
- **Repair a main move, never remove it.** Cutting it, shrinking it or putting a plain cut or a stock
  transition there is no fix. Try another way to make the same move first (effects). When none works,
  keep the better version and tell the user what is still rough.
- Leave alone what it says works.
- After the fixes, start one new `reviewer`, which hasn't heard of the first. Fix what is still broken, then
  show the draft. Two reviews are enough.

## Then

- Fix what fails, render again and check only what changed.
- When `pmag brief --json` has `one_pass` true, the one-pass skill says when to stop. Otherwise,
  after two rounds, show the draft to the user with what you couldn't fix, and why.
- Tell the user what to look at first, in one or two lines.
