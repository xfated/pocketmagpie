# Masks

A zone is a grade for a part of one picture. `pmag edit zones <n> '<json list>'` sets all zones of a
clip (`[]` removes them), and a clip in `pmag build` takes the same list as `zones`. So does an inset, in `pmag build` and
`pmag edit insets`, so a clip laid over the reel keeps the colours it has as a shot. At most 8, graded in
order after the clip's (or inset's) grade and before the reel's. Each sees what the one before left, its `key` too: a warm zone first can
leave a key on blue with nothing to find. So lift the subject before you change what is around it, and put zones with a key early.

A zone has a `name`, a `grade` with the controls of `pmag edit grade`, and:

- `clarity`, -1 to 1: the contrast of details. 0.3 to 0.5 brings out fur, stone or a building. Below 0 softens
  water, mist or a busy background. Keep it at 0 or a little below on skin, and low on a grainy or
  already sharp phone picture, where it makes the grain crawl.
- `bloom`, 0 to 1: the bright parts of the zone spill soft light over what is next to them, past its edge too. For light that is in the
  picture: a window, a lamp, sun through a roof or at the mouth of a cave. 0.3 to 0.6 on a zone that holds only the light; on a whole
  sunny picture it is fog.
- `amount`, 0 to 1: how much of the zone is on. A number makes a finished mask milder. Keys let it change
  during a shot (`video.md`).
- where it works, by one or more of the three below. Without any, a zone with `clarity`, `bloom` or keys in
  `amount` is the whole picture. With several, it works where all agree. `"invert": true` grades
  everything else instead, outside all of them together.

| | Picks | Best for |
| -- | -- | -- |
| `key` | by colour: `light` [low, high], `saturation` [low, high], `hue` [from, to] in degrees (0 red, 30 orange, 60 yellow, 120 green, 210 sky, 240 blue, may wrap), `soft` | sky, light, leaves, water |
| `shape` | a soft polygon: `points` as parts of the clip's whole picture, `at` the second they were drawn on, `soft` the width of its edge, `follow` | a side, a beam, the ground, a face, eyes |
| `object` | a thing cut out with `pmag cutouts`: `at` a point on it, `of` people or things, `soft` | a person or animal against a busy background, anything small that moves |

- **A side or a corner** (a linear or round gradient elsewhere) is a shape drawn far past the picture, to
  -0.5 or 1.5 (at most -1 to 2), with `soft` 0.25 to 0.5.
- **A thing**: trace it with as many points as it needs, up to 24, never a box, and go past the edge of the picture where it does.
  In a photo a close trace just inside its edge, with `soft` about 0.008, is often the cleanest. In a video a loose trace lights the ground
  around a subject like a halo: add a `key` on what sets it apart, and drop the key again if its mask is speckled, as on fur.
- **What is around it** takes the same trace again with `"invert": true`. Subject up, surroundings down does most of the work, and a big step between
  the two shows every mistake of the edge. A bright rim close up goes away with
  the trace drawn about 0.005 of the picture inside the edge. In a video, dim the surroundings mostly by a `key` on their colour instead.
- **Every key needs `soft`**, about 0.2. A hard or speckled mask needs more of it or a wider range. On nearly grey parts a `hue` is
  noise: raise the low end of `saturation` to about 0.2, or add a shape. Where the key finds the edge, draw the shape loosely.
- **Skin in shade** needs a very wide key, such as `saturation` from 0.02 and `soft` 0.35, or the eye sockets stay dark. Hold it with a shape.
- Two `hue` keys next to each other, such as orange and green, both take what lies between them, and it is graded twice.
- A key takes everything of that colour or light. Taken down far, bright bits of a striped coat, grass or leaves
  turn into painted patches: stay mild, or keep them out with a shape.
- Keep `soft` well below the width of a narrow shape, or its middle is only half graded.
- For an `object`, run `pmag cutouts <clip> --start <in> --end <out> --of <people or things> --at x,y` first, with the shot's own
  in and out, and judge its sheet with `pmag check-cutout` (the effects skill, `cut-outs.md`; the zone takes `guess`, `also`,
  `without` and `every_frame` too). Take it when a shape and key can't hold the thing.

