---
name: effects
description: What each energetic technique is for, what sound sells it, and a recipe that pmag build reads. Use when pitching a lively or creative reel and when building an edit with transitions, flashes, whips, zooms and sound effects.
---

# Effects that make a reel lively

You never wait for the user to name a technique. Choose from what the footage and the song
allow, say in the pitch why, and use each one the same way every time it comes back. These
are recipes to change, not styles. Every `at`, `from`, `to` and `length` is the reel's time.

## How to choose

- Ask what each effect is *for*: a zoom-through carries the eye into a new place, a whip
  carries motion across a cut, a flash marks a beat, a tile change says "another place, same
  trip". An effect with no job is noise.
- Pace changes sell energy: a burst of very short shots, then a long hold. Follow every
  burst with a hold.
- Every big picture change gets a sound, and every sound goes with a picture change. Make
  the sounds with `pmag sounds make` (kinds: whoosh, swish, riser, reverse_swell, hit,
  thump, boom, whoomp, tick, click, pop, shutter, sparkle, ting, glitch) and read
  `pmag sounds list --json` for each one's `peak`. Put `"align": "peak"` on a whoosh, a
  riser or a whoomp so that its peak lands on the cut.
- Prefer cleared sounds (`cleared` in `pmag sounds list --json`). Render warns about a
  sound that is reference only (not cleared). To match the sound of a reference, cut it with
  `pmag sounds extract`, then use the cleared sound from its `closest` list, or make one
  with the `make` kind and length it gives.
- To copy a technique from a reference, read `pmag reference <name> --json`: it names the
  tiles, wipes, zooms and whips, the cut-outs and the sounds that line up with a change.
- Big moments sit on downbeats, small ones on 8th and 16th notes (`pmag song`).
- Keep a budget: a heavy transition (zoom, push, tiles) at most once every four bars, and
  one accent colour for flashes and lines.
- Cost: `mix`, `reveal`, `zoom` and `push` need spare footage on both sides of the cut and
  take longer to render than a cut. Try them on a draft first.

## Sounds from a reference

To match the sound of a reference:

1. Read `pmag reference <name>`: its loudness and its storyboard show where the sound
   changes with the picture. Pick the moments that sell a picture change.
2. Cut each one with `pmag sounds extract`, with a little padding on both sides.
3. Clean it: `--low-cut` and `--high-cut` around the band of the sound, `--gate` and
   `--trim` for the quiet around it, `--fade-in` and `--fade-out` so that it does not click,
   `--normalise` to a known peak. Cleaning can't remove a song under the sound.
4. Compare `before` and `sound` in the answer. If the sound is still full of song, cut
   another moment.
5. The cut stays reference only. Match it to a cleared sound from `closest`, or make one
   with `pmag sounds make`.

## Recipes

Each recipe is a fragment of what `pmag build` takes: a shot's `then`, a list of `effects`,
`sounds`, `clips` or `insets`, or the song's `mix`. Put it where it belongs in the whole edit.

