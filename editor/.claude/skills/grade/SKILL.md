---
name: grade
description: Make the clips match, then give the reel its look, and judge both on stills. Use when footage looks flat or mismatched, or when the pitch names a look.
---

# Grading

## First make the clips match

1. Read the `warnings` of `pmag analyse --json`. A camera whose colour profile is unknown or
   wrong is named there, with the setting that fixes it.
2. Flat grey footage needs a conversion.
   `pmag set-folder colour_profiles.<camera>=<profile>` sets one for a camera. A profile is
   normal, hdr, dlog, dlog2, or a conversion of the user's own from `pmag luts list --json`.
3. `pmag set colour_match=<0 to 1>` sets how strongly clips are pulled towards each other.

## Then the look

- `pmag luts list --json` also lists the looks: built in, and the user's own.
- `pmag edit look <name> --strength <0 to 1>` sets the look of the whole reel.
  `pmag edit look null` takes it off.

## Then the grade

- `pmag edit grade --exposure <-2 to 2> --contrast --highlights --shadows --warmth --tint
  --saturation <-1 to 1>` grades the whole reel. With `--clip <number>` it grades one clip
  and pins it. 0 changes nothing, options that you leave out stay as they were, and
  `--reset` sets all to 0 first. The clip's grade comes first, then the reel's, then the look.
- `pmag contact-sheet --grade` shows each clip without and with its grade, in pairs of rows, in the shape of the first draft format.

## Judge on stills

- After a draft, `pmag frames --draft --start <s> --end <s> --count 6` over the shots that
  differ most: bright and dark, day and night, people and landscape.
- Look at skin, white things and the sky. Check that nothing is clipped to white or crushed
  to black, and that clips side by side feel like one reel.
- Each look you try costs a draft and a sheet, so ask the user before trying many.
