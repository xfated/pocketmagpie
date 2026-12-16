# Building PocketMagpie

`README.md` is the spec. For each issue, read section 1 and the sections the issue names. To
work on an issue, use the `pmag-task` skill.

- Never move, change or delete originals. Clean up only inside
  `.pocketmagpie/{proxies,cache,renders}` (section 1.2).
- This repo is public. Never commit footage, songs, photos, other people's LUTs, model
  weights, personal paths or secrets. Clips contain GPS data: never print or save a location.
- Don't hard-code sizes or frame rates. Every new capability gets a command with `--json`,
  settings, and an entry in the editor kit. Add a UI control only for watching, commenting,
  approving or exporting.
- Build tools, not styles: never hard-code a creative choice (section 1).
- Claude never processes media: build that into the engine. Claude may look at sheets of
  frames, and what it saw is saved so that it looks once.
- Where the README says **verify in M0**, **not verified** or **still open**, don't build on
  it until it is measured and recorded there.
- After changing a command, run `pmag docs --for-editor`, update the affected editor skills
  and run the editor kit tests (once task 40 has added them).
- `editor/` holds instructions for editor sessions only. Never put builder rules there.
- Before adding a package, read `DEPENDENCIES.md`.
- Outside engines such as HyperFrames: follow section 1.3. They go behind `pmag`, and you always
  refuse their usage reports.
