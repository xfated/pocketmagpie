---
name: study-clips
description: What to look for in a clip and how to note it once. Use before a pitch, and when a clip has no note.
---

# Studying clips

Looking costs tokens, so look once and keep what you saw as a note.

## The order

Hard rule: the video model's times and actions are hints. It can name the wrong person,
object or action and be seconds off. Never trust a moment from its text alone. Either check
the span before you save it, with `pmag frames <clip> --start <s> --end <s> --count <n>`
where `<n>` is (end - start) / `checks.gap` + 1, rounded up. Or save it, then run
`pmag moments check <id>` and fix or remove the moment if the stills disagree. Save the
times and words of what the stills show. Before you pitch, every moment you use must be
checked: `pmag moments list` marks the others `(not checked)`.

Start with `pmag brief --json` and the brief's list of what to look for (brief). Look for
those moments, not for everything.

1. `pmag notes list --json` and `pmag moments list --json`. Plan from the notes and moments
   that exist. Don't look at those clips again unless you are choosing a moment in one.
   `pmag tags groups --json` gives an overview of what is in which clip. To look for one
   thing, shortlist with `pmag tags find waterfall walking --json` before you read results
   clip by clip. Tags are hints like the model's text: when stills show a tag is wrong or
   missing, run `pmag tags remove <tag> <clip>` or `pmag tags add <tags> <clip>`.
2. The first look at clips that aren't watched is the video model on this Mac, which watches
   every clip in the background, so you don't. If the `proxies` step is ready and
   `clips_not_watched` in `pmag status --json` is 0, start nothing and go on with point 3. If it
   is null, the saved view can't be read: run `pmag watch --all --background` for the fix.
   `failed` in `pmag watch --progress --json` names the clips that `clips_failed_to_watch`
   counts, with the reason. If the reason is the model or its parts, not the clip, fix that and
   run the queue once more. For clips that fail again, or that the model can't read, look at
   frames (point 5): don't start the queue for them.
   1. Read `pmag health --json`. If `room` is false, don't start the queue: tell the user in
      one line that memory is short. Otherwise run `pmag watch --all --background --json`
      and tell the user it runs on their Mac. If it says `started: false`, a queue is already
      running.
   2. Ask the brief's questions first. Then wait with `pmag watch --progress --wait 100 --json`
      and repeat it until `seen` equals `total`: the best part of every clip has been
      watched, which is enough to start planning. Go on with 3. The rest is watched in the
      background; read the results again before you choose the final moments. Don't check
      `pmag health` in between: the queue waits for memory by itself. If it stopped with `waiting` set, that clip is waiting
      for memory, not failed: tell the user, and run the queue again once memory is free.
      If `error` is set, or `running` is false and `finished` is null, the queue stopped:
      tell the user the error, and once it is fixed, run
      `pmag watch --all --background --json` again. It goes on where it stopped.
   3. Read `pmag watch --results --json`. It gives, for each clip, how many parts it has, how
      many failed and one short line per part. It leaves out a failed or unwatched count of zero. Then
      `pmag watch --results <clip> --json` for the clips you need in full: `action_arc`,
      `camera`, `mood`, `events` (each with `start`, `end`, `what` and `sure`, in order) and
      `awkward`, in seconds of the clip, and `shapes` (`what` and `where` in the frame) and
      `light`, for the "For joins" line of the note. `--results` never starts the model.
      `owner_says` is the user's own note on the clip: where it differs from the model's text,
      follow their note, and leave it as it is.
   4. Write each clip's note from that text with `pmag notes set`. Save each moment that
      fits the brief with `pmag moments add`, and check it (the hard rule above).
   5. Look at frames where the model failed, an event has `sure` false or two events could
      be mixed up. `camera` with seconds in it is measured from the picture, but a `push in`
      can be a zoom or a step closer. Without seconds it is the model's guess. `[name]`
      stands for a name the model gave, which may be wrong: look at a frame or ask the user.
      A name at the start of a sentence can slip through, so never copy a name into a note.
   If `pmag watch` stops because the model, or the parts that run it, are missing or
   out of date, tell the user to run `pmag models fetch watch`, and go on with steps 3 to 7.
   When the user adds clips later, run `pmag watch --all --background --json` again after
   `pmag proxies` makes their copies. It skips what is saved, and a running queue takes
   new clips by itself. `pmag proxies` leaves out the clips the last queue failed on.
3. `pmag contact-sheet --top 20` shows the 20 best shots on one sheet. It is the
   cheapest look with pictures. `pmag highlights` shows every clip.
4. Hear every clip once with `pmag sound-timeline --all --json`, even clips with a note:
   the video model's notes describe the picture, not the sound. It lists the kinds of
   sound in each clip and for how many seconds. The first run hears each clip, which can
   take a while on many clips. Run it once step 2's queue has finished (`finished` is
   set), or at once if no queue can run: each kind is checked against what the video model
   saw. The classifier often mistakes the car you ride in for a train or rain, and feet on gravel for traffic or fireworks, so
   use a sound when `seen` is true, or null once you have checked it on stills. Kinds in
   `unseen` were heard where nothing that makes them was seen: never use them. If nothing
   is seen, run step 2's queue again: it also watches again clips watched
   before this check. For a clip with a kind worth keeping,
   `pmag sound-timeline <clip> --json` gives the spans with their `seen`. Look at stills around them
   (`pmag frames` with `--count` as in the hard rule) and save the moment with the kind
   among its tags, such as `--tags train,sound`. Say in its text when
   people out of view talk over it. Where only voices are heard but the picture shows something that makes a
   sound, look and save it too, as unsure. If `pmag sound-timeline` gives an error, go on with frames.
