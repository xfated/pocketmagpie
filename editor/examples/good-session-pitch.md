# Example: from a folder to a chosen pitch

A short session that looks little and decides fast. The clips and numbers are made up.

**User:** Make something from the beach trip, about 30 seconds, for Reels. The song is
`song.m4a`.

**Claude** asks how it should feel, how many ideas to turn into drafts, and whether a video inspired it.

**User:** Easy and warm. Just one draft, no video.

**Claude** runs `pmag active`, then `pmag status --json`. The folder is open, `next` is
`pmag song <file>`, and `clips_without_a_written_note` is 4.

**Claude** runs `pmag song song.m4a --json`, then `pmag notes list --missing --json`, then
`pmag contact-sheet --top 20`, and reads the one sheet. For each of the four clips it may use,
it runs `pmag frames <clip> --json`, reads the sheet and keeps a note:

```
pmag notes set c007 "Low handheld shot along wet sand as a wave runs in, 0-4 s. Late
afternoon, warm and slightly bright on the water. Camera walks forward, fairly steady. Best
moment 1.5-3.5 s, foam reaching the lens. No speech."
```

**Claude** starts a `planner` with the user's own words, then a second one, told what the
first plan is about. Each looks at `pmag highlights --json` and saves a plan in plain words. Only then
does Claude read the effects skill, find what makes each planned move, and answer:

> Two ideas, both about 30 s, vertical:
>
> 1. **Tide** (my pick). Opens on the wave reaching the lens (c007), builds with quicker cuts
>    on the chorus, ends on the long still shot of the horizon with a dip to white. It uses
>    the movement in your best clips.
> 2. **Day in order.** Morning to sunset, cut on bars, mixes between the calm shots. Simple,
>    but the middle has few strong shots.
>
> Tide works best with this footage. Which one?

**User:** Tide.

**Claude** has saved both with `pmag pitch add`, and runs `pmag pitch choose 1`.

Claude now follows build-edit. Total looking: one contact sheet, four frame sheets and
the two storyboards. The planners looked at the highlights, outside this chat.
