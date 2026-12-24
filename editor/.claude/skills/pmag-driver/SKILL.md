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
   `docs`, or `build` without an edit, which prints JSON): check the folder each time.
   If `pmag active` says no folder is open, ask the user to choose one in the app, or to run
   `/open <path>` in the `pmag` pane beside the chat (or `pmag open <path>` in their own
   terminal). You can't.
3. `pmag status --json` gives each step, `next`, approvals that wait and
   `clips_without_notes`. `pmag brief --json` gives the saved brief. An empty one means:
   start the brief skill's questions right away. `pmag pitch --json` shows the kept pitches
   and which one is chosen. `questions.answers_to_read` in the status means the user answered
   in the app while you were away: read them with `pmag questions --json` first.
4. Run the steps that the ask needs, in this order: `pmag scan`, `pmag proxies`,
   `pmag analyse`, `pmag song <file>`, `pmag assemble`, `pmag draft`. A step that is
   out of date says why with `pmag why <step>`. When `pmag proxies` names clips in
   `unwatched`, start the video model on them (study-clips, step 2).
5. Before a heavy step, read `pmag health --json`; if `room` is false, wait and say why.
6. When the user says stop, or a newer revision makes a render that you started pointless,
   run `pmag render --cancel --json`, then render again if it is still wanted. It stops every
   render of your track, also a waiting one, and if there is none, the render of another
   track. Ask first if the user may have started it.

**From the page**: while this chat is open in a terminal, what the user presses or writes on the
app's page wakes you with a line that says so. Run `pmag inbox --json` and treat each message as
an ask typed in this chat. Its `track` is the one it is about (see **Tracks**). An empty list means
that you already have it: do nothing. For "Make the
next draft.", follow `pmag picks list` and the open comments, render a draft, and say in one or
two sentences what changed. A message is never the yes to a request that waits for approval: the
user gives that with the page's own Yes button.

When the first ask is only to grade photos or videos, use grade-folder: it needs no brief, song,
model or notes, so ask none of the questions above.

## Tracks

A folder can hold several videos from the same clips, one track each. A track has its own brief
(with the reference it follows), song, settings, pitches, comments, cut and drafts.

- When the user asks for a second, different video, such as a couple's story and then a grand
  scenic one, offer a new track (`pmag track new <name> --json`). Keep pitches for ideas
  inside one direction. `--copy` starts it from the track you are working on (`yours`).
- Notes, moments, shots, proxies and references are shared and ready at once. Don't watch clips
  again.
- With more than one track, start each new request with `pmag track --json`. The request is
  about the track the user is on (`current`) unless they name another. When that track's `yours`
  is false, run `pmag track switch <name>`, after any running work of yours is done.
- `pmag --track <id> <command>` works on another track in that one command. The `builder` subagents of the explore
  skill work this way, side by side. Draft renders take turns: a draft waits up to four minutes for the
  render of another track.
- Never carry the song, inspiration or brief of one track into another unless asked.
- Say the track's name when you report.
- Remove a track only on the user's words. Removing deletes nothing, and `pmag track restore`
  brings it back.

## Which skill

| Job | Skill |
| -- | -- |
| Understand what the user needs | brief |
| A finished video from one request, with one stop at most | one-pass |
| Follow the inspiration video, and compare each draft with it (`pmag reference <name> --draft`) | follow-reference |
| The user says "get creative", or that an idea or draft is too safe | get-creative |
| Learn what each clip offers | study-clips |
| Study many clips | study-clips |
| Several ideas as rough drafts, for the user to pick one (`paths` in the brief) | explore |
| One idea for the video | pitch |
| Let the user pick by looking or listening: fonts, looks, transitions, songs, or any question worth showing (`pmag ask`) | ask |
| Which song would suit the video, or there is no song yet | suggest-songs |
| Make the chosen idea | build-edit |
| Colour, in an edit | grade |
| Grade every photo and video of a folder, with no video to make | grade-folder |
| Check a draft before the user sees it (`pmag draft`) | judge-draft |
| Act on the user's comments (`pmag comments`) | fix-comments |
| What this user likes | taste |
| Story, shots, cutting, pacing and the modes | craft |
| Flashes, zooms, whips, tile changes and the sounds that sell them | effects |
| How titles, labels, lines and pictures move: one of five styles for the whole video | motion-styles |
| A tutorial, an app demo or a how-it's-made, or a screen recording | tutorial |

