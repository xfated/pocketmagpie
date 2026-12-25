---
name: grade
description: Grade like a colourist - fix white balance, match the clips, light a part of a shot with masks, give the reel its look, and judge on stills. Use when a shot is too blue, too orange, flat, dull or mismatched, when indoor light is harsh or glaring, when a landscape is flat and could be relit, when light or the subject should stand out, when the pitch names a look, when a video should look cinematic, filmed or professional, or when the user wants to show the grade building up or its mask outlines.
---

# Grading

This is for the shots of an edit. For graded copies of the photos and videos of a folder
themselves, start with grade-folder.

You are the colourist. Look, say what is off and what the eye should go to, then grade it.
Work in this order.

## 1. Look and measure

- `pmag contact-sheet --grade` shows every shot without and with its grade and the look.
- `pmag scopes --json` measures every shot, in `pages` when there are many. `shot` is before any
  grade, `graded` is after. `light`, `black` and `white` run from 0 to 1, `crushed` and `blown`
  are the shares of the picture lost to black or clipped, and `red` and `blue` are the cast of the
  grey parts (`blue` above 0 is a blue cast).
- iPhone clips are usually HDR, which comes in darker than it looks on the phone. Lift them, unless
  the look is meant to be dark.
- Read the `warnings` of `pmag analyse --json` first. Flat grey footage needs a conversion:
  `pmag set-folder colour_profiles.<camera>=<profile>`, where the profile is normal, hdr,
  dlog, dlog2, or one from `pmag luts list --json`.
- **Harsh indoor light** is easy to miss, because the shot is sharp and well lit: pale walls,
  curtains and sofas glow, faces are darker than the wall behind them, and often all of it is
  orange. In the scopes, `light` and `white` stand well above the other shots, `blown` is not
  0, and `balance` asks for much less warmth, often with `reaches` false. Look for it in every
  indoor shot, and fix it without being asked (section 4).
- **The look of the project** is what every fix aims for. `project` in the scopes gives the
  tones of its clips that aren't left out, in the reel or not, and `typical`, their median,
  all before any grade. In a small project the odd shot itself pulls `typical`, so read the
  tones of the other clips one by one, and look at them on `pmag contact-sheet --top 20`. Say
  in a line what they share: how bright, how warm, how much contrast.
- **Start from the plain shots.** In an edit nobody has graded yet, a look may already be on that
  nobody chose: a built-in vibe brings one, and an older project may
  still have the old default, `muted_film` at 0.6. It colours
  every number and sheet below, so take it off with `pmag edit look null`; section 5 puts the
  chosen one on. Leave a look that the user, their own vibe or an earlier pass chose.
- **Decide shot by shot**, before the look of the reel goes on and without being asked. Go
  through every shot of the edit and write its verdict in a line: what is wrong with it, such as
  a cast, flat light, a glare or a subject lost in the dark, and what deserves to stand out. Then
  grade it for that, whole (sections 2 and 3) or in parts (section 4). A shot with nothing wrong
  and its light already on the right thing gets the verdict "leave it" and no grade of its own.
  The same numbers on every shot mean that nobody looked.

## 2. Balance

`balance` in the scopes gives the `warmth` and `tint` that would make the shot neutral, as
two estimates: `greys`, from its grey parts (null when it has too few), and `average`, from
all of it. They are measurements of the shot before its grade, so they don't change as you
grade, and they are not orders.

- Is something in the shot white or grey in life: snow in the sun, a road, a wall, a white
  shirt? Measure it: `pmag scopes --clip <n> --at <x,y> --time <s> --json`, and use the
  `warmth` and `tint` of `point`. This beats both estimates.
- Then `pmag edit grade --clip <n> --warmth <w> --tint <t>`: above 0 is warmer, and more
  magenta; below 0 is bluer, and greener. Start at about two thirds of what was measured and
  look: a full correction often goes pink or loses the hour of day.
- Leave a cast that is the point of the shot: a sunset, blue hour, neon, candles. Shade is
  bluer than sun, so never measure snow or a road in the shade.
