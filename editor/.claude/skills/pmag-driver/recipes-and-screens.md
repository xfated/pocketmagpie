# Recipes and made-up screens

- `pmag screens draw <name> '<json>'` draws a made-up chat, folder of clips or timeline as a
  clip of its own (`--help` for the settings), to show how something is done (see the
  tutorial skill). It is a clip like any other, so keep it out of reels that are not about it. `pmag screens list` names them.
- `pmag recipe list` and `pmag recipe show <video>` say how a video was made.
  `pmag recipe diff <a> <b>` shows what differs between two. `pmag recipe rebuild <video>`
  renders it again into `rebuilt` in the folder of drafts and compares, and refuses when an
  input (an original, the song, a setting) changed. Changed proxies only warn.
  `pmag recipe apply <video>` makes a draft on new footage from a recipe, and lists what
  you must place yourself: build-edit, "Make it again on new footage".
