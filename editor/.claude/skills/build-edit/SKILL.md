---
name: build-edit
description: Turn the chosen pitch into exact shots, transitions, effects and sounds with `pmag build`. Use once the user has picked a pitch, and for any change bigger than one edit command.
---

# Building the edit

With a reference in the brief, read follow-reference first: it says what to take from it. With
`exactly`, that is the cuts, the caption times, the words, the font and the style.

Read `pmag picks list --json` first, and keep to the user's ticks (pmag-driver, **Ticks**).
Tick each clip you add, with why, and untick each you take out.

## Read before you use them

| For | Read |
|---|---|
| J and L cuts, fades, voices, noise, rumble or wind on a clip's own sound, and the song's level and ducking (`mix`) | `clip-sound.md` |
| a voiceover | `voiceover.md` |
| titles, captions, labels and moving graphics: fonts, text presets, recipes | `words-and-graphics.md` |
| making a video again from its recipe on new footage | `recipe-on-new-footage.md` |

## Send the edit

Read the chosen pitch with `pmag pitch show <id> --json`, and its plan with `pmag plan show <plan> --json`:
only the plan has the times in the reel. Set its part of the song and its
length, `pmag set song.start=<s> length=<s>` (and `song.delay`), because beats, reel times and
lyric words count from there. If pinned clips of an older edit block that, `pmag edit unpin
--all` first. Then read the song's `changes` with `pmag song --json`.

Place the shots at the plan's times, then land them on the song: move each cut, which is the
middle of its transition, onto the nearest beat or change, unless the plan holds against it. Outside a fast
burst, a drum hit between two beats feels early as a cut: give it an accent inside the shot, such as a zoom,
a flash or a word. A plan made from stills
is only right to a few tenths of a second, and people notice a late landing. On a change of
the song, use the change's `beat`, or its `reel` seconds when `beat` is null. A
change without `reel` comes before the part of the song you use. In a stretch that `no_beats`
lists, there are no beats to cut on: use a change or the start of a lyric's word, never a round
number of seconds.

- **You choose every shot, its order and its length.** Send them with `pmag build '<json>' --json`, or `pmag draft '<json>' --json` to see
  the draft too. `pmag build` alone prints the whole current edit.
- **A command of more than 10,000 characters is refused.** Send a long edit in pieces:
  `pmag build` with `clips` (with `song_start` and `song_delay`: beats count from them), then with `effects`, then with `insets`, and send
  the last piece with `pmag draft`. A key left out stays as it was. When one list is too long by
  itself, send its first part, then add the rest with `insert` changes. The first part of `clips` has to
  end on a shot that cuts.
- **Change parts of a built edit.** `pmag build --outline` gives one line for each part, with its
  time in the reel and what has keys. Then print only the parts you change and the ones that lie
  across the same time, `pmag build --show clips/8-9,effects/1,mix`, and send all the changes in
  one list: `pmag draft --changes '[{"set": "clips/3/until", "to": "9b"}, {"remove": "effects/2"},
  {"insert": "sounds", "to": {"sound": "whoosh", "at": "8b"}}]' --json`. Numbers count from 1 and
  mean the edit as it was printed, also after a removal in the same list. `pmag build --changes`
  does the same with no draft. Never write the whole edit again to change parts of it.

## The edit

The values here are made up. Only the keys are fixed.

```json
{
  "song_start": 12.0,
  "clips": [
    {"clip": "c004", "in": 1.2, "until": "8b", "why": "opens on the wave",
     "steady": {"smoothing": 1.0, "edges": "zoom"}},
    {"clip": "c011", "in": 4.0, "until": "16b", "speed": 0.5, "sound": -12,
     "sound_before": "1 beat", "sound_fade_in": 0.3}
  ],
  "effects": [{"effect": "tone", "from": "8b", "to": "16b", "settings": {"saturation": 0.1}}],
  "sounds": [{"sound": "whoosh", "at": "8b", "volume": -12}]
}
```

- `song_start` is the song time heard first. `song_delay` (left out or 0 for none) is the
  seconds of silence in the reel before it, for example for a title in silence. That
  silence has no beats, so give cuts in it in seconds. The clips' own sound and sound
  effects are still heard there.
- `in` is seconds into the clip. `until` is where the shot ends in the reel, in seconds or
  as a beat such as `8b`.
- A shot can be `{"moment": "m7"}`: it starts where the moment starts and runs to its end,
  so the action plays out. Give `until` only to end on a beat after the moment ends, or
  when the user asks for a shorter shot. A keyed `speed` needs `until`.
