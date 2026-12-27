# Saved techniques

A technique is a part of one of the user's own edits, kept by name for every folder: its
shots without their clips, with their transitions, moves, effects, insets, collages and
sounds, and a short example clip the user can watch on the My style page, under **Looks to use again**.

It is an example to look at. To use it again, make it anew for this video, with its own shapes,
clips and timing: never paste its saved settings.

- **Save** when the user likes a part and asks to keep it, or says yes when you offer. Use
  their name for it, or offer one that says what it looks like (`black_grid_cells_land`):
  `pmag technique save <name> --shots 3-5 --about "<what it is and when it works>"`. Shot
  numbers are those of `pmag build`. It renders the draft first if it is out of date. Read
  `left_out` and tell the user what wasn't kept: an effect, inset or collage that starts
  before the first shot or runs on after the last. Save more shots, or keep it without.
  A sound that starts before the first shot is left out without a line. For an effect that you
  made up and they liked, give its name as `--about` and keep its guide too (taste).
- **Choose**: `pmag technique list --json` lists them with their `about` and, where the user
  answered, their `choice` (taste). Before you use one for
  the first time in a session, `pmag technique show <name> --json` and look once at its
  `sheet`; the `fragment` says the rest.
- **Use**: learn from its `sheet` and `fragment` which tools make what, in which order, then
  build it anew (build-edit). `pmag technique place <name> --at <time or beat> --clips
  <c1>,<c2> --json` prints the saved fragment in this reel's times, at this song's beat
  (`--no-stretch` keeps its seconds), to read beside your own. `?1`, `?2`... are its clips:
  `holes` says which shots, insets and cells showed the same clip.
- **Rename** with `pmag technique rename <name> <new-name>` and **remove** with
  `pmag technique remove <name>` only when the user asks. A pitch motif that names it keeps
  the old name.
