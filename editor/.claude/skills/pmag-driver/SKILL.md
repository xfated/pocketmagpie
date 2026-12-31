---
name: pmag-driver
description: How to drive PocketMagpie with its `pmag` commands. Use at the start of every session, and whenever you are unsure which command does something.
---

# Driving PocketMagpie

Every command is in [commands.md](commands.md). Read only the part you need.

## Start

1. Qwen on this Mac watches the clips, and you (this model) read its notes. Don't ask which
   model studies them. Ask about a cheaper first pass, such as `haiku` or `sonnet` in
   clip-reader subagents, only when there are many clips, or when the user brings it up.
   The answer is for this session only. Don't save it.
   If `pmag watch` can't run (the model is missing, or this is neither an Apple-silicon Mac nor Linux), ask
   about the cheaper first pass for any folder with clips without notes.
2. The app opens beside the chat. `pmag active` shows the folder and the settings in use, and most
   plain commands that work on the folder start with a `Folder:` line (`--json` has none, and
   neither do commands that don't depend on a folder, such as `taste`, `sounds`, `effects` or
   `docs`, or `build` when it only reads the edit): check the folder each time.
   If `pmag active` says no folder is open, ask the user to choose one in the app, or to run
   `/open <path>` in the `pmag` pane beside the chat (or `pmag open <path>` in their own
   terminal). You can't.
3. `pmag status --json` gives each step, `next`, approvals that wait and
   `clips_without_notes`. `pmag brief --json` gives the saved brief. An empty one means:
   start the brief skill's questions right away. `pmag pitch --json` shows the kept pitches
   and which one is chosen. `questions.answers_to_read` in the status means the user answered
   in the app while you were away: read them with `pmag questions --json` first.
4. Run the steps that the ask needs, in this order: `pmag scan`, `pmag proxies`,
   `pmag analyse`, `pmag song <file>`, then `pmag draft '<json>'` with your edit (build-edit). A step that is
   out of date says why with `pmag why <step>`. When `pmag proxies` names clips in
   `unwatched`, start the video model on them (study-clips, step 2).
5. Before a heavy step, read `pmag health --json`; if `room` is false, wait and say why.
6. When the user says stop, or a newer revision makes a render that you started pointless,
   run `pmag render --cancel --json`, then render again if it is still wanted. It stops every
   render of your workflow, also a waiting one, and none of another workflow. Ask first if
   the user may have started it.

**From the page**: while this chat is open in a terminal, what the user presses or writes on the
app's page wakes you with a line that says so. Run `pmag inbox --json` and treat each message as
an ask typed in this chat. Its `workflow` is the one it is about (see **Workflows**). An empty list means
that you already have it: do nothing. For "Make the
next draft.", follow `pmag picks list` and the open comments, render a draft, and say in one or
two sentences what changed. A message is never the yes to a request that waits for approval: the
user gives that with the page's own Yes button. Learn from `to_learn` comments (fix-comments).

When the first ask is only to grade photos or videos, use color-grader, with its
`folder.md`: it needs no brief, song,
model or notes, so ask none of the questions above.

## Workflows

A folder can hold several videos from the same clips, one workflow each. Read
[workflows.md](workflows.md) when there is more than one, or the user asks for a second, different video.

## Which skill

