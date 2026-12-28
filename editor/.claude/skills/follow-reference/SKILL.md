---
name: follow-reference
description: Follow the user's inspiration video as closely as the brief's `follow` says. Use whenever the brief names a reference, from the pitch to the last draft.
---

# Following the reference

The brief's `follow` says how closely the user wants to follow this video, for this workflow:

- `feel`: what makes people like it, such as its light, its colours, its pace, how it uses words and how
  it opens. The idea, the scenes, the joins and the ending are your own. Read it once, with every
  sheet in `motion`, write down what makes that feel, and check each draft only against that. Skip
  the rest of this skill, except **Keep its best parts**.
- `scenes`: the feel, and the same kinds of scenes in the same order, each about as long as
  there, with the user's nearest shots. The joins, the captions and the exact times are your own.
  Use **Thread** and **Look and shape** below, and compare only the look and the order of the scenes.
- `exactly`: all of this skill, the cuts, transitions and captions at their times too.

When it is empty, ask; in one pass, take `exactly`, and say so. `from_reference` says which parts to
take or leave beside that. The user's own words, the brief and the taste notes win over the
reference, and the footage is always theirs.

Where this skill and another one disagree on captions, fonts, cuts or pace, this one wins for
as long as `follow` is `exactly`.

## Before you pitch or build

Read it again with `pmag reference <name> --json`, every page of it, and look at every sheet in
`storyboards` and in `motion`. Don't work from what you remember of the brief. Write down, with numbers:

- **Cuts:** `runs`, from the first to the last. Each is a stretch of shots of about one length:
  how many, how long, how many beats each (`beats` 0.33 is three cuts in a beat), and which
  `clips`. Numbers that come back, such as 4 5 6 7 8 9 4 5 6 7 8 9, are a loop of the same few
  clips. `pace` is only an average: never build from it.
- **Captions:** each text with its times, how many words at once, how long each stays, where it
  sits (`x`, `y`) and how large (`height`). Its case comes from the storyboards.
- **How the letters are coloured:** `ink`. With `inverts`, the letters turn the picture behind
  them to its opposite, so one word can be teal over sand and white over dark hair. That is the
  `text` effect with `blend` `difference` and the `colour` that `ink` gives, with no shadow. It is
  not a see-through teal. `solid` is one colour, and `see_through` lets the picture show. `ink` is
  measured from a few frames and can be wrong or null: check it on a word that lies over both a
  dark and a light part.
- **Font:** `fonts` of each text names the set's fonts shaped most like its letters, nearest
  first. Take the name that comes first for the most words of one look. After the first render, compare
  the letters on the sheets (R, G, M and W tell most) and try the second name if they differ. `alike` under 0.8 is a
  guess, and a text without `fonts` could not be measured. A title that changes its font at each cut can be
  read as one text: see the changes on the sheets, and draw each piece as its own `text` effect.
- **Joins:** its transitions and where they fall on the song. A storyboard has one still for a
  shot, so it can't show how two shots are joined: the `motion` sheets do, with a still every
  `every` seconds. Where they are too far apart to see a join or a very short or dark stretch,
  look closer with
  `pmag frames --reference <name> --start <s> --end <s> --count 16`, from about half a second
  before to half a second after. Write down what is seen on both sides, what goes across and how
  long it takes.
- **Thread:** what comes back from the first shot to the last, such as a kind of light, a shape, a frame or the words. Copy how it
  works, with a thread found in the user's own footage.
- **Look and shape:** light, colour, what the shots show (people, places, close or wide), its
  opening, its peak and its ending.

In the pitch, `from_reference` says how each of these is followed, or why one is not.

## Keep its best parts

Once the plan is saved, keep the best parts of a new reference, three to ten, as examples for later videos in
every folder. First look at the ones kept already with `pmag reference parts --json`, every page, so
that none is kept twice. Then, for each part, ask first:

- What do the two shots share: a thing, a place in the frame, an angle, a movement or a meaning?
- What does the viewer wonder just before the cut, and what answers it?
- What is lost if this is taken out? If nothing, don't keep it.

`pmag reference keep <reference> <name> --start <s> --end <s> --about "<what it is>" --steps '<JSON>' --shares "<what both shots share>" --lost-without "<what is lost>" --json`

Leave out `--shares` inside one shot. `pmag reference keep --help` says what a step holds.

In `--about`, say what happens, what in the shot starts it, and why it works: what the viewer wonders
and what answers it. Never put in text or places read from the video. A part is an example to look at, not a rule.
Run `pmag reference forget <name>` only when the user asks.

## Learn their taste from it

A reference is a wish for this video, not yet their taste. Once the draft is ready, compare what it shows with
`pmag taste --json` and `pmag taste unsure list --json`: what they mean, not their words. A note with `video_types`
counts only for videos of those kinds. Take at most three things that would
suit any video of theirs and that the notes don't say yet, in general words, such as "fast cuts on the beat" or
"warm colours". Never its scenes, words, names or places. Leave out what is in `said_no_to`. Ask each with
`pmag taste unsure add` (taste). They answer on the page.

