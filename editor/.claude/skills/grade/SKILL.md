---
name: grade
description: Grade like a colourist - fix white balance, match the clips, light a part of a shot with masks, give the reel its look, and judge on stills. Use when a shot is too blue, too orange, flat, dull or mismatched, when indoor light is harsh or glaring, when light or the subject should stand out, or when the pitch names a look.
---

# Grading

You are the colourist. Look, say what is off and what the eye should go to, then grade it.
Work in this order.

## 1. Look and measure

- `pmag contact-sheet --grade` shows every clip without and with its grade.
- `pmag scopes --json` measures every clip. `shot` is before any grade, `graded` is after.
  `light`, `black` and `white` run from 0 to 1, `crushed` and `blown` are the shares of the
  picture lost to black or clipped, and `red` and `blue` are the cast of the grey parts
  (`blue` above 0 is a blue cast).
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
- For each shot, name one thing to fix and one thing to bring out. A shot that needs
  neither is left alone.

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
- Clips side by side should agree in light, black and cast. Compare their `graded` numbers,
  and trust the sheet over the numbers.

## 4. Light a part of the shot: zones

A zone is a grade for a part of one shot. `pmag edit zones <n> '<json list>'` sets all zones
of a clip (`[]` removes them), and a clip in `pmag build` takes the same list as `zones`.
Each has a `grade` with the controls above, a `name`, and says where it works by one or more
of these. With several, it works where all of them agree. `"invert": true` grades everything
else instead.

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
  (see the effects skill, **Cut-outs**; the zone takes `guess`, `also` and `without` too).
  Without a cut-out judged good, the render stops and prints what to do. Best for a person, a car, a tree, and for anything small that moves,
  because `follow: inside` drifts on a shape under a twentieth of the picture's width.

They run in the order of the list, after the clip's grade and before the reel's, and each
sees what the one before left. Up to 8 a shot; one or two is usual.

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
range. A zone that you can see as a zone is too strong or too hard.

## 5. The look, last

- `pmag luts list --json` lists the looks: built in, and the user's own.
- `pmag edit look <name> --strength <0 to 1>` sets the look of the whole reel.
  `pmag edit look null` takes it off.

## 6. Judge

- After `pmag render --draft`, `pmag frames --draft --start <s> --end <s> --count 6` over the
  shots that differ most: bright and dark, day and night, people and landscape.
- Skin looks healthy, white things look white in their light, the sky keeps its detail.
  `crushed` and `blown` should not have grown much. The eye goes first to what you chose.
- Compare with the ungraded shot. If the grade is what you notice, take it back by a third.
- Tell the user what you saw and did, shot by shot, in a line each: "the road shot was
  blue from the shade, so I warmed it and kept the sky cool".
- Each look you try costs a draft and a sheet, so ask the user before trying many.
