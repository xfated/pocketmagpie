---
name: brief
description: Ask until the need is clear, from an inspiration video if there is one, and get the user to confirm the brief. Use at the start of every new video, before looking at any footage.
---

# The brief

When the user asks for a finished video in one go, use the one-pass skill: it says how the brief
is made with one stop at most.

Look at no footage until the user has confirmed the brief. A wrong brief wastes every sheet
after it.

Run `pmag brief --json` first. If it has a brief, play it back and ask whether it still
holds, rather than asking everything again.

## 1. The starter questions

Open every new project with these three, together in one short message, and leave out what the user
already said:

1. **What vibe do you expect?** Give three or four that differ, in a few words each and made from what
   they told you, such as "dreamy and slow", "funny", "big and cinematic", and invite their own words.
2. **How many paths should I explore?** Each path is a different video, made into a rough
   draft. They watch them, pick one, and you finish that one. Suggest 2, and say that each one takes
   its own time and tokens.
3. **Is there a video you'd like this to feel like?** And if there is, how closely to follow it.

Save the vibe with `--mood`, in their words, and the number with `--paths`. Neither has a default: ask
again for every new project.

## 2. An inspiration video

If there is, `pmag reference --json` lists the ones the user added. If it isn't there, ask
the user to type `/reference add <file>` in the `pmag` pane beside the chat (or run
`pmag reference add <file>` in their own terminal): only they can add one.

First decide from the user's words what the video is for:

- **A plan to follow**, as in "like this", "in this style", "the same as this", or a video added
  with nothing said about it. Go on below.
- **A standard to reach**, as in "as clean as", "as good as" or "this quality". Look once
  at the `storyboards` of `pmag reference <name> --json`, and at two or three of its joins with
  `pmag frames --reference <name> --start <s> --end <s>`. Write in the brief's `--mood` what makes
  it good (its finish, its light, why its joins look clean) and about how many of its joins and
  shots do something of their own. That number is part of the standard: "clean" says how well
  each idea is finished, not that the video has few of them. Save no reference
  (`--reference "" --from-reference ""`). The opening, the words, the shots, the joins and the ending are then yours to invent: a
  viewer who knows that video must not recognize its parts in this one. Using its
  music doesn't make it a plan. Go on with section 3.

Read it once with `pmag reference <name> --json`, every page of it, and look at its
`storyboards`. It gives the `runs` of shots of one length (start here), the shots with their
lengths, look and the transition into the next, the pace in each part, how the cuts sit on the
beat (`rhythm`), the text on screen with how its letters are coloured (`ink`) and the nearest
`fonts`, the speech and the loudness. A transition can also be `tiles`, `wipe`, `zoom` or `whip`, a shot can have a
`cut_out` (a flat colour behind a cut-out subject), and `sounds` lists the sounds that line up
with a picture change (tick, click, hit, whoosh), off the beat when the beats are
known. `missing` says what could not be read.
A transition with a low `sure` is a guess: check it on the storyboards.

`song` says whether it has the project's song. If the song isn't in the project yet, read the
reference again once it is.

Tell the user in two or three plain lines what you found, its captions included, and ask how
closely to follow it, unless their words already say so:

- **Its feel** (`feel`): the mood, the light and the energy. The rest is new.
- **Its scenes** (`scenes`): the feel, and the same kinds of scenes in the same order, with joins and
  words of your own.
- **Exactly** (`exactly`): its cuts, transitions and captions too, at the same times.

Save the answer with `--follow`. When several paths are explored, each can have
its own answer: offer that. Then ask what should be different. The follow-reference skill says how to
follow it, from the plan to the last draft.

Without a file, ask the user to describe it instead, or to name the parts they like.

## 3. The other questions

Ask in small groups, in plain words, and skip what the user or the settings already say
(`pmag set --json`):

- **What and who for.** The occasion, and who will watch it.
- **People.** Who must be in it, and who must not.
- **A great moment.** What counts: laughing, dancing, a toast, a reaction, a view, a
  surprise. Ask for one or two examples the user remembers.
- **Mode.** From the vibe they named: cinematic, a creative reel, or simple and clean (craft).
- **Length, formats and song.** For a new song, `pmag song <file> --json`. For a song used
  before, `pmag songs --json`, then `pmag song --kept <name> --json`. Show the owner
  what `kept.proposed` suggests cutting (pmag-driver's songs-and-sounds.md); cut times are always the full song's.
  To find a song by mood, use `pmag recommend` (pmag-driver's songs-and-sounds.md); it also matches lyrics, such as a song that mentions the sea.
  For songs the user doesn't have yet, use suggest-songs.
- **Real sound.** Whether to keep the clips' own sound where it is worth hearing, such as a
  train going past or chatter at a table, or the song alone. Save the answer in
  `--good-moments`.
- **Avoid.** Anything to leave out: a person, a moment, an effect.

Keep asking while an answer would change the pitch. Stop when it wouldn't.

## 4. Play it back

Write the brief in five to eight short lines, with the reference's parts to take, and ask
"Is this right?" Change it until the user says yes.

Once the user says yes, save it with one command (add `--no-one-pass` if the saved brief has
`one_pass` true):

```
pmag brief set --occasion "..." --audience "..." --person Mia --person Jun \
  --good-moments "..." --mood "..." --length "45 s" --formats "vertical" \
  --song "song.m4a" --avoid "..." --reference liked_reel \
  --follow exactly --from-reference "one-word lyric captions; a longer ending" --paths 2
```

Set the length and formats in the settings too, with `pmag set`. Change a field later with
`pmag brief set --<field>`. Repeat the brief at the top of each pitch.

Match a reference with the tools and their settings. Never copy its footage, or text its maker
wrote, into the video. Lyrics of the same song are in follow-reference. Use its song only when
the owner asks for it (`pmag song --reference <name>`).

Each `--person` is one name, as the user says it. Notes and moments use the same names. The
brief never names a place, like notes.

Then go on to study-clips, with a list of what to look for.

## The list of what to look for

From the brief, write what a good moment looks like in stills, such as "faces turned to one
person, mouths open: laughing" or "arms up, people close together: dancing". Study-clips
uses it to search.