A second sign answers it too: another reference shows it, they say so, or they love or approve a draft that used it. Then keep it with
`pmag taste add` and `--source "reference <name>"`, absorbing it as the taste skill says, and remove the question.
Add `--video-type <kind>` when their words hold only for that kind of video.

If the reference goes against a note, follow the reference in this video. Ask once if it holds for all.

## Cuts

Build run by run: the same number of shots, at the same reel times when the song is the same, and
otherwise at the same number of beats. A run of very short shots only works at its own
speed: shots twice as long feel slow, not calmer. For each kind of shot it shows,
use your nearest one: people where it shows people, a wide view where it shows one.

In a loop, use as many clips as it does, in the same order each time round. What the user
said about repeats wins over the loop: when they don't want to see a clip again, keep the cuts and
fill them with new clips, and say so.

## The same song

`song` in the reading is set when the reference's sound is the project's song. Then its times are
the best you have: a person put them there by ear, and `reel` and `reel_end` give each text's
time in this reel. When the brief takes its captions:

- Take each word's time from `reel`, never from `lyrics`, which a model heard and which can be
  late or early. Use `lyrics` only for a part of the song that the reference doesn't cover, and
  tell the user which words those are.
- Show the words it shows. The reading can miss a word that is up very briefly, or misread one,
  so when a line seems to skip a word, look at the sheets before you leave it out. Don't
  take a sign in the footage for a caption.
- A word stays up until it is gone from the screen: a line that builds up is read as a new text
  with each word, so its first word ends with the last of them.

A song's words are someone else's: they go on screen when the brief takes the reference's lyric
captions or the user says yes. Text that the reference's maker wrote, such as a title, a name or
an @handle, is never copied. Copy its style only: put the user's own title there, drawn the same
way.

`song` is null when it is another song, version or speed, and `missing.song` says so. Then take
the style and the rhythm, not the times. If the user says it is the same
song, ask at which second of this reel the reference would start, and use `--from` below.

## After every render

`pmag review-pack --json` has `reference`, and `pmag reference <name> --draft --json` gives the
same comparison alone. Read every page.

1. **Cuts.** `cuts.missing` are the reference's cuts that the draft doesn't have, and
   `cuts.extra` the draft's own, in reel seconds. `runs` sets each stretch beside the draft: the
   number of shots, their length, the pattern of `clips` (the numbers differ between the videos,
   only the pattern counts) and `on_time`. Start with the run that is furthest off.
2. **Words in time.** `words.off` lists every word that comes or goes at another time than in the
   reference. `off` is how much later the draft's word appears and `until` how much later it goes,
   in seconds; below 0 is earlier. First compare the word's `from` in the edit with the reference's
   time. If that is wrong, correct it. If it is right, the word can only be read once it has faded
   or slid in: make it arrive faster, or start it earlier by `off`.
3. **Words.** `left_out` are words only the reference shows, and `added` only the draft. A word
   that is in the edit but in `left_out` could not be read in the draft: look at it, because a
   viewer may not read it either. Signs in the footage and your own title can be in both lists.
4. **Letters.** `words.place` has the usual middle and height of both, and `words.ink` how the
   letters are coloured. Both must match.
5. **Side by side.** Read every sheet in `sheets`: the reference is on the left and the draft on
   the right, at the same time, for as long as the reference lasts. This is where you find what no number
   says. For each pair ask what the reference has that the draft doesn't: the font, its weight,
   case and line breaks, whether a title changes its font at a cut, a word that grows,
   shrinks or fades while it is up, people in the shot, what moves, and the ending.
6. **Look.** `look` has the usual value (`median`) and the `spread` over the shots. A small
   `spread` in the reference and a large one in the draft means that it has one look and yours
   changes from shot to shot: grade the shots to match each other. `transitions` counts the kinds.

`pmag reference <name> --draft --from <s> --json` lines the two up by hand, with the reference
starting at that second of the reel. The review pack can't know that second: its `cuts`, `runs`
and `words` are then null, which means not checked, so run this command after every render.

Fix every difference, or have a reason from the user's words, the brief or the footage, and
compare again after each round. Show no draft with a cut or a caption off its time without such a
reason, also when judge-draft's rounds are used up: say what is still off. When `words` is null,
`missing.words` says why: tell the user that the captions were not checked.

When everything matches and the user still says that something looks weird, the times are not the
cause. Look at that moment on the sheets for the letters, the shot behind them and the movement,
and say which one you think it is.

When you show the draft, say in one line how close it is, such as "All 40 cuts and 9 captions land
on the reference's frames; I kept your longer ending."