- `average` is wrong when one colour fills the picture, such as a forest or the sea.
- `reaches: false` means that the controls can't take all of the cast out. Under strong lamps
  even white things measure so, and they disagree: go by eye from the recipe for harsh indoor
  light in section 4.

## 3. Exposure, then match

- `pmag edit grade --exposure <-2 to 2> --contrast --highlights --shadows --warmth --tint
  --saturation <-1 to 1>` grades the whole reel. With `--clip <number>` it grades one clip
  and pins it. 0 changes nothing, options that you leave out stay as they were, and
  `--reset` sets all to 0 first. `exposure` holds back in the bright parts, so they don't
  clip: to darken a bright sky, use more of it than seems right, or `highlights`.
- `pmag set colour_match=<0 to 1>` sets how strongly clips are pulled towards each other.
  A new project has 0, and a built-in vibe 0.5.
- Clips side by side should agree in light, black and cast. Compare their `graded` numbers,
  and trust the sheet over the numbers.

## 4. Light a part of the shot: zones

A zone is a grade for a part of one shot. `pmag edit zones <n> '<json list>'` sets all zones
of a clip (`[]` removes them), and a clip in `pmag build` takes the same list as `zones`.
Each has a `grade` with the controls above, a `name`, and says where it works by one or more
of these. With several, it works where all of them agree. `"invert": true` grades everything
else instead: outside all of them together, so for one colour outside a shape, draw that outside
as the shape.

- `key`: by colour. `light` [low, high], `saturation` [low, high], `hue` [from, to] in
  degrees (0 red, 30 orange, 60 yellow, 120 green, 210 sky, 240 blue; it may wrap), and
  `soft`. Best for light, sky and leaves.
- `shape`: a soft polygon. `points` are parts of the clip's whole picture, as you see it in
  `pmag frames <clip>`, `at` is the second of the clip whose frame you drew them on, and
  `soft` is the width of the edge. It follows the shot: `follow` is `scene` (moves with the
  camera, the default), `inside` (moves with what is in it) or `none`. Trace the thing with as
  many points as it needs, never a box, and go past the edge of the picture where the thing does.
- `object`: a thing cut out with `pmag cutouts`. `at` is the point on it. Run
  `pmag cutouts <clip> --start <in> --end <out> --of <people or things> --at x,y` first, with
  the shot's own in and out and the zone's `of`, and judge its sheet with `pmag check-cutout`
  (see the effects skill, `cut-outs.md`; the zone takes `guess`, `also` and `without` too).
  Without a cut-out judged good, the render stops and prints what to do. Best for a person, a car, a tree, and for anything small that moves,
  because `follow: inside` drifts on a shape under a twentieth of the picture's width.

They run in the order of the list, after the clip's grade and before the reel's, and each
sees what the one before left. Up to 8 a shot: use as many as it needs. One often fixes a
sky or a glare, and relighting a flat landscape can take four or five.

The numbers and points here are examples. Take yours from the shot.

