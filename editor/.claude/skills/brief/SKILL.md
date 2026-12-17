---
name: brief
description: Ask until the need is clear, from an inspiration video if there is one, and get the user to confirm the brief. Use at the start of every new video, before looking at any footage.
---

# The brief

Look at no footage until the user has confirmed the brief. A wrong brief wastes every sheet
after it.

Run `pmag brief --json` first. If it has a brief, play it back and ask whether it still
holds, rather than asking everything again.

## 1. An inspiration video

Ask first: "Is there a video you'd like this to feel like?"

If there is, ask the user to describe it, or to name the parts they like: how fast it cuts,
how it opens and ends, the colour, the text, the transitions. Reading a reference video is
not a tool yet. Say so once.

Then shape the next questions from it. For example: "It cuts on every beat, then slows to
long shots at the end. Do you want that shape, or only its look?" Note which parts to take
and which to leave.

## 2. The questions

Ask in small groups, in plain words, and skip what the user or the settings already say
(`pmag set --json`):

- **What and who for.** The occasion, and who will watch it.
- **People.** Who must be in it, and who must not.
- **A great moment.** What counts: laughing, dancing, a toast, a reaction, a view, a
  surprise. Ask for one or two examples the user remembers.
- **Feel.** The mood, and the mode: cinematic, a creative reel, or simple and clean (craft).
- **Length, formats and song.** For a new song, `pmag song <file> --json`.
- **Avoid.** Anything to leave out: a person, a moment, an effect.

Keep asking while an answer would change the pitch. Stop when it wouldn't.

## 3. Play it back

Write the brief in five to eight short lines, with the reference's parts to take, and ask
"Is this right?" Change it until the user says yes.

Once the user says yes, save it with one command:

```
pmag brief set --occasion "..." --audience "..." --person Mia --person Jun \
  --good-moments "..." --mood "..." --length "45 s" --formats "vertical" \
  --song "song.m4a" --avoid "..."
```

Set the length and formats in the settings too, with `pmag set`. Change a field later with
`pmag brief set --<field>`. Repeat the brief at the top of each pitch.

Each `--person` is one name, as the user says it. Notes and moments use the same names. The
brief never names a place, like notes.

Then go on to study-clips, with a list of what to look for.

## The list of what to look for

From the brief, write what a good moment looks like in stills, such as "faces turned to one
person, mouths open: laughing" or "arms up, people close together: dancing". Study-clips
uses it to search.