- The `speed` of a shot or an inset can go down to 0.01 on any clip: the pictures that the
  clip lacks are made. A final takes a few seconds for each, and longer from a 4K clip. Keyed
  from 1 to 0.3 and back, it stretches one moment. Glitter on water, and thin things that cross
  fast, can smear: look at stills one frame apart. A shot or an inset played backwards stays at the
  slowest speed that the clip's own pictures allow.
- A clip filmed at a few pictures a second fewer than the reel shows some of them twice and stutters, and `build` doesn't warn of it. On draft stills one frame
  apart, every fifth picture twice means 24 in a reel of 30, every sixth 25. A `speed` of 1.25 or 1.2 then shows each once. Where people, a calm pace or the
  clip's own sound would suffer from hurrying, 0.95 makes the pictures in between.
- `why` says why the shot is there. The app shows it, and it helps the next change.
- `sound` is the level in dB of the clip's own sound. Left out, the clip is silent. Only the part of
  the clip that the shot uses plays. Give it to every shot whose storyboard shot in the pitch has a
  `sound`, and lower the song under it (`mix`, in `clip-sound.md`). A shot with keyed `speed` can't
  have `sound`: give it a steady speed.
- Where the plan has the song step back, fall silent or stop, key `song_volume` at the plan's times.
- `soft` puts the shot's own picture out of focus, to set it back behind a sharp inset or
  text. It is a part of the frame's height, 0 to 0.1, or keys with reel times inside the
  shot. What is drawn over the shot stays sharp, unlike under the `blur` effect.
- `steady` smooths the shake of a handheld shot. Both settings are required. `smoothing` is
  seconds of the reel, 0.1 to 5: more removes slower sway but follows the camera less.
  `edges` is what shows where the picture was moved: `zoom` enlarges the whole shot a fixed
  amount, `follow` enlarges it only as much as each moment needs, `black` leaves black edges.
  Start with `zoom`: the changing size of `follow` can look like the picture breathes in and
  out, so use it only when `zoom` cuts off too much, and with a much higher `smoothing`.
  The first render of a shot measures it once, and a new setting does not measure it again.
  The values are not tuned on badly shaky footage, so judge the draft. Leave `steady` out of a
  shot that is steady already or that pans on purpose, and of one taken from a moving vehicle
  or with things passing close by: there it can add shake.
- Lamps and LEDs that flicker are evened out by themselves in shots, insets and collage cells
  filmed at about 50 pictures a second or more, so leave `remove_flicker` out. Shots where the
  camera pans fast or follows something are left as filmed, because the background would show
  several times. If something fast still gets too soft, set `"off"`. If lamps still flicker, as
  in a clip of 30 pictures a second, give the seconds that each mean covers, such as `0.1`, and
  check on the draft that moving things don't show twice. Collage cells have no such setting.
  `pmag flicker c014 --start 12 --end 14` tells what is found in those seconds. Black bands of
  an LED screen that are in every picture can't be taken away: use another part of the clip.
- `"steady": {"hold": 12.4, "enlarge": 1.05}` holds the camera still instead: every picture is
  lined up with the one at 12.4 s of the clip, as if the phone had stood on a tripod there. Two
  parts of one clip held at the same moment show the place in the same spot, so a person from
  one can stand in the other (see the effects skill, **Clones**). Pick a moment near the middle of the parts: a
  part is refused if any of its pictures shows too little of what is seen at that moment. `enlarge`, 1 to 1.5, hides the black edges
  where the camera had moved away: raise it until none is left on the draft, and give all parts
  held together the same. It lines up what is far away. Things close to the camera still shift
  when it was carried along.
- `grade` and `zones` colour a shot, whole or only a part of it, such as a ray of light or
  everything around it. A `color-grader` subagent sets both and the look of the whole reel
  (the color-grader skill): give it the user's words, the plan's id and the workflow, and judge what it made. Grade
  before the first draft render, because a draft without its look can't be judged.
- `then` is how the shot goes into the next one: `{"transition": "<name>", "length": <seconds>,
  "settings": {...}}`, with a name from `pmag transitions`. Take the one the plan describes. Left out,
  it is a cut, and a `length` left out is the transition's default. All but `burn` and `dip` need spare
  footage on both sides of the cut, and `build` says how much is missing. The last shot can only cut
  or dip.
  `drops`, `silk`, `planet`, `tide`, `outlines`, `pass_light`, `dive`, `wall` and **Rises from
  behind** suit only some pairs of shots: read `joins.md` in the effects skill
  before you use one. `through` needs a whole object in one of the two shots: read
  `recipes/fly-through-something.md` there. `open_along_lines` needs a held shot with real lines
  that run out from a point: read `recipes/open-along-lines.md` there.