**Look at every mask:** `pmag contact-sheet --grade --clip <n> --json` shows before, each mask (white is graded) and
after, at several times. It must cover its thing and nothing else that matters.

## Examples

Take the points and numbers from your picture, never from here. These lifts are for a subject in shade: one in the sun needs about a
quarter of them, or fur and skin turn harsh and white.

- **An animal on sunny grass, light from the top left.** The subject, all around it, its eyes, the ground in front, the side the light comes from, after the whole picture was taken down by about 0.4: `[{"name": "animal", "shape": {"points": [[0.3, 0.25], [0.7, 0.25], [0.8, 0.9], [0.2, 0.9]], "at": 1.0, "soft": 0.02, "follow": "inside"}, "clarity": 0.35, "grade": {"exposure": 1.3, "shadows": 0.5, "warmth": 0.2}}, {"name": "around it", "shape": {"points": [[0.3, 0.25], [0.7, 0.25], [0.8, 0.9], [0.2, 0.9]], "at": 1.0, "soft": 0.02, "follow": "inside"}, "invert": true, "grade": {"exposure": -1.5, "highlights": -0.7, "saturation": -0.15}}, {"name": "eyes", "shape": {"points": [[0.44, 0.33], [0.56, 0.33], [0.56, 0.37], [0.44, 0.37]], "at": 1.0, "soft": 0.02, "follow": "inside"}, "grade": {"exposure": 0.4, "contrast": 0.2}}, {"name": "ground in front", "shape": {"points": [[-0.5, 0.85], [1.5, 0.85], [1.5, 1.5], [-0.5, 1.5]], "at": 1.0, "soft": 0.3}, "grade": {"exposure": -1.2}}, {"name": "light from the left", "shape": {"points": [[-0.5, -0.5], [0.6, -0.5], [-0.5, 0.6]], "at": 1.0, "soft": 0.5}, "grade": {"exposure": 0.9, "warmth": 0.4}}]`
- **A ray or pool of light**: darken all outside the shape, then warm only the bright parts inside it: `[{"name": "off the ray", "shape": {"points": [[0.45, -0.1], [0.6, -0.1], [0.9, 1.1], [0.3, 1.1]], "at": 2.0, "soft": 0.2}, "invert": true, "grade": {"exposure": -1.2, "saturation": -0.15}}, {"name": "the ray", "shape": {"points": [[0.45, -0.1], [0.6, -0.1], [0.9, 1.1], [0.3, 1.1]], "at": 2.0, "soft": 0.2}, "key": {"light": [0.45, 1], "soft": 0.2}, "grade": {"warmth": 0.3, "exposure": 0.4}}]`
- **A deeper sky**, with land and clouds left alone. On a pale or hazy sky a `hue` leaves patches: use the shape alone, or with a key on `light`: `[{"name": "sky", "shape": {"points": [[-0.3, -0.3], [1.3, -0.3], [1.3, 0.45], [-0.3, 0.45]], "at": 1.0, "soft": 0.1}, "key": {"hue": [185, 235], "saturation": [0.25, 1], "soft": 0.15}, "grade": {"exposure": -0.8, "saturation": 0.1}}]`
- **Warm light, cool shade**: `[{"name": "sun", "key": {"light": [0.6, 1], "soft": 0.2}, "grade": {"warmth": 0.25}}, {"name": "shade", "key": {"light": [0, 0.3], "soft": 0.2}, "grade": {"warmth": -0.15}}]`
- **The subject stands out**: `[{"name": "off the subject", "object": {"at": [0.5, 0.55], "of": "people", "soft": 0.03}, "invert": true, "grade": {"exposure": -0.5, "saturation": -0.2}}]`
- **Calmer greens**: `[{"name": "greens", "key": {"hue": [70, 160], "saturation": [0.2, 1], "soft": 0.2}, "grade": {"saturation": -0.3, "warmth": 0.1}}]`
- **Light that comes in** through an opening, a roof or a window: `[{"name": "light coming in", "shape": {"points": [[0.1, 0.2], [0.5, 0.2], [0.5, 0.75], [0.1, 0.75]], "at": 1.0, "soft": 0.1}, "key": {"light": [0.45, 1], "soft": 0.2}, "bloom": 0.5, "grade": {"warmth": 0.2}}]`
- **A calm reflection**: `[{"name": "reflection", "shape": {"points": [[-0.3, 0.6], [1.3, 0.6], [1.3, 1.3], [-0.3, 1.3]], "at": 1.0, "soft": 0.1}, "clarity": -0.5, "grade": {"exposure": -0.3}}]`

