---
name: study-clips
description: What to look for in a clip and how to note it once. Use before a pitch, and when a clip has no note.
---

# Studying clips

Looking costs tokens, so look once and keep what you saw as a note.

## The order

Start with `pmag brief --json` and the brief's list of what to look for (brief). Look for
those moments, not for everything.

1. `pmag notes list --json` and `pmag moments list --json`. Plan from the notes and moments
   that exist. Don't look at those clips again unless you are choosing a moment in one.
2. `pmag contact-sheet --top 20` shows the best moments of every clip on one sheet. It is the
   cheapest first look.
3. For a clip without a note, `pmag frames <clip> --json`, read the sheet, then
   `pmag notes set <clip> "<note>"`.
4. A long clip can hold several scenes. Read it in parts, such as
   `pmag frames <clip> --start 0 --end 60 --count 12`, then the next part, and note where the
   scene changes.
5. Before you use a moment, look closer: `pmag frames <clip> --start <s> --end <s> --count 8`
   over two or three seconds.

## Many clips: batches

When many clips have no note:

1. Split them into batches of a few clips each.
2. Start one `clip-reader` per batch, all in one turn so they run side by side. Give each the
   look-for list and its clip names. Pass `model` only when the user picked a cheaper model.
   Each reader reads the brief with `pmag brief --json` and saves a note and its timed moments
   for every clip (see "What a moment says").
3. Start no other kind of subagent.
4. Wait for every report, then run `pmag notes list --json` and `pmag moments list --json`
   and check the shortlist up close yourself (step 5 above).

## What a note says

One paragraph, at most 1,500 characters:

- What is in it: the subject, what happens, the kind of setting.
- Light and colour: time of day, too dark or too bright, flat grey footage that needs a
  conversion.
- The camera: still, handheld, panning, from a vehicle. Say how sure you are.
- The parts to avoid, with why.
- Speech or sound worth keeping.

No place, landmark, street or sign that tells where it is, even when you can read it.

## What a moment says

Save each moment that fits the brief with
`pmag moments add <clip> --start <s> --end <s> --tags <tags> [--people <names>] "<what happens>"`,
such as `pmag moments add c012 --start 41 --end 45 --tags laughing,toast --people Sam "Everyone
turns to Sam as he raises a glass"`. Tags are your own words, from the brief's list of what to
look for. Name people only as the brief's `people` names them. The note stays one paragraph on
the clip as a whole. A helper that studies some clips saves its own moments, and needs no other
command.

## What stills can't show

- Shake and speed happen between stills. Judge them on a short part with many stills.
- In `pmag frames --json`, each second has `steadiness`, `sharpness`, `exposure`, `motion`,
  `light`, `black` and `white`. Low steadiness can come from things passing close to the
  camera, not from shake. Check on a close sheet before you drop a clip for it.
- `pmag shots --json` gives each moment a `total` score. A low score is a hint, not a
  verdict. It scores sharpness and steadiness, not expression: a blurry laugh can be the
  best shot of the party.
- Laughter, cheering and loudness can't be found yet. Look for their signs in faces and
  bodies.