- Send only `clips`, or only `effects`, or only `mix`, to keep the other part as it is.
- `pmag effects <name>` and `pmag transitions <name>` give the settings, and what
  `shared_settings` names is explained in the list without a name. A setting
  marked `keyed` can move over time with keys.
- After its last key a setting stays still. Something that travels has its last key at the
  effect's `to`, unless it is meant to stop: a stop long before the end looks like a mistake.
- `pmag sample <name>` makes a short video of what a built-in effect or transition looks like.
  Look at it once at most.
- `build` saves nothing when a shot is wrong, and says what to fix. Its answer lists the
  `cuts` and the `bars`.

## Mask and blend

Every effect also takes `mask` and `blend`, inside its `settings`. `mask` is `{"matte": "tiles", "settings": {...},
"invert": false, "soft": 0}`: the effect shows only where a matte from `pmag transitions` is
white, and the matte opens over the effect's time, so a `wipe` mask wipes the effect on.
`soft` blurs the matte's edge, as a part of the frame's height; an inset's `matte` takes it
too, as a part of its box's height. `blend` is `normal`, or one of these to join what an effect that
draws (such as flat, paper, shape, path, text, overlay, grid, light_leak, flare, rain, gate, screen) adds to the shot: `add` or
`screen` to light it, such as a bright glint; `multiply` to darken it; `overlay` or
`soft-light` for contrast or a gentle tint; `lighten` or `darken` to keep the lighter or darker
of the two; `difference` to invert it where the drawing is bright, for a hit. On effects that
change the shot (erase, blur, glitch, rgb_split, zoom_blur, grain, flicker, tone, glow, rays, lens,
colour_map, mirror, pixelate, halftone, echo, step, tape) use normal: a blend changes little, or tints the shot grey. Masks cost render time, so try them on a draft first.

## Camera moves

`pmag motion <clip> --start <s> --end <s> --json` gives the camera moves of a clip, and the
`entry` and `exit` move of every shot in `pmag shots --json`.

- Cut on a `boundary`, where one move ends, and not in the middle of a pan or push.
- Join a shot that ends in a move to one that starts in the same direction: `pan_right` into
  `pan_right`, not into `pan_left`. A `static` shot can join any.
- Avoid `jolt`, unless it is the beat. Windows are not moved to boundaries for you: change
  `in` with `pmag edit trim`.
- Check a doubtful move with `pmag frames`.

## Moving inside a shot

A shot's `moves` are `[{"move", "settings"}]`, drawn in order inside its own picture.
`pmag moves frame` gives the settings: `zoom`, `x`, `y` (the centre of the view) and
`rotation`, each a number or keys. Keys' `at` is a time in the reel inside the shot.

- **Punch-in on the beat:** `{"move": "frame", "settings": {"zoom": [{"at": "3b", "value": 1}, {"at": "4b", "value": 1.3, "ease": "hold"}]}}` jumps to 1.3 on the beat at 4b.
- **Slow push:** `{"move": "frame", "settings": {"zoom": [{"at": 8.0, "value": 1}, {"at": 11.0, "value": 1.15}]}}` over the whole shot.
- A zoom below 1, a centre near an edge or a turn shows black past the picture. `build`
  lists those times in `warnings`: zoom in more there. It checks shots only, so look along the edges of an inset
  that is enlarged, turned or moved yourself. A move is never added for you.

## Footage over footage

An inset is a second clip on its own track over the shots, in `insets` next to `effects`.
It has `clip`, `in` (seconds, or `"follow"`), `from` and `to` (reel times or beats), a `box`
and, as on a shot, `speed`, `freeze`, `crops` and `moves`. `box` is `x` and `y` (the centre),
`width` and `height` (parts of the frame, so its shape is fixed), `scale`, `opacity` and `rotation` (degrees
clockwise). `x`, `y`, `scale`, `opacity` and `rotation` can be keys in reel times, and
`motion_blur` (0.5) smears a box along its keyed `x` and `y`. The clip fills the box around its
subject and is never stretched. Insets are over the shots and transitions, and effects such
as text are over the insets, unless their `settings` have `under_insets`. `grade` grades an inset alone, as on a clip; it does not take
the grade of a shot of the same clip, so repeat it where the two must match. For a cut-out from
another clip, `pmag scene-light <inset>` measures a `grade`, `pmag scene-sharpness <inset>` the `soft` for its box, and `shadow` with `ground` makes them stand there (see `cut-outs.md` of the effects skill). `fill` paints an
inset one flat colour, for a silhouette with a matte. `flash` `{}` starts an inset as a white shape for 0.04 s before it shows as itself
(`colour` and `seconds` change it). `paint` `{}`
draws a frozen inset by hand, over the shot or on a plain `canvas` (see the effects skill,
**Drawn, then real** (quick, over this shot)). No layout is built in: these are all just boxes.