5. For a clip without a written note, `pmag frames <clip> --json`, read the sheet, then
   `pmag notes set <clip> "<note>"`.
6. A long clip can hold several scenes. `pmag scenes <clip> --json` lists them, each with its
   start and end, on one sheet with a still for each. Read that sheet first. The settings behind
   the cuts were measured, but the cuts are still suggestions: confirm each one from
   the stills, and look again where a pan may hide a change or a flash may make a false one.
   Then look only at the scenes the brief needs, with
   `pmag frames <clip> --start <start> --end <end> --count 12`, and say in the note where each
   scene starts.
7. `pmag moments check <ids>` makes one sheet of close stills for several saved moments,
   and with no ids for every moment not checked yet.

## Clip readers, when the user asks

Use clip-reader subagents only when the user asks, such as "use haiku for a first pass".
Otherwise read the video model's text yourself, as in step 2.

1. Read `pmag health --json`. Start readers only when `room` is true, and never more than
   one while the video model runs (the queue counts).
2. Split the clips without a written note into batches of a few clips each.
3. Start one `clip-reader` per batch, one at a time: start the next batch when the last one
   reports. Each reader runs the video model on this Mac, and readers side by side made it
   too slow to use. Run more at once only when the user asks, up to the number they give; if
   they give none, ask. Give each the look-for list and its clip names. Pass `model` only
   when the user picked a cheaper model.
   Each reader reads the brief with `pmag brief --json` and saves a note and its timed moments
   for every clip (see "What a moment says").
4. Start no other kind of subagent for this. The `planner` comes after it (pitch).
5. Wait for every report, then run `pmag notes list --json` and `pmag moments list --json`
   and run `pmag moments check` on the shortlist yourself.

## What a note says

One paragraph, at most 1,500 characters:

- What is in it: the subject, what happens, the kind of setting.
- Light and colour: time of day, too dark or too bright, flat grey footage that needs a
  conversion.
- The camera: still, handheld, panning, from a vehicle. Say how sure you are.
- The parts to avoid, with why.
- For joins, in one line that starts with "For joins:", what could tie this clip to another
  one: up to three strong shapes or lines with where they sit (such as "round clock, upper
  middle, a third of the height" or "road leading to the centre from below"), the skyline or
  horizon and its height, a level line that crosses four or more colours, a clear reflection and where it begins, and the light (its colour,
  its side, the time of day). Heights and places are parts of the frame, by eye. Leave out
  what the clip doesn't have. Always note, with place and seconds, each source of light in the
  picture (sun, lamp, flame, glint), its strongest colour, and anything that fills or crosses the
  frame, even in a blurred pan: it can hide a cut, so look there a few frames apart.
- Sound worth keeping, with its times. `wind_noise` is noise, not sound to keep.

No place, landmark, street or sign that tells where it is, even when you can read it.

## What a moment says

Save each moment that fits the brief with
`pmag moments add <clip> --start <s> --end <s> --tags <tags> [--people <names>] "<what happens>"`,
such as `pmag moments add c012 --start 41 --end 45 --tags laughing,toast --people Sam "Everyone
turns to Sam as he raises a glass"`. Tags are your own words, from the brief's list of what to
look for. Name people only as the brief's `people` names them. The note stays one paragraph on
the clip as a whole. A helper that studies some clips saves its own moments, and needs no other
command.

When the check sheet shows it, the words also say which way people and things move and look
on screen: "she turns from left to right", "the car leaves on the left". Match cuts are found
from these words.

## What stills can't show

- Shake and speed happen between stills. Judge them on a short part with many stills.
- Camera moves and the subject's path are in text: `pmag motion <clip> --json` (see build-edit).
- In `pmag frames --json`, each second has `steadiness`, `sharpness`, `exposure`, `motion`,
  `light`, `black` and `white`. Low steadiness can come from things passing close to the
  camera, not from shake. Check on a close sheet before you drop a clip for it. To drop a
  clip from everything, run `pmag set exclude_clips=c014,c022` (write the whole list each
  time); `pmag set exclude_clips=null` brings them all back. It leaves the cut, the shot
  lists, contact sheets, `pmag fits` and the watch queue. `replaced` in the answer lists the
  reel places that were refilled, and `removed_insets` and `removed_collages` list the
  insets and collages that were removed because they used a left-out clip. Effects stay
  where they were, so check any effect that sat over a removed collage.
- `pmag shots --json` gives each moment a `total` score. A low score is a hint, not a
  verdict. It scores sharpness, steadiness and light, not expression or mood: a blurry laugh can
  be the best shot of the party, and a streaked, foggy or dark shot can give a video speed or
  mood, meant or not. Look before you drop one, and say in the note what it could add.
- `peak` is how sure the classifier is, not how good the moment is. It can miss quiet
  laughs and take a loud room for cheering, so check the stills before you save a moment. How sure
  it must be is a first guess that has not been measured yet. A
  sudden jump in `loudness` with no event is worth a look too. For the words, use
  `pmag captions` after the cut.
