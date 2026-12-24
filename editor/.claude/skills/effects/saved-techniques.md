# Saved techniques

A technique is a part of one of the user's own edits, kept by name for every folder: its
shots without their clips, with their transitions, moves, effects, insets, collages and
sounds, and a short example clip the user can watch on the My style page, under **Looks to use again**.

- **Save** when the user likes a part and asks to keep it, or says yes when you offer. Use
  their name for it, or offer one that says what it looks like (`black_grid_cells_land`):
  `pmag technique save <name> --shots 3-5 --about "<what it is and when it works>"`. Shot
  numbers are those of `pmag build`. It renders the draft first if it is out of date. Read
  `left_out` and tell the user what wasn't kept: an effect, inset or collage that starts
  before the first shot or runs on after the last. Save more shots, or keep it without.
  A sound that starts before the first shot is left out without a line.
- **Choose**: `pmag technique list --json` lists them with their `about`. Before you use one for
  the first time in a session, `pmag technique show <name> --json` and look once at its
  `sheet`; the `fragment` says the rest.
- **Use**: `pmag technique place <name> --at <time or beat> --clips <c1>,<c2> --json` prints
  the fragment in this reel's times, stretched to this song's beat (`--no-stretch` keeps
  its seconds). `?1`, `?2`... are its clips: `holes` says which shots, insets and cells
  showed the same clip, so give those the same clip. Put its `clips` where the shot before
  ends at `--at` and set each shot's `in` (it is 0 in the fragment). Add its `effects`,
  `insets`, `collages` and `sounds` to yours with `insert` changes of `pmag build --changes`
  (build-edit). The last shot's `then` leads into the shot after it.
- **Rename** with `pmag technique rename <name> <new-name>` and **remove** with
  `pmag technique remove <name>` only when the user asks. A pitch motif that names it keeps
  the old name.