- **Side by side:** two insets with `"box": {"x": 0.25, "y": 0.5, "width": 0.5, "height": 1}` and `"box": {"x": 0.75, "y": 0.5, "width": 0.5, "height": 1}`.
- **Top and bottom:** `"box": {"x": 0.5, "y": 0.25, "width": 1, "height": 0.5}` and the same with `"y": 0.75`.
- **Picture in a picture:** `{"clip": "c021", "in": 2.0, "from": "8b", "to": "12b", "box": {"x": 0.8, "y": 0.2, "width": 0.3, "height": 0.2}}`.
- **A pause:** play, then freeze with `follow`, so the clip stops on the frame where it was:
  `{"clip": "c030", "in": 4.0, "from": "8b", "to": "10b", "box": {"x": 0.75, "y": 0.5, "width": 0.5, "height": 1}}` and
  `{"clip": "c030", "in": "follow", "freeze": true, "from": "10b", "to": "12b", "box": {"x": 0.75, "y": 0.5, "width": 0.5, "height": 1}}`.
  The other inset keeps playing while this one holds.
- **Iris:** a `matte` makes the inset show only where a matte from `pmag transitions` is
  white, drawn in the inset's box over the inset's own time, so a `shape` circle opens the
  inset from a point and a `wipe` wipes it on. `invert` shows it where the matte is black:
  `{"clip": "c021", "in": 2.0, "from": "8b", "to": "10b", "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1}, "matte": {"matte": "shape", "settings": {"shape": "circle", "x": 0.5, "y": 0.4}}}`.
  The `noise` matte opens the inset through blotches like ink, or as a torn edge.
  `within` is a second matte that also limits the inset: it shows only where both are white.
  `"matte_over": "frame"` draws `matte` and `within` over the whole frame instead, with their
  places as parts of the frame, while the picture still fills the box. For a grid whose lines run
  over the whole frame and bend together, give each cell a box a little larger than the cell and
  the same line keys: the cells meet on the lines with no gap, and `outline` follows the lines.
  Such a box can move by `x` and `y` keys and reach outside the frame: the matte stays put on the
  frame while the box slides under it (see the effects skill, **Something lifts the scene** (something in one piece, such as a balloon)). It can't
  scale or turn by keys, and takes no `rotation` or `motion_blur`.
  The `subject` matte cuts objects out of the inset's own clip and shows the inset where they are, from the time each `lands`: a frozen `window` inset with it snaps the next shot in object by object (see the effects skill, **Snap-in**). Run `pmag cutouts` for each piece first and judge its sheet with `pmag check-cutout` (see the effects skill, `cut-outs.md`).
- **Block collage, clones, rectangles of the same shot:** with `"window": true` the clip is
  framed for the whole frame, as a shot is, and the inset shows only the part under its
  box, in the same place. With the shot's own clip and `in`, boxes pop in as cut-outs of the
  shot: `{"clip": "c021", "in": 2.0, "from": "8b", "to": "10b", "window": true, "box": {"x": 0.7, "y": 0.35, "width": 0.4, "height": 0.3}}`.
  Add a `tiles` matte to open a box tile by tile. A window can't have keyed `x`, `y` or
  `scale`, a `rotation` or `motion_blur`, and must lie inside the frame; `opacity` can still be keyed. A window is framed
  and follows its subject as a shot is, in fill and fit, but does not copy the shot's `moves`.
- **Blend:** `blend` on an inset joins its picture with what is under it, by the names of an
  effect's `blend` (see the effects skill, **Double exposure** and **Your own overlay clip**).
- **An inset that moves with its shot:** `"in_shot": true` makes the inset part of the picture of
  the shot that it is over for the longest, so a slide, push or zoom carries it along as that shot
  leaves or arrives. It can run past the cut only as long as the transition shows its shot. Without
  it the inset stays in place while the shots change under it.
- Fade an inset in or out with `opacity` keys. Send only `insets` to keep the shots as they are,
  and `"insets": []` to remove them. `pmag build --show insets` prints each inset's `out` in its clip.
- At most six insets can be on screen at the same time, a clip that is too short is refused
  with how much is missing. An inset can be `freeze`d or `reverse`d like a shot, with its
  sound backwards too.
