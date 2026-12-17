---
name: pitch
description: Two or three ideas for the video that really differ, honest about the footage and the tools. Use after studying the clips and before building anything.
---

# Pitching

## Read first

- The brief the user confirmed: `pmag brief --json` (brief), the craft skill and the taste skill.
- The clip notes (study-clips).
- The song: `pmag song --json` gives its `duration`, `bars` and the energy `bands` of each bar.
- What the tools can do: `pmag effects --json`, `pmag transitions --json`,
  `pmag luts list --json`, `pmag sounds list --json`, `pmag pictures list --json`.

## Each pitch

- One line: the idea, and its mode (craft).
- How it opens and how it ends, and which clips carry it.
- Which parts follow the reference, if there is one.
- Pacing, and where it changes with the song.
- The look, transitions and effects, by their names in the tools.
- Length and formats.
- Anything it needs that no tool does yet.
- A storyboard: one line per shot, in order.

Keep the idea to a short paragraph and a few bullets.

## The storyboard

| # | Clip and time | What we see | Why | Until |
| -- | -- | -- | -- | -- |
| 1 | c012 3.0–5.5 s | Sam's face as the lights go down | The hook: someone waiting | 4b |

- Shortlist with `pmag moments list --tag <tag> --json` (and `--person`). Name the moment id
  in the storyboard's Clip column, such as `m7 c021 96–100 s`.
- Leave out clips that don't serve the idea. One clip may give several shots, anywhere.
- When the user wants to see a shot, `pmag frames <clip> --start <s> --end <s> --count 4`
  gives a sheet. Ask before making many: each one costs tokens.
- A storyboard sheet with one still per shot is not a tool yet.

## Rules

- The pitches differ in structure, mood or pacing, not only in details.
- Say which one you prefer, and why.
- Say so when the brief or the footage won't work, such as too few steady shots for a slow
  piece, or too little footage for the length.
- Offer only what the tools do now. Mark the rest as a new tool, and record it with
  `pmag request-tool` only once the user picks that pitch.
- The user can choose one, mix parts of two, or send them back. Build nothing until then.
