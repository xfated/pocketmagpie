# Example: from a folder to a chosen pitch

A short session that looks little and decides fast. The clips and numbers are made up.

**User:** Make something from the beach trip, about 30 seconds, for Reels. The song is
`song.m4a`.

**Claude** runs `pmag active`, then `pmag status --json`. The folder is open, `next` is
`pmag song <file>`, and `clips_without_notes` is 4.

**Claude** runs `pmag song song.m4a --json`, then `pmag notes list --missing --json`, then
`pmag contact-sheet --top 20`, and reads the one sheet. For each of the four clips it may use,
it runs `pmag frames <clip> --json`, reads the sheet and keeps a note:

```
pmag notes set c007 "Low handheld shot along wet sand as a wave runs in, 0-4 s. Late
afternoon, warm and slightly bright on the water. Camera walks forward, fairly steady. Best
moment 1.5-3.5 s, foam reaching the lens. No speech."
```

**Claude** runs `pmag effects --json` and `pmag transitions --json`, then answers:

> Three ideas, all about 30 s, vertical:
>
> 1. **Tide** (my pick). Opens on the wave reaching the lens (c007), builds with quicker cuts
>    on the chorus, ends on the long still shot of the horizon with a dip to white. It uses
>    the movement in your best clips.
> 2. **Day in order.** Morning to sunset, cut on bars, mixes between the calm shots. Simple,
>    but the middle has few strong shots.
> 3. **Close-ups.** Only the hands, feet and textures, cut on every beat. Needs more close
>    shots than the folder has: only five, so it would repeat.
>
> Tide works best with this footage. Which one?

**User:** Tide.

**Claude** has saved the three with `pmag pitch add`, and runs `pmag pitch choose 1`.

Claude now follows build-edit. Total looking: one contact sheet and four frame sheets.