## Relight a flat landscape

A landscape under even light can get depth and one place to look. Leave one that is already well lit, or whose
bright, even look is the point.

1. Find the light that is there and say it: "low sun from the right". With no sign of a direction, only
   darken the edges and lift the subject. Never invent a sun.
2. Take the whole shot down: more `contrast`, less `exposure`, less `highlights` if the sky is pale.
3. One zone for each thing the light does, in the shape of the real thing: the beam or glow, the face it
   hits, its reflection, the side in shade, the sky and foreground away from it. Lit parts go warmer and brighter, the rest darker and a
   little cooler. Light in the air gets a wide `soft`, a ridge or a tree line a narrow one.
4. Go far enough: a clip exposure near -0.8 with zones 0.5 to 1.5 up or down did it on dull
   daylight shots, and a third of that was hardly seen. A `key` on `light` keeps a lift off dark trees that stand in the
   beam, so they don't turn grey.

Strong warmth turns a grey sky or mist pink, and darkening one can turn it mauve. Take `tint` below 0 in the same zone until that is
gone; too far turns it green.

An example, for sun through mist from the top right over a dark wood and a river, after
`pmag edit grade --clip <n> --exposure -0.9 --contrast 0.45 --highlights -0.3 --warmth 0.15`:
`[{"name": "sky away from the sun", "shape": {"points": [[-0.3, -0.3], [0.7, -0.3], [0.42, 0.2], [0.2, 0.36], [-0.3, 0.4]], "at": 1.0, "soft": 0.25}, "grade": {"exposure": -1.5, "warmth": -0.15}}, {"name": "sun in the mist", "shape": {"points": [[0.8, -0.1], [1.3, -0.1], [1.2, 0.3], [0.5, 0.6], [0.28, 0.52]], "at": 1.0, "soft": 0.2}, "key": {"light": [0.35, 1], "soft": 0.25}, "grade": {"exposure": 0.9, "warmth": 0.9, "tint": -0.35}}, {"name": "wood in shade", "shape": {"points": [[-0.3, -0.02], [0.16, 0.08], [0.34, 0.34], [0.36, 0.62], [-0.3, 0.66]], "at": 1.0, "soft": 0.12}, "grade": {"exposure": -0.8, "warmth": -0.35}}, {"name": "near water", "shape": {"points": [[-0.3, 0.72], [1.3, 0.72], [1.3, 1.3], [-0.3, 1.3]], "at": 1.0, "soft": 0.35}, "grade": {"exposure": -1.2, "warmth": -0.3}}]`

## Harsh light

- **Indoor lamps** are easy to miss, because the shot is sharp and well lit: pale walls and curtains glow, faces
  are darker than the wall behind them, and often all of it is orange. `light` and `white` stand well above the other shots,
  `blown` is not 0, and `reaches` in `balance` is often false. Fix it without being asked, and aim at the clips most like it rather than at
  neutral. First the clip's own grade, such as `--exposure -0.4 --highlights -0.3 --shadows 0.1 --warmth -0.65 --tint 0.1`,
  which leaves some of the lamp's warmth in. Then darken what glares more than the people, and give the hottest part its warmth back, or it turns
  blue: `[{"name": "glare", "key": {"light": [0.72, 1], "soft": 0.35}, "grade": {"exposure": -0.9, "warmth": 0.2}}, {"name": "hot wall", "key": {"light": [0.8, 1], "soft": 0.2}, "grade": {"warmth": 0.45, "tint": 0.35}}]`.
  Raise the low end of `light` until faces are nearly black in the mask of the glare. Judge warmth by eye: under strong lamps the
  numbers disagree. Stop when skin turns grey, dull or blotchy.
- **A hard sun**: people look pasted in when all around them goes as dark as before a storm. Go about a third less far, with
  sky and ground alike.
- **Something on the glass or the lens**, such as a red reflection on a car window, only needs its colour and light taken down. It stays where it is
  in the picture, so its shape takes `"follow": "none"`.
