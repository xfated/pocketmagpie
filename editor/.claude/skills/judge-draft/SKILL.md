---
name: judge-draft
description: What to check in a draft before the user sees it, and how to check it cheaply. Use after every draft render.
---

# Judging a draft

Check the draft yourself first. The user's time is the scarcest thing in the project.

## The plan first

Read the pitch's plan again (`pmag plan show <id>`). Its second line is the goal: does the draft
reach it, and will a stranger remember the star? Unless `director` is `calm_film`, `follow` is `exactly` or the user asked for
something calmer, will they also wonder how it was done? If not, that comes first. Then go
through the plan move by move on the sheets below. Where a transition of the draft is plainer than
the plan's, such as a blur, a fade or a plain cut that the plan doesn't have, make the planned one.
For every other move: is it there, does it show what turns into what, and would a stranger get it? A
move that is missing or can't be understood comes before everything below. When a check below
disagrees with the plan, the plan wins, unless the picture is really broken. The user's comments,
the brief and the taste notes win over the plan: a move they ruled out isn't missing. A part with `by_hand` is the user's own choice: never
ask for another shot or other words in its place (pmag-driver, **Changed by hand**).

## Look

When an answer has `brief_waiting` (in `review` of `pmag draft --json`), they changed the brief
on the page and the draft isn't ready to show: bring it in first (brief, **When they change the
brief**).

`pmag draft --json` renders the draft and gives steps 1 and 2 in one answer: `review` and `vet`.
With `--changes` or an edit it builds that first (build-edit). When the answer has `pages`, ask for
all the others in one call (`pmag draft --json --page 2; pmag draft --json --page 3`), without the
edit. Each cut-out in `cutouts` was just made and nobody has looked at it: read its sheet and judge
it with `pmag check-cutout` (effects, `cut-outs.md`), because `pmag render` refuses it until then.
An answer without `vet` comes from the folder setting `checks.draft_close_ups=false`: run
`pmag vet --json` for step 2 once nothing is left to fix.
Then look at the whole draft, before any sheet of `vet`:

**Someone will pause this video anywhere.** Run `pmag frames --draft --whole --json` and start one
fresh `viewer` with only the `files` in its prompt: no word about the plan, and don't read those
stills yourself. A picture on its list that the plan asks for, such as the blur in the middle of a
whip, stays. Fix every other 6 and up. Look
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
     the reference's (`reference_...`), a song change with nothing on it, a draft that its grading made
     darker (`darker`: lift the reel, or say why this video should be dark), actions cut short,
     repeated footage (among `optional_notes` unless the brief's `director` is `story_first`: the others may
     bring a scene back on purpose), and sound effects lost under the rest or far louder than it (`sound_buried`, `sound_loud`;
     `pmag sound-levels --json` measures every effect again with no render), and a song too near to
     words that should be understood (`song_near_voice`: leaving it needs a reason, such as words
     that are only colour). Fix each one or
     have a reason for it, such as the plan's own choice;
   - `optional_notes`: counts that may be just what the video wants, in the same form: no look of
     its own, a run of plain cuts, cuts between beats, song hits in a row with no cut and nothing landing, an even
     pace, a clip that keeps coming back, unused moments,
     many kinds of transition, one kind that comes back often, one kind with different lengths or angles. They need no answer and
     no reason, but a cut between beats (`off_beat_cuts`) stays only when it is meant. A run of plain cuts can show that a move of the plan got lost: then put it back;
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
     and after it, two frames so alike that it looks like a
     jump, a flash of a wrong shot, a subject cut off. A late landing does not show in stills:
     judge it by `off_by` and the `off_beat_cuts` note, and by `off_hit` in a fast burst;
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
   It does not judge anything else. When `pmag watch` isn’t available on this machine, look for
   them in the frames of the whole draft, and skip step 4.
4. `pmag watch --draft --story --json` lets the video model watch the draft cold, without the
   brief or the pitch. For each part of about 6 s it gives `what_happens`, `who`, `mood` and
   timed `events`, in seconds of the reel. It costs no tokens but takes about 11 s a part
   (measured on clips) and waits while the model watches clips, so give it a timeout of 10
   minutes. Read `pmag health --json` first and skip this step if `room` is false. Parts of
   an unchanged draft are not watched again. Read the parts in order as one story.

## Check

- Every kept comment in the pack still holds in this draft, and so do the taste notes
  (`pmag taste --json`). Follow a note with `video_types` only when this video is of that kind.
  The draft has no effect that they dislike for this kind of video (`pmag effect-choice --json`),
  and one with a `condition`, liked or
  `sometimes`, stands only as it says.
  When the user says they like or don't want one effect, keep it as the taste skill says.
