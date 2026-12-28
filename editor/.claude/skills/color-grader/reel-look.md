# Grade an edit

Matching, then one look over all of it. In an edit nobody has graded yet, a look may already be on that nobody chose: a built-in vibe
brings one, and an older project may still have `muted_film` at 0.6. It colours every number and sheet, so take it off with
`pmag edit look null` first. Leave a look that the user, their own vibe or an earlier pass chose.

## 1. The shots match

- Correct each shot by itself first (`SKILL.md`). One look over ungraded shots makes the odd ones stand out more.
- Shots side by side agree in light, black and cast. Compare their `graded` numbers, and trust the sheet over them. A relit shot
  beside a flat one looks like another video: bring the flat one towards it.
- In one place the light comes from one direction: the same side when the camera faces the same way, the other when it faces back.
- `pmag set colour_match=<0 to 1>` pulls clips towards each other. A new project has 0, a built-in vibe 0.5.
- `typical` in the scopes is the median of the project's clips. In a small project the odd shot itself pulls it, so read the
  tones of the others one by one.

## 2. The look

The look that the pitch chose. Skip this when it keeps the colours as filmed. Before the first draft:

1. **Light.** `pmag edit grade` without `--clip`: down and stronger for a low sun or a night feel, up and softer for a bright, airy one.
2. **Colour of the light and the shadows.** A `colour_map` effect over the whole reel with the pitch's two colours, taken from what the
   footage has: its sun, its water, its trees. Or a look: `pmag luts list --json`, then `pmag edit look <name> --strength <0 to 1>`.
3. **Lens and film, only if the look asks for it:** a soft `glow` round bright parts, a `vignette`, fine `grain`, each too faint to be
   noticed by itself.

Add these effects from 0 to the end of the reel with `pmag build --changes`, each as `{"insert": "effects/1", "to": {...}}`
(`"effects"` when the edit has none yet), so that they come before any text and words stay clean. When the reel's length changes, change their `to`.

Two examples on ordinary daylight phone clips. Dark and golden: exposure -0.55, contrast 0.35, highlights -0.2, and a `colour_map` strength of
0.25 to 0.35; at 0.45, snow and white shirts turned beige. Bright and fresh: exposure 0.6, contrast 0.2, highlights -0.35.

## 3. On the draft

`pmag contact-sheet --grade` shows no effects, and `pmag scopes` measures only grades and zones. So after `pmag draft`, look at the shots that differ
most with `pmag frames --draft --start <s> --end <s> --count 6`: bright and dark, day and night, people and landscape.

- One look never suits every shot. Lift one that was dark before, hold back one that turned grey, muddy or beige.
- The opening, the ending and the shots that stay longest get a light of their own.
- If skin, snow or a white shirt looks wrong, change that shot, not the whole reel.
- An inset takes a `grade` and `zones` of its own. A collage cell takes neither. A snap-in copies no zones: give its insets the shot's list,
  or the colour jumps at the cut. Leave out of a shot that a cell turns into what the cell can't take.
- Each look you try costs a draft and a sheet, so ask the user before trying many.