For a new video: brief, study-clips, explore or pitch (the brief's `paths`), build-edit, grade, judge-draft, then fix-comments.

Worked examples: `examples/good-session-brief.md`, `examples/good-session-pitch.md` and
`examples/good-session-fix-comments.md`.

## Reading what comes back

- Add `--json` and keep lists short, such as `pmag shots --top 10 --json` and
  `pmag notes list --missing --json` and `pmag moments list --tag laughing --json`. A long clip's
  answer can be kept short too: `pmag sound-timeline c014 --start 30 --end 90 --json`. If
  `left_out` appears, rows are missing: narrow with more filters.
- An answer with `pages` is not whole: run the same command with `--page 2`, and on to the
  last page, before you plan from it.
- `pmag tags groups --json` is a cheap overview of what the clips show, and
  `pmag tags find <words> --json` shortlists clips before you read them one by one. Fix a tag
  that stills show is wrong with `pmag tags add` or `pmag tags remove` (study-clips).
- `pmag shots --clip c014 --json` lists the shots of one clip, even a clip that is left out.
  The answer's `excluded` says whether that clip is left out.
- `pmag watch <clip>` gives a small video model's notes as text: look at frames only to check them.
  For every clip, follow study-clips step 2.
- A sheet is the `file` in the answer. Read it once, and keep what you saw in a note.
- An error ends with `Fix: ...`. Run the fix if it is a `pmag` command inside the ask.
  Otherwise tell the user.

## Ticks

The user sees every clip on the page, ticked when it goes in the video. `pmag picks list --json`
gives each clip's `ticked`, `good`, `part`, `why`, `by` and `in_cut`.

- Tick what you mean to use, with a reason: `pmag picks tick c014 --why "the best wave"
  [--part 1.2-4.5]`. Untick what you take out. The user sees your changes and can undo them.
- Read the list before every pitch and build. `by` "you" is the user's own choice: use their
  ticked clips and leave out their unticked ones. After `pmag build`, `picks.missing` and
  `picks.taken_out` say where the edit differs: fix it, or say why in one line.
- `--asked` changes a tick or a part they saved. Use it only when they asked for that change in
  words. A comment that names the clip is such an ask.
- "More animals" means ticking more clips with that tag, then building with them.
- `pmag picks good` marks a good moment. It doesn't put the clip in.

## Times and numbers

- A time in an edit is seconds, or a beat of the reel such as `8b`. A length can be
  `'2 beats'`. A trim is `+0.5` or `-1beat`.
- In `pmag edit` commands, a clip is its place in the reel, from 1. Names such as `c014` are
  clips of the folder.
- `pmag set` shows the settings and vibes. `pmag sizes --json` shows the size of each video.
- `pmag screens draw <name> '<json>'` draws a made-up chat, folder of clips or timeline as a
  clip of its own (`--help` for the settings), to show how something is done (see the
  tutorial skill). It is a clip like any other, so keep it out of reels that are not about it. `pmag screens list` names them.
- `pmag recipe list` and `pmag recipe show <video>` say how a video was made.
  `pmag recipe diff <a> <b>` shows what differs between two. `pmag recipe rebuild <video>`
  renders it again into `.pocketmagpie/renders/rebuilt` and compares, and refuses when an
  input (an original, the song, a setting) changed. Changed proxies only warn.
  `pmag recipe apply <video>` makes a draft on new footage from a recipe, and lists what
  you must place yourself: build-edit, "Make it again on new footage".

## What only the user does

- Adding LUTs, sounds, pictures and reference videos reads files you can't see. Ask the
  user to run `pmag luts add <file> --kind <look or conversion>`, `pmag sounds add <file>`,
  `pmag pictures add <file>` or `pmag reference add <file>`, by typing the same command with a leading `/` in
  the `pmag` pane beside the chat (or in their own terminal). The engine refuses these
  from you, and `pmag song <file>` too unless the file is inside the open folder. You can
  list them with `pmag luts list`, `pmag sounds list`, `pmag pictures list` and
  `pmag reference`. You can make sounds yourself: `pmag sounds make <kind> --name <name>`
  (generated by the engine, nothing is read from the Mac). You can make a picture from a
  clip of the open folder too: `pmag pictures from-clip` (effects, "Sticker from the footage"). `pmag sounds list --json` gives
  each sound's `peak`, `rise`, `tail`, `brightness` and `role`; in `pmag build` a sound with
  `"align": "peak"` peaks on its `at` instead of starting there, and `pan` (-1 left to 1
  right, or `[from, to]`) places it. The facts of a long sound
  come from its first 30 seconds.
- `pmag sounds say "<text>" --name <name>` makes a voiceover in a generated voice (build-edit,
  Voiceover), plain or with `--style announcer`. The user's own voice is theirs to add with `pmag sounds add`, and
  `pmag sounds treat` makes a copy of either with cuts or a room's echo.
- `pmag sounds find <words> --json` looks for sounds that may be used: real recordings of
  places, water, weather, fire, birds and insects first, then online ones (only the words are sent).
  `pmag sounds get <id> --name <name>` downloads one, and needs the user's yes (for a kit
  sound only the first time, when it downloads the whole kit): it
  gives a request id, the user types `/approve <id>` in the `pmag` pane or runs
  `pmag approve <id>`, then run it again. Search shows only sounds that need no
  credit; with `--licence any`, a sound with a `credit` needs that line in the caption.