- **A ray or pool of light**: darken everything outside the shape, then warm and lift only the bright parts inside it, so dark things standing in the light stay dark: `[{"name": "off the ray", "shape": {"points": [[0.45, -0.1], [0.6, -0.1], [0.9, 1.1], [0.3, 1.1]], "at": 2.0, "soft": 0.2}, "invert": true, "grade": {"exposure": -1.2, "saturation": -0.15}}, {"name": "the ray", "shape": {"points": [[0.45, -0.1], [0.6, -0.1], [0.9, 1.1], [0.3, 1.1]], "at": 2.0, "soft": 0.2}, "key": {"light": [0.45, 1], "soft": 0.2}, "grade": {"warmth": 0.3, "exposure": 0.4}}]`
- **A deeper sky**, with the land and clouds left alone: `[{"name": "sky", "shape": {"points": [[-0.3, -0.3], [1.3, -0.3], [1.3, 0.45], [-0.3, 0.45]], "at": 1.0, "soft": 0.1}, "key": {"hue": [185, 235], "saturation": [0.25, 1], "soft": 0.15}, "grade": {"exposure": -0.8, "saturation": 0.1}}]`
- **Warm light, cool shade**: `[{"name": "sun", "key": {"light": [0.6, 1], "soft": 0.2}, "grade": {"warmth": 0.25}}, {"name": "shade", "key": {"light": [0, 0.3], "soft": 0.2}, "grade": {"warmth": -0.15}}]`
- **The subject stands out**, the rest a little darker and duller: `[{"name": "off the subject", "object": {"at": [0.5, 0.55], "of": "people", "soft": 0.03}, "invert": true, "grade": {"exposure": -0.5, "saturation": -0.2}}]`
- **Harsh indoor light**: you decide how far to go, by the look of the project. Aim the shot at the clips most like it (indoors, at night, with people), or at `typical` when none are: its `graded` light and white should sit with theirs, `graded` against `graded` where they have a grade too. Judge warmth by eye on the sheets, because under strong lamps `red` and `blue` are null or read far too small. Side by side it should look filmed on the same day. Don't make it neutral or dark when they are warm and bright. When most of the project is lit this harshly, calm every one of those shots, the milder ones by less. First the clip's own grade, such as `pmag edit grade --clip <n> --exposure -0.4 --highlights -0.3 --shadows 0.1 --warmth -0.65 --tint 0.1`, which leaves some of the lamp's warmth in. Then darken what glares more than the people, and give the hottest part its warmth back, or it turns blue: `[{"name": "glare", "key": {"light": [0.72, 1], "soft": 0.35}, "grade": {"exposure": -0.9, "warmth": 0.2}}, {"name": "hot wall", "key": {"light": [0.8, 1], "soft": 0.2}, "grade": {"warmth": 0.45, "tint": 0.35}}]`. A key sees the shot after the clip's grade. Raise the low end of `light` until the faces are nearly black in the mask of the glare; some lit skin in it is fine. To go further, make the clip's own `exposure` and `warmth` stronger first, about -0.8 at most, and add `"saturation": [0, 0.3]` to the glare's key, which keeps skin out of it. Stop when skin turns grey, dull or blotchy. What was recorded as pure white has no detail to bring back, and these controls leave it white, so say that when `blown` is large.
- **Calmer greens**, which often look too strong from a phone: `[{"name": "greens", "key": {"hue": [70, 160], "saturation": [0.2, 1]}, "grade": {"saturation": -0.3, "warmth": 0.1}}]`

**Check the mask every time:** `pmag contact-sheet --grade --clip <n> --json` shows the shot
at several times: before, each zone's mask (white is graded), after. The mask must hold on
the thing in every column. `lost` above 0.1 means that the shape lost its place: draw it at
another `at`, or use a key or an object. A hard or speckled mask needs more `soft` or a wider
range. A blocky one usually comes from a `hue` key on nearly grey parts, such as mist or snow in
the shade: raise the low end of its `saturation` to about 0.2, or add a shape. In a zone with
both, where the key finds the edge of the thing, draw the shape loosely, past that edge. A zone
that you can see as a zone is too strong or too hard.

### Relight a flat landscape

A landscape under a dull or even light can get depth and one place to look. Do it without
being asked when a shot is flat and stays on screen long enough to be seen, and the pitch has
room for mood. Leave a shot that is already well lit, or whose flat, bright look is the point.

1. **Find the light that is there.** Look at `pmag frames` for the brighter side of the sky,
   a sunlit face, a glow in mist or a reflection, and for where the shadows fall. Say it in a
   line: "low sun from the right". Every mask follows that one light. When there is no sign of
   a direction, only darken the edges and lift the subject: never invent a sun. The sheet of
   step 4 shows whether the lit part is inside the reel's crop.
2. **Take the whole shot down first** with the clip's own grade, so that the light has room to
   show: raise `contrast`, lower `exposure`, and lower `highlights` a little if the sky is pale.
   A sky recorded as pure white stays white (`blown` is large) and glares over darkened land:
   take such a shot down only a little, or leave it.