- It follows the reference, if there is one, as closely as the brief's `follow` says. With `exactly`:
  every point of follow-reference, "After every render", and no cut or caption off its time without a reason.
- Everything the brief and the chosen pitch promised: the opening, the pacing, where cuts
  fall, the ending and the length.
- The chosen pitch's motifs (`pmag pitch show <id> --json`): each is used where the pitch
  said and no more often than its `budget`. Every sound goes with something seen (effects).
- Every cut and the landing of every transition sits on the song: read `off_by` of all `cuts` (in a
  fast burst `off_hit` will do too), and fix what is more than a frame off without a reason in the plan.
- Each change in `song_parts` is seen as well as heard, unless the plan holds a shot through it or has
  the song silent there.
- The ending gives closure: the last picture makes the video feel complete, is sharp, holds long
  enough to be taken in, and ends with the song instead of being cut off by it, unless the plan lets the
  song stop sooner.
- Each shot follows from the one before, as its `link` in the pitch says when it has one.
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
- Every shot the chosen pitch gave a `sound` has it in the edit, with the song lowered (`mix`), unless the
  user agreed to drop it. You can't listen: ask the user how it sounds. A sound that `to_fix` doesn't name
  is only neither lost nor far too loud. Whether it feels right is the user's call.
- No strangers out of view talk over a heard shot, most of all where the song is low or silent
  (`pmag sound-timeline <clip> --min-confidence 0.1 --json`; what helps is in build-edit, `clip-sound.md`).
  Voices that belong to the moment can stay.
- Where the plan has silence, `mix` has it too, and no sound effect fills it.
- Every J and L cut (`sound_before`, `sound_after` in `pmag build --json`): the song is low
  while the sound is heard without its picture, no line in `pmag captions` starts or
  ends exactly where that sound does (it is probably cut off), and no other shot's speech is
  under it.
- The look the pitch chose is there in every shot on the sheet of shots, as strong as it was
  meant, and no shot is too dark or falls out of it. When the pitch changes the colours and
  the draft doesn't show it, grade again (color-grader, `reel-look.md`).
- The user can post it as it is. Name what looks unfinished or broken, and fix it.
- A line, grid or caption left after its job is done is in the way, most of all over the best picture. One that stays on purpose is
  fine; a caption must then be readable over its busiest shot.
- No shot repeats by mistake. One that comes back for a reason is fine.
- The subject stays in frame in each format.
- A cut-out that snaps in shows the whole object and nothing else, and its edge does not
  flicker. If not, judge it bad (`pmag check-cutout`) and repair it (effects, `cut-outs.md`).
  Look at `pmag frames --draft` where each piece lands: it does not land on a face of the
  shot before or slice across a person. If it does, move the landing or choose another piece.
- A person, animal or thing in a scene that it wasn't filmed in has that scene's light, stands whole
  with a shadow on its ground, and keeps its ears, hands and feet in every frame. If not, repair it
  (effects, `cut-outs.md`, which says when light, sharpness or shadow is left out).
- No frame is clipped to white or crushed to black, unless it is meant to be.

## A reviewer who didn't make it

For a change after the user has watched a draft, `goal.md` says whether it needs a reviewer, what to work out first and when to stop.

When the brief's `director` is `movie`, start or skip a `movie-reviewer` as below, and for everything else follow the movie skill,
section 6, in place of this section.

You made this draft, so you see what you meant. Before the user gets it, once your own checks pass and no 6 or more of
the last `viewer` is open or three are used up, start one `reviewer` with the user's own words and the plan's id, plus any
planned move that the user's comments or taste notes changed, and the workflow's id when you work with `--workflow`. Don't tell it what you think of the draft. Skip it for the rough drafts of explore, and for a
small change the user asked for.

- Look at each fault it reports on the frames. Fix it, or write why it stays.
- **Repair a main move before you give it up.** Try another way to make the same move first (effects). When
  none works, invent another one for these two shots that
  you can make well, and tell the user. A plain cut there is no fix, except in a `calm_film`.
- Leave alone what it says works.
- After the fixes, start one new `reviewer`, which hasn't heard of the first. Fix what is still broken, then
  show the draft. Two reviews are enough for a first draft.

## Then

- Fix what fails, render again and check only what changed.
- Before you show a draft with a new song, describe the song, as pmag-driver's songs-and-sounds.md
  says.
- When `pmag brief --json` has `one_pass` true, the one-pass skill says when to stop. Otherwise,
  after two rounds on a first draft, show it to the user with what you couldn't fix, and why.
- Tell the user what to look at first, in one or two lines.