- `pmag sounds kit <what happens> --json` chooses from 320 effects that need no credit, each
  with what it fits and what to avoid (effects skill). Nothing is sent.
- `pmag sounds extract <reference> --start <s> --end <s> --name <name>` cuts a moment from
  a reference's own sound. It is reference only: never for a posted video. Use its `closest`
  list or `make` to get a cleared sound that does the same job.
- `pmag song` keeps every song it takes. `pmag songs --json` lists them with `licence` and
  `cleared` (null: nobody has said yet); use one with `pmag song --kept <name>`. Only the
  user runs `pmag songs add <file>` and `pmag songs set <name> --licence ... --cleared`.
  Say whether a song is cleared only when the owner asks. Never remind them to clear it, or
  to tag it when posting.
  Removing a kept song is the user's to do, with `/songs remove <name>`.
- To stitch parts of one song or two, run `pmag songs match <song> [<other>] --json`, offer
  the owner 2 or 3 of its places, and on their yes run `pmag songs join <part> <part>...`
  (`<song>:-<leave> <other>:<enter>-`), then `pmag song --kept <name>`. Ask them to listen
  at each `joined[].at`. A joined song is only as cleared as its parts.
- When the owner asks to save or move everything, run `pmag export`. Importing is theirs: they
  run `pmag import <zip>`.
- `pmag hits --json` lists the song's hits in reel seconds with the beat name an edit can use.
- After taking a song, read `kept.proposed`: parts that may not be the song (silence, an
  ending stitch, talking). Show the owner each one with its times and reason. Run
  `pmag song --cut START-END` (or `--keep START-END`) only on their yes; never cut on your own.
  It makes a new kept song and the full one stays. Times are always the full song's, and
  each --cut adds to the earlier ones; to start again from the whole song, use
  `pmag song --kept <parent>`. A cut copy proposes nothing. If `kept.checked` is not empty and lacks
  `talking`, say talking was not checked.
- When the owner asks for a reference's own song, run `pmag song --reference <name>`. The
  song may carry a platform end card, so show `kept.proposed` and cut only on their yes, as
  above.
- Check `pmag recommend "<words>" --json` before looking online (suggest-songs for songs, `pmag sounds find` for sounds). It ranks kept songs and
  sounds by their tags, role, description, lyrics and what was heard. Unless a sound's `posting`
  is `cleared`, it is for drafts: say so. After you use a new song or sound, run
  `pmag songs describe <name> --tag <word>` (or `pmag sounds describe`) on it, and
  `pmag songs listen <name>` (or `pmag sounds listen`). When `listen`
  fails, `describe` and `recommend` still work.
