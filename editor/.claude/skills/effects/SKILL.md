---
name: effects
description: What each energetic technique is for, what sound sells it, and a recipe that pmag build reads. Use when pitching a lively or creative reel and when building an edit with transitions, flashes, whips, zooms and sound effects.
---

# Effects that make a reel lively

You never wait for the user to name a technique. Choose from what the footage and the song
allow, say in the pitch why, and use each one the same way every time it comes back. These
are recipes to change, not styles. Every `at`, `from`, `to` and `length` is the reel's time. A transition's
`length` can be left out, and is then its default, which `pmag transitions` shows.

## How to choose

- Ask what each effect is *for*: a zoom-through carries the eye into a new place, a whip
  carries motion across a cut, a flash marks a beat, a tile change says "another place, same
  trip". An effect with no job is noise.
- Pace changes sell energy: a burst of very short shots, then a long hold. Follow every
  burst with a hold.
- Put sounds only where they belong (see **When a sound belongs**). Put `"align": "peak"` on
  a whoosh, a riser, a whoomp or any kit sound; the engine then lands its `peak` on `at`.
- Prefer cleared sounds (`cleared` in `pmag sounds list --json`). Render warns about a
  sound that is reference only (not cleared). To match the sound of a reference, cut it with
  `pmag sounds extract`, then use the cleared sound from its `closest` list, or make one
  with the `make` kind and length it gives.
- To copy a technique from a reference, read `pmag reference <name> --json`: it names the
  tiles, wipes, zooms and whips, the cut-outs and the sounds that line up with a change.
- Read `pmag fits --json` once per project to see what the clips allow: still shots with
  a clear subject for clones, same framing for match cuts and day/night swaps, places
  with many shots for bursts and grids, the song's gaps for drop-outs. Say in the pitch
  which fact a motif rests on.
- Read a still's `cut_out` (on a Mac) as facts to judge by. A `matte_share` close to 1
  suggests the subject can take clones, vanish/appear or text behind it. A `free` side with
  low `detail` (sky or a wall) may take a title. `of: things` with a large `cover` is one
  clear close object, which may suit a cut-out on a colour, a glint or a sticker.
  `busy_scenery: true` means no frame has a clear subject: propose no cut-out effect there.
  `pmag cutouts` with the same `clip`, `start`, `end` and `of` gives the matte (cached).
- A `crossings` entry is a foreground object that enters across one edge and leaves across
  the opposite one (two crossers that overlap in the frame may be missed); its `widest`
  moment may suit an object wipe into the next shot, with a whoosh whose `pan` goes from
  its `entry` side to its `exit` side (left to right is `[-0.5, 0.5]`).
- The biggest moments sit on the song's `changes` (`pmag song --json`), big ones on
  downbeats, small ones on 8th and 16th notes. `pmag hits --json` lists
  the song's hits in reel seconds with their names (`12.25b`) when they land on a step of a
  beat, and `busy` in `pmag fits --json` where they come fast.
- A change under singing lands on the start of the word it belongs to (`words` in
  `pmag song --json`, after `pmag songs lyrics`; a word's reel time is its line's `at` + the
  word's `start` - the line's `start`). An effect that builds up, such as a bloom, reaches its
  peak there, with the cut on the same time. Where the song has neither words nor beats at
  that moment, don't pick a round second in silence: say that the time is a guess and ask the
  owner which word or moment it should hit.
- Keep a budget: a heavy transition (zoom, push, tiles) at most once every four bars, and
  one accent colour for flashes and lines.
- Cost: `mix`, `reveal`, `zoom` and `push` need spare footage on both sides of the cut and
  take longer to render than a cut. Try them on a draft first.

## When a sound belongs

Decide this for the whole reel before you look for any sound.

1. Read the brief, the mood and what the shots keep of their own sound. A calm, tender or
   sad reel, a voice that tells the story, or a song that carries it, often needs no added
   effect. None is a good answer: say so in one line and why.
2. Go through the edit and list only the moments that ask for a sound: a move or change the
   viewer notices, text or a graphic that arrives, a thing seen to happen whose own sound is
   missing or weak. If the clip's own sound is good, keep that and add nothing.
3. Choose the few that matter most. Leave plain cuts silent, and don't put the same sound on
   every change. Two or three well-placed sounds usually beat ten.
4. For each, name the moment, the job and how strong it should be. A sound with no job, or
   one that only fills a gap, goes.
5. Tell the user which moments got a sound and which you left silent on purpose. You can't
   hear them, so ask how they sound.

## The kit

`pmag sounds kit` holds 320 effects by Wyzowl that need no credit. Prefer it to a made kind
for a single effect. Use a made kind for an exact length or a loop, and a recording for nature
and places.

- `pmag sounds kit --json` lists the groups. `needs` says what must happen in the picture. If
  nothing in the shot answers it, take nothing from that group. Many groups are for text and
  graphics on screen or for a thing that is seen, not for scenery.
- `pmag sounds kit --group <group> --json` lists the sounds of a group, and
  `pmag sounds kit <what happens> --json` searches all of them. Choosing the group by its
  `needs` is surer: the first row of a search is only the best match of words. Read `about`,
  `fits`, `avoid` and `mood`, and drop a sound when `avoid` describes this moment. If none
  fits, use none. When `matches` is more than the rows you got, add `--count`.
- Match the strength (soft, medium, hard) to the size of the change and the mood, and
  `move_seconds` to the length of the move.
- `pmag sounds get <id> --name <name>` fetches it. Only the first one asks the user: it
  downloads the whole kit (24 MB). Get only what the edit uses.
- Give every kit sound `"align": "peak"` and make `at` the moment that `place` names. The
  engine starts the sound earlier by its `peak`, so never subtract that yourself. `peak` is
  the moment meant to meet the picture, not always the loudest one, and is 0 for a sound
  that starts with the action.
- Their levels are already set by role, so start at `volume` 0, lower under a voice.

## Sound kinds

`pmag sounds kinds --json` lists every kind with what it is for, its own length, its longest
and whether it loops. A kind that loops is a bed: make it once and place it back to back. It
also lists the recordings (`recordings`).

| Group | For | Kinds |
|---|---|---|
| motion and hits | a change in the picture: a cut, a landing, a small detail | `whoosh`, `swish`, `riser`, `reverse_swell`, `hit`, `thump`, `boom`, `whoomp`, `tick`, `click`, `pop`, `shutter`, `sparkle`, `ting`, `glitch` |
| cinematic | trailer weight: builds, big arrivals, falls, tension | `impact`, `braam`, `sub_drop`, `downer`, `drone`, `tonal_riser`, `reverse_cymbal`, `ping`, `sting`, `heartbeat`, `whip`, `ringing` |
| vlog and retro | jokes, on-screen text and prices, rewinds, old film and tape looks | `beep`, `scratch`, `tape_stop`, `rewind`, `typing`, `cash_register`, `buzzer`, `static`, `projector`, `vinyl`, `clock`, `shimmer` |
| nature and people | the sound of the place, water, weather, birds and insects, a crowd's applause | `rain`, `thunder`, `waves`, `wind`, `crickets`, `drip`, `applause`, `birds`, `stream`, `waterfall`, `underwater` |

- Stack sounds for a big moment, as trailer editors do: a build that ends on the cut, a hit
  on it for the attack and a `sub_drop` under it for weight. Give each a job and turn the
  lower layers down; two sounds in the same band only blur each other.
- Use a `braam` or a `sting` at most once in a reel, and `buzzer`, `scratch` or
  `cash_register` only when the footage makes the joke.
- `pan` on a sound follows the picture: -1 is left, 0 (left out) the middle, 1 right, and
  `[from, to]` moves it over its whole length. A whip or a car that crosses the frame goes the
  way the picture moves; a small detail sits to its side of the frame at about 0.3 to 0.5.
  Never pan a deep hit or a bed. A phone in the hand plays nearly mono, so nothing may
  depend on it.
- `beep` and `buzzer` are steady full tones, far louder than the other kinds at the same
  `volume`: start near -14.
- For places, weather, water, fire, birds and insects, prefer a recording: `pmag sounds find
  campfire`, then `pmag sounds get recorded:fireplace --name fire`. There are recordings of
  birds, a stream, a fireplace, crickets, wind, a boat, a coffee shop, rain, rain with
  thunder, thunder and waves; search online for cicadas. The made `rain` sounds
  like static, so use it only when offline or when no download is wanted.
  A recording does not loop with no seam as a made bed does, and a part cut from a longer
  one starts and ends abruptly: give it `fade_in` and `fade_out`.
- Search shows only sounds that need no credit. Leave it so: `--licence any` brings sounds
  that need a credit in every post, so only use it when the user asks for it.
- Gulls, owls, frogs and other single animals: recordings only, from `pmag sounds find`.
- Made sounds are synthesised. For real voices, cheering, laughing, animals, engines or
  city streets use a recording: `pmag sounds find crowd cheering`, `pmag sounds find city
  street ambience`, `pmag sounds find dog bark`, `pmag sounds find motorbike engine`.

## Sounds from a reference

To match the sound of a reference:

1. Read `pmag reference <name> --json`. Its `sounds` lists the sounds that stand out from
   the music and line up with a picture change, each with its time `at`, a `role` (tick, click,
   hit or whoosh) and the shot it leads into. Pick the ones that sell a change you want; the
   loudness and the storyboard help when `sounds` is empty or missing.
2. Cut each one with `pmag sounds extract`: `--start` and `--end` a little either side of
   `at`, a `--name`, and `--role` set to its `role`, so the answer names the kind to make
   in step 5.
3. Clean it: `--low-cut` and `--high-cut` around the band of the sound, `--gate` and
   `--trim` for the quiet around it, `--fade-in` and `--fade-out` so that it does not click,
   `--normalise` to a known peak. Cleaning can't remove a song under the sound.
4. Compare `before` and `sound` in the answer. If the sound is still full of song, cut
   another moment.
5. The cut stays reference only. Match it to a cleared sound from `closest`, or make one
   with `pmag sounds make`.

## Saved techniques

A technique is a part of one of the user's own edits, kept by name for every folder: its
shots without their clips, with their transitions, moves, effects, insets, collages and
sounds, and a short example clip the user can watch on the Taste page.

- **Save** when the user likes a part and asks to keep it, or says yes when you offer. Use
  their name for it, or offer one that says what it looks like (`black_grid_cells_land`):
  `pmag technique save <name> --shots 3-5 --about "<what it is and when it works>"`. Shot
  numbers are those of `pmag build`. It renders the draft first if it is out of date. Read
  `left_out` and tell the user what wasn't kept: an effect, inset or collage that starts
  before the first shot or runs on after the last. Save more shots, or keep it without.
  A sound that starts before the first shot is left out without a line.
- **Choose**: `pmag technique list --json` lists them with their `about`. Before you use one for
  the first time in a session, `pmag technique show <name> --json` and look once at its
  `sheet`; the `fragment` says the rest.
- **Use**: `pmag technique place <name> --at <time or beat> --clips <c1>,<c2> --json` prints
  the fragment in this reel's times, stretched to this song's beat (`--no-stretch` keeps
  its seconds). `?1`, `?2`... are its clips: `holes` says which shots, insets and cells
  showed the same clip, so give those the same clip. Put its `clips` where the shot before
  ends at `--at` and set each shot's `in` (it is 0 in the fragment). Add its `effects`,
  `insets`, `collages` and `sounds` to yours, and `pmag build` the whole edit. The last
  shot's `then` leads into the shot after it.
- **Rename** with `pmag technique rename <name> <new-name>` and **remove** with
  `pmag technique remove <name>` only when the user asks. A pitch motif that names it keeps
  the old name.

## Maps

The `map` effect draws a map from place names. It needs its data once: `pmag maps fetch`
(about 80 MB from GitHub, so tell the user before the first time).

