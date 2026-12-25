# Make it again on new footage

For a video of this folder that has a recipe (`pmag recipe list`), `pmag recipe apply
<video> --json` makes a draft of the new footage with the recipe's song, settings, effects,
sounds, mix, transitions and moves, and never makes a final. For a recipe from another
folder, ask the user to run `pmag recipe apply <path>`. It lays the recipe on the cut that
assemble makes for this footage; the instructions list the shots that were picked by hand.
Use `--dry-run` first to see the steps and instructions.

1. Tell the user what was `dropped` and why: a drop is an effect, sound, transition or
   move that had no place on this footage. An effect that ran to the end of the old reel
   runs to the end of the new one; nothing else was moved to fit.
2. Each `instructions` entry is a choice the recipe tied to its own footage: `rule` says
   what it was, `original` has the values (shot, in, out, speed, why, reel times). The shot
   ids are those of the recipe's folder, so never reuse them. Find a shot of this footage
   that fits the rule from the notes and moments (study-clips, and look only once), and
   place it at the same reel times with `pmag edit swap` or `pmag edit trim`. Insets and
   collage cells have no edit command: re-pick them with `pmag build`, which changes
   several parts at once (start from the edit that `pmag build` prints).
3. Render a draft and use judge-draft. For a final, run `pmag render --final` when the user asks.
