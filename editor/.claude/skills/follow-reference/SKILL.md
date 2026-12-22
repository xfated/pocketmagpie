---
name: follow-reference
description: Follow the user's inspiration video closely, in caption times, words, pace and style, and compare every draft with it frame by frame. Use whenever the brief names a reference, from the pitch to the last draft.
---

# Following the reference

The user picked this video because they want theirs to feel like it. Follow it closely unless
they said otherwise: `from_reference` in the brief says which parts to take and which not. Where
it is silent, follow. Their own words, the brief and the taste notes win over the reference, and
the footage is always theirs.

## Before you pitch or build

Read it again with `pmag reference <name> --json` and look at its `storyboard`. Don't work from
what you remember of the brief. Write down, with numbers:

- **Pace:** `pace`, the shot lengths, and what makes it speed up or hold.
- **Captions:** each text with its times, which words are shown and which are left out, how many
  at once, how long each stays, where it sits (`x`, `y`) and how large (`height`). Font, case,
  colour and how it arrives come from the storyboard.
- **Joins:** its transitions and where they fall on the song.
- **Look and shape:** light, colour, its opening, its peak and its ending.

In the pitch, `from_reference` says how each of these is followed, or why one is not.

## The same song

`song` in the reading is set when the reference's sound is the project's song. Then its times are
the best you have: a person put them there by ear, and `reel` gives each text's time in this
reel. When the brief takes its captions:

- Take each word's time from `reel`, never from `lyrics`, which a model heard and which can be
  late or early. Use `lyrics` only for a part of the song that the reference doesn't cover, and
  tell the user which words those are.
- Show the words it shows. The small words it skips are skipped on purpose, so that each word
  stays up longer. Show every word only when the user asks.
- Keep each word up as long as it does, `end` - `start`, and move a cut that turned on a word to
  the word's new time.
- Read each word against the storyboard: the reader can misread a letter or take a sign in the
  footage for a caption.

A song's words are someone else's: they go on screen when the brief takes the reference's lyric
captions or the user says yes. Text that the reference's maker wrote, such as a title or a
name, is never copied.

`song` is null when it is another song, version or speed, and `missing.song` says so. Then take
the style and the rhythm of the captions, not their times. If the user says it is the same
song, ask at which second of this reel the reference would start, and use `--from` below.

## After every render

`pmag review-pack --json` has `reference`, and `pmag reference <name> --draft --json` gives the
same comparison alone. The words of both videos are read from the pictures, frame by frame.

1. **Times.** `words.off` lists every word that comes or goes at another time than in the
   reference. `off` is how much later the draft's word appears and `until` how much later it
   goes, in seconds; below 0 is earlier. A word that fades or slides in is
   read only once it can be read, so start it earlier by `off`. Move each one, render, compare
   again, and go on until `off` is empty.
2. **Words.** `left_out` are words only the reference shows, and `added` only the draft. A word
   that is in the edit but in `left_out` could not be read in the draft: look at it, because a
   viewer may not read it either. A sign in the footage can be in `added`.
3. **Place and size.** `words.place` has the usual middle and height of both.
4. **Side by side.** Read every sheet in `sheets`: the reference is on the left and the draft on
   the right, at the same time. Look at the font, weight, case, colour, shadow, place, size and
   line breaks, at what is behind the words, and at whether the picture turns with the word. When
   the user says that captions look weird, start here: it is often not the timing.
   `pairs_left_out` counts the pairs that had no room.
5. **Pace and joins.** Compare `pace` part by part, and the kinds in `transitions`.

`pmag reference <name> --draft --from <s> --json` lines the two up by hand, with the reference
starting at that second of the reel.

Fix every difference, or have a reason from the user's words, the brief or the footage. Show no
draft with a caption off its time. When `words` is null, `missing.words` says why: tell the user
that the caption times were not checked.

When you show the draft, say in one line how close it is, such as "All 9 captions now land on the
reference's frames; I kept your longer ending."
