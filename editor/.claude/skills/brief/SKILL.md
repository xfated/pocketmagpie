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

The app's page writes the brief too. A field in `from_page` is their answer: never ask it
again, and don't play it back for a yes. `pmag brief set` refuses to give such a field another
value without `--asked`, which is only for a change that they asked for in words. A `length`
from there also goes in the settings before you plan: `pmag set length=<seconds>`.

## 1. The starter questions

Open every new project with these four, together in one short message, and leave out what the user
already said. `one_pass` with `paths` 1 answers the second. An inspo that is there
(`pmag reference --json`) answers the third: follow its feel unless they said more, and save it
with `--reference <name> --follow feel`.

1. **What vibe do you expect?** Give three or four that differ, in a few words each and made from what
   they told you, such as "dreamy and slow", "funny", "big, like a trailer", and invite their own words.
2. **How many paths should I explore?** Each path is a different video, made into a rough
   draft. They watch them, pick one, and you finish that one. Suggest 2, and say that each one takes
   its own time and tokens.
3. **Is there a video you'd like this to feel like?** And if there is, how closely to follow it.
4. **Which director?** "Highlights director" tells a story with their best shots and a few big moments. "Flashy edit director"
   (`editing_first`) runs one editing idea through the whole video, so that the edit itself impresses. "Movie director" (`movie`) makes something catchy of it:
   one visual idea that keeps coming back, quick rushes against long looks, and a look of its own. "TV ad director" (`ad`) makes their trip, a place, a meal or
   something they made look as strong as a great ad: one idea from their own clips, in strong, simple pictures, such as two moments side by side or
   one bowl on a plain background. It doesn't sell or boast. "Cinematic director" (`calm_film`) is calm and does little to their clips: only their most beautiful shots, the same
   colours throughout, as in a film, and plain cuts that follow the light of the day. It suits quiet, beautiful clips, and you will say so
   when theirs don't carry it. Suggest the one that suits their words. Without an answer it is the Highlights director.

Save the vibe with `--mood`, in their words, the number with `--paths`, and the director with
`--director story_first`, `--director editing_first`, `--director movie`, `--director ad` or `--director calm_film`. The first two have no default: ask again for every new project.
When they pick `ad`, save in `--mood` what they said about words on screen: "a few words are fine" when they said nothing, or "no words on screen" when they want none.
With `movie`, say that you will offer up to three stories once you have seen the clips, and agree on one before you build (the movie skill's story.md).
For each new video also save `--guiding-light`, light that leads the eye, or
`--no-guiding-light` when they want natural light. Don't ask about it, or about colours.
The director of an earlier video stays saved, so always save it for a new one, also when it is the Highlights director. So do its story and goal: empty them with `--story "" --goal ""`.

## 2. An inspiration video

If there is, `pmag reference --json` lists the ones the user added. If it isn't there, ask
the user to type `/reference add <file>` in the `pmag` pane beside the chat (or run
`pmag reference add <file>` in their own terminal): only they can add one.

"As clean as" or "as good as" that video still shows their taste: save it with `--follow feel`, and
don't ask how closely.

Read it once with `pmag reference <name> --json`, every page of it, and look at its
`storyboards` and every sheet in `motion`, which show how one shot turns into the next. It gives the `runs` of shots of one length (start here), the shots with their
lengths, look and the transition into the next, the pace in each part, how the cuts sit on the
beat (`rhythm`), the text on screen with how its letters are coloured (`ink`) and the nearest
`fonts`, the speech and the loudness. A transition can also be `tiles`, `wipe`, `zoom` or `whip`, a shot can have a
`cut_out` (a flat colour behind a cut-out subject), and `sounds` lists the sounds that line up
with a picture change (tick, click, hit, whoosh), off the beat when the beats are
known. `missing` says what could not be read.
A transition with a low `sure` is a guess: check it on the `motion` sheets.

`song` says whether it has the project's song. If the song isn't in the project yet, read the
reference again once it is.

Tell the user in two or three plain lines what you found, its captions included, and ask how
closely to follow it, unless their words already say so:

- **Its feel** (`feel`): what makes them like it, such as its light, its colours, its pace,
  how it uses words and how it opens. The rest is new.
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
- **Length, formats and song.** For a new song, `pmag song <file> --json`. For a song used
  before, `pmag songs --json`, then `pmag song --kept <name> --json`, or `pmag songs used --json` for
  the parts earlier videos played. Show the owner
  what `kept.proposed` suggests cutting (pmag-driver's songs-and-sounds.md); cut times are always the full song's.
  To find a song by mood, use `pmag recommend` (pmag-driver's songs-and-sounds.md); it also matches lyrics, such as a song that mentions the sea.
  For songs the user doesn't have yet, use suggest-songs.
  These shapes have a format, whether the user names one or shows it in a picture:
  `landscape_4k` and `landscape_1080` (16:9), `reels_vertical` (9:16), `feed_portrait` (4:5),
  `square` (1:1), `portrait_3x4`, `portrait_2x3`, `landscape_3x2`, `landscape_4x3` and
  `cinema_21x9`. Never put a picture on black in another shape because a format seems to be missing. A user who
  asks for black bars gets them from the finished video, with `pmag black-bars`.
- **Real sound.** Whether to keep the clips' own sound where it is worth hearing, such as a
  train going past or chatter at a table, or the song alone. Save the answer in
  `--good-moments`.
- **Avoid.** Anything to leave out: a person, a moment, an effect.

Keep asking while an answer would change the pitch. Stop when it wouldn't.

## 4. Play it back

Write the brief in five to eight short lines, with the reference's parts to take, and ask
"Is this right?" Change it until the user says yes.
When the director is `ad`, also when they named it before any question, and they haven't said if they want words on screen,
what you play back has the line
"A few big words may come on screen. Say so if you'd rather have none."
When they chose `ad` on the page, a few big words are fine without it, because the page says so.

Once the user says yes, save it with one command (add `--no-one-pass` if the saved brief has
`one_pass` true):

```
pmag brief set --director "..." --occasion "..." --audience "..." --person Mia --person Jun \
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

## When they change the brief

They can change it on the page at any time. `waiting` in `pmag brief --json` names each field
that the edit doesn't follow yet, with its value from before. `brief_waiting` names them in the
answers of `pmag status`, `build`, `draft` and `review-pack`, so look there while you work.
Read the brief and bring each into the edit. With no plan yet, just plan from the brief as it is.

- `director`: plan the whole video again with that director's planner, and keep what they love
  and asked for. For `movie`, agree on a story first (the movie skill's story.md).
- `story`: they agreed on another one. The movie skill's story.md says what to do.
- `mood`: read the old words and the new. Plan again if it would be another video, else change
  what differs.
- `length`: `pmag set length=<seconds>`, then rebuild.
- `song`: plan again, since the vibe and the moments differ.
- `inspo`: they added a video (section 2). Read it, and plan again if its feel makes another video.
- `colours`, `guiding_light`: change the grade only (color-grader).

Then run `pmag brief done <field>... --read <at>`, with the `at` of the brief that you read. If
it is refused, they changed something since: read it again.

## The list of what to look for

From the brief, write what a good moment looks like in stills, such as "faces turned to one
person, mouths open: laughing" or "arms up, people close together: dancing". Study-clips
uses it to search.
