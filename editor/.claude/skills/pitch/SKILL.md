---
name: pitch
description: From free plans to pitches - the video is planned in plain words first, and only then matched to effects and tools. Use after studying the clips and before building anything.
---

# Pitching

When the brief's `paths` is 2 or more, use the explore skill: it takes section 1 from here, and shows
rough drafts instead of pitches. This skill is for one path.

The idea comes first and the tools follow. A plan made from a list of effects only holds what the
list holds, so the plan is made by someone who hasn't seen it.

## 1. Plan, without the tools

- Have the brief confirmed, the clips studied and the song in place. Choose the part of the song
  by its `changes` and its words (`pmag songs lyrics <name>`), and don't cut a sentence in half. Set
  it with `pmag set song.start=<s> length=<s>`: the planner gets beats, changes and words in seconds
  of the video.
- Start one `planner` subagent for each pitch, or one `editing-planner` when the brief's `director` is `editing_first`, or one `ad-planner` when it is
  `ad`, or one `calm-film-planner` when it is `calm_film`, or one `movie-planner` when it is `movie` (read the movie skill first: the user agrees to a
  story before the planner starts). What this kit says about the planner holds for all of them. It reads `pmag highlights --json`: a picture of each
  clip, the notes and moments, what the video model saw, the song and the brief. It leaves out the clips the user doesn't want or took out of the
  draft (pmag-driver, **Ticks**). The planner sees every clip. How much of each depends on the size of the folder: a large picture, or a few small
  stills and then the large pictures that the planner asks for. A tick, a note or a moment says what matters, not what is seen. If the planner names
  `unreadable` clips, run `pmag proxies`, tell the user which clips still can't be read, and plan again if it brought any.
- Its message holds the user's own words, word for word, and nothing else but:
  - the name of the reference, if the brief has one, and how closely (`follow` in the brief);
  - for a further pitch, the idea of each earlier plan, and that this one must be a
    different video;
  - when the user asked you to get creative, or the brief's `mood` says so: the
    section "The usual edit, named first" of the get-creative skill, copied whole.
- Never name an effect, a transition, a rule of your own or an idea of your own to the planner. Before
  the plan is saved, don't read the effects skill, `pmag effects`, `pmag transitions` or
  `pmag fits` either.

## 2. Match the plan to the tools

Read the plan with `pmag plan show <id> --json`. The planner has already refined it with the taste
notes. Read them too (`pmag taste --json`), only to choose what the plan leaves open and to avoid what
the user dislikes. Follow a note with `video_types` only when this video is of that kind. The effects
they like, like only sometimes or don't want, each to use as its `condition` says, are in
`pmag effect-choice --json`; one with a `guide` is made anew for this video. Then open the
effects skill and run its menu (`menu.md`). A plan of the `editing-planner` or the `ad-planner` has already chosen its moves by
name: skip the menu, and open the recipe of each. The `calm-film-planner` describes its one or two effects in words: skip the menu for it too. Go
through the plan move by move. For each one write
down what makes it: an effect, a recipe, or several together. Cut-outs, drawn shapes, mattes, split
pictures and animated positions combine into most of what a plan can ask for.

- **The plan leads.** When nothing gives a move exactly, build the nearest thing that keeps its
  idea: what turns into what, and what carries the eye. Put what is missing in `needs`, precisely
  enough to be built. Never swap a planned move for a plain cut or a stock transition because
  that is easier.
- Where an effect's advice or a check disagrees with the plan, the plan wins,
  unless the picture is really broken. The brief, the taste notes and the user's words,
  their comments too, win over the plan.
- The plan was made from stills. Check its times on close stills, and move them where the clip
  says so.