3. **Then one zone for each thing the light does**, each in the shape of the real thing: the
   beam or glow, the face it hits, its reflection on water, the side in shade, the sky and the
   foreground away from it. Light parts go warmer and brighter, the rest darker and a little
   cooler. Give light in the air and dark edges a wide `soft`, and a ridge or a tree line a
   narrow one.
4. **Check after every few zones** on `pmag contact-sheet --grade --clip <n>`, and take out any
   zone that you can't see the use of. Go far enough: next to the ungraded shot it should plainly
   have more depth and one lit place, and still look filmed that way. A clip exposure near -0.8,
   with zone exposures of 0.5 to 1.5 up or down, did that on dull daylight shots; a third as much
   was hardly seen.

An example, for sun through mist from the top right over a dark wood and a river, after
`pmag edit grade --clip <n> --exposure -0.9 --contrast 0.45 --highlights -0.3 --warmth 0.15`:
`[{"name": "sky away from the sun", "shape": {"points": [[-0.3, -0.3], [0.7, -0.3], [0.42, 0.2], [0.2, 0.36], [-0.3, 0.4]], "at": 1.0, "soft": 0.25}, "grade": {"exposure": -1.5, "warmth": -0.15}}, {"name": "sun in the mist", "shape": {"points": [[0.8, -0.1], [1.3, -0.1], [1.2, 0.3], [0.5, 0.6], [0.28, 0.52]], "at": 1.0, "soft": 0.2}, "key": {"light": [0.35, 1], "soft": 0.25}, "grade": {"exposure": 0.9, "warmth": 0.9, "tint": -0.35}}, {"name": "wood in shade", "shape": {"points": [[-0.3, -0.02], [0.16, 0.08], [0.34, 0.34], [0.36, 0.62], [-0.3, 0.66]], "at": 1.0, "soft": 0.12}, "grade": {"exposure": -0.8, "warmth": -0.35}}, {"name": "near water", "shape": {"points": [[-0.3, 0.72], [1.3, 0.72], [1.3, 1.3], [-0.3, 1.3]], "at": 1.0, "soft": 0.35}, "grade": {"exposure": -1.2, "warmth": -0.3}}]`

- The `key` on "sun in the mist" keeps the lift off dark trees that stand in the light, so they
  don't turn grey.
- Strong warmth turns a grey sky or mist pink, and darkening one can turn it mauve. Take `tint`
  below 0 in the same zone until the pink or mauve is gone and the warmth is left; too far turns
  it green.
- **Neighbours match** in depth and warmth too, or a relit shot looks like it came from another
  video. Relight the flat shots towards the best lit one, which gets a light hand at most, then
  compare them on `pmag contact-sheet --grade`. In one place, the light comes from one direction:
  the same side of the picture when the camera faces the same way, the other side when it faces
  back. Where a shot shows its own light, follow that.

## 5. The look

Correcting is half of the job. The other half is the look the pitch chose (craft, "Look"), on the
whole reel, over shots that each had their verdict (section 1) and already match. One look over
ungraded shots makes the odd ones stand out more. Before the first draft:

1. **Light.** `pmag edit grade` without `--clip` sets how dark and how contrasty the reel is, with
   `exposure`, `contrast`, `highlights` and `shadows`: down and stronger for a low sun or a night
   feel, up and softer for a bright, airy one. What the video is about decides: spring, a beach day
   or a party in the sun looks brighter than its clips, and a filmed look there comes from soft
   highlights and few colours. A `colour_map`, a `vignette` and `grain` can also take
   light, and `pmag scopes` measures only grades and zones. The draft check measures the finished
   picture (`darker`).
2. **Colour of the light and of the shadows.** A `colour_map` effect over the whole reel, with
   the pitch's two colours, or a look from the list below. Take the colours from what the footage
   has: its sun, its water, its trees.
3. **Lens and film, only if the look asks for it:** a soft `glow` round bright parts, a
   `vignette`, fine `grain`, each over the whole reel and too faint to be noticed by itself.

