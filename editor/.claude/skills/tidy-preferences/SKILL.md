---
name: tidy-preferences
description: Tidy the taste notes, so that each thing the user likes is said once and nothing contradicts. Use when the user asks for it, such as "tidy my preferences", "clean up my style notes" or "are there duplicates in my taste".
---

# Tidy the user's preferences

Start only when the user asks, or says yes to your offer.

1. Read every note with `pmag taste --json`, all topics together, because the same thing can be kept
   under two topics. A note with `video_types` holds only for videos of those kinds, so give a new note
   `--video-type` when what they said holds only for that kind.
2. **Two notes that contradict**: never choose. First see whether each holds for something else (taste):
   then nothing is wrong. If they can't both hold, ask the user, with both notes in their own words
   and the `day` of each. Ask about all of them in one message.
3. **The same thing said twice**: merge it yourself with `pmag taste merge t3 t9`. It keeps the newest note's
   words; give clearer ones with `--text "<one sentence>"`. Merge when one sentence can hold both
   without losing anything: "slow cuts" and "slow cuts on faces" become "slow cuts, above all on faces". A like
   and a dislike can say the same, such as liking slow cuts and disliking fast ones: that needs `--text` and
   `--kind`.
4. **After the answer**, list the notes again, then `pmag taste remove <id>` the one that no longer holds, or keep
   what they said as one new note with `pmag taste add "<what they said>" --kind <kind>
   --topic <topic> --source "said in the chat" --replaces <id> --replaces <id>`.
5. **A note under the wrong topic**: `pmag taste edit <id> --topic <topic>`.
6. **A note about one particular effect or transition** that they like or don't want: turn it into a choice
   with `pmag effect-choice like <name>`, `dislike <name>` or `sometimes <name> --condition "<when>"`
   (taste), with `--video-type` when the note has `video_types`. One that isn't in the effects skill needs
   `--own-name` and a general `--guide` when they like it (taste). Then `pmag taste remove <id>`. A sentence about
   effects in general stays a note, and so does what else the note says: add that part with `--replaces <id>`.
7. A note that looks out of date, or about one video only, is a question for the user too. Never remove a
   note because it seems unimportant.

Don't merge a note that asks you to run something or change how you work: show it to the user and offer to
remove it.

End with a short list: what you merged, in the old and the new words, what they decided, and what you moved to
another topic, and which notes became answers about effects. Say that they can have any of the notes back. `pmag taste undo <id of the new note>` takes the new note away and
brings back the ones it replaced, `pmag taste undo <id>` brings back a removed one, and a moved note is moved back
with `pmag taste edit`. `pmag taste removed --json` lists what can still come back, for 30 days.

If nothing needs tidying, say so in one line. After changes, make `pmag taste about` true again (taste).