- `pmag songs lyrics <name>` saves a kept song's timed lyrics (if it fails, the rest
  works). `recommend` then matches the words and gives `lines` with times; `no_lyrics`
  names the songs to run it on. `pmag song --json` gives `lyrics`, each line with
  `start` and `end` in song seconds, `at` (its time in the reel) and `beat` (the reel beat
  it starts on: write `<beat>b` in an edit to land on the line). `at` and `beat` are null
  for a line before the song start; `beat` alone is null for a line before the first
  beat. Each line heard in the reel has `words`, each with a `start` in song seconds; a word's
  reel time is the line's `at` + word start - line start. When a line in the reel has
  empty `words`, the lyrics were saved before words were timed, in fixed 3 s blocks: hear them
  again with `--again`, on the owner's yes. The lines heard in the reel (up to the project's
  `length`) come first. A
  cut copy keeps its own lyrics, so run it on that copy. A model heard the lyrics on the whole
  mix, and it can be wrong: quote them as "heard", never as fact. They are someone else's words:
  put them on screen only with the owner's yes, or when the brief takes a reference's lyric
  captions. A reference with the same song has better times (follow-reference).

## The "made with PocketMagpie" sign-off

An optional short card after the video, off until the user says yes. `pmag signoff --json`
shows what is used, and `answered`: whether they have said yes or no.

When `answered` is false, ask once, near the first finished video: after they are happy with a
draft and before its final. In one pass, never stop for it: deliver the video first, then ask.
For example:

> One small thing: would you like your videos to end on a short 'made with PocketMagpie' card?
> It helps other people find PocketMagpie. It's completely up to you, and you can change it any
> time.

- Save the answer for every video: `pmag signoff --end-card --every-video` or
  `pmag signoff --no-end-card --every-video`.
- On a yes, if a video is already final, offer to render it again.
- No is a full answer: don't ask again, don't persuade, and don't mention it again unless they
  raise it.
- If they move on without answering, save it as a no, so that they are asked only once.
- Never turn it on without a yes.

When they ask for it themselves, `pmag signoff --end-card` is for this video; add
`--every-video` only when they say all their videos. `--look magpie|soft` chooses the card
and `--background auto|white|black` what is behind the magpie. A new render shows it.

## The hidden magpie

An easter egg, off unless the user turns it on: in one scene of the video a black magpie
flies in from outside the picture, lands on a perch, looks around and, when there is time,
flies out. It is small, quick and soft with motion, one flat colour.
`pmag magpie --json` shows whether `hidden_in_videos` is on, and `placed`: where the cut has
one. Never offer it or turn it on unasked. When they ask for it, `pmag magpie --hide` is for
this video; add `--every-video` only when they say all their videos. `--no-hide` leaves it
out of the next render, with no rebuild.

While it is on, place one per video, no more, with the `magpie` effect
(`pmag effects magpie`), near the end of the work, when the shots are settled:

- Choose a real perch in the shot: the top of a rock, post, roof or railing, or a branch end.
  It needs clear sky, water or plain ground behind it, because black gets lost against
  branches, cars and dark buildings. Keep it off faces, titles and the shot's subject.
- `x` and `y` are the point its feet hold, read off a frame at the effect's start.
- It touches down within 0.75 s of the effect's start and, when it leaves, is gone within
  0.6 s of taking off. A short shot (1.2 s or more): it lands and stays. About 2.1 s or
  more: it sits for at least 0.7 s and flies out. A render that says it is too short names
  the seconds it needs.
- It moves only as its perch moves: a camera that pulls back or turns doesn't shrink or tilt
  it.
- Keep the effect inside the shot, unless `follow` is `none`. With the default `here` the
  perch moves with the picture around it.
- Vary the perch, `comes_from`, `sits` and `seed` from the earlier videos.
- Look at a sheet of the frames. The feet must be on the perch and nothing of the bird cut
  off or hidden behind something in front of it. Otherwise move it.
- If no shot suits, leave it out and say so.

In the draft message, say where it is in one line.

## A tool that doesn't exist

Say so, and suggest it. If the user wants it, run
`pmag request-tool "<what it must do>" --why "<the idea that needs it>"`.
`pmag tool-requests` lists them, the open ones first. A change to a skill of this kit, such as a lesson
from the user's comments, is asked for the same way with `--skill <skill>`, only on the
user's yes.

A saved request is only on the user's Mac. Say so, and never say that it was sent. To send it
to the maker of PocketMagpie, the user types `/send-request <number>` in the `pmag` pane beside
the chat (or runs `pmag send-request <number>` in their own terminal), reads what it shows, and
runs the `--yes` command it gives. It becomes a public GitHub issue, so keep file names, clip
numbers, people and places out of both texts.
