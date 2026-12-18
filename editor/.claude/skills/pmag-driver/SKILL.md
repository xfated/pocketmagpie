---
name: pmag-driver
description: How to drive PocketMagpie with its `pmag` commands. Use at the start of every session, and whenever you are unsure which command does something.
---

# Driving PocketMagpie

Every command is in [commands.md](commands.md). Read only the part you need.

## Start

1. Before the brief, ask which model studies the clips: this session's model, or a cheaper
   one such as `haiku` or `sonnet` for the first pass, with this model checking only the
   shortlist. The answer is for this session only. Don't save it.
2. The app opens beside this chat. `pmag active` shows the folder and the settings in use, and most
   plain commands that work on the folder start with a `Folder:` line (`--json` has none, and
   neither do commands that don't depend on a folder, such as `taste`, `sounds`, `effects` or
   `docs`, or `build` without an edit, which prints JSON): check the folder each time.
   If `pmag active` says no folder is open, ask the user to choose one in the app, or to run
   `pmag open <path>` in their own terminal. You can't.
3. `pmag status --json` gives each step, `next`, approvals that wait and
   `clips_without_notes`. `pmag brief --json` gives the saved brief. An empty one means:
   start the brief skill's questions right away. `pmag pitch --json` shows the kept pitches
   and which one is chosen.
4. Run the steps that the ask needs, in this order: `pmag scan`, `pmag proxies`,
   `pmag analyse`, `pmag song <file>`, `pmag assemble`, `pmag render --draft`. A step that is
   out of date says why with `pmag why <step>`.

## Which skill

| Job | Skill |
| -- | -- |
| Understand what the user needs | brief |
| Learn what each clip offers | study-clips |
| Study many clips | study-clips, which hands batches to clip-reader |
| Ideas for the video | pitch |
| Make the chosen idea | build-edit |
| Colour | grade |
| Check a draft before the user sees it (`pmag review-pack`) | judge-draft |
| Act on the user's comments (`pmag comments`) | fix-comments |
| What this user likes | taste |
| Story, shots, cutting, pacing and the modes | craft |

For a new video: brief, study-clips, pitch, build-edit, judge-draft, then fix-comments.

Worked examples: `examples/good-session-brief.md`, `examples/good-session-pitch.md` and
`examples/good-session-fix-comments.md`.

## Reading what comes back

- Add `--json` and keep lists short, such as `pmag shots --top 10 --json` and
  `pmag notes list --missing --json` and `pmag moments list --tag laughing --json`. A long clip's
  answer can be kept short too: `pmag sound-timeline c014 --start 30 --end 90 --json`. If
  `left_out` appears, narrow with more filters.
- `pmag watch <clip>` gives a small video model's notes as text: look at frames only to check them.
- A sheet is the `file` in the answer. Read it once, and keep what you saw in a note.
- An error ends with `Fix: ...`. Run the fix if it is a `pmag` command inside the ask.
  Otherwise tell the user.

## Times and numbers

- A time in an edit is seconds, or a beat of the reel such as `8b`. A length can be
  `'2 beats'`. A trim is `+0.5` or `-1beat`.
- In `pmag edit` commands, a clip is its place in the reel, from 1. Names such as `c014` are
  clips of the folder.
- `pmag set` shows the settings and vibes. `pmag sizes --json` shows the size of each video.

## What only the user does

- `pmag render --final` gives you a request id (see CLAUDE.md). Once `pmag status` shows it
  approved, run `pmag render --final` again: approving doesn't render.
- Adding LUTs, sounds, pictures and reference videos reads files you can't see. Ask the
  user to run `pmag luts add <file> --kind <look or conversion>`, `pmag sounds add <file>`,
  `pmag pictures add <file>` or `pmag reference add <file>`. The engine refuses these
  from you, and `pmag song <file>` too unless the file is inside the open folder. You can
  list them with `pmag luts list`, `pmag sounds list`, `pmag pictures list` and
  `pmag reference`.

## A tool that doesn't exist

Say so, and suggest it. If the user wants it, run
`pmag request-tool "<what it must do>" --why "<the idea that needs it>"`.
`pmag tool-requests` lists the open ones.
