---
name: pitch
description: Two or three ideas for the video that really differ, honest about the footage and the tools. Use after studying the clips and before building anything.
---

# Pitching

## Read first

- The brief, and the taste skill.
- The clip notes (study-clips).
- The song: `pmag status --json` says whether it is ready. Its length and bars come with
  `pmag build` and `pmag assemble`.
- What the tools can do: `pmag effects --json`, `pmag transitions --json`,
  `pmag luts list --json`, `pmag sounds list --json`, `pmag pictures list --json`.

## Each pitch

- One line: the idea.
- How it opens and how it ends.
- Which clips carry it, and why those.
- Pacing for the calm, middle and strong parts of the song.
- The look, transitions and effects, by their names in the tools.
- Length and formats.
- Anything it needs that no tool does yet.

Keep a pitch to a short paragraph and a few bullets.

## Rules

- The pitches differ in structure, mood or pacing, not only in details.
- Say which one you prefer, and why.
- Say so when the brief or the footage won't work, such as too few steady shots for a slow
  piece, or too little footage for the length.
- Offer only what the tools do now. Mark the rest as a new tool, and record it with
  `pmag request-tool` only once the user picks that pitch.
- Build nothing until the user chooses.
