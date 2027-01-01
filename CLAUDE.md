# Building PocketMagpie

The spec lives in Linear, in the [PocketMagpie spec](https://linear.app/xfated/document/pocketmagpie-spec-4eeb8aaa265c)
document and its numbered pages. For each issue, read section 1 and the
sections the issue names. Each kind of work has a skill in `.claude/skills/` that runs in its own subagent.
For an issue: `track-issue`, `write-issue-plan`, `build-issue`, then `review-logic` and
`review-simplicity` until they find nothing, then `track-issue` again. New, changed or removed tests also need
`review-tests`, what people see needs both design reviews, and an effect starts with `propose-effect`. A new rule for one kind of work goes
into its skill, not here.

Work side by side: start everything that doesn't wait on something else in one message. That goes for issues, for parts
of a build that touch different files (each in its own git worktree and branch, merged into the issue's branch before the
reviews) and for all reviews of a round. Fix the findings of a round together. PocketMagpie's full tests never run in a
session: after a merge GitHub runs those that the change can affect, and once a day all of them.

- Never add a spec, design doc or plan to the repo, and never
  open a PR that only changes the spec: edit the Linear page instead. `README.md` is
  for people who use PocketMagpie: setup and how to use it.

- Never move, change or delete originals. Clean up only what `cleaned_folders` in `state.py`
  names: proxies, caches and drafts inside `.pocketmagpie` (section 1.2).
- In `.pocketmagpie`, `analysis/` is what is learnt from the clips once, for every workflow.
  `cache/` is shared by workflows that render at the same time: name a file after what it is made
  from, write it whole or not at all, and never change it. `hashes.json` and `trials/` have locks.
  `workflows/<id>/` belongs to one workflow: change files there under its locks.
- This repo is public. Never commit footage, songs, photos, other people's LUTs, model
  weights, personal paths or secrets. Clips contain GPS data: never print or save a location.
- Don't hard-code sizes or frame rates. Every new capability gets a command with `--json`,
  settings, and an entry in the editor kit. Every page control calls the engine that the
  command calls. The page has controls for watching, ticking and describing scenes, notes, ideas,
  describing the next video, asking Claude, answering Claude's questions, adding material, taste,
  approving and saving, naming a video, and for small changes by hand.
  Changes to the edit itself go through Claude, with three exceptions: going back to an earlier
  draft, another moment or clip for a shot, and other words (`pmag by-hand`). A change by hand
  keeps every place and length, and is refused where something was made for the old picture. Add
  no other without the owner's yes.
- Build tools, not styles: never hard-code a creative choice (section 1).
- Claude reads media only to understand it, through what the engine gives it: sheets of
  frames, text and timelines. All processing is done by tools in the engine. What Claude saw
  is saved so that it looks once.
- Where the spec says **verify in M0**, **not verified** or **still open**, don't build on
  it until it is measured and recorded there.
- After adding or changing an effect or a transition, run `just effect-speed`. It may take at
  most 3 times the work and 3.5 times the memory of a plain clip. Fix a slow one instead of raising its limit in
  `scripts/effect_speed.py`: draw what stands still once, and only what is seen.
- After changing a command, run `pmag docs --for-editor`, update the affected editor skills
  and run `tests/test_docs.py` and `tests/test_editor*.py`.
- Before the user sees a sample, a demo or a new effect, let the `structure-first-editor` subagent judge it, beside
  example edits when there are any, and fix what it finds.
- `editor/` holds instructions for editor sessions only. Never put builder rules there.
- Before adding a package, read `DEPENDENCIES.md`.
- Outside engines such as HyperFrames: follow section 1.3. They go behind `pmag`, and you always
  refuse their usage reports.

## No code comments

Code explains itself through names, types and small functions. A comment, docstring or
`/** */` block is allowed only when it records something the code can't show, because the
reason lives outside the code:

1. An outside tool, file format, device or platform behaves in a way you would not guess:
   "Files can state a wrong duration", "Vision counts from the bottom".
2. A number was measured or chosen against something outside the code, and the comment says
   what: "on nine real iPhone clips".
3. A security or privacy limit: what is refused and what it protects.
4. An infra decision: CI, the lockfile, a pinned version, a package setting or a workaround
   for a library, and why. A deferred import that keeps other commands fast counts too.
5. Two places that must change together but can't share code, such as a test and a timing in
   the app.

Everything else goes:

- Units, meaning and purpose go into the name: `CHUNK_SECONDS`, a type alias such as
  `Seconds`, or a function named for what it does.
- A comment that explains the next lines becomes a function with that name.
- Module, class and function docstrings that restate the name go. Keep text that the program
  reads: typer command help and effect docstrings (`pmag --help`, `pmag docs` and the
  editor kit read them), and pydantic field descriptions.
- Field names of saved state are a file format. Don't rename them to drop a comment: use a
  type alias, or keep the comment if it is a case above.
- A test name says what it checks.

This applies to Python, JS, shell and config files. Section headers in config files may
stay.

When you touch a file, clean up its comments by these rules.