Add these effects, from 0 to the end of the reel, with `pmag build --changes`, each as
`{"insert": "effects/1", "to": {...}}` (`"effects"` when the edit has none yet), so that they come
before any text and words stay clean. `pmag build --outline` shows the order. When the reel's length
changes, change their `to`.

Two examples on ordinary daylight phone clips. Dark and golden: exposure -0.55, contrast 0.35,
highlights -0.2, and a `colour_map` strength of 0.25 to 0.35. At 0.45 snow and white shirts
turned beige. Bright and fresh: exposure 0.6, contrast 0.2, highlights -0.35, which made
four sunny shots about a tenth brighter with nothing clipped.

Then, on the draft, because `pmag contact-sheet --grade` shows no effects:

4. **Each shot again.** One look never suits all of them. Lift a shot that was dark before, hold
   back one that turned grey, muddy or beige, and give the shots that stay longest, the opening
   and the ending a light of their own with zones (section 4). An inset takes a `grade` but no
   zones, and a collage cell takes neither. So the shot that a snap-in or a cell turns into
   jumps in colour at the cut if it has what they can't take: leave that out of it.

- `pmag luts list --json` lists the looks: built in, and the user's own.
- `pmag edit look <name> --strength <0 to 1>` sets the look of the whole reel.
  `pmag edit look null` takes it off.

## 6. Judge

- After `pmag render --draft`, `pmag frames --draft --start <s> --end <s> --count 6` over the
  shots that differ most: bright and dark, day and night, people and landscape.
- Skin looks healthy, white things look white in their light, the sky keeps its detail.
  `crushed` and `blown` should not have grown much. The eye goes first to what you chose.
- Compare with the ungraded shot. If you notice a shot's own grade before the shot, take it back
  by a third. A relit landscape is meant to be noticed more: there, judge whether the light looks
  real.
- In an edit, the look should be as plain to see as the pitch wants it, and still look filmed that
  way. If skin, snow or a white shirt looks wrong, or dark parts lose what matters in them, change
  that shot, not the whole reel.
- Tell the user the look in a line, then what you did shot by shot: "the road shot was blue from
  the shade, so I warmed it and kept the sky cool", and which shots you left alone.
- Each look you try costs a draft and a sheet, so ask the user before trying many.

## 7. Show how it was made, only when asked

Do this when the user wants to see the grade build up, the masks or a "making of". It is never
part of a normal grade. Finish and judge the grade first, then
`pmag edit making-of <n> '<json>'` shows it on that clip; `null` takes it off. Three options,
each off until you ask for it, work alone or together:

- `steps`: the ungraded shot, then the clip's grade, then its zones one at a time.
- `outlines`: a thin line round each zone's shape or object just before it lands.
- `labels`: words for each step, taken from the `name` of each zone. Name the zones for the
  viewer: "sun in the mist", not "zone 2".

Give what the user named and no more: "build up the grade" is `{"steps": true}`, "show the
masks" is `{"steps": true, "outlines": {}}`, and a tutorial is `{"steps": true, "outlines": {}, "labels": {}}`.
A custom one, with thicker yellow lines, on beats: `{"steps": true, "outlines": {"line": 0.004, "colour": "#ffd60a"}, "start": "2 beats", "every": "1 beat"}`.

- A key alone has no outline. Give such a zone a loose shape when its outline should show.
  A shot with `moves` or `steady` can't have outlines.
- The last step lands at `start` + zones × `every` seconds, both 0.7 by default. Leave about
  `every` more of the shot after it, so that it is seen. With a song, use whole beats, on a shot that starts on a beat.
- **Hold, then play** is the clearest: put the clip in the reel twice, with the same `in`,
  `grade` and `zones`. The first has `"freeze": true` and the making-of, the second plays the
  finished shot. For a moving build-up, use one long, calm shot.
- One or two shots make the point. On every shot of a reel it gets slow.
- Judge it on `pmag frames --draft`, with one frame inside each step: a step that changes
  nothing you can see is a zone to make stronger or to take out.