| Job | Skill |
| -- | -- |
| Understand what the user needs | brief |
| A finished video from one request, with one stop at most | one-pass |
| A short film or a music video (the brief's `director` is `movie`) | movie |
| Follow the inspiration video, and compare each draft with it (`pmag reference <name> --draft`) | follow-reference |
| The user says "get creative", or that an idea or draft is too safe | get-creative |
| Learn what the clips offer, also many | study-clips |
| Several ideas as rough drafts, for the user to pick one (`paths` in the brief) | explore |
| One idea for the video | pitch |
| Let the user pick by looking or listening: fonts, looks, transitions, songs, or any question worth showing (`pmag ask`) | ask |
| Which song would suit the video, or there is no song yet | suggest-songs |
| Several songs in one video: a mashup, a medley or a blend | music-mixer |
| Make the chosen idea | build-edit |
| Colour and light: the shots of an edit, one photo or clip, or every photo and video of a folder | color-grader |
| Check a draft before the user sees it (`pmag draft`) | judge-draft |
| Act on the user's comments (`pmag comments`) | fix-comments |
| What this user likes | taste |
| The user asks to tidy their preferences: duplicates and contradictions | tidy-preferences |
| Flashes, zooms, whips, tile changes and the sounds that sell them | effects |
| How titles, labels, lines and pictures move: one of five styles for the whole video | motion-styles |
| A tutorial, an app demo or a how-it's-made, or a screen recording | tutorial |

For a new video: brief, study-clips, explore or pitch (the brief's `paths`), build-edit, grade, judge-draft, then fix-comments.

Worked examples: `examples/good-session-brief.md`, `examples/good-session-pitch.md` and
`examples/good-session-fix-comments.md`.

## Reading what comes back

- Add `--json` and keep lists short, such as `pmag shots --top 10 --json` and
  `pmag moments list --tag laughing --json`. A long clip's answer can be kept short too:
  `pmag sound-timeline c014 --start 30 --end 90 --json`. If `left_out` appears, rows are
  missing: narrow with more filters.
- An answer with `pages` is not whole: run the same command with `--page 2` and so on to
  the end before you plan from it.
- `pmag tags groups --json` is a cheap overview of what the clips show, and
  `pmag tags find <words> --json` shortlists clips before you read each. Fix a tag
  that stills show is wrong with `pmag tags add` or `pmag tags remove` (study-clips).
- `pmag shots --clip c014 --json` lists one clip's shots, also a left-out one (`excluded`).
- `pmag watch <clip>` gives a small video model's notes as text: look at frames only to check them.
  For every clip, follow study-clips step 2.
- Read a sheet (the answer's `file`) once, and keep what you saw in a note.
- `pmag layers --json` lists what a draft holds, in plain words.
- An error ends with `Fix: ...`: run it if it is a `pmag` command inside the ask, else tell the user.

## Ticks

The page shows each scene of a clip, ticked when it goes in the video. Read
`pmag picks list --json` before every pitch and build. It gives each clip's `ticked`, `good`,
`parts`, `dont_use`, `why`, `by` and `in_cut`. Use every part in `parts`; in a used clip, one over
several scenes may go unused.

- Use what the user ticked. An unticked scene is yours to use or not. Never use the seconds in
  `dont_use`: the user doesn't want them in this video.
- Tick what you use before you build: `pmag picks tick c014 --why "the best wave"`. Untick what
  you take out. `pmag picks clear c014` clears a saved tick.
- `tick --part 0-31` sets parts, `tick --also --part` adds, `untick --part` removes.
- `picks` in the answer of `pmag build`: use what is `missing`, tick what is `unticked`, and remove
  what is `taken_out`, or say why. Always remove `dont_use`.
- "Take this shot out": untick only the scene the shot shows. "Never use it":
  `pmag picks dont-use c014 --part 10-20 --asked`.
- `--asked` changes what they saved. Use it only when they asked in words, such as in a comment
  that names the clip.
- `pmag picks good` marks a good moment. It doesn't put the clip in.

## Times and numbers

- A time in an edit is seconds, or a beat of the reel such as `8b`. A length can be
  `'2 beats'`. A trim is `+0.5` or `-1beat`.
- In `pmag edit` commands, a clip is its place in the reel, from 1. Names such as `c014` are
  clips of the folder.
- `pmag set` shows the settings and vibes. `pmag sizes --json` shows the size of each video.
- Read [recipes-and-screens.md](recipes-and-screens.md) to draw a made-up screen (`pmag screens`), or to
  see or repeat how a video was made (`pmag recipe`).

## What only the user does

- Adding LUTs, sounds, pictures and reference videos reads files you can't see. Ask the
  user to run `pmag luts add <file> --kind <look or conversion>`, `pmag sounds add <file>`,
  `pmag pictures add <file>` or `pmag reference add <file>`, by typing the same command with a leading `/` in
  the `pmag` pane beside the chat (or in their own terminal). The engine refuses these
  from you, and `pmag song <file>` too unless the file is inside the open folder. You can
  list them with `pmag luts list`, `pmag sounds list`, `pmag pictures list` and
  `pmag reference`. You can make a picture from a clip of the open folder yourself:
  `pmag pictures from-clip` (effects, "Sticker or photo card").
- Only the user runs `pmag songs add <file>` and `pmag songs set <name> --licence ... --cleared`.
  Only the user removes a kept song: `/songs remove <name>`. Say whether a song is
  cleared only when the owner asks. Never remind them to clear it, or to tag it when posting.
- When the owner asks to save or move everything, run `pmag export`. Importing is theirs: they
  run `pmag import <zip>`.
- `pmag sounds get` needs the user's yes (`/approve <id>`).

Read [songs-and-sounds.md](songs-and-sounds.md) before you take, find, make, cut, join or
describe a song or sound, or use lyrics or hits.

## The end card

An optional "made with PocketMagpie" card after the video, off until the user says yes. When
`answered` in `pmag signoff --json` is false, ask once, near the first finished video. In one pass, never
ask before delivery. Never turn it on without a yes.
Read [end-card.md](end-card.md) before you ask, or when the user brings it up or asks for a
watermark.

## The hidden magpie

An easter egg, off unless the user turns it on. Never offer it or turn it on unasked.
Read [magpie.md](magpie.md) when they ask for it, or `hidden_in_videos` in `pmag magpie --json` is true.

## A tool that doesn't exist

Say so, and suggest it. If the user wants it, or the chosen pitch needs it, run
`pmag request-tool "<what it must do>" --why "<the idea that needs it>"`.
`pmag tool-requests` lists them, the open ones first. A change to a skill of this kit, such as a lesson
from the user's comments, is asked for the same way with `--skill <skill>`, only on the
user's yes.

A saved request is only on the user's Mac. Say so, and never say that it was sent. To send it
to the maker of PocketMagpie, the user types `/send-request <number>` in the `pmag` pane beside
the chat (or runs `pmag send-request <number>` in their own terminal), reads what it shows, and
runs the `--yes` command it gives. It becomes a public GitHub issue, so keep file names, clip
numbers, people and places out of both texts.