- Use only places the user typed or confirmed. Propose the list of stops first ("Vancouver,
  Banff, Jasper?") and wait for the yes.
- Never take a place from a clip's data, and don't guess one from a picture without asking.
- `pmag maps find <name> --json` gives the full name to use; `--in` narrows it. When a name
  could be several places, ask which; for a name that is two places, such as Georgia (the
  country and the US state), confirm the country or state. Read the saved full name back: it shows a wrong
  place, such as a village with a country's name.
- For a place the data lacks, such as a village or a sight, give it by hand as
  `{"name": "Hakone", "latitude": 35.2, "longitude": 139.0}`, with its position from what you
  know, and only for a name the user confirmed.
- The data shows countries, states and provinces, towns and lakes, with no streets. A route
  is a smooth arc between places and does not follow roads: say so.
- Borders are Natural Earth's, which show who controls the land in practice. Some countries
  dispute them.
- For streets, the user adds a map picture with `pmag pictures`, and you draw a `path` on
  top, with points read by eye.
- Labels are `text` effects at the numbers of `pmag maps positions <effect number> --json`.

## Recipes

Each recipe is a fragment of what `pmag build` takes: a shot's `then`, a list of `effects`,
`sounds`, `clips` or `insets`, or the song's `mix`. Put it where it belongs in the whole edit.
Where a recipe has **Look for** points, check them in the frames of the draft.

- **Flash cut**, a white dip on a downbeat with a hit: `{"then": {"transition": "dip", "length": 0.2, "settings": {"colour": "white"}}, "sounds": [{"sound": "hit", "at": "8b", "volume": -6}]}`
- **Zoom-through** into a point and out of it in the next shot, with a swell that peaks on the cut: `{"then": {"transition": "zoom", "length": 0.6, "settings": {"x": 0.5, "y": 0.45, "depth": 4, "blur": 0.8}}, "sounds": [{"sound": "whoomp", "at": "16b", "align": "peak", "volume": -6}]}`
- **White flash cut**, the picture jumps to white on the cut and the next shot comes out of it fast: `{"then": {"transition": "dip", "length": 0.2, "settings": {"colour": "white", "fade_out": 0, "ease": "cubic-out"}}, "sounds": [{"sound": "hit", "at": "8b", "volume": -6}]}`
  **Look for:** white that starts on the cut, not before it, and is gone within about three frames; no washed-out frames after that.
- **Flash hold**, the screen goes white and stays a beat before the next shot (`hold` is part of the length): `{"then": {"transition": "dip", "length": 0.5, "settings": {"colour": "white", "hold": 0.2}}, "sounds": [{"sound": "hit", "at": "8b", "volume": -6}]}`
- **Pull-out**, the mirror of a zoom-through: the shot shrinks away from a point and the next one lands from far, growing to fill the frame, at one speed through the cut (`ease` takes the key eases): `{"then": {"transition": "zoom", "length": 0.6, "settings": {"way": "out", "ease": "linear"}}, "sounds": [{"sound": "whoosh", "at": "16b", "align": "peak", "volume": -8}]}`
- **Whip**, a push with heavy blur between two shots with a whoosh peaking on the cut and moving with the picture (`angle` 0 moves it to the right, so `pan` runs left to right; with `angle` 180 swap the two): `{"then": {"transition": "push", "length": 0.35, "settings": {"angle": 0, "blur": 0.8}}, "sounds": [{"sound": "whoosh", "at": "24b", "align": "peak", "volume": -8, "pan": [-0.5, 0.5]}]}`
- **Tile change** between places, tiles turning over in random order with a click each: `{"then": {"transition": "reveal", "length": 0.5, "settings": {"matte": {"matte": "tiles", "settings": {"columns": 6, "rows": 4, "order": "random", "seed": 3, "stagger": 0.85}}}}, "sounds": [{"sound": "click", "at": "32b"}, {"sound": "click", "at": "32.5b"}]}`
- **Checker** of small squares into the next shot: `{"then": {"transition": "reveal", "length": 0.4, "settings": {"matte": {"matte": "tiles", "settings": {"columns": 12, "rows": 8, "order": "rows", "stagger": 0.7}}}}}`
- **Tiles in your own order**, tiles turning two at a time, a chosen tile first: `{"then": {"transition": "reveal", "length": 0.5, "settings": {"matte": {"matte": "tiles", "settings": {"columns": 3, "rows": 3, "order": "list", "sequence": [[2, 2]], "together": 2, "stagger": 0.9}}}}}`
- **Tiles from a point**, the next shot spreading from where something happens: `{"then": {"transition": "reveal", "length": 0.5, "settings": {"matte": {"matte": "tiles", "settings": {"columns": 8, "rows": 5, "order": "from", "x": 0.7, "y": 0.4, "stagger": 0.8}}}}}`
- **Scattered block reveal**, blocks of random sizes popping in at random places until the next shot covers the frame, with three ticks while it opens (keep them inside the transition): `{"then": {"transition": "reveal", "length": 0.6, "settings": {"matte": {"matte": "tiles", "settings": {"layout": "scatter", "count": 10, "seed": 2, "stagger": 0.85}}}}, "sounds": [{"sound": "tick", "at": "45b"}, {"sound": "tick", "at": "45.25b"}, {"sound": "tick", "at": "45.5b"}]}`
- **Grid lines** that draw themselves over a still shot and stay: `{"effects": [{"effect": "grid", "from": 4.0, "to": 9.0, "settings": {"columns": 3, "rows": 3, "line": 0.004, "colour": "white", "opacity": 0.9, "draw": [{"at": 4.0, "value": 0}, {"at": 4.5, "value": 1, "ease": "cubic-out"}]}}], "sounds": [{"sound": "tick", "at": 4.0}]}`
- **Dividers only**, lines between clips or panels side by side with no outer edge: `{"effects": [{"effect": "grid", "from": 4.0, "to": 12.0, "settings": {"columns": 3, "rows": 1, "line": 0.004, "colour": "white", "outer": false}}]}`
- **Punch on a hit**, a quick zoom that blurs outwards: `{"effects": [{"effect": "zoom_blur", "from": 8.0, "to": 8.4, "settings": {"strength": [{"at": 8.0, "value": 1}, {"at": 8.4, "value": 0, "ease": "cubic-out"}], "depth": 1.6, "blur": 0.7}}], "sounds": [{"sound": "hit", "at": 8.0, "volume": -4}]}`
- **Flash on a beat**, a white frame or two over the shot: `{"effects": [{"effect": "flat", "from": 12.0, "to": 12.07, "settings": {"colour": "white"}}], "sounds": [{"sound": "pop", "at": 12.0}]}`
- **Flash that turns red**, white, then snapping to red: `{"effects": [{"effect": "flat", "from": 12.0, "to": 12.2, "settings": {"colour": [{"at": 12.0, "value": "white"}, {"at": 12.1, "value": "#ff3000", "ease": "hold"}]}}], "sounds": [{"sound": "pop", "at": 12.0}]}`
- **Vignette closing in** like an iris on the last beat of a section, from a light edge to a tight black ring: `{"effects": [{"effect": "vignette", "from": 30.0, "to": 31.0, "settings": {"amount": 1, "size": [{"at": 30.0, "value": 0.6}, {"at": 31.0, "value": 0.1, "ease": "cubic-in"}], "softness": 0.3}}], "sounds": [{"sound": "whoosh", "at": 30.5}]}`
- **Halation**, the red-orange fringe of film round lamps, snow and other bright edges. `outside` keeps the bright parts themselves clean; without it, snow and clouds turn pink. Lower `threshold` for more fringe: `{"effects": [{"effect": "glow", "from": 8.0, "to": 12.0, "settings": {"threshold": 0.45, "size": 0.03, "colour": "#ff3a10", "tint": 1, "strength": 1, "outside": true}}]}`
- **Bloom**, bright parts spilling soft light round them: `{"effects": [{"effect": "glow", "from": 8.0, "to": 12.0, "settings": {"threshold": 0.65, "size": 0.06, "strength": 0.8}}]}`
- **Mist filter**, a lens diffusion filter: highlights lifted and soft over a wide area: `{"effects": [{"effect": "glow", "from": 8.0, "to": 12.0, "settings": {"threshold": 0.3, "size": 0.12, "strength": 0.5}}]}`
- **Anamorphic streak**, a blue level line through each small bright light, for night lamps and car lights: `{"effects": [{"effect": "glow", "from": 8.0, "to": 12.0, "settings": {"streaks": 1, "size": 0.4, "threshold": 0.85, "colour": "#4a90ff", "tint": 0.8, "strength": 0.8}}]}`
- **Star filter**, a four-point star on each small bright light (`streaks` 3 gives six points). It needs points of light: a large bright area only gets a soft band: `{"effects": [{"effect": "glow", "from": 8.0, "to": 12.0, "settings": {"streaks": 2, "angle": 45, "size": 0.08, "threshold": 0.85, "strength": 0.9}}]}`
- **Sun rays**, light streaming from the sun through trees, clouds or a window. Put `x` and `y` on the sun (they may be outside the frame); it shows where dark things break up a bright sky, and little on an even one: `{"effects": [{"effect": "rays", "from": 8.0, "to": 12.0, "settings": {"x": 0.55, "y": -0.1, "threshold": 0.7, "length": 0.8, "strength": 1, "colour": "#ffc070", "tint": 0.6}}]}`
- **Flare crossing the frame**, a lens flare whose light passes from left to right, its ghosts moving the other way, with a swish: `{"effects": [{"effect": "flare", "from": 8.0, "to": 10.0, "settings": {"x": [{"at": 8.0, "value": -0.3}, {"at": 10.0, "value": 1.3, "ease": "cubic-in-out"}], "y": 0.3}}], "sounds": [{"sound": "swish", "at": 9.0, "align": "peak", "volume": -10}]}`
- **Flare over a cut**, a light that swells as it crosses and hides the cut: put the cut in the middle of the effect's time: `{"effects": [{"effect": "flare", "from": 15.5, "to": 16.5, "settings": {"x": [{"at": 15.5, "value": 0}, {"at": 16.5, "value": 1}], "y": 0.4, "size": [{"at": 15.5, "value": 0.1}, {"at": 16.0, "value": 1, "ease": "cubic-in"}, {"at": 16.5, "value": 0.1, "ease": "cubic-out"}], "strength": [{"at": 15.5, "value": 0}, {"at": 16.0, "value": 1}, {"at": 16.5, "value": 0}]}}], "sounds": [{"sound": "whoosh", "at": 16.0, "align": "peak", "volume": -8}]}`
- **Words on the beats**, a name arriving word by word with a click each (`order` `backward`, `middle` or `edges` changes which word comes first): `{"effects": [{"effect": "text", "from": 20.0, "to": 23.0, "settings": {"words": "Old town hotel", "font": "Helvetica", "size": 0.08, "colour": "#ff3000", "piece": "word", "gap": 0.03, "in_time": 0.1}}], "sounds": [{"sound": "click", "at": 20.0}, {"sound": "click", "at": 20.5}, {"sound": "click", "at": 21.0}]}`
- **Fast-cut burst**, anywhere in the edit and not only on a main beat: cuts on the song's own hits, a very short push with blur and a tile flash inside it, then a hold. Find the stretch in `busy` of `pmag fits --json` (its `level_db` helps pick the strongest), or list the hits of the part the user asked about with `pmag hits --from S --to S --json`; both give reel seconds. Cut on the hits' `beat` names (`12.25b`); a hit with `beat` null is off the grid: use its `at` in reel seconds. Mix one or two very short transitions (a push of 0.12 s) with plain cuts, and let the last shot run. `until` counts from the start of the reel, so the shots before the burst must reach it (here `c001` runs up to `12b`): `{"clips": [{"clip": "c001", "in": 0.0, "until": "12b"}, {"clip": "c002", "in": 0.0, "until": "12.25b"}, {"clip": "c003", "in": 0.0, "until": "12.5b"}, {"clip": "c004", "in": 0.0, "until": "12.75b", "then": {"transition": "push", "length": 0.12, "settings": {"angle": 0, "blur": 0.8}}}, {"clip": "c005", "in": 0.5, "until": "13b"}, {"clip": "c006", "in": 0.0, "until": "13.25b"}, {"clip": "c007", "in": 0.0, "until": "17b"}], "effects": [{"effect": "flat", "from": "12.75b", "to": "13.5b", "settings": {"colour": "white", "mask": {"matte": "tiles", "settings": {"columns": 8, "rows": 5, "order": "random", "seed": 2, "stagger": 0.8}}}}], "sounds": [{"sound": "tick", "at": "12.25b"}, {"sound": "tick", "at": "12.5b"}, {"sound": "whoosh", "at": "12.75b", "align": "peak", "volume": -8}, {"sound": "tick", "at": "13b"}, {"sound": "tick", "at": "13.25b"}]}`
- **Cell swap**, one cell of a collage changing its clip on 16th notes while the other cells stay. A collage draws over insets, so split it in time instead: the same grid again as the next collage, back to back, with one cell's clip changed. Give every cell a `lands` equal to its collage's `from` so nothing lands again, and keep the cells in the same order and the same `gap`, `order` and `background` so each stays in its place. Each cell's `in` is its clip's time at `lands`, so a carried-on cell's `in` grows by the seconds since the first `from`, times its `speed`. Here the first cell takes c005 and then c006: `{"collages": [{"from": "8b", "to": "8.25b", "columns": 2, "rows": 2, "gap": 0, "order": "rows", "cells": [{"clip": "c001", "in": 1.0, "lands": "8b"}, {"clip": "c002", "in": 0.0, "lands": "8b"}, {"clip": "c003", "in": 2.5, "lands": "8b"}, {"clip": "c004", "in": 0.0, "lands": "8b"}]}, {"from": "8.25b", "to": "8.5b", "columns": 2, "rows": 2, "gap": 0, "order": "rows", "cells": [{"clip": "c005", "in": 0.0, "lands": "8.25b"}, {"clip": "c002", "in": 0.125, "lands": "8.25b"}, {"clip": "c003", "in": 2.625, "lands": "8.25b"}, {"clip": "c004", "in": 0.125, "lands": "8.25b"}]}, {"from": "8.5b", "to": "12b", "columns": 2, "rows": 2, "gap": 0, "order": "rows", "cells": [{"clip": "c006", "in": 0.0, "lands": "8.5b"}, {"clip": "c002", "in": 0.25, "lands": "8.5b"}, {"clip": "c003", "in": 2.75, "lands": "8.5b"}, {"clip": "c004", "in": 0.25, "lands": "8.5b"}]}], "sounds": [{"sound": "tick", "at": "8.25b"}, {"sound": "tick", "at": "8.5b"}]}`
- **Drop-out before a hit**, the song falls away for half a second and then returns on the downbeat: `{"mix": {"song_volume": [{"at": 9.0, "value": 0}, {"at": 9.05, "value": -30}, {"at": 9.5, "value": -30}, {"at": 9.55, "value": 0}]}, "sounds": [{"sound": "hit", "at": 9.5, "volume": -4}]}`
- **Row build**, three insets side by side, each landing on the next beat with a tick, and grid lines drawn on: `{"insets": [{"clip": "c001", "in": 0.0, "from": 4.0, "to": 12.0, "box": {"x": 0.1667, "y": 0.5, "width": 0.3333, "height": 1, "scale": [{"at": 4.0, "value": 1.15}, {"at": 4.3, "value": 1, "ease": "cubic-out"}], "opacity": [{"at": 4.0, "value": 0}, {"at": 4.3, "value": 1, "ease": "cubic-out"}]}}, {"clip": "c002", "in": 0.0, "from": 4.5, "to": 12.0, "box": {"x": 0.5, "y": 0.5, "width": 0.3333, "height": 1, "scale": [{"at": 4.5, "value": 1.15}, {"at": 4.8, "value": 1, "ease": "cubic-out"}], "opacity": [{"at": 4.5, "value": 0}, {"at": 4.8, "value": 1, "ease": "cubic-out"}]}}, {"clip": "c003", "in": 0.0, "from": 5.0, "to": 12.0, "box": {"x": 0.8333, "y": 0.5, "width": 0.3333, "height": 1, "scale": [{"at": 5.0, "value": 1.15}, {"at": 5.3, "value": 1, "ease": "cubic-out"}], "opacity": [{"at": 5.0, "value": 0}, {"at": 5.3, "value": 1, "ease": "cubic-out"}]}}], "effects": [{"effect": "grid", "from": 4.0, "to": 12.0, "settings": {"columns": 3, "rows": 1, "line": 0.004, "colour": "white", "opacity": 0.9, "draw": [{"at": 4.0, "value": 0}, {"at": 5.0, "value": 1, "ease": "cubic-out"}]}}], "sounds": [{"sound": "tick", "at": 4.0}, {"sound": "tick", "at": 4.5}, {"sound": "tick", "at": 5.0}]}`
- **Same-framing swap**, such as day and night: two shots with the same framing swapped on the beats, each at the same moment of its own clip, with a hit on the last swap. Check the framing on stills first: `{"clips": [{"clip": "c010", "in": 0.0, "until": 0.5}, {"clip": "c011", "in": 0.5, "until": 1.0}, {"clip": "c010", "in": 1.0, "until": 1.5}, {"clip": "c011", "in": 1.5, "until": 2.0}, {"clip": "c010", "in": 2.0, "until": 6.0}], "sounds": [{"sound": "hit", "at": 2.0, "volume": -4}]}`
- **Glitch hit**, a glitch and a colour split for about 0.2 s on a hit: `{"effects": [{"effect": "glitch", "from": 8.0, "to": 8.2, "settings": {"rate": 20, "strips": 6, "amount": 0.3, "seed": 1}}, {"effect": "rgb_split", "from": 8.0, "to": 8.2, "settings": {"amount": [{"at": 8.0, "value": 0.04}, {"at": 8.2, "value": 0, "ease": "cubic-out"}], "angle": 0}}], "sounds": [{"sound": "glitch", "at": 8.0, "volume": -4}]}`
- **Fisheye**, the shot bulging like a wide action camera, with a trace of colour at the edges; the corners stay covered, so the shot is zoomed in a little: `{"effects": [{"effect": "lens", "from": 4.0, "to": 6.0, "settings": {"bulge": 1, "fringe": 0.004}}]}`
- **Lens fringe**, red and blue parting very slightly towards the edges, like an old lens: `{"effects": [{"effect": "lens", "from": 4.0, "to": 8.0, "settings": {"fringe": 0.003}}]}`
- **Bulge on a hit**, the picture swelling on the hit and settling flat: `{"effects": [{"effect": "lens", "from": 8.0, "to": 8.6, "settings": {"bulge": [{"at": 8.0, "value": 0.6}, {"at": 8.6, "value": 0, "ease": "cubic-out"}]}}], "sounds": [{"sound": "thump", "at": 8.0, "volume": -4}]}`
- **Teal and orange split tone**, teal in the shadows and orange in the highlights with the brightness unchanged (`balance` above 0 gives more of the picture to the orange): `{"effects": [{"effect": "colour_map", "from": 4.0, "to": 12.0, "settings": {"shadows": "#00485c", "highlights": "#ff9a3c", "strength": 0.7}}]}`
- **Duotone**, the whole shot in two colours, from dark to bright: `{"effects": [{"effect": "colour_map", "from": 4.0, "to": 8.0, "settings": {"way": "replace", "shadows": "#1b1464", "highlights": "#ffd9a0", "strength": 1}}]}`
- **Pixel burst into a cut**, the picture breaking into big blocks up to the cut at 8.0 and coming back together after it: `{"effects": [{"effect": "pixelate", "from": 7.6, "to": 8.4, "settings": {"size": [{"at": 7.6, "value": 0.002}, {"at": 8.0, "value": 0.09, "ease": "cubic-in"}, {"at": 8.4, "value": 0.002, "ease": "cubic-out"}]}}], "sounds": [{"sound": "glitch", "at": 8.0, "volume": -6}]}`
- **Hide a part**, blocks over a face or a number plate (the mask stays where it is put, so use it only while the thing holds still in the frame; `from` just under `to` keeps the circle one size): `{"effects": [{"effect": "pixelate", "from": 4.0, "to": 6.0, "settings": {"size": 0.025, "mask": {"matte": "shape", "settings": {"shape": "circle", "x": 0.5, "y": 0.4, "from": 0.24, "to": 0.25}}}}]}`
- **Mirror**, one half reflected over the other, or `corners` for four ways: `{"effects": [{"effect": "mirror", "from": 8.0, "to": 9.0, "settings": {"side": "left"}}], "sounds": [{"sound": "swish", "at": 8.0, "volume": -8}]}`
- **Newsprint**, the shot printed as dots in ink on paper. Smaller dots keep more of the picture: `{"effects": [{"effect": "halftone", "from": 8.0, "to": 10.0, "settings": {"size": 0.009, "ink": "#1b1b3a", "paper": "#f4ecd8"}}]}`
- **Comic dots**, the shot in dots of its own colours. It suits large, plain shapes; a busy shot such as leaves turns to coloured noise when `size` is over about 0.009: `{"effects": [{"effect": "halftone", "from": 8.0, "to": 10.0, "settings": {"size": 0.007, "colour": true}}]}`
- **Motion blur**, a streak along one line that dies away as a shot lands (`angle` 0 is level, 90 upright): `{"effects": [{"effect": "blur", "from": 8.0, "to": 8.3, "settings": {"amount": [{"at": 8.0, "value": 0.05}, {"at": 8.3, "value": 0, "ease": "cubic-out"}], "angle": 90}}], "sounds": [{"sound": "whoosh", "at": 8.0, "volume": -8}]}`
- **Dim for a title**, the shot dims to half in 0.4 s and stays dim under the words (a fade with `amount`, then a `flat` at the same opacity): `{"effects": [{"effect": "fade", "from": 20.0, "to": 20.4, "settings": {"way": "out", "amount": 0.5, "ease": "cubic-out"}}, {"effect": "flat", "from": 20.4, "to": 23.0, "settings": {"opacity": 0.5}}]}`
- **Landing**, a two-second fade out to black at the end, with the song keyed down: `{"effects": [{"effect": "fade", "from": 56.0, "to": 58.0, "settings": {"way": "out", "colour": "black"}}], "mix": {"song_volume": [{"at": 56.0, "value": 0}, {"at": 58.0, "value": -30, "ease": "cubic-in"}]}}`
- **Ring draw-on**, a ring that draws itself round a subject from the bottom, anticlockwise: `{"effects": [{"effect": "shape", "from": 6.0, "to": 7.0, "settings": {"shape": "ellipse", "x": 0.5, "y": 0.45, "width": 0.4, "height": 0.4, "fill": false, "line": 0.01, "colour": "white", "sweep_from": 180, "clockwise": false, "sweep": [{"at": 6.0, "value": 0}, {"at": 6.6, "value": 1, "ease": "cubic-out"}]}}], "sounds": [{"sound": "whoosh", "at": 6.0, "volume": -10}]}`
- **Arrow** drawn on to a point, the head travelling with the line, with a tick as it arrives: `{"effects": [{"effect": "path", "from": 6.0, "to": 8.0, "settings": {"points": [[0.2, 0.7], [0.3, 0.52], [0.55, 0.45]], "smooth": true, "line": 0.007, "colour": "white", "end": "arrow", "draw_to": [{"at": 6.0, "value": 0}, {"at": 6.5, "value": 1, "ease": "cubic-out"}]}}], "sounds": [{"sound": "tick", "at": 6.5}]}`
- **Trace**, a line along the edge of a real building, person or thing, for an animated feel. It needs the object's cut-out: put the effect in with `around` `at` a point on it (`of` `people` for a person), render, run the `pmag cutouts` command the render prints (a Mac), judge its sheet with `pmag check-cutout` (see **Cut-outs**) and render again; `around` takes `guess`, `also` and `without` as the command does. The line follows one object of one shot, so keep `from` and `to` inside that shot (no `moves`, `steady` or following crop); the line doesn't move with a push or slide. The cut-out covers the whole shot, so `around.at` is read on the clip at the printed command's `--start` (for a reversed shot, the last frame shown), moving the effect inside the shot needs no new cut-out, and the same cut-out serves `around` and an `object` with the same point, `of`, `guess`, `also` and `without`. Where the object runs off the picture, the line stops at the border, so a building that fills the bottom is traced from one side over the roof to the other; `begin` picks the side it draws from. The outline has only the outer edge (`holes` also goes round gaps in the cut-out): for windows and other parts, cut out each part on its own (`around.at` on it), or place a `path` by eye. A building drawn on over 1 s in stepped motion, with a second, thinner line a little further out that waits through `draw_to` (the same `around`, so one cut-out serves both), then a person traced in stepped motion: `{"effects": [{"effect": "trace", "from": 6.0, "to": 9.0, "settings": {"around": {"at": [0.5, 0.45]}, "line": 0.006, "colour": "white", "wobble": 0.003, "wobble_every": 0.25, "motion_fps": 12, "draw_to": [{"at": 6.0, "value": 0}, {"at": 7.0, "value": 1, "ease": "cubic-out"}]}}, {"effect": "trace", "from": 6.0, "to": 9.0, "settings": {"around": {"at": [0.5, 0.45]}, "offset": 0.015, "line": 0.003, "colour": "#ffd400", "wobble": 0.003, "wobble_every": 0.25, "seed": 1, "motion_fps": 12, "draw_to": [{"at": 6.2, "value": 0}, {"at": 7.2, "value": 1, "ease": "cubic-out"}]}}, {"effect": "trace", "from": 12.0, "to": 14.0, "settings": {"around": {"at": [0.4, 0.55], "of": "people"}, "offset": 0.01, "line": 0.005, "colour": "#ff3000", "wobble": 0.004, "wobble_every": 0.17, "motion_fps": 8}}], "sounds": [{"sound": "swish", "at": 6.0, "volume": -10}]}`
- **Call-out that follows**, a dot on an object, a leader line and a name on a plate that all stay with it while it or the camera moves. Run `pmag object-keys <shot> --from <s> --to <s>` without `--at` first: it prints a `pmag cutouts` command. Read the object's point off the clip at that command's `--start` (`pmag frames`), run `object-keys` again with `--at x,y`, and run the `pmag cutouts` command it now prints (a Mac). Judge its sheet with `pmag check-cutout` (see **Cut-outs**); `object-keys` takes the same `--also` and `--without`. Then `object-keys` with `--json` gives the keys of the dot and the leader (a `path` whose points start at 0,0, with the keys as its `x` and `y`), and once more with `--offset 0.14,-0.13`, the leader's far end, those of the `text` with its `plate`. One effects list serves every format and the keys are one format's own, so set the project to that one format (`pmag set formats=...`) before you paste them and render. Give the effects the same `from` and `to` as the keys, and pick `--anchor` for the part of the object to point at. The keys leave the frame with the object (`outside` says when), so put the label on the side with room. These keys are made up, to show where the real ones go: `{"effects": [{"effect": "shape", "from": 6.0, "to": 8.0, "settings": {"shape": "ellipse", "width": 0.04, "height": 0.04, "colour": "white", "x": [{"at": 6.0, "value": 0.42}, {"at": 8.0, "value": 0.58}], "y": [{"at": 6.0, "value": 0.55}, {"at": 8.0, "value": 0.5}]}}, {"effect": "path", "from": 6.0, "to": 8.0, "settings": {"points": [[0, 0], [0.14, -0.13]], "line": 0.004, "colour": "white", "x": [{"at": 6.0, "value": 0.42}, {"at": 8.0, "value": 0.58}], "y": [{"at": 6.0, "value": 0.55}, {"at": 8.0, "value": 0.5}]}}, {"effect": "text", "from": 6.0, "to": 8.0, "settings": {"words": "Old tower", "font": "Helvetica", "size": 0.03, "colour": "white", "plate": "black", "plate_corner": 0.3, "x": [{"at": 6.0, "value": 0.56}, {"at": 8.0, "value": 0.72}], "y": [{"at": 6.0, "value": 0.42}, {"at": 8.0, "value": 0.37}]}}]}`
- **Still call-out**, the same over a shot that holds still, with plain `x` and `y` read off `pmag frames`: `{"effects": [{"effect": "shape", "from": 6.0, "to": 8.0, "settings": {"shape": "ellipse", "width": 0.04, "height": 0.04, "colour": "white", "x": 0.42, "y": 0.55}}, {"effect": "path", "from": 6.0, "to": 8.0, "settings": {"points": [[0.42, 0.55], [0.56, 0.42]], "line": 0.004, "colour": "white"}}, {"effect": "text", "from": 6.0, "to": 8.0, "settings": {"words": "Old tower", "font": "Helvetica", "size": 0.03, "colour": "white", "plate": "black", "plate_corner": 0.3, "x": 0.56, "y": 0.42}}]}`
- **Route**, a dashed line that travels to a dot. For a map of countries and towns use **Route map**; for streets, list this after an `overlay` of a map picture the user added with `pmag pictures` and take the points from that picture by eye: `{"effects": [{"effect": "path", "from": 10.0, "to": 14.0, "settings": {"points": [[0.18, 0.78], [0.35, 0.6], [0.62, 0.62], [0.58, 0.42], [0.8, 0.26]], "smooth": true, "line": 0.006, "dash": 0.018, "gap": 0.012, "end": "dot", "colour": "#ff3000", "draw_to": [{"at": 10.0, "value": 0}, {"at": 12.5, "value": 1, "ease": "cubic-in-out"}]}}], "sounds": [{"sound": "pop", "at": 12.5, "volume": -8}]}`
- **Route map**, a map with a dashed line that draws on from town to town, pins popping as it arrives. Labels are `text` effects at the numbers `pmag maps positions` gives (the `x` and `y` here are made up, to show where the real ones go): put the map in with `pmag build`, run `pmag maps positions <its number>`, then add one `text` per place: `{"effects": [{"effect": "map", "from": 10.0, "to": 14.0, "settings": {"show": ["Vancouver, British Columbia, Canada", "Banff, Alberta, Canada", "Jasper, Alberta, Canada"], "region_borders": true, "routes": [{"through": ["Vancouver, British Columbia, Canada", "Banff, Alberta, Canada", "Jasper, Alberta, Canada"], "bend": 0.25, "line": 0.006, "dash": 0.018, "gap": 0.012, "end": "dot", "draw_to": [{"at": 10.0, "value": 0}, {"at": 12.5, "value": 1, "ease": "cubic-in-out"}]}], "pins": [{"place": "Vancouver, British Columbia, Canada"}, {"place": "Banff, Alberta, Canada", "from": 11.7}, {"place": "Jasper, Alberta, Canada", "from": 12.5}]}}, {"effect": "text", "from": 11.7, "to": 14.0, "settings": {"words": "Banff", "font": "Helvetica", "size": 0.03, "colour": "black", "x": 0.8, "y": 0.53}}], "sounds": [{"sound": "pop", "at": 12.5, "volume": -8}]}`
- **Zoom to a town**, a country first, then one even zoom down to the town while its province fills in: `{"effects": [{"effect": "map", "from": 0.0, "to": 4.0, "settings": {"views": [{"at": 0.5, "show": ["Canada"]}, {"at": 3.0, "show": ["Banff, Alberta, Canada"], "ease": "cubic-in-out"}], "region_borders": true, "highlight": [{"region": "Alberta, Canada", "colour": "#f2b134", "opacity": [{"at": 2.0, "value": 0}, {"at": 3.0, "value": 0.7}]}], "pins": [{"place": "Banff, Alberta, Canada", "from": 3.0}]}}], "sounds": [{"sound": "whoosh", "at": 1.75, "align": "peak", "volume": -10}]}`
- **Map over footage**, the shot blurred and showing through the water: `{"effects": [{"effect": "blur", "from": 6.0, "to": 9.0, "settings": {"amount": 0.02}}, {"effect": "map", "from": 6.0, "to": 9.0, "settings": {"show": ["Canada"], "water": "none", "land": "white", "border": "#222222", "opacity": 0.85, "highlight": [{"region": "Alberta, Canada", "colour": "#ff3000"}]}}]}`
- **Hand-drawn circle** round something, drawn on and then boiling in stepped motion (eight points make it round, and these are for a 9:16 frame: move and size them to the subject): `{"effects": [{"effect": "path", "from": 16.0, "to": 19.0, "settings": {"points": [[0.5, 0.338], [0.641, 0.37], [0.7, 0.45], [0.641, 0.53], [0.5, 0.562], [0.359, 0.53], [0.3, 0.45], [0.359, 0.37]], "form": "closed", "smooth": true, "line": 0.006, "colour": "#ffd400", "wobble": 0.006, "wobble_length": 0.08, "wobble_every": 0.25, "motion_fps": 12, "draw_to": [{"at": 16.0, "value": 0}, {"at": 16.6, "value": 1, "ease": "cubic-out"}]}}], "sounds": [{"sound": "swish", "at": 16.0, "volume": -10}]}`
- **Underline** swipe under a word, quick and a little uneven: `{"effects": [{"effect": "path", "from": 20.0, "to": 22.0, "settings": {"points": [[0.25, 0.565], [0.5, 0.558], [0.76, 0.552]], "smooth": true, "line": 0.009, "colour": "#ff3000", "wobble": 0.003, "wobble_length": 0.1, "draw_to": [{"at": 20.0, "value": 0}, {"at": 20.25, "value": 1, "ease": "cubic-out"}]}}], "sounds": [{"sound": "swish", "at": 20.0, "volume": -10}]}`
- **Cross out**, two strokes one after the other over what is wrong: `{"effects": [{"effect": "path", "from": 24.0, "to": 26.0, "settings": {"points": [[0.3, 0.4], [0.7, 0.58]], "line": 0.012, "colour": "#ff3000", "wobble": 0.004, "draw_to": [{"at": 24.0, "value": 0}, {"at": 24.15, "value": 1, "ease": "cubic-out"}]}}, {"effect": "path", "from": 24.2, "to": 26.0, "settings": {"points": [[0.7, 0.4], [0.3, 0.58]], "line": 0.012, "colour": "#ff3000", "wobble": 0.004, "seed": 1, "draw_to": [{"at": 24.2, "value": 0}, {"at": 24.35, "value": 1, "ease": "cubic-out"}]}}], "sounds": [{"sound": "click", "at": 24.0}, {"sound": "click", "at": 24.2}]}`
- **Light sweep**, a soft bar of light crossing the shot with a sparkle (`blend: add` makes it light, not paint): `{"effects": [{"effect": "shape", "from": 6.0, "to": 6.6, "settings": {"shape": "box", "colour": "white", "width": 0.4, "height": 2, "rotation": 20, "softness": 0.15, "opacity": 0.6, "x": [{"at": 6.0, "value": -0.3}, {"at": 6.6, "value": 1.3, "ease": "cubic-out"}], "blend": "add"}}], "sounds": [{"sound": "sparkle", "at": 6.0, "volume": -8}]}`
- **Tile flash**, white landing tile by tile over the shot with a pop (a `flat` masked by a `tiles` matte, which opens over the effect's time): `{"effects": [{"effect": "flat", "from": 12.0, "to": 12.4, "settings": {"colour": "white", "mask": {"matte": "tiles", "settings": {"columns": 8, "rows": 5, "order": "random", "seed": 2, "stagger": 0.8}}}}], "sounds": [{"sound": "pop", "at": 12.0}]}`
- **Words that land white and turn red 0.05 s later** (`x`, `y` and `colour` take keys at reel times; a key with `ease: "hold"` jumps at its time): `{"effects": [{"effect": "text", "from": 21.0, "to": 23.0, "settings": {"words": "Old town hotel", "font": "Helvetica", "size": 0.08, "colour": [{"at": 21.6, "value": "white"}, {"at": 21.65, "value": "#ff0000", "ease": "hold"}], "piece": "word", "gap": 0.1, "in_time": 0.2}}]}`
- **Title wipe**, words wiped on from the left in 0.4 s, then held with the same settings and a whoosh: `{"effects": [{"effect": "text", "from": 20.0, "to": 20.4, "settings": {"words": "Old town hotel", "font": "Helvetica", "size": 0.08, "colour": "white", "mask": {"matte": "wipe", "settings": {"angle": 0}}}}, {"effect": "text", "from": 20.4, "to": 23.0, "settings": {"words": "Old town hotel", "font": "Helvetica", "size": 0.08, "colour": "white"}}], "sounds": [{"sound": "whoosh", "at": 20.2, "align": "peak", "volume": -10}]}`
- **Masked title**, each line rising from behind its own edge and leaving upwards, with a swish (`fade: false` keeps the edge clean): `{"effects": [{"effect": "text", "from": 20.0, "to": 23.0, "settings": {"words": "OLD TOWN\nAT DAWN", "font": "Helvetica", "size": 0.08, "colour": "white", "piece": "line", "gap": 0.1, "in_time": 0.4, "out_time": 0.3, "reveal_in": "up", "reveal_out": "up", "fade": false}}], "sounds": [{"sound": "swish", "at": 20.0, "volume": -10}]}`
- **Highlighter**, a marker stroke wiped on under the lower part of each line once the words are read: `{"effects": [{"effect": "text", "from": 20.0, "to": 23.0, "settings": {"words": "worth the\nclimb", "font": "Helvetica", "size": 0.06, "colour": "white", "shadow": 0.6, "plate": "#ff3000", "plate_for": "line", "plate_height": 0.4, "plate_x": 0.15, "plate_delay": 1.0, "plate_in": 0.5}}], "sounds": [{"sound": "swish", "at": 21.0, "volume": -10}]}`
- **Counter**, a distance that counts up and settles (for a day number use `"DAY {number}"` with `digits` 2; `number_as` `clock` shows seconds as m:ss): `{"effects": [{"effect": "text", "from": 20.0, "to": 23.0, "settings": {"words": "{number} km", "font": "Helvetica", "size": 0.09, "colour": "white", "number": [{"at": 20.0, "value": 0}, {"at": 22.0, "value": 12.4, "ease": "cubic-out"}], "decimals": 1}}], "sounds": [{"sound": "tick", "at": 22.0}]}`
- **Hollow echo**, hollow copies of a word stacked above and below a filled one, each pair a little after the one inside it: `{"effects": [{"effect": "text", "from": 20.5, "to": 23.0, "settings": {"words": "SUMMIT", "font": "Helvetica", "size": 0.09, "colour": "white", "fill": false, "outline": 0.02, "outline_colour": "white", "y": 0.3}}, {"effect": "text", "from": 20.25, "to": 23.0, "settings": {"words": "SUMMIT", "font": "Helvetica", "size": 0.09, "colour": "white", "fill": false, "outline": 0.02, "outline_colour": "white", "y": 0.4}}, {"effect": "text", "from": 20.0, "to": 23.0, "settings": {"words": "SUMMIT", "font": "Helvetica", "size": 0.09, "colour": "white", "y": 0.5}}, {"effect": "text", "from": 20.25, "to": 23.0, "settings": {"words": "SUMMIT", "font": "Helvetica", "size": 0.09, "colour": "white", "fill": false, "outline": 0.02, "outline_colour": "white", "y": 0.6}}, {"effect": "text", "from": 20.5, "to": 23.0, "settings": {"words": "SUMMIT", "font": "Helvetica", "size": 0.09, "colour": "white", "fill": false, "outline": 0.02, "outline_colour": "white", "y": 0.7}}], "sounds": [{"sound": "tick", "at": 20.0}, {"sound": "tick", "at": 20.25}, {"sound": "tick", "at": 20.5}]}`
- **Button**, a round-cornered plate that opens from its middle as its words pop, then a tap: a ring spreads on it with a click: `{"effects": [{"effect": "text", "from": 20.0, "to": 23.0, "settings": {"words": "Follow", "font": "Helvetica", "size": 0.045, "colour": "white", "y": 0.75, "plate": "#ff3000", "plate_x": 0.8, "plate_y": 0.3, "plate_corner": 1, "plate_in": 0.2, "plate_from": "middle", "in_time": 0.25, "from_scale": 0.5, "ease": [0.3, 1.6, 0.6, 1]}}, {"effect": "shape", "from": 21.0, "to": 21.4, "settings": {"shape": "ellipse", "x": 0.55, "y": 0.755, "fill": false, "line": 0.006, "colour": "white", "width": [{"at": 21.0, "value": 0.02}, {"at": 21.4, "value": 0.1, "ease": "cubic-out"}], "height": [{"at": 21.0, "value": 0.02}, {"at": 21.4, "value": 0.1, "ease": "cubic-out"}], "opacity": [{"at": 21.0, "value": 1}, {"at": 21.4, "value": 0}]}}], "sounds": [{"sound": "pop", "at": 20.0}, {"sound": "click", "at": 21.0}]}`
- **Lyric words one at a time**, a line shown one word at a time, each word alone in the middle and swapped for the next on its time (`times` are seconds after the effect starts and need one per word; `gap` and `order` are left out with them; each step must fit `in_time` + `out_time` and one frame; lyrics go on screen only with the owner's yes, and `times` can come from the lyric's words, see `pmag songs lyrics`, instead of beats being a guess): `{"effects": [{"effect": "text", "from": 20.0, "to": 23.0, "settings": {"words": "Slow down now", "font": "Helvetica", "size": 0.1, "colour": "white", "piece": "word", "one_at_a_time": true, "times": [0, 0.8, 1.6], "in_time": 0.1, "out_time": 0.1, "from_scale": 1.3}}]}`
- **Font flicker**, a held word that swaps through fonts every 0.1 s from the effect's start (these fonts are examples: pick from `pmag fonts`; `fonts` are the other installed fonts, `font_every` the seconds each stays): `{"effects": [{"effect": "text", "from": 8.0, "to": 9.5, "settings": {"words": "GLITCH", "font": "Helvetica", "fonts": ["Courier", "Didot"], "font_every": 0.1, "size": 0.12, "colour": "white"}}]}`
- **Gradient word**, a word that fades from one colour to another from top to bottom (`gradient_angle` 90 runs left to right; the gradient runs across each piece, so use `piece` `all` for one across the whole text; keep an outline thin, it covers the fill's inner half): `{"effects": [{"effect": "text", "from": 5.0, "to": 7.0, "settings": {"words": "SUNSET", "font": "Helvetica", "size": 0.14, "colour": "#ffd400", "colour_to": "#ff0060"}}]}`
- **Knockout stack**, one word with another cut out of it, the cut-out word then written on top (a `text` matte is a fixed shape, so its pace settings stay out; `margin` grows the hole): `{"effects": [{"effect": "text", "from": 10.0, "to": 13.0, "settings": {"words": "LOVE", "font": "Helvetica", "size": 0.25, "colour": "#ff3000", "mask": {"matte": "text", "settings": {"words": "ME", "font": "Helvetica", "size": 0.1, "margin": 0.06}, "invert": true}}}, {"effect": "text", "from": 10.0, "to": 13.0, "settings": {"words": "ME", "font": "Helvetica", "size": 0.1, "colour": "white"}}]}`
- **Warm wash**, a colour that climbs from the bottom of the shot with a soft edge and only lights it (`screen` under a soft `wipe` mask that moves up): `{"effects": [{"effect": "flat", "from": 14.0, "to": 16.0, "settings": {"colour": "#ff8a3c", "opacity": 0.5, "blend": "screen", "mask": {"matte": "wipe", "settings": {"angle": 270}, "soft": 0.3}}}], "sounds": [{"sound": "riser", "at": 16.0, "align": "peak", "volume": -10}]}`
- **Slide over**, the next shot sliding down over a shot that holds still, with a swish that peaks as it lands (`way: out` slides the shot before away instead; any `angle`): `{"then": {"transition": "slide", "length": 0.5, "align": "before", "settings": {"angle": 90, "ease": "cubic-out", "blur": 0.3}}, "sounds": [{"sound": "swish", "at": "40b", "align": "peak", "volume": -8}]}`
- **Strip widens**, the next shot opening from a thin upright strip at a third of the frame until it fills it (a `band` from a line through x, y; `angle` 90 opens up and down): `{"then": {"transition": "reveal", "length": 0.6, "settings": {"matte": {"matte": "band", "settings": {"angle": 0, "x": 0.35}}}}}`
- **Bar opening**, the first shot showing through a thin bar across the middle of black that opens to the whole frame (a black `flat` that shows where the band is not yet open): `{"effects": [{"effect": "flat", "from": 0.0, "to": 0.4, "settings": {"colour": "black", "mask": {"matte": "band", "settings": {"angle": 90}, "invert": true}}}]}`
- **Snap to colour**, the shot in black and white that turns to full colour at once on a downbeat, with a hit. The colour comes back where the effect ends; to fade it in instead, key `saturation` from -1 to 0. Give `x`, `y`, `width` and `height` to change only a box, such as one cell of a grid: `{"effects": [{"effect": "tone", "from": 4.0, "to": 4.8, "settings": {"saturation": -1}}], "sounds": [{"sound": "hit", "at": 4.8, "volume": -6}]}`
- **Bloom to white**, the shot over-exposing until its bright parts blow out, then a cut on the beat, with a swell that peaks on the cut (softer than a white `flat`): `{"effects": [{"effect": "tone", "from": 9.0, "to": 9.4, "settings": {"exposure": [{"at": 9.0, "value": 0}, {"at": 9.4, "value": 3, "ease": "cubic-in"}]}}], "sounds": [{"sound": "riser", "at": 9.4, "align": "peak", "volume": -10}]}`
- **Tint**, a gentle colour over the whole shot that keeps its light and shade (`soft-light`), easing in over a second: `{"effects": [{"effect": "flat", "from": 20.0, "to": 26.0, "settings": {"colour": "#3060ff", "blend": "soft-light", "opacity": [{"at": 20.0, "value": 0}, {"at": 21.0, "value": 0.6, "ease": "cubic-out"}]}}]}`
- **Invert on a hit**, the shot turned to its negative for a split second (`difference` with white): `{"effects": [{"effect": "flat", "from": 30.0, "to": 30.07, "settings": {"colour": "white", "blend": "difference"}}], "sounds": [{"sound": "hit", "at": 30.0, "volume": -4}]}`
- **Grid build**, a 3×7 grid of short shots landing two at a time in random places on 16th notes, under a title, with a tick per landing. Any `order` works (rows, columns, spiral, from a point, random, a `list`), `reverse` turns it around, and a cell's own `lands` puts it anywhere in time. Take each cell's box from `cells` in the build answer for a white `flat` flash as it lands, and a `tone` over the whole frame turns it from black and white to colour on a beat: `{"collages": [{"from": 0.5, "to": 5.3, "columns": 3, "rows": 7, "gap": 0.006, "order": "random", "seed": 4, "together": 2, "spacing": 0.13, "cells": [{"clip": "c001", "in": 1.0}, {"clip": "c002", "in": 0.0}, {"clip": "c003", "in": 2.5}]}], "effects": [{"effect": "tone", "from": 0.5, "to": 4.8, "settings": {"saturation": -1}}], "sounds": [{"sound": "tick", "at": 0.5}, {"sound": "tick", "at": 0.63}]}`
- **Iris open**, the next place opening in a circle from a point in this shot, with a swell that peaks as the circle fills the frame, then a cut to that clip where the inset leaves it (here 3.4 s). The inset is the next shot's clip over the whole frame, with a `shape` matte that grows from the point: `{"insets": [{"clip": "c021", "in": 2.0, "from": 14.6, "to": 16.0, "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1}, "matte": {"matte": "shape", "settings": {"shape": "circle", "x": 0.52, "y": 0.45}}}], "sounds": [{"sound": "whoomp", "at": 16.0, "align": "peak", "volume": -8}]}`
- **Iris to a picture**, a circle that grows quickly to 40% of its full size and holds there, so a picture shows in a round window over the whole shot (a `shape` matte with `to: 0.4` and `ease: cubic-out`; `way: close` shuts it again): `{"insets": [{"clip": "c021", "in": 2.0, "from": 14.6, "to": 18.0, "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1}, "matte": {"matte": "shape", "settings": {"shape": "circle", "to": 0.4, "ease": "cubic-out"}}}]}`
- **Block reveal**, rectangles of the next shot popping in at their own places on 8th notes (take the times from `pmag song`), each with a hit, then a cut to that clip at 2.0 s. Each is a `window` inset of the next clip, so it shows that clip's own picture in its place; give each `in` the next clip's time at its `from`: `{"insets": [{"clip": "c022", "in": 1.0, "from": 45.0, "to": 46.0, "window": true, "box": {"x": 0.25, "y": 0.3, "width": 0.5, "height": 0.4}}, {"clip": "c022", "in": 1.25, "from": 45.25, "to": 46.0, "window": true, "box": {"x": 0.7, "y": 0.65, "width": 0.6, "height": 0.5}}, {"clip": "c022", "in": 1.5, "from": 45.5, "to": 46.0, "window": true, "box": {"x": 0.3, "y": 0.8, "width": 0.4, "height": 0.4}}], "sounds": [{"sound": "hit", "at": 45.0, "volume": -8}, {"sound": "hit", "at": 45.25, "volume": -8}, {"sound": "hit", "at": 45.5, "volume": -8}]}`
- **Window tiles**, one part of the next shot turning over tile by tile inside this one, with a tick: a `window` inset with a `tiles` matte: `{"insets": [{"clip": "c022", "in": 0.0, "from": 30.0, "to": 31.0, "window": true, "box": {"x": 0.5, "y": 0.5, "width": 0.6, "height": 0.6}, "matte": {"matte": "tiles", "settings": {"columns": 4, "rows": 4, "order": "random", "seed": 5, "stagger": 0.8}}}], "sounds": [{"sound": "tick", "at": 30.0}, {"sound": "tick", "at": 30.25}, {"sound": "tick", "at": 30.5}]}`
- **Snap-in**, the next shot frozen over this one while objects of it snap in one by one on the beat, then a cut to that clip at the same clip time. It is a `window` inset of the next clip with a `subject` matte; each piece has a point `at` on an object, the reel time it `lands`, `of`: `things` (default) or `people`, and `guess` as in `pmag cutouts`. Build, then render: run the `pmag cutouts` commands the render prints, on a Mac, judge each one's sheet with `pmag check-cutout` (see **Cut-outs**), and render again. Then look at `pmag frames --draft` where each piece lands: a good cut-out can still land on a face of the shot before, or slice across a person; move the landing or choose another piece. A piece takes `also` and `without` lists of points, as the command does. `freeze: true` holds one frame of the clip. On 120 or 240 fps slow-motion clips a cut-out can be a few ms off in finals; `dilate` hides it. Three pieces landing on beats at 20.0, 20.5 and 21.0, with the next clip at 22.0 (`in` 3.0): `{"insets": [{"clip": "c022", "in": 3.0, "freeze": true, "from": 20.0, "to": 22.0, "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1}, "window": true, "matte": {"matte": "subject", "settings": {"pieces": [{"at": [0.22, 0.55], "lands": 20.0}, {"at": [0.61, 0.48], "lands": 20.5}, {"at": [0.83, 0.6], "lands": 21.0}]}}}], "sounds": [{"sound": "pop", "at": 20.0}, {"sound": "pop", "at": 20.5}, {"sound": "pop", "at": 21.0}]}`
  **Look for:** each piece whole, with no slice missing and no strip of its background; no piece over a face; no jump at the cut to the clip.
- **Flash, then snap**, an object of the next shot appears as a white shape for a moment and then as itself, before the cut to that clip. One frozen inset with `"flash": {}`: each piece of its `subject` matte is flat from the time it `lands` (0.04 s, white; `colour` and `seconds` change them), and here the inset ends 0.25 s after it starts: `{"insets": [{"clip": "c022", "in": 3.0, "from": 20.0, "to": 20.25, "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1}, "window": true, "freeze": true, "flash": {}, "matte": {"matte": "subject", "settings": {"pieces": [{"at": [0.22, 0.55], "lands": 20.0}]}}}], "sounds": [{"sound": "pop", "at": 20.0}]}`
  **Look for:** one or two white frames per piece, then the same outline filled with its picture; a white shape you can't recognise means a poor cut-out.
- **Silhouette flicker**, the white shape blinks before the person is there: `opacity` keys with `hold` on the filled inset, then the picture: `{"insets": [{"clip": "c022", "in": 3.0, "from": 20.0, "to": 20.4, "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1, "opacity": [{"at": 20.0, "value": 1}, {"at": 20.07, "value": 0, "ease": "hold"}, {"at": 20.13, "value": 1, "ease": "hold"}, {"at": 20.2, "value": 0.35, "ease": "hold"}, {"at": 20.27, "value": 0, "ease": "hold"}, {"at": 20.33, "value": 1, "ease": "hold"}]}, "window": true, "freeze": true, "fill": "white", "matte": {"matte": "subject", "settings": {"pieces": [{"at": [0.22, 0.55], "lands": 20.0}]}}}, {"clip": "c022", "in": 3.0, "from": 20.4, "to": 21.0, "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1}, "window": true, "freeze": true, "matte": {"matte": "subject", "settings": {"pieces": [{"at": [0.22, 0.55], "lands": 20.4}]}}}], "sounds": [{"sound": "click", "at": 20.0}, {"sound": "click", "at": 20.13}, {"sound": "click", "at": 20.33}]}`
  **Look for:** a shape you can name from its outline alone, and the picture landing exactly where the white shape was.
- **Snap-in in groups**, pieces with the same `lands` land together, so ten lanterns can come as three, two and five, and then the whole shot (up to 24 pieces). Here two, then one: `{"insets": [{"clip": "c022", "in": 3.0, "from": 20.0, "to": 21.0, "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1}, "window": true, "freeze": true, "matte": {"matte": "subject", "settings": {"pieces": [{"at": [0.22, 0.3], "lands": 20.0}, {"at": [0.4, 0.25], "lands": 20.0}, {"at": [0.8, 0.35], "lands": 20.5}]}}}], "sounds": [{"sound": "pop", "at": 20.0}, {"sound": "pop", "at": 20.5}]}`
  **Look for:** the right number of pieces after each landing, none cut in half and none that already came in with an earlier group.
- **Object on a colour, with blocks**, only the object stays, on a flat colour, while blocks of the real scene come and go. Without blocks, use **Cut-out on a colour**: an effect would cover the blocks, which are insets. The shot under it is the same clip with `freeze` and the same `in` (c022 at 3.0 here). Over it is a filled inset whose `subject` matte is inverted, then the blocks as frozen windows of the same clip. At most three insets show at once, so at most two blocks can overlap: `{"insets": [{"clip": "c022", "in": 3.0, "from": 20.0, "to": 21.0, "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1}, "window": true, "freeze": true, "fill": "#e5000f", "matte": {"matte": "subject", "settings": {"pieces": [{"at": [0.22, 0.55], "lands": 20.0}]}, "invert": true}}, {"clip": "c022", "in": 3.0, "freeze": true, "from": 20.25, "to": 20.5, "window": true, "box": {"x": 0.3, "y": 0.3, "width": 0.4, "height": 0.2}}, {"clip": "c022", "in": 3.0, "freeze": true, "from": 20.5, "to": 20.75, "window": true, "box": {"x": 0.7, "y": 0.7, "width": 0.5, "height": 0.25}}], "sounds": [{"sound": "hit", "at": 20.0}, {"sound": "tick", "at": 20.25}, {"sound": "tick", "at": 20.5}]}`
  **Look for:** the colour flat right up to the object and over any bars, with no rim of the scene round it; blocks that line up with the scene and don't hide the object.
- **Grid cells that follow**, under grid lines, only the cells that a moving person of the next shot touches show that shot, and they change as the person moves; then a cut to that clip at the clip time the inset reached (here `in` 5.0 at 22.0). `cells` rounds the matte to the grid, so the cut-out's edge need not be perfect. A lower `share` lights a cell at a lighter touch. A lit cell holds for 0.3 s after the person last touched it, so the edges stay calm; `hold` changes that (0 to 2 s, 0 turns it off). Use the same columns and rows for the lines, and cells that are about square: `{"insets": [{"clip": "c022", "in": 3.0, "from": 20.0, "to": 22.0, "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1}, "window": true, "matte": {"matte": "subject", "settings": {"pieces": [{"at": [0.5, 0.5], "lands": 20.0, "of": "people"}]}, "cells": {"columns": 9, "rows": 16, "share": 0.12}}}], "effects": [{"effect": "grid", "from": 20.0, "to": 23.0, "settings": {"columns": 9, "rows": 16, "line": 0.001, "colour": "black", "opacity": 0.6}}]}`
  **Look for:** no part of the person outside the lit cells, no cell that blinks on and off, no lit cell far from the person, and lines that run along the cells' edges.
- **Strip tiles in bursts**, small tiles that open in thin strips, a quarter of them at a time: `strips` splits each tile into level strips that each open at its own time, `together` is how many tiles make a burst, and at `stagger` 0.6 each strip takes about 0.07 s of the 0.6 s (a higher `stagger` makes them too fast to see; `strip_share` is how much of a tile's opening one strip takes): `{"then": {"transition": "reveal", "length": 0.6, "settings": {"matte": {"matte": "tiles", "settings": {"columns": 9, "rows": 16, "strips": 4, "together": 36, "stagger": 0.6, "seed": 3}}}}, "sounds": [{"sound": "glitch", "at": 20.0, "volume": -8}]}`
  **Look for:** bursts you can tell apart in frames next to each other, and no thin line of the old shot left on the last frame.
- **Through an opening**, the next place shows inside an eye, a window or a clock face, and the view flies in through it. The shot's `frame` move centres the opening (`x`, `y`) and zooms in; the next clip is an inset in a soft circle over the opening, and its `scale` grows by the same factor with the same ease (here 0.17 × 8 / 1.3). End on a scale of 1 or a little more, then cut to that clip at the time the inset reached: `{"clips": [{"clip": "c010", "in": 0.0, "until": 2.0, "moves": [{"move": "frame", "settings": {"x": 0.5, "y": 0.6, "zoom": [{"at": 1.4, "value": 1.3}, {"at": 2.0, "value": 8, "ease": "cubic-in"}]}}]}, {"clip": "c022", "in": 1.0, "until": 4.0}], "insets": [{"clip": "c022", "in": 0.4, "from": 1.4, "to": 2.0, "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1, "scale": [{"at": 1.4, "value": 0.17}, {"at": 2.0, "value": 1.046, "ease": "cubic-in"}]}, "matte": {"matte": "shape", "settings": {"shape": "circle", "from": 0.49, "to": 1, "ease": "cubic-in"}, "soft": 0.03}}], "sounds": [{"sound": "whoomp", "at": 2.0, "align": "peak", "volume": -6}]}`
  **Look for:** the next shot staying inside the opening as it grows, no hard ring round it, and the same picture on both sides of the cut.
- **Title behind a person**, big words that stand between the people and the scene. Every effect takes an `object`: a point `at` on it, `of`, `guess`, `also`, `without` and `soft` (the width of the edge). The effect shows only on the object, or with `invert` everywhere but on it. Pick a shot with room above the subject, make the words wide and heavy, and let the subject cover part of a letter or two, never so much that a word can't be read. The effect stays inside one shot, outside its transitions. Build, then render: it prints the `pmag cutouts` command; judge the sheet (see **Cut-outs**), render again, and look at `pmag frames --draft` for a halo round hair or a flicker: `{"effects": [{"effect": "text", "from": 4.0, "to": 6.5, "settings": {"words": "KYOTO", "font": "Helvetica", "size": 0.3, "colour": "white", "y": 0.4, "object": {"at": [0.5, 0.6], "of": "people", "invert": true}}}]}`
  **Look for:** no letter over any part of the subject, zoomed in, on every frame; no letter colour bleeding onto its edge, no rim of the old background; the word still readable.
- **Cut-out on a colour**, the subject alone on a flat colour for a few beats: `{"effects": [{"effect": "flat", "from": 8.0, "to": 9.0, "settings": {"colour": "#ffd400", "object": {"at": [0.5, 0.6], "of": "people", "invert": true}}}]}`
  **Look for:** no rim of the scene round the subject, and no hole of colour inside it.
- **Silhouette flash**, the subject as a white shape for an instant before it is seen: `{"effects": [{"effect": "flat", "from": 8.0, "to": 8.13, "settings": {"colour": "white", "object": {"at": [0.5, 0.6], "of": "people"}}}]}`
  **Look for:** a shape you can name from its outline, with no frame of the plain shot before it.
- **Glint on an object**, a soft bar of light that crosses only the object (`blend: add` makes it light): `{"effects": [{"effect": "shape", "from": 6.0, "to": 6.6, "settings": {"shape": "box", "colour": "white", "width": 0.4, "height": 2, "rotation": 20, "softness": 0.15, "opacity": 0.6, "x": [{"at": 6.0, "value": -0.3}, {"at": 6.6, "value": 1.3, "ease": "cubic-out"}], "blend": "add", "object": {"at": [0.5, 0.6]}}}]}`
  **Look for:** light that stops at the object's edge and doesn't spill onto what is behind it.
- **Falling sticker**, a picture from `pmag pictures` that drops in from the top and overshoots a little (the curve on `y`), then swings to rest, with a pop as it lands. Any picture works; stickers cut from footage are not built: `{"effects": [{"effect": "overlay", "from": 17.5, "to": 19.0, "settings": {"picture": "logo", "width": 0.2, "x": 0.7, "y": [{"at": 17.5, "value": 0}, {"at": 18.0, "value": 0.35, "ease": [0.3, 1.4, 0.6, 1]}], "rotation": [{"at": 18.0, "value": 0}, {"at": 18.3, "value": 12, "ease": "cubic-out"}, {"at": 18.6, "value": -8, "ease": "cubic-in-out"}, {"at": 19.0, "value": 0, "ease": "cubic-in-out"}]}}], "sounds": [{"sound": "pop", "at": 18.0, "volume": -6}]}`
- **Rainy night**, the shot darkened and drained of colour with rain falling over it, a quiet rain bed under the song and a thunder that peaks on a big moment. Use real recordings: `pmag sounds get recorded:rain --name rain` (12 s) and `pmag sounds get recorded:thunderstorm --name thunder`. To make the rain run longer, start each placement 1 s before the last one ends and fade both over that second. `density`, `opacity`, `angle` and `speed` shape the rain; the thunder's crack is 4.3 s into the recording, so its `at` is that long before the big moment, here 18.0: `{"effects": [{"effect": "tone", "from": 0.0, "to": 30.0, "settings": {"exposure": -0.8, "saturation": -0.4, "contrast": 0.2}}, {"effect": "rain", "from": 0.0, "to": 30.0, "settings": {"density": 0.6, "opacity": 0.45, "colour": "#cfe0ff", "angle": 10}}], "sounds": [{"sound": "rain", "at": 0.0, "volume": -14, "fade_in": 2, "fade_out": 1}, {"sound": "rain", "at": 10.9, "volume": -14, "fade_in": 1, "fade_out": 1}, {"sound": "rain", "at": 21.8, "length": 8.2, "volume": -14, "fade_in": 1, "fade_out": 3}, {"sound": "thunder", "at": 13.7, "length": 16, "volume": -6, "fade_in": 1, "fade_out": 4}]}`
- **Old film**, the shot in black and white with a smooth brightness flicker, dust, scratches and grain over all of it (`strength`, `dust` and `scratches` each run from 0 to 1 and can be keyed to build up): `{"effects": [{"effect": "tone", "from": 0.0, "to": 30.0, "settings": {"saturation": -1, "contrast": 0.2}}, {"effect": "flicker", "from": 0.0, "to": 30.0, "settings": {"strength": 0.6, "dust": 0.5, "scratches": 0.5, "seed": 1}}, {"effect": "grain", "from": 0.0, "to": 30.0, "settings": {"amount": 0.5, "size": 0.004}}]}`
- **Trailer hit**, a pitched build that ends on the cut, then a deep hit with a bass fall under it and a white frame: `{"effects": [{"effect": "flat", "from": 8.0, "to": 8.07, "settings": {"colour": "white"}}], "sounds": [{"sound": "tonal_riser", "at": 8.0, "align": "peak", "volume": -10}, {"sound": "impact", "at": 8.0, "volume": -4}, {"sound": "sub_drop", "at": 8.0, "volume": -8}]}`
- **Beach bed**, surf and wind under the song for as long as the sea is on screen, each made once and looping with no seam (`length` cuts it to the shot): `{"sounds": [{"sound": "waves", "at": 0.0, "length": 12, "volume": -18, "fade_in": 1.5, "fade_out": 2}, {"sound": "wind", "at": 0.0, "length": 12, "volume": -24, "fade_in": 1.5, "fade_out": 2}]}`
- **Letterbox closing in**, cinema bars that slide in over a second, here from a 16:9 frame (start at the frame's own ratio so nothing is covered: 0.5625 for 9:16, 1 for square): `{"effects": [{"effect": "gate", "from": 4.0, "to": 8.0, "settings": {"ratio": [{"at": 4.0, "value": 1.7778}, {"at": 5.0, "value": 2.39, "ease": "cubic-in-out"}]}}]}`
- **Super 8 gate**, a film gate with rounded, slightly soft corners (on an upright frame it leaves a wide window with deep bars; `scale` shrinks it further): `{"effects": [{"effect": "gate", "from": 4.0, "to": 8.0, "settings": {"ratio": 1.33, "round": 0.12, "softness": 0.004}}]}`
- **VHS**, smeared colour, wobbling lines, scan lines and streaks of noise (the words REC and the date are `text` effects): `{"effects": [{"effect": "tape", "from": 4.0, "to": 8.0, "settings": {"bleed": 0.8, "wobble": 0.35, "lines": 0.45, "noise": 0.45}}]}`
- **Camcorder**, a lighter tape look: `{"effects": [{"effect": "tape", "from": 4.0, "to": 8.0, "settings": {"bleed": 0.35, "wobble": 0.1, "lines": 0.2, "noise": 0.15}}]}`
- **Tracking hit**, a torn band of noise on a hit that dies away in 0.3 s (the band's place follows the reel's time and `seed`: change the seed if it sits badly): `{"effects": [{"effect": "tape", "from": 8.0, "to": 8.3, "settings": {"tracking": [{"at": 8.0, "value": 1}, {"at": 8.3, "value": 0}], "seed": 1}}], "sounds": [{"sound": "glitch", "at": 8.0, "volume": -6}]}`
- **Dream trails**, soft ghosts that follow whatever moves (not on reversed shots; restarts at a cut or transition): `{"effects": [{"effect": "echo", "from": 4.0, "to": 8.0, "settings": {"count": 4, "gap": 0.12, "decay": 0.7}}]}`
- **Light trails**, bright things leave a fading tail, best on lamps and headlights against dark: `{"effects": [{"effect": "echo", "from": 4.0, "to": 8.0, "settings": {"count": 8, "gap": 0.06, "decay": 0.85, "join": "lighten"}}]}`
- **Stop motion**, 8 pictures a second, counted on the reel so shots step together: `{"effects": [{"effect": "step", "from": 4.0, "to": 8.0, "settings": {"rate": 8}}]}`
- **Step print**, 6 pictures a second, each the blur of all its frames; it needs movement to show (not on reversed shots; restarts at a cut or transition): `{"effects": [{"effect": "step", "from": 4.0, "to": 8.0, "settings": {"rate": 6, "smear": 1}}]}`
- **Gate weave**, the picture drifting a little, as film in a projector: a small `shake` with a slight `frame` zoom so that no edge shows: `{"clips": [{"clip": "c001", "in": 0.0, "until": 4.0, "moves": [{"move": "shake", "settings": {"amount": 0.002, "speed": 3}}, {"move": "frame", "settings": {"zoom": 1.01}}]}]}`
- **Super 8**, film from a home camera: faded colour, grain, 18 pictures a second, the gate and the weave (put the moves on every shot it covers): `{"clips": [{"clip": "c001", "in": 0.0, "until": 4.0, "moves": [{"move": "shake", "settings": {"amount": 0.002, "speed": 3}}, {"move": "frame", "settings": {"zoom": 1.01}}]}], "effects": [{"effect": "tone", "from": 0.0, "to": 4.0, "settings": {"saturation": -0.2, "contrast": -0.08}}, {"effect": "grain", "from": 0.0, "to": 4.0, "settings": {"amount": 0.5, "size": 0.004}}, {"effect": "step", "from": 0.0, "to": 4.0, "settings": {"rate": 18}}, {"effect": "gate", "from": 0.0, "to": 4.0, "settings": {"ratio": 1.33, "round": 0.12, "softness": 0.004}}]}`
- **Tilt-shift**, a sharp strip with soft blur above and below, so a wide view looks like a model (`from` and `to` close together keep the strip still; `y` places it): `{"effects": [{"effect": "blur", "from": 4.0, "to": 8.0, "settings": {"amount": 0.012, "mask": {"matte": "band", "settings": {"angle": 90, "y": 0.55, "from": 0.3, "to": 0.301}, "invert": true, "soft": 0.2}}}]}`
- **Rack focus**, one shot goes soft into the cut and the next comes sharp out of it: `{"effects": [{"effect": "blur", "from": 3.5, "to": 4.0, "settings": {"amount": [{"at": 3.5, "value": 0}, {"at": 4.0, "value": 0.03, "ease": "cubic-in"}]}}, {"effect": "blur", "from": 4.0, "to": 4.5, "settings": {"amount": [{"at": 4.0, "value": 0.03}, {"at": 4.5, "value": 0, "ease": "cubic-out"}]}}]}`
- **Film burn**, heat that grows in from the edges as blobs through red, orange and yellow to white, hides the cut and dies away over the next shot, with a swell that peaks on the cut. `angle` brings it from one side (0 is the right), `cover` under 1 lets the cut show through, `hold` keeps it at its height: `{"then": {"transition": "burn", "length": 0.8, "settings": {"size": 0.35, "seed": 2}}, "sounds": [{"sound": "whoomp", "at": "16b", "align": "peak", "volume": -8}]}`
- **Ink reveal**, the next shot spreading like ink from a point (a `noise` matte with `x` and `y`; leave them out for blotches all over). The boundary is soft with `edge`, and `spread` says how far it is from a clean circle: `{"then": {"transition": "reveal", "length": 1.0, "align": "centre", "settings": {"matte": {"matte": "noise", "settings": {"x": 0.45, "y": 0.45, "edge": 0.15, "spread": 0.55, "detail": 0.7, "size": 0.3}}}}}`
- **Torn edge**, the shot before torn away from one side with a ragged, sharp edge (`angle` is the way the tear travels). There is no white line along the tear, so don't promise one: `{"then": {"transition": "reveal", "length": 0.6, "settings": {"matte": {"matte": "noise", "settings": {"angle": 0, "spread": 0.1, "detail": 1, "edge": 0}}}}, "sounds": [{"sound": "swish", "at": "16b", "align": "peak", "volume": -8}]}`
- **Luma fade**, the bright parts of the shot turn into the next one first and the dark ones last (`first` `dark` turns it around); it works best where one shot has clear lights and darks, such as a sky over land: `{"then": {"transition": "mix", "length": 1.0, "settings": {"first": "light", "soft": 0.3}}}`
- **Double exposure**, a second clip over the whole frame on `screen`, which shows only in the dark parts of the shot under it. Pick a shot with a clear dark shape against a bright sky, and grade that shot hard first (`pmag edit grade --clip <n> --contrast 1 --shadows -1 --highlights 1 --saturation -0.8`), so that the shape is nearly black and the sky white: two ordinary shots wash out into milk. `multiply` does the reverse and shows it in the light parts: `{"insets": [{"clip": "c021", "in": 2.0, "from": 14.0, "to": 17.0, "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1, "opacity": [{"at": 14.0, "value": 0}, {"at": 15.0, "value": 1, "ease": "cubic-out"}]}, "blend": "screen"}]}`
- **Your own overlay clip**, a film burn, dust or light leak the user filmed or bought, on black, added to the folder as a clip and laid on `screen`, so its black does nothing. The inset fills its box, so a wide overlay on an upright reel is cropped at the sides, around its subject: `{"insets": [{"clip": "c030", "in": 0.0, "from": 20.0, "to": 21.5, "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1}, "blend": "screen"}]}`

A `shape` matte works as an effect `mask` too, like `wipe` and `tiles`.

### Transitions that need the right two shots

These are showpieces. Each works only between shots that have what it needs, so start from the
shots and never from the list:

1. Read the "For joins" line of the clip notes (study-clips) for both shots of a cut that
   matters: a new place, a change of mood, the start of a chorus. Leave ordinary cuts as cuts.
2. Check the **Needs** of a transition against both shots. If one is missing, or the **Not**
   line fits the video, leave it out. No showpiece at all is a good answer.
3. Look at one still of each side of the cut (`pmag frames`) and set the numbers from what
   you see: where the horizon, the subject or the colourful line sits. The numbers below are
   examples.
4. Use one or two kinds in a video, each once, far apart. Give it its full length on the
   song: these last 1 to 2 seconds, so both shots need that much spare footage and the
   song needs a phrase that carries it, not a run of fast hits.
5. Look at 8 to 12 frames of it in the draft (`pmag frames --draft`) against **Look for**. If
   it fails and one change of settings doesn't fix it, use a cut or a `mix`.

- **Raindrops**, a drop falls and lands on water or wet ground, and the next shot opens inside its spreading ring, rippling like a reflection; more drops land until it fills the frame. With a real rain recording under it (`pmag sounds get recorded:rain --name rain`): `{"then": {"transition": "drops", "length": 1.6, "settings": {"x": 0.45, "y": 0.76, "ground": 0.6, "tilt": 0.36}}, "sounds": [{"sound": "rain", "at": "14b", "volume": -18}]}`
  **Suits:** going into a rainy scene or out of one, which is where it belongs first; also mist, lakes, rivers and puddles. Keep the rain sound running over the rainy shots, so that the drops belong to the story. **Needs:** water or wet ground in the first shot, in the lower part of the frame. Put `x` and `y` on it, `ground` where it begins, and `tilt` by the camera: 1 looking straight down, about 0.35 from standing height. **Not:** a dry, sunny place with no rain or water in the story, or a fast part.
  **Look for:** the first drop landing on the water and not on a wall, a face or the sky; rings as flat as the ground looks; the next shot calm and sharp at the end. Too busy: lower `drizzle` or `ripples`. Don't add drawn rain streaks to it.
- **Silk threads**, one line of the shot is drawn out into long swaying threads that shrink back into the next shot: `{"then": {"transition": "silk", "length": 1.1, "settings": {"row": 0.36, "next_row": 0.18}}}`
  **Suits:** colourful, dreamy or fashion moments; gardens, markets, sunsets. **Needs:** in each shot a level line that crosses several clearly different colours; put `row` and `next_row` on them. **Not:** grey or one-colour shots (the threads turn into a flat wash), documentary or tense parts, a cut on a face.
  **Look for:** at least four or five clear colours in the threads at the middle. Fewer: move `row` or `next_row`.
- **Tiny planet**, the shot curls up into a small round world that spins, and unrolls into the next place: `{"then": {"transition": "planet", "length": 1.6, "settings": {"horizon": 0.5, "next_horizon": 0.62, "size": 0.32, "spin": 1}}}`
  **Suits:** playful travel, "all over the world", a jump between two wide views. **Needs:** wide shots with a level horizon and open sky in both; put `horizon` and `next_horizon` on the ground lines. **Not:** people or faces near the camera, rooms, tight streets, tender or sad parts.
  **Look for:** land inside the ball and sky around it, no cut-off person round the edge, and the horizon level again when it opens. More than one `spin` only on a fast song.
- **Tide**, water rises from the bottom with the next shot under its surface, then turns calm and clear: `{"then": {"transition": "tide", "length": 1.4, "settings": {"water": "#0a5a78", "murk": 0.25, "waves": 0.5}}}`
  **Suits:** the sea, lakes, rivers, pools, boats; arriving at water. **Needs:** water in the next shot, or a story reason for it. Take the colour of `water` from that shot. **Not:** two dry places with no link to water, or a next shot whose main thing is a face low in the frame, which the waves bend.
  **Look for:** a surface line that you can see against both shots, and no tint left when the next shot is clear.
- **Glowing outlines**, a wave turns the shot dark except for its glowing outlines, which become those of the next shot: `{"then": {"transition": "outlines", "length": 1.3, "settings": {"x": 0.6, "y": 0.5, "detail": 0.5}}}`
  **Suits:** cities, bridges, machines, night, electronic music, a drop. **Needs:** strong clean shapes in both shots (steel, buildings, a vehicle, a skyline); put `x` and `y` on the main one of the next shot. **Not:** leaves, water, crowds or gravel over most of the frame, which turn into specks; soft, tender parts.
  **Look for:** shapes you can name from their outlines alone. Specks: lower `detail`. Lines too thin: raise it. `colour` gives all the lines one colour.
- **Rising peak**, the next mountain or skyline rises behind this one, the sky changes, and this one sinks out of the frame. It is two insets with `subject` mattes over a short `mix`, and it needs cut-outs, so a Mac. Below, the cut is at 8.0: `{"clips": [{"clip": "c021", "in": 2.0, "until": 8.0, "then": {"transition": "mix", "length": 0.26}}, {"clip": "c022", "in": 1.85, "until": 11.0}], "insets": [{"clip": "c022", "in": 1.0, "from": 7.15, "to": 8.15, "box": {"x": 0.5, "width": 1, "height": 1, "y": [{"at": 7.15, "value": 1.0}, {"at": 7.87, "value": 0.5, "ease": "cubic-out"}]}, "matte": {"matte": "subject", "settings": {"pieces": [{"at": [0.3, 0.5], "lands": 7.15}]}}}, {"clip": "c021", "in": 9.15, "from": 7.15, "to": 8.75, "box": {"x": 0.5, "width": 1, "height": 1, "y": [{"at": 7.15, "value": 0.5}, {"at": 8.1, "value": 0.5}, {"at": 8.75, "value": 1.6, "ease": "cubic-in"}]}, "matte": {"matte": "subject", "settings": {"pieces": [{"at": [0.5, 0.8], "lands": 7.15}]}}}]}`
  The first `y` of the rising land must hide it whole behind this shot's land.
  Keep the clip times in step, or the land jumps when an inset ends: each inset shows its clip at the same clip time as the shot does at that reel time. The cut-outs are all the land from the skyline to the bottom edge; add `also` points for the ground, water and trees below the peak.
  **Suits:** mountains, dunes, city skylines; "and then an even bigger one". **Needs:** a clear skyline against open sky in both shots, a camera that is nearly still, and a next skyline that stands higher than this one. **Not:** branches or wires across the skyline, people against the sky, moving cameras.
  **Look for:** a skyline with no old sky stuck to it and no holes; this shot's land solid in front all the way; nothing that jumps when each inset ends.

## Cut-outs

`pmag cutouts <clip> --start <s> --end <s> [--of people|things] [--at x,y] [--guess best|largest] [--also x,y] [--without x,y] --json`
cuts a subject out of a range, frame by frame, and saves the mattes. People use Apple
Vision. With `--of things` and `--at`, trees, cars and other scenery are cut out and
followed by the SAM model (needs `pmag models fetch cutouts`). Without `--at` Vision
follows the biggest thing, and a crowd or a flash gives nothing: the command refuses with
"No clear subject".

- **First pick what the shot is about.** Look at stills of the clip and name the target in
  words before you choose a point: who or what the shot shows, together with what they use or
  hold (a man cooking: him and his pot, not the car behind him). Sharp, central, moving or
  looked-at things are more likely to be it than the biggest thing. A target can be several
  objects: give each its own piece with the same `lands`, and they snap in as one (`--of
  people` for him, `--of things` at the pot). How much of the frame it may fill is your call
  for each shot. If a shot has no clear target, let it come in whole.
- For people start with `--of people`: it keeps a couple whole where `--of things` may keep
  one person or lose a face. It cuts out every person, and can miss a small or crouching one:
  then use `--of things --at` on them.
- **Look at every cut-out before it is used.** Read its `sheet` once: up to 8 frames, cropped
  around each frame's cut-out, each as the picture with the matte's outline and the cut-out on
  magenta. Then `pmag check-cutout <id> good|bad --subject "what it should cut out" --seen
  "what the sheet shows"`. The `subject` matte, `object-keys`, grade zones and `object` refuse one
  that is not judged good. `check` in the answer is the verdict already given: don't look again.
- Good means all of these, in every cell: the whole subject (head, face, hands, feet, things
  held unless another piece cuts them out), nothing extra (another person, its shadow, ground, sky, a wall, something else in
  front of it, specks), and no flicker between neighbouring cells (an edge or a thin part
  that comes and goes). Only part of a building or mountain, or a flat or ragged lower edge,
  is bad too, and so is a bite where something stands in front of it: no point repairs that,
  so take a moment or an object with nothing in front. Look at the picture side too, for a
  part the outline leaves out. When in doubt
  it is bad: a person half cut off is worse than no effect.
- Read every point off `pmag frames <clip> --start <the command's --start> --count 1`, never
  off the sheet, whose cells are cropped. The same goes for a piece's `at`.
- Repair a bad one, then look at the new sheet. Try `--also x,y` on a missing part,
  `--without x,y` on something extra (both repeat, all points on the first frame, `--of
  things --at` only), `--guess largest`, another `--at`, or the other `--of`. Or take another
  moment of the clip (the inset's `in` or a piece's `lands`; for `object-keys` its `--from`
  and `--to`), then run the command the render or `object-keys` prints. Put the same points
  in the piece or in `object-keys`. An edge smeared by motion on the sheet: `pmag set-folder
  cutouts.steady=0`. `cutouts.steady` and `cutouts.detail` (`careful`) are for the whole
  folder, so changing one makes every cut-out need cutting and checking again. After three
  tries, judge it bad, leave the effect out and tell the user.
- `empty_share` (over 0.3 is poor: the subject was lost or swapped) and `jump` (how much a
  cut-out overlaps the one before; a median under 0.8 or a `p10` under 0.5 means a flicker)
  are hints only: good numbers don't say the right thing was cut out.
- With SAM, sky between bare branches stays in. A thing that is covered or leaves the
  picture has empty frames, never filled. One covered by a crowd is lost, and at
  `cutouts.detail` fast it may drift onto people: use careful.
- Vision only: `--at` is refused, with the subjects it found, when the point is not on one
  on the first frame with a subject (for people too); people close together merge into one
  thing; `jump` counts frames Vision found; a subject lost for longer than `cutouts.fill`
  frames is picked again on the next frame with a cut-out at `--at`, or the biggest one.
- The `subject` matte of an inset reads the saved cut-outs (see **Snap-in** and the recipes after it), `pmag object-keys` reads them to place keys (see **Call-out that follows**), a grade zone's `object` reads them (see the grade skill), and so does `object` of any effect (see **Title behind a person**), and the `trace` effect draws round them (see **Trace**). No transition reads them yet, so do not promise one that does.

## Not built yet

These wait for the engine. Do not promise them to the user until `pmag effects` and
`pmag transitions` list them.

- Other effects that use cut-outs: clones, and stickers cut from the footage.
- A command that lists what each shot allows: a still camera, one clear subject, two shots
  with the same framing. Until then, read `pmag motion` and stills.

