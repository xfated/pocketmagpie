---
name: taste
description: How to learn and keep what this user likes. Use before pitching, and when the user says what they like or dislike.
---

# The user's taste

There is no fixed style. What the user likes is kept in two places:

- Settings, per folder: `pmag set --json` shows the vibe, pacing, look, formats and the vibes
  saved before. The ratings in those settings show which shots the user rated.
- Taste notes, for every folder: `pmag taste --json`. Read them at the start of a session and
  before every pitch, and use them.

## Learning it

- Ask about the video itself with the brief skill. Taste is what carries over between
  videos.
- When the user settles on pacing or a look they like, offer to keep it as a vibe with
  `pmag save-vibe <name>`, so that every folder can start from it.
- When the user says what they like or dislike, keep it at once, in their words and about
  the style, never a place:
  `pmag taste add --kind like "slow, warm cuts on faces"` (or `--kind dislike`).
- Notice what the user changes in your drafts. Say once what you think it shows, and when
  they agree keep it with `--kind habit`.
- Keep a note once, short, and only what carries over between videos. One-off requests for
  this video belong in the brief or a comment.
- If a note is wrong or out of date, remove it with `pmag taste remove <id>`, only on the
  user's words.
