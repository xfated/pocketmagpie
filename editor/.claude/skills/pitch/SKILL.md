---
name: pitch
description: Two or three ideas for the video that really differ, honest about the footage and the tools. Use after studying the clips and before building anything.
---

# Pitching

Plan from `pmag picks list --json`: a storyboard uses the clips the user ticked and none
that they unticked (pmag-driver, **Ticks**).

## Read first

- The brief the user confirmed: `pmag brief --json` (brief), the craft skill and the taste skill.
- The clip notes (study-clips).
- What the video model saw: `pmag watch --results --json`, every page, before the first pitch.
  `watched_unread` in the answers of `pmag pitch` says how many clips are still unread.
- The song: `pmag song --json` gives its `duration`, `bars`, the `changes` a listener hears, with
  their reel times, and the loudness `bands` of each bar. Pick the part of the song by its
  changes.
- What the tools can do: `pmag effects --json`, `pmag transitions --json`,
  `pmag luts list --json`, `pmag sounds list --json`, `pmag pictures list --json`,
  `pmag songs --json`.
- For a sound or a song that fits a mood, use `pmag recommend` (pmag-driver); it also matches song lyrics.

When the user asked you to get creative, or the brief's `mood` says "get creative", read the
get-creative skill before you pitch.

## Each pitch

- One line: the idea, and its mode (craft).
- How it opens and how it ends, and which clips carry it.
- How it follows the reference, if there is one: `from_reference` in the pitch. Every pitch
  follows it closely (follow-reference), and they differ in story and shots.
- The thread (craft): what it is, where it returns and how it ends, in `idea` (up to 600
  characters). When an effect or a transition carries it, make it the first motif too. Let the
  pitches differ in it. In a creative reel, the `link` (up to 120 characters) of each shot in a
  chain says what the move before leaves for it.
- Pacing: for each change of the song in the reel, its time and what the picture does there,
  and how the rhythm of each part differs from the one before (`shape`, up to 600 characters).
- The look (craft, "Look"): the colour of the light and of the shadows, how dark, and what is
  lit. Then the transitions and effects, by their names in the tools.
- How titles, labels and pictures move: one motion style for the whole video, or none, chosen
  with the motion-styles skill and named in `look` with its reason. Let the pitches differ in
  it only where their ideas do.
- Motifs: two to five techniques that come back, each with its sound, if one belongs, and where it returns,
  and one accent colour (`motifs` and `accent`). Read the `effects` skill and propose them
  yourself, from what the clips and the song allow (from `pmag fits`), in every pitch of
  a creative reel and wherever they fit in the others. A reference the user liked feeds
  them too.
  Motifs the user liked before (in taste) are the first ones you propose, and so are the
  techniques they saved (`pmag technique list --json`): a motif that is one names it in
  `technique`.
- Natural sound: which shots keep their own sound, in the shot's `sound` (craft). Take it
  from the brief, the notes, the moments tagged `sound` and
  `pmag sound-timeline --all --json`, using only kinds that were seen, or unchecked ones you
  checked on stills. Consider it in every pitch, and say why when a pitch
  keeps none.
- Length and formats.
- Anything it needs that no tool does yet.
- A storyboard: one line per shot, in order.

Keep the idea to a short paragraph and a few bullets.

Save each one with `pmag pitch add '<json>' --json`. It checks the pitch, makes its
storyboard sheet and gives the pitch an id. A JSON that starts with `-` goes after `--`.

```json
{
  "title": "Candlelight",
  "idea": "The candles carry it: lit in quiet, blown out by Mia on the drop, and her laugh in the dark after.",
  "shape": "slow build, peak on the cake, calm landing",
  "length": 45,
  "formats": ["reels_vertical"],
  "song": "From the first bar to the second chorus",
  "look": "Candlelight: amber light on faces, the room falls to deep brown, a soft glow round the flames",
  "left_out": "The dancing, which has no steady shots",
  "unsure": "The last shot is a bit shaky",
  "motifs": [{"name": "warm flash on each chorus downbeat", "tools": ["dip"], "sound": "hit", "returns": "every chorus downbeat", "budget": 4}],
  "accent": "#ffb347",
  "needs": [{"what": "Text that appears word by word", "shots": [2]}],
  "mixes": [],
  "storyboard": [
    {"clip": "c004", "start": 2.0, "end": 5.0, "still": 3.0,
     "see": "Candles being lit, close", "why": "The hook: warm, quiet",
     "tools": ["fade"]},
    {"clip": "c021", "start": 96.0, "end": 100.0,
     "see": "Mia blows out the candles", "why": "The peak, on the drop",
     "link": "The same candles, now lit and in front of her",
     "text": "Happy birthday", "sound": "The cheer as the candles go out, the song lowered under it",
     "tools": ["mix"]}
  ]
}
```

- `start`, `end` and `still` are seconds in the clip. Left out, `still` is the middle.
- `link` says what ties the shot to the one before (craft, "Linking shots"), or why nothing
  ties them, and where the eye goes across the cut. Every shot after the first needs one. If
  you can't name a link, change the order or the shot.
- `plain_runs` in the answer lists the shots of each run joined only by plain cuts. A viewer sees
  the picture, not the link you wrote, and a long run looks like a slideshow. In a creative reel,
  look at the first and last frames of those shots, let something in them make a move into the
  next one (craft, **Chain the moves**), and revise the pitch. Do it now: once built, a plain
  middle tends to stay. A run may stay when an inset, a collage or words already carry it across
  the cuts, in a fast burst on the beat, in a simple or cinematic video, and where a reference you
  follow cuts that way.
  The tool of a join goes in the `tools` of the shot it leads into.
