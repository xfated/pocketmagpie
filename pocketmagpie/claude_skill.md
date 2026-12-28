---
name: pmag-grade-folder
description: Colour grade the photos and videos of a folder themselves and give back a graded copy of each, with no edit or reel. Use when the user asks to colour grade, colour correct, fix the colours of, relight with masks, or improve the look of all or some of their photos, pictures, clips or files in the folder that is open, such as "color grade everything in this folder" or "make my trip photos look better". Not for shots of an edit, a cut or a reel.
metadata: {made-by: pmag}
---

# Grade this folder with PocketMagpie

PocketMagpie is a program on this computer, run as `pmag`. It grades copies of photos and videos
and never changes the originals. You decide every grade and mask; `pmag` does all the work.

If `pmag` isn't found, stop and tell the user that PocketMagpie isn't installed, or that the
`pmag` command from its README isn't set up.

## Start

The folder to grade is the working folder, unless the user names another.

1. `pmag active --json` names the folder that PocketMagpie works on now. Note it. An error that no
   folder is open is fine.
2. `pmag open <folder> --json` makes PocketMagpie work on your folder.
3. Read these guides whole, with `pmag docs --skill <name>`: `color-grader`, `color-grader/masks`,
   `color-grader/folder`, and `color-grader/video` when there are videos. Follow color-grader/folder, and use the
   commands in its table, not the ones of an edit. Only for an `object` mask, also read
   `pmag docs --skill effects/cut-outs`.
4. If step 1 named a different folder, run `pmag open` on it again when you finish or give up, and
   say so in one line.

There is no app and no `pmag` pane beside this chat. Where a guide speaks of one, show the user
the files, or ask them to run the command in their own terminal.

## Rules

- Run only these `pmag` commands: `pmag open`, `pmag active`, `pmag scan`, `pmag proxies`,
  `pmag grades`, `pmag frames`, `pmag cutouts`, `pmag check-cutout`,
  `pmag docs --skill` and `pmag render --cancel`. Everything else, such as approving a request
  or cleaning up, is the user's. When a `Fix:` names another command, ask the user to run it.
- Look at pictures only with Read, on the sheets and frames whose paths `pmag` prints. Never open
  the originals.
- Run media tools only through `pmag`: never ffmpeg, exiftool or a script of your own on the
  photos and videos.
- Never move, change, rename or delete the originals, or any file in `.pocketmagpie`.
- Never put a location in words. Don't say or write where a photo or video was taken.
