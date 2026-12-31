# Cut-outs

`pmag cutouts <clip> --start <s> --end <s> [--of people|things] [--at x,y] [--guess best|largest] [--also x,y] [--without x,y] [--every-frame] --json`
cuts a subject out of a range. People use Apple Vision; off a Mac
they need `pmag models fetch subjects`. `--of things --at` cuts out trees, cars and other
scenery and follows them with the SAM model (needs `pmag models fetch cutouts`).
Without `--at` Vision follows the biggest thing; a crowd or a flash gives "No clear subject".

- **First pick what the shot is about.** Look at stills of the clip and name the target in
  words before you choose a point: who or what the shot shows, together with what they use or
  hold (a man cooking: him and his pot, not the car behind him). Sharp, central, moving or
  looked-at things are more likely to be it than the biggest thing. A target can be several
  objects: give each its own piece with the same `lands`, and they snap in as one (`--of
  people` for him, `--of things` at the pot). How much of the frame it may fill is your call
  for each shot. If a shot has no clear target, let it come in whole.
- For people start with `--of people`: it keeps a couple whole where `--of things` may lose
  one or a face. It takes every person, but can miss a small or crouching one: then use
  `--of things --at`. Off a Mac, start where all of them are in view and `--at` one of them;
  whoever comes in later needs
  `--every-frame`, in an edit `"every_frame": true` (4 times as long).
- **Look at every cut-out before using it.** Read its `sheet` once: up to 8 frames, cropped
  around each frame's cut-out, each as the picture with the matte's outline and the cut-out on
  magenta. Then `pmag check-cutout <id> good|bad --subject "what it should cut out" --seen
  "what the sheet shows"`. The `subject` matte, `object-keys`, grade zones and `object` refuse one
  that is not judged good. `check` in the answer is the verdict already given: don't look again.
- **Cut a little more than the shot shows,** such as half a second on each side. Once that one is
  judged good, a new range inside it is taken from it at once, with its verdict, so moving or
  trimming the shot is free. With `--at`, the point must be on the subject on
  the new range's first frame too, else it is cut anew. `--of things` with no `--at` always is.
- Good means all of these, in every cell: the whole subject (head, face, hands, feet, thin parts such as wings, by which people know a flat shape, things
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
  in the piece or in `object-keys`. To place a shot by a cut-out, give it as `object` to
  `pmag place`. An edge smeared by motion on the sheet: `pmag set-folder
  cutouts.steady=0`. When SAM keeps missing parts of clear objects,
  `cutouts.model=large` can find more of them (`pmag models fetch cutouts-large`, a
  download: ask first). `cutouts.steady`, `cutouts.detail` (`careful`) and `cutouts.model` are for the
  whole folder, so changing one means cutting and checking its cut-outs again (`model`: those SAM made at a point). After three
  tries, judge it bad, leave the effect out and tell the user.
- `empty_share` (over 0.3 is poor: the subject was lost or swapped) and `jump` (how much a
  cut-out overlaps the one before; a median under 0.8 or a `p10` under 0.5 means a flicker)
  are hints only: good numbers don't say the right thing was cut out.
- With SAM, sky between bare branches stays in. A thing that is covered or leaves the
  picture has empty frames, never filled. One covered by a crowd is lost, and at
  `cutouts.detail` fast it may drift onto people: use careful.
- Vision only: `--at` is refused, with the subjects it found, when the point is not on one
  on the first frame with a subject (for people too, followed or not); people close together merge into one
  thing; `jump` counts frames Vision found; a subject lost for longer than `cutouts.fill`
  frames is picked again on the next frame with a cut-out at `--at`, or the biggest one.
- **Whatever stands in a scene that it wasn't filmed in needs three things**: the scene's light,
  its sharpness and a shadow on its ground, except where the points below on light,
  sharpness and shadow say to leave one out. Show it whole, with its feet inside the frame: feet cut off by the frame's edge have no
  ground to stand on.
  - Feet in grass or sand are the first thing a cut-out loses. Give each foot its own `--also`
    point when the sheet shows one missing. Two cut-outs of the same thing add up when both are
    pieces with the same `lands`, so one with whole ears can complete one with whole feet.
    Judge each good if what it misses is whole in the other.
  - When either camera moves, the feet slide over the ground. Compare two stills, the first and
    the last, and give the box `x` and `y` keys that move with the ground.
  - Then look at stills, zoomed in at the edge, the thin parts such as ears and hands, and the feet.
- **Someone from one scene in another looks pasted on until the light agrees.** Build it, then
  `pmag scene-light <inset> --json` measures the `grade` that takes the inset from the light it
  was filmed in to that of the shot under it. Start at about two thirds of each number and look
  at a still: fog and haze want nearly all of it, and over dark water all of it makes a ghost.
  It takes the colour of things for the colour of the light: when sky, trees or sea fill the
  scene, or the picture the inset was filmed in, take less `warmth` and `tint` or none.
  It can't put a colour from below or behind on them.
- **A crisp cut-out on a soft shot looks pasted on too.** After the light, `pmag scene-sharpness
  <inset> --json` compares the two as the draft shows them. `too sharp`: put its `soft` on the
  inset's `box`, and look at a still, zoomed in. Water, sky, snow and fog have few crisp edges and
  read softer than they are, so there take half or none. `too soft`: nothing sharpens it, so show
  it smaller, use another take, or give the shot a little `soft`. Keys of the box's
  `soft`, with opposite keys of the shot's `soft`, pull focus from the shot to the person.
- **Someone who should stand in a scene needs a shadow on its ground.** `"shadow": {"ground": {}}`
  on the inset lays their shape down from their lowest point in each frame, so it walks with
  them. Read the light off the scene first. Sun: the shadow falls the way the other shadows
  there do, `x` right or left, `y` below 0 away from the camera (the sun is in front of them)
  or above 0 towards it, longer when the sun is low, with a small `size` (0.01 to 0.02). Cloud,
  fog or shade: only a soft patch at the feet, such as `{"size": 0.03, "opacity": 0.6,
  "ground": {"x": 0, "y": -0.07}}`. Pick `opacity` from the scene's own shadows. It lies
  flat, so not where a wall or a step begins behind them, and it needs their feet in the
  cut-out and on the scene's ground: place the box first. It stays with the feet, so leave it
  out while they jump or fly. Look at the feet, zoomed in, on a few frames of a step.
- The `subject` matte of an inset reads the saved cut-outs (see **Snap-in** and the list's "Effects with something cut out"), `pmag object-keys` reads them to place keys (see **Call-out** (it or the camera moves)), a grade zone's `object` reads them (see the color-grader skill), and so does `object` of any effect (see **Title behind something** (a subject) and **Appear or vanish** (vanish)), and the `trace` effect draws round them (see **Trace**). Of the transitions only `through` reads them by itself, cut from the join's own footage (see **Fly through something** (into a cut-out thing)); **Rises from behind**, **Something passes and wipes** and **Flying light** use them with insets.
- An inset with the `subject` matte can have a `speed`, also a changing one, and `reverse`, and
  its cut-out follows. `at` is still a point on the first frame of the clip's range, which
  `reverse` shows last.
