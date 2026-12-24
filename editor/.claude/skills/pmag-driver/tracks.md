# Tracks

A folder can hold several videos from the same clips, one track each. A track has its own brief
(with the reference it follows), song, settings, pitches, comments, cut and drafts.

- When the user asks for a second, different video, such as a couple's story and then a grand
  scenic one, offer a new track (`pmag track new <name> --json`). Keep pitches for ideas
  inside one direction. `--copy` starts it from the track you are working on (`yours`).
- Notes, moments, shots, proxies and references are shared and ready at once. Don't watch clips
  again.
- With more than one track, start each new request with `pmag track --json`. The request is
  about the track the user is on (`current`) unless they name another. When that track's `yours`
  is false, run `pmag track switch <name>`, after any running work of yours is done.
- `pmag --track <id> <command>` works on another track in that one command. The `builder` subagents of the explore
  skill work this way, side by side. Draft renders take turns: a draft waits up to four minutes for the
  render of another track.
- Never carry the song, inspiration or brief of one track into another unless asked.
- Say the track's name when you report.
- Remove a track only on the user's words. Removing deletes nothing, and `pmag track restore`
  brings it back.