- `sound` is the clip's own sound the shot keeps and how it sits with the song. Say here when
  it starts before the picture or carries on after it (craft, "J and L cuts"), and why. Left
  out, the shot is silent under the song. A photo has no sound.
- `tools` are names from `pmag effects` and `pmag transitions`. Anything else is a need:
  put it in `needs` with the numbers of the shots that need it, from 1.
- A motif's `tools` are names from `pmag effects` and `pmag transitions`, its `sound` is a
  kit sound (`pmag sounds kit`), a kind from `pmag sounds make` or a sound of the library, and `budget` is how many times the
  video may use it. `technique` is a name from `pmag technique list`; leave it out otherwise.
- `mixes` names the pitches that this one mixes. A different or mixed idea is a new pitch.
  The same idea, corrected or refined, is a new version: `pmag pitch revise <id> '<json>'
  --changes "<what changed, in one line>"` takes the keys that change: a key given replaces the
  old one whole (the whole storyboard too), a key left out keeps its value, and `""`, `[]` or
  null clears one. Give `needs` again with a new storyboard when they name shots. Read `kept`
  in the answer: the keys left out that held something. The newest version stands for the
  pitch, a chosen pitch stays chosen, and the earlier ones stay as history.
- Read the `file` it gives once, and check that each still shows what its line says. If one
  doesn't, revise the pitch with the corrected shot.

## Does a stranger get it

Someone who scrolls onto this video knows nothing about the user or the pitch. Read each
storyboard as that person, with only the pictures, the words on screen and the song:

- By the end of the opening they can say what this video is about.
- The idea comes back in the middle, so that part isn't a row of nice shots about nothing.
- The ending gives them something for staying: an answer, a turn, the opening seen again with
  a new meaning, or the strongest moment held.

When the idea lives only in the pitch, show it more plainly in the shots themselves or in a few
words on screen, or choose a simpler idea.

## The storyboard

| # | Clip and time | What we see | Why | Tools |
| -- | -- | -- | -- | -- |
| 1 | c012 3.0–5.5 s | Sam's face as the lights go down | The hook: someone waiting | fade |

- Every shot must be checked on close stills. `pmag pitch add` refuses a shot whose span
  isn't, and gives the `pmag frames` command that checks it. Check first with
  `pmag moments check <ids>`; `pmag moments list` marks the unchecked ones.
- Shortlist with `pmag moments list --tag <tag> --json` (and `--person`). Name the moment id
  in the storyboard's Clip column, such as `m7 c021 96–100 s`.
- The answer gives `clips_used` of `usable_clips`, and `unused_moments`: the checked moments
  left out. Go through that list before you show the pitch: add each one that fits, with
  `pmag pitch revise`, and say in `left_out` what you left and why, like ones together.
  Tell the user how many of their clips the pitch uses.
- When the user wants to see a shot, `pmag frames <clip> --start <s> --end <s> --count 4`
  gives a sheet. Ask before making many: each one costs tokens.
- The sheet that `pmag pitch add` makes has one still per shot, numbered, with its clip and
  time. The why is kept in the pitch with the same number: `pmag pitch show <id>`.

## Rules

- The pitches differ in structure, mood or pacing, not only in details.
- Say which one you prefer, and why.
- Say so when the brief or the footage won't work, such as too few steady shots for a slow
  piece, or too little footage for the length.
- Offer only what the tools do now: a shot names only tools from `pmag effects` and
  `pmag transitions`. Put the rest in `needs`, and record it with `pmag request-tool` only
  once the user picks that pitch.
- The user can choose one, mix parts of two, or send them back. Build nothing until then.
  In one pass you choose (the one-pass skill). Otherwise, only on the user's words: chose one,
  `pmag pitch choose <id>`. Mixed, add a new pitch with `"mixes": [ids]`, then choose it. Sent
  back, `pmag pitch back <id> --why "<their words>"`
  for each, then pitch again. The user may also do this on the page, under **Ideas** (on **Watch**,
  in the menu of the draft's name): before
  asking, run `pmag pitch --json`. Its `chosen` field is their choice, and a sent-back
  pitch's `answer` holds their words.

## Keeping every pitch up to date

The user may switch to another pitch at any time, so keep every pitch current, the chosen one
too, while you refine.

- After each round of comments (fix-comments), and after you keep or remove taste notes or
  check new moments, run `pmag pitch --json`. Each open or chosen pitch has `behind`: the
  taste notes changed or removed, the comments sorted and the moments newly checked since its
  newest version.
- Revise every pitch that is behind, the chosen one too, with `pmag pitch revise`, so that it
  follows the new taste notes, the kept comments and what the comments taught about the
  footage: swap a shot they ruled out, change the pacing, the motifs or the look. A new
  checked moment goes in only where it serves that pitch's idea. Keep each pitch's own idea:
  the pitches still differ in structure, mood or pacing.
- It costs only text and the storyboard sheet: render nothing and make no new frame sheets.
  Read the new sheet only when a shot is new. A pitch with nothing to change is left alone:
  `behind` stays, and the next round looks again.
- `--changes` says what changed in the user's terms, such as "Slower cuts, from your pacing
  note; the shaky pier shot is gone". Then tell the user in one line, such as "Pitches 2 and
  3 now follow your slower pacing note."
- When the user switches, `pmag pitch choose <newest id>` and build from that version.