- `pmag luts list --json`, `pmag sounds list --json`, `pmag pictures list --json` and
  `pmag songs --json` list what else there is. For a sound or a song that fits a mood, use
  `pmag recommend` (pmag-driver's songs-and-sounds.md); it also matches song lyrics.
- Read what the video model saw, if you haven't: `watched_unread` in the answers of `pmag pitch`
  says how many clips are still unread (`pmag watch --results --json`).

- When the plan names sounds for its joins, choose each now with `pmag sounds pair` for its effect and the effects skill's `sounds.md`, and name it in the
  pitch at its shot. Before anyone has agreed to fetch the kit, use a made kind (`pmag sounds make`) or a
  sound that is already in the project. When none fits, leave it silent and say so.

## 3. Write each pitch

A pitch is the plan in short, with its tools. Its `plan` is the id of the plan.

- One line: the idea, and the goal it serves (the plan's second line).
- How it opens and how it ends, and which clips carry it.
- How it follows the reference, if there is one: `from_reference` (follow-reference).
- What carries the video from start to end, in `idea` (up to 600 characters). The `link` of a
  shot (up to 120 characters) says what the move before leaves for it.
- Pacing: for each change of the song in the reel, its time and what the picture does there
  (`shape`, up to 600 characters).
- The look: the colours as filmed, or the colour of the light and of the
  shadows, how dark, and what is lit. A few colours that belong together can carry the whole video: when the
  clips hold some, read `palettes.md` of the color-grader skill and give them as `palette`. Then the transitions and effects, by their names in the tools.
- How titles, labels and pictures move, when the plan leaves that open: one motion style
  (motion-styles), named in `look`.
- Motifs, only where the plan brings a technique back: each with its sound, if one belongs, and
  where it returns, and one accent colour (`motifs` and `accent`). One that is a saved technique
  (`pmag technique list --json`) names it in `technique`.
- What is heard, as the plan has it. `song` says which part of the song plays, and the seconds of the
  reel where it steps back, falls silent or stops. A placed voice goes in `shape`, with its time.
- Natural sound: which shots keep their own sound, in the shot's `sound`. Where the plan and the brief leave
  it open, take it from the notes, the moments tagged `sound` and `pmag sound-timeline --all --json`, using
  only kinds that were seen, or unchecked ones you checked on stills. Say why when a pitch keeps none.
- Length and formats.
- Words that the planner asks for, as a question to the user.
- Anything it needs that no tool does yet.
- A storyboard: one line per shot, in order.

Keep the idea to a short paragraph and a few bullets.

Save each one with `pmag pitch add '<json>' --json`. It checks the pitch, makes its
storyboard sheet and gives the pitch an id. A JSON that starts with `-` goes after `--`. The values here
are made up. Only the keys are fixed.

```json
{
  "title": "Candlelight",
  "plan": 1,
  "idea": "The candles carry it: lit in quiet, blown out by Mia on the drop, and her laugh in the dark after.",
  "shape": "slow build, peak on the cake, calm landing",
  "length": 45,
  "formats": ["reels_vertical"],
  "song": "From the first bar to the second chorus",
  "look": "Candlelight: amber light on faces, the room falls to deep brown, a soft glow round the flames",
  "left_out": "The dancing, which has no steady shots",
  "unsure": "The last shot is a bit shaky",
  "motifs": [{"name": "a flame lights up", "tools": ["glow"], "sound": "hit", "returns": "each chorus", "budget": 3}],
  "accent": "#ffb347",
  "palette": ["#ffb347", "#8a4b22", "#2a1a12"],
  "needs": [{"what": "Text that appears word by word", "shots": [2]}],
  "mixes": [],
  "storyboard": [
    {"clip": "c004", "start": 2.0, "end": 5.0, "still": 3.0,
     "see": "Candles being lit, close", "why": "The hook: warm, quiet"},
    {"clip": "c021", "start": 96.0, "end": 100.0,
     "see": "Mia blows out the candles", "why": "The peak, on the drop",
     "link": "The same candles, now lit and in front of her",
     "text": "Happy birthday", "sound": "The cheer as the candles go out, the song lowered under it",
     "tools": ["text"]}
  ]
}
```

- `start`, `end` and `still` are seconds in the clip. Left out, `still` is the middle.
- `link` says what ties the shot to the one before and where the eye
  goes across the cut. Leave it out where nothing ties them.
- `plain_runs` in the answer lists the shots of each run joined only by plain cuts. Compare each
  run with the plan: a move that got lost on the way goes back in now. A run that the plan wants
  stays.
  The tool of a join goes in the `tools` of the shot it leads into.
- `sound` is the clip's own sound the shot keeps and how it sits with the song. Say here when
  it starts before the picture or carries on after it, and why. Left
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

## The storyboard

| # | Clip and time | What we see | Why | Tools |
| -- | -- | -- | -- | -- |
| 1 | c012 3.0–5.5 s | Sam's face as the lights go down | The hook: someone waiting | glow |

- Every shot must be checked on close stills. `pmag pitch add` refuses a shot whose span
  isn't, and gives the `pmag frames` command that checks it. Check first with
  `pmag moments check <ids>`; `pmag moments list` marks the unchecked ones.
- Shortlist with `pmag moments list --tag <tag> --json` (and `--person`). Name the moment id
  in the storyboard's Clip column, such as `m7 c021 96–100 s`.
- The answer gives `clips_used` of `usable_clips`, and `unused_moments`: the checked moments
  left out. Look through that list once for something better than what you have. Leaving the
  rest out needs no reason. Name in `left_out` only what the user would miss, such as something
  they asked for, and tell them how many of their clips the pitch uses.
- When the user wants to see a shot, `pmag frames <clip> --start <s> --end <s> --count 4`
  gives a sheet. Ask before making many: each one costs tokens.
- The sheet that `pmag pitch add` makes has one still per shot, numbered, with its clip and
  time. The why is kept in the pitch with the same number: `pmag pitch show <id>`.

## Rules

- Offer one pitch, or two when you are unsure which the user would like. Each has its own plan. Say
  which one you prefer, and why.
- Say so when the brief or the footage won't work, such as too few steady shots for a slow
  piece, or too little footage for the length.
- Say plainly which moves of the
  plan no tool gives yet and what you build instead. Record each need with `pmag request-tool`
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