- For more clips at once, use `collages`: a grid of `columns` × `rows` cells, each a clip
  filled around its subject, landing one by one or in groups (`order`, `together`,
  `spacing`, or a cell's own `lands`). Behind the cells it is black: `"background": null` shows
  the shot there until they land. A collage is silent and shows at most 48 cells at once.
  A cell with a `box` instead of a column and row goes anywhere, over others and past the
  frame's edge. With `until` a cell ends early, so another clip can take its place. Cells
  also take a `border`, a `flash`, `round` corners, a `soft` edge, or an `object` to show
  only that thing of their clip. `grows` makes each cell larger from when it lands, away from
  the point `around`; a keyed `scale` does it to the whole collage. With `behind` a cut-out
  person or thing stands in front of it all. See the effects skill, **Clip windows**.
  `pmag build --json` answers with `cells[].boxes`, each cell's box per format, so a `flat`
  flash or a `tone` can cover one cell or, with the area's box, the whole grid.
  Send only `collages` to keep the rest, and `"collages": []` to remove them.

- A photo is a clip like a video, always frozen from its one picture, so `in` is ignored.
  Leave out `speed`, `reverse`, `sound`, `clean`, `low_cut`, `voices`, `steady` and `in: follow`. A
  photo shot or inset can be any length. Automatic assembly leaves photos out: place them
  with `pmag build`.
- A GIF is a video clip without sound that plays once. For longer, place it again, or freeze
  it.

## Speech and captions

`pmag captions --json` gives what is said in the clips and by placed voices, with its time in
the reel. When you know the language that is spoken, give it: `--language en`. Clips in
`without_voice` were skipped. If someone does speak in one, run it again with
the same language and `--every-clip`. Show the words,
or any title, name or date, with the `text` effect: `pmag effects text` lists its settings.

## After building

1. `pmag sizes --json` if the edit has more than one format, and `pmag edit crop` where a
   subject is cut off. For a vertical reel of horizontal clips whose subject walks, try
   `pmag set framing.follow=true`: the crop then follows the subject second by second, at
   most `framing.follow_speed` of the picture per second of the reel (whatever the speed of
   the shot), with the subject's position averaged over `framing.follow_smoothing` seconds
   of the reel. A crop axis set by hand with `pmag edit crop --x/--y` stays put while the
   other axis follows, and fit mode has nothing to follow. Following applies to shots,
   reversed shots and insets (inside the inset's box), but not to frozen shots. The
   defaults come from a few clips, so look at a contact sheet of the draft
   (`pmag contact-sheet --draft`) to see that the subject stays in view, then change them.
   `--mode fit|fill` shows the whole picture or fills the format. `--behind
   black|blur|#1a1a1a` is what shows around a fitted shot (add `--mode fit` to a shot
   that fills); `framing.behind` and `framing.behind_blur` set it for all. Insets and
   collage cells take the same through `crops`. A fitted shot takes no `x`, `y` or
   `zoom`. `framing.fit_scale` makes fitted shots smaller, so that what is behind shows all
   round, `framing.fit_round` rounds their corners and `framing.fit_soft` softens their
   edge (see the effects skill, **Rounded frame**). To put a subject or a horizon at a
   set place and size, `pmag place` works out the crop.
2. Grade every shot and give the reel its look (color-grader), if that isn't done.
3. **Get the hard moves right before the first draft.** A hard move is any join that isn't a plain cut, mix or
   dip (a cut with short effects at it isn't plain), any cut-out that lands or leaves, the opening
   and the ending. Make and check their cut-outs first (effects, `cut-outs.md`). Skip this step for the rough drafts of explore: render those
   with `pmag draft --rough`.
   - `pmag draft` refuses a first draft until each such join and cut-out was drawn and a viewer saw it.
     Give the viewer's list with `pmag draft --viewed`; don't write one yourself.
     It doesn't check the opening and the ending, so draw them too.
     `pmag frames --edit` also makes missing cut-outs and lists them: judge each with `pmag check-cutout`.
   - Draw each one from the edit in one call, with no draft:
     `pmag frames --edit --start 4.2 --end 4.9 --count 16 --json; pmag frames --edit --start ...`,
     from just before it to just after, with a still every 0.05 s or closer. Send all the files to one fresh
     `viewer` (judge-draft), with no word about the plan.
   - Hold its list against the plan's words for that move. Fix every 6 and up that the plan doesn't ask
     for, and a move whose picture isn't the one in the plan, with `pmag build --changes`, and draw
     only those again for a new `viewer`. Note the revision first: when the new one is worse, go back to it.
   - A move that one change of settings doesn't fix is made the wrong way: choose another way to the same
     idea, not a third value.
4. `pmag draft --json`, then judge-draft. If the edit changes while your own render
   runs, or the user says stop, run `pmag render --cancel --json` and then render again if it
   is still wanted.