- **Flash cut**, a white dip on a downbeat with a hit: `{"then": {"transition": "dip", "length": 0.2, "settings": {"colour": "white"}}, "sounds": [{"sound": "hit", "at": "8b", "volume": -6}]}`
- **Zoom-through** into a point and out of it in the next shot, with a swell that peaks on the cut: `{"then": {"transition": "zoom", "length": 0.6, "settings": {"x": 0.5, "y": 0.45, "depth": 4, "blur": 0.8}}, "sounds": [{"sound": "whoomp", "at": "16b", "align": "peak", "volume": -6}]}`
- **Whip**, a push with heavy blur between two shots with a whoosh peaking on the cut: `{"then": {"transition": "push", "length": 0.35, "settings": {"angle": 0, "blur": 0.8}}, "sounds": [{"sound": "whoosh", "at": "24b", "align": "peak", "volume": -8}]}`
- **Tile change** between places, tiles turning over in random order with a click each: `{"then": {"transition": "reveal", "length": 0.5, "settings": {"matte": {"matte": "tiles", "settings": {"columns": 6, "rows": 4, "order": "random", "seed": 3, "stagger": 0.85}}}}, "sounds": [{"sound": "click", "at": "32b"}, {"sound": "click", "at": "32.5b"}]}`
- **Checker** of small squares into the next shot: `{"then": {"transition": "reveal", "length": 0.4, "settings": {"matte": {"matte": "tiles", "settings": {"columns": 12, "rows": 8, "order": "rows", "stagger": 0.7}}}}}`
- **Tiles from a point**, the next shot spreading from where something happens: `{"then": {"transition": "reveal", "length": 0.5, "settings": {"matte": {"matte": "tiles", "settings": {"columns": 8, "rows": 5, "order": "from", "x": 0.7, "y": 0.4, "stagger": 0.8}}}}}`
- **Grid lines** that draw themselves over a still shot and stay: `{"effects": [{"effect": "grid", "from": 4.0, "to": 9.0, "settings": {"columns": 3, "rows": 3, "line": 0.004, "colour": "white", "opacity": 0.9, "draw": [{"at": 4.0, "value": 0}, {"at": 4.5, "value": 1, "ease": "cubic-out"}]}}], "sounds": [{"sound": "tick", "at": 4.0}]}`
- **Punch on a hit**, a quick zoom that blurs outwards: `{"effects": [{"effect": "zoom_blur", "from": 8.0, "to": 8.4, "settings": {"strength": [{"at": 8.0, "value": 1}, {"at": 8.4, "value": 0, "ease": "cubic-out"}], "depth": 1.6, "blur": 0.7}}], "sounds": [{"sound": "hit", "at": 8.0, "volume": -4}]}`
- **Flash on a beat**, a white frame or two over the shot: `{"effects": [{"effect": "flat", "from": 12.0, "to": 12.07, "settings": {"colour": "white"}}], "sounds": [{"sound": "pop", "at": 12.0}]}`
- **Words on the beats**, a name arriving word by word with a click each: `{"effects": [{"effect": "text", "from": 20.0, "to": 23.0, "settings": {"words": "Old town hotel", "font": "Helvetica", "size": 0.08, "colour": "#ff3000", "piece": "word", "gap": 0.03, "in_time": 0.1}}], "sounds": [{"sound": "click", "at": 20.0}, {"sound": "click", "at": 20.5}, {"sound": "click", "at": 21.0}]}`
- **Burst**, six short shots in one second, then a hold. Cut the shots on 16th notes and let the last one run: `{"clips": [{"clip": "c001", "in": 0.0, "until": 0.15}, {"clip": "c002", "in": 0.0, "until": 0.3}, {"clip": "c003", "in": 0.0, "until": 0.45}, {"clip": "c004", "in": 0.0, "until": 0.6}, {"clip": "c005", "in": 0.0, "until": 0.75}, {"clip": "c006", "in": 0.0, "until": 4.0}], "sounds": [{"sound": "tick", "at": 0.0}, {"sound": "tick", "at": 0.15}, {"sound": "tick", "at": 0.3}, {"sound": "tick", "at": 0.45}, {"sound": "tick", "at": 0.6}]}`
- **Drop-out before a hit**, the song falls away for half a second and then returns on the downbeat: `{"mix": {"song_volume": [{"at": 9.0, "value": 0}, {"at": 9.05, "value": -30}, {"at": 9.5, "value": -30}, {"at": 9.55, "value": 0}]}, "sounds": [{"sound": "hit", "at": 9.5, "volume": -4}]}`
- **Row build**, three insets side by side, each landing on the next beat with a tick, and grid lines drawn on: `{"insets": [{"clip": "c001", "in": 0.0, "from": 4.0, "to": 12.0, "box": {"x": 0.1667, "y": 0.5, "width": 0.3333, "height": 1, "scale": [{"at": 4.0, "value": 1.15}, {"at": 4.3, "value": 1, "ease": "cubic-out"}], "opacity": [{"at": 4.0, "value": 0}, {"at": 4.3, "value": 1, "ease": "cubic-out"}]}}, {"clip": "c002", "in": 0.0, "from": 4.5, "to": 12.0, "box": {"x": 0.5, "y": 0.5, "width": 0.3333, "height": 1, "scale": [{"at": 4.5, "value": 1.15}, {"at": 4.8, "value": 1, "ease": "cubic-out"}], "opacity": [{"at": 4.5, "value": 0}, {"at": 4.8, "value": 1, "ease": "cubic-out"}]}}, {"clip": "c003", "in": 0.0, "from": 5.0, "to": 12.0, "box": {"x": 0.8333, "y": 0.5, "width": 0.3333, "height": 1, "scale": [{"at": 5.0, "value": 1.15}, {"at": 5.3, "value": 1, "ease": "cubic-out"}], "opacity": [{"at": 5.0, "value": 0}, {"at": 5.3, "value": 1, "ease": "cubic-out"}]}}], "effects": [{"effect": "grid", "from": 4.0, "to": 12.0, "settings": {"columns": 3, "rows": 1, "line": 0.004, "colour": "white", "opacity": 0.9, "draw": [{"at": 4.0, "value": 0}, {"at": 5.0, "value": 1, "ease": "cubic-out"}]}}], "sounds": [{"sound": "tick", "at": 4.0}, {"sound": "tick", "at": 4.5}, {"sound": "tick", "at": 5.0}]}`
- **Same-framing swap**, such as day and night: two shots with the same framing swapped on the beats, each at the same moment of its own clip, with a hit on the last swap. Check the framing on stills first: `{"clips": [{"clip": "c010", "in": 0.0, "until": 0.5}, {"clip": "c011", "in": 0.5, "until": 1.0}, {"clip": "c010", "in": 1.0, "until": 1.5}, {"clip": "c011", "in": 1.5, "until": 2.0}, {"clip": "c010", "in": 2.0, "until": 6.0}], "sounds": [{"sound": "hit", "at": 2.0, "volume": -4}]}`
- **Glitch hit**, a glitch and a colour split for about 0.2 s on a hit: `{"effects": [{"effect": "glitch", "from": 8.0, "to": 8.2, "settings": {"rate": 20, "strips": 6, "amount": 0.3, "seed": 1}}, {"effect": "rgb_split", "from": 8.0, "to": 8.2, "settings": {"amount": [{"at": 8.0, "value": 0.04}, {"at": 8.2, "value": 0, "ease": "cubic-out"}], "angle": 0}}], "sounds": [{"sound": "glitch", "at": 8.0, "volume": -4}]}`
- **Landing**, a two-second fade out to black at the end, with the song keyed down: `{"effects": [{"effect": "fade", "from": 56.0, "to": 58.0, "settings": {"way": "out", "colour": "black"}}], "mix": {"song_volume": [{"at": 56.0, "value": 0}, {"at": 58.0, "value": -30, "ease": "cubic-in"}]}}`
- **Light sweep**, a soft bar of light crossing the shot with a sparkle (`blend: add` makes it light, not paint): `{"effects": [{"effect": "shape", "from": 6.0, "to": 6.6, "settings": {"shape": "box", "colour": "white", "width": 0.4, "height": 2, "rotation": 20, "softness": 0.15, "opacity": 0.6, "x": [{"at": 6.0, "value": -0.3}, {"at": 6.6, "value": 1.3, "ease": "cubic-out"}], "blend": "add"}}], "sounds": [{"sound": "sparkle", "at": 6.0, "volume": -8}]}`
- **Tile flash**, white landing tile by tile over the shot with a pop (a `flat` masked by a `tiles` matte, which opens over the effect's time): `{"effects": [{"effect": "flat", "from": 12.0, "to": 12.4, "settings": {"colour": "white", "mask": {"matte": "tiles", "settings": {"columns": 8, "rows": 5, "order": "random", "seed": 2, "stagger": 0.8}}}}], "sounds": [{"sound": "pop", "at": 12.0}]}`
- **Title wipe**, words wiped on from the left in 0.4 s, then held with the same settings and a whoosh: `{"effects": [{"effect": "text", "from": 20.0, "to": 20.4, "settings": {"words": "Old town hotel", "font": "Helvetica", "size": 0.08, "colour": "white", "mask": {"matte": "wipe", "settings": {"angle": 0}}}}, {"effect": "text", "from": 20.4, "to": 23.0, "settings": {"words": "Old town hotel", "font": "Helvetica", "size": 0.08, "colour": "white"}}], "sounds": [{"sound": "whoosh", "at": 20.2, "align": "peak", "volume": -10}]}`
- **Warm wash**, a colour that climbs from the bottom of the shot and only lights it (`screen` under a `wipe` mask that moves up): `{"effects": [{"effect": "flat", "from": 14.0, "to": 16.0, "settings": {"colour": "#ff8a3c", "opacity": 0.5, "blend": "screen", "mask": {"matte": "wipe", "settings": {"angle": 270}}}}], "sounds": [{"sound": "riser", "at": 16.0, "align": "peak", "volume": -10}]}`

## Not built yet

These wait for the engine. Do not promise them to the user until `pmag effects` and
`pmag transitions` list them.

- Cut-outs: text behind a subject, silhouettes, clones, object wipes, a cut-out on a colour
  and glints.
- A command that lists what each shot allows: a still camera, one clear subject, two shots
  with the same framing. Until then, read `pmag motion` and stills.
- A 3x3 grid build, which needs more than three insets at once.

Built now, as insets in `build-edit`: an iris composite (an inset with a `shape` matte), and
a block collage or clones of rectangles (`"window": true` insets, with `tiles` mattes).
Masks and blend modes on effects work with `shape`, `tiles` and `wipe` mattes too.
