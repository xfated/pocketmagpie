---
name: build-edit
description: Turn the chosen pitch into exact shots, transitions, effects and sounds with `pmag build`. Use once the user has picked a pitch, and for any change bigger than one edit command.
---

# Building the edit

With a reference in the brief, read follow-reference first: it says what to take from it. With
`exactly`, that is the cuts, the caption times, the words, the font and the style.

Read `pmag picks list --json` first, and keep to the user's ticks (pmag-driver, **Ticks**).
Tick each clip you add, with why, and untick each you take out.

## Two ways in

Read the chosen pitch with `pmag pitch show <id> --json`. Set its part of the song and its
length, `pmag set song.start=<s> length=<s>` (and `song.delay`), because beats, reel times and
lyric words count from there. If pinned clips of an older edit block that, `pmag edit unpin
--all` first. Then read the song's `changes` with `pmag song --json`.

Place the changes first: a cut on each one's `beat`, or on its `reel` seconds
when `beat` is null, unless the pitch holds a shot through it. Then fill the parts between. A
change without `reel` comes before the part of the song you use. In a stretch that `no_beats`
lists, there are no beats to cut on: use a change or the start of a lyric's word, never a round
number of seconds.

- **Let the app cut, then adjust.** `pmag set vibe=<vibe> length=<seconds> formats=<name>`,
  then `pmag assemble --json`. Change single clips with `pmag edit swap`, `pmag edit trim`,
  `pmag edit move`, `pmag edit speed`, `pmag edit hero` and `pmag edit crop`.
- **Give the exact edit.** `pmag build '<json>' --json`, or `pmag draft '<json>' --json` to see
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
     "steady": {"smoothing": 1.0, "edges": "zoom"},
     "then": {"transition": "mix", "length": 0.5}},
    {"clip": "c011", "in": 4.0, "until": "16b", "speed": 0.5, "sound": -12,
     "sound_before": "1 beat", "sound_fade_in": 0.3,
     "then": {"transition": "dip", "length": 1.0}}
  ],
  "effects": [{"effect": "fade", "from": 0, "to": 1.0, "settings": {"way": "in"}}],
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
  fast, can smear, and a zone, an inset's cut-out, an erased thing or words behind a person
  can trail: look at stills one frame apart. A shot or an inset played backwards stays at the
  slowest speed that the clip's own pictures allow.
- `why` says why the shot is there. The app shows it, and it helps the next change.
- `sound` is the level in dB of the clip's own sound. Left out, the clip is silent. Only the
  part of the clip that the shot uses plays. Give it to every shot whose storyboard shot in
  the pitch has a `sound`, and lower the song under it (`mix` below). A shot with keyed
  `speed` can't have `sound`: give it a steady speed.
- `sound_before` and `sound_after` (with `sound`, in seconds of the reel or beats such as
  `"2 beats"`) make J and L cuts (craft): the shot's own sound starts that long before its
  picture, or carries on that long after it, in sync with its own picture. It can pass over
  a whole short shot, such as a silent one between two with sound, but not the ends of the
  reel. Both count from the cut, also under a `mix`, which blends pictures and not sounds. The
  clip needs that much more footage there, and `build` says how much it has. Check what is
  heard in that footage with `pmag sound-timeline`. After the build, `pmag captions` gives
  the lines heard: one that starts or ends exactly where the shot's sound does is probably
  cut off, though its text shows the whole line, so move that end into a pause.
- `sound_fade_in` and `sound_fade_out` (with `sound`, same units) fade the shot's own sound
  at the ends of what is heard. A sound of a place that starts or stops with no cut in the
  picture sounds like a mistake without one; speech needs only a very short one. Where
  two shots' sounds overlap, fade one out as the other comes in, and never overlap two lines
  of speech.
- `clean` (1 to 40, with `sound`) is the dB of noise taken out of the clip's own sound
  before its level. You cannot listen, so ask the user how a draft sounds. On two ordinary
  talking clips no strength made an audible difference, so use it only when the user hears
  noise or `pmag sound-timeline` hears `wind_noise`.
- `low_cut` (40 to 300 Hz, with `sound`) cuts the clip's own sound below that frequency.
  For the rumble of a car or the inside of a train, start at 200, unless that sound is part
  of the moment: then leave it in. Tell the user which you chose. For wind, start at 120, and
  ask the user how it sounds. Where `pmag sound-timeline` hears `wind_noise`, wind is
  blowing on the microphone: start with `low_cut` and `clean`, and if the user still hears a
  roar, leave that shot's sound out.
  `wind` alone can be worth keeping. `wind` in the same seconds as `wind_noise` is the
  microphone.
- `mix` is `{"song_volume": ..., "duck": {...}}`. `song_volume` is the song's level in dB
  (-60 to 6), a number or keys `[{"at": "9b", "value": -12}]` in reel time: lower it by hand
  for a line of speech. `duck` is `{"threshold", "ratio", "attack", "release", "lead"}`
  and lowers the song by itself while the clips' own sound, or a placed sound with
  `"voice": true`, is loud. It follows loudness only, so wind
  ducks the song as much as speech does: on a windy shot, lower `song_volume` with keys
  under the speech instead. Send `"mix": {}` to clear it. `lead` (0 to 2 s, default 0) starts
  the dip up to that long before the sound, and keeps the song low across pauses shorter than
  that. With a slow attack, a lead also makes the dip about 5 dB deeper: raise `threshold`
  if the song gets too quiet. Attack 0.05 with release 0.5 and no lead sounded abrupt.
  `attack` 1.5, `release` 1.5 and `lead` 0.5 sounded great under one voice, so start near
  them. Where no line has to be heard clearly, a steady lower `song_volume` is enough.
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
- `"steady": {"hold": 12.4, "enlarge": 1.05}` holds the camera still instead: every picture is
  lined up with the one at 12.4 s of the clip, as if the phone had stood on a tripod there. Two
  parts of one clip held at the same moment show the place in the same spot, so a person from
  one can stand in the other (see the effects skill, **Clones**). Pick a moment near the middle of the parts: a
  part is refused if any of its pictures shows too little of what is seen at that moment. `enlarge`, 1 to 1.5, hides the black edges
  where the camera had moved away: raise it until none is left on the draft, and give all parts
  held together the same. It lines up what is far away. Things close to the camera still shift
  when it was carried along.
- `grade` and `zones` colour a shot, whole or only a part of it, such as a ray of light or
  everything around it. Use the grade skill for both, and for the look of the whole reel: grade
  before the first draft render, because a draft without its look can't be judged.
- `then` is how the shot goes into the next one. Left out, it is a cut, and a `length` left
  out is the transition's default. All but `burn` and `dip` need spare footage on both sides of the
  cut, and `build` says how much is missing. The last shot can only cut
  or dip.
  `drops`, `silk`, `planet`, `tide`, `outlines`, `pass_light`, `dive`, `wall` and the rising
  peak recipe suit only some pairs of shots: read `joins.md` in the effects skill
  before you use one. `through` needs a whole object in one of the two shots: read
  `recipes/fly-through-an-object.md` there. `open_along_lines` needs a held shot with real lines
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
  lists those times in `warnings`: zoom in more there. A move is never added for you.

## Footage over footage

An inset is a second clip on its own track over the shots, in `insets` next to `effects`.
It has `clip`, `in` (seconds, or `"follow"`), `from` and `to` (reel times or beats), a `box`
and, as on a shot, `speed`, `freeze`, `crops` and `moves`. `box` is `x` and `y` (the centre),
`width` and `height` (parts of the frame, so its shape is fixed), `scale`, `opacity` and `rotation` (degrees
clockwise). `x`, `y`, `scale`, `opacity` and `rotation` can be keys in reel times, and
`motion_blur` (0.5) smears a box along its keyed `x` and `y`. The clip fills the box around its
subject and is never stretched. Insets are over the shots and transitions, and effects such
as text are over the insets, unless they have `under_insets`. `grade` grades an inset alone, as on a clip; it does not take
the grade of a shot of the same clip, so repeat it where the two must match. For a cut-out from
another clip, `pmag scene-light <inset>` measures a `grade`, `pmag scene-sharpness <inset>` the `soft` for its box, and `shadow` with `ground` makes them stand there (see `cut-outs.md` of the effects skill). `fill` paints an
inset one flat colour, for a silhouette with a matte. `flash` `{}` starts an inset as a white shape for 0.04 s before it shows as itself
(`colour` and `seconds` change it). `paint` `{}`
draws a frozen inset by hand, over the shot or on a plain `canvas` (see the effects skill,
**Sketch, then pop**). No layout is built in: these are all just boxes.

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
  frame while the box slides under it (see the effects skill, **Balloon lifts the scene**). It can't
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
  also take a `border` and a `flash`, and a keyed `scale` grows the whole collage slowly
  from the middle (see the effects skill, **Clip windows**).
  `pmag build --json` answers with `cells[].boxes`, each cell's box per format, so a `flat`
  flash or a `tone` can cover one cell or, with the area's box, the whole grid.
  Send only `collages` to keep the rest, and `"collages": []` to remove them.

- A photo is a clip like a video, always frozen from its one picture, so `in` is ignored.
  Leave out `speed`, `reverse`, `sound`, `clean`, `low_cut`, `steady` and `in: follow`. A
  photo shot or inset can be any length. Automatic assembly leaves photos out: place them
  with `pmag build`.
- A GIF is a video clip without sound that plays once. For longer, place it again, or freeze
  it.

## Voiceover

- Ask whose voice it is before you make one: the user's own recording, or a generated voice.
  For their own, ask them to record it and run `/sounds add <file>` in the `pmag` pane.
- For a generated one, ask which voice and style, or suggest one. The voices are `emma` (the
  default) and `isabella` (British women), `heart` and `bella` (American women), `george`
  (British man), `michael` and `fenrir` (American men); `pmag sounds voices --json` lists them
  with the styles' settings. `pmag sounds say "<text>" --name <name> --voice <voice> --style
  <style>` makes the sound. `plain` (the default) is the voice as it is. `announcer` is a
  two-note chime and then the voice as in a station hall, all in one sound, with the words
  1.35 s in. `--speed` (0.5 to 2), `--chime` and `--no-chime` change the style. It speaks
  English only. The voices are the model's own fixed set, and there is no way to
  copy someone's voice with them. If the voice model is missing, ask the user before
  `pmag models fetch voice`, a download of several hundred MB.
- The answer's `lines` say where each sentence starts and ends inside the sound, so a shot or
  a title can meet it. A line break in the text is a longer pause than a full stop.
- A place name or other name can come out wrong: respell it as it sounds in the text, and
  write it right in any title. Write short forms out (Saint Kilda, not St. Kilda). Put a name that a title shows in a sound of its own, so that
  you can place it to land on the title. A second announcer sound takes `--no-chime`.
- Place it in `sounds` with `"voice": true`, so that the song is ducked under it (set `duck`
  in `mix`) and `pmag captions` writes its words.
- Keep any treatment light, so that the voice stays clean. For the user's own
  recording, or for other settings than a style's, `pmag sounds treat <sound> --name <new>`
  makes a treated copy and keeps the original: `--low-cut` and `--high-cut` (Hz) trim the low and high
  sound, and `--room` (0 to 1, keep it low) adds a room's soft echo that fades over
  `--room-seconds` (0.2 to 3, default 0.7). Place the new sound, not the original. To change
  the treatment, treat the original again under another name.
- You can't hear it. Ask the user how it sounds: whether it is clean, the voice, the names
  and the level.

## Speech and captions

`pmag captions --json` gives what is said in the clips and by placed voices, with its time in
the reel. Show it, or any title,
name or date, with the `text` effect: `pmag effects text` lists its settings.

## Choosing fonts

`font` is a name from the font set, such as `Montserrat Black`, or an installed font. Run
`pmag fonts <mood, kind, language or paid name> --json`, such as `pmag fonts cursive --json`.
A search that finds many answers with names by kind and the moods to narrow it by.

- Decide from the mood and the footage, not habit. At most two fonts in a video: one for
  titles, and one for captions and small text. `pairs` lists fonts that go together. Another
  style of the same family counts as the same font. Keep them for the whole video and note
  them. Leave a font whose `use` says "only when asked" unless the user asks for that look.
- Cursive: one to three words, large, in mixed case. Never all capitals or letter-spaced (it
  breaks the joins), no `piece: letter`, and not for spoken captions.
- Thin fonts, most cursive ones too, get lost over snow, leaves, rock and other busy or
  bright footage. Put them over a dark or calm area, or pick a heavier one, such as
  Yellowtail for cursive. Check in `pmag frames` that every word is readable at the size of a phone.
- Captions: a `sans` or `rounded` font, or Barlow Condensed.
- Other languages: pick a font whose `languages` lists it, or missing letters fall back to
  another font. French, German, Spanish and the like are listed as `Western European`; Polish,
  Czech, Turkish and the like as `Central European`.
- `thick` fonts suit glass, text mattes with footage inside, and hollow letters.
- If the user names a paid font, find it by name and say in one line which free one you use
  instead. An installed copy can be used if the user's licence allows it.
- For a font in `not_fetched`, run `pmag fetch-fonts "<name>"`. Without a name it skips the
  large ones, mostly Chinese, Japanese and Korean (up to 15 MB each).

## Text presets

Starting points for the settings of a `text` effect. Add `words`, `font`, `size` and `colour`,
which have no default. Every value can be changed, and none is used unless you choose it.
When the video has a motion style (motion-styles), its recipe and its times come first.
The times must fit inside the effect's length, or the render says how long it needs to be.

- Words rising one by one: `{"piece": "word", "gap": 0.15, "in_time": 0.4, "from_y": 0.04, "ease": "power3"}`
- A title that fades in, holds, then slides up and out: `{"in_time": 0.6, "out_time": 0.6, "from_y": 0.03, "to_y": -0.03}`
- A title with weight, each word passing its place a little and settling, then leaving faster than it came: `{"piece": "word", "gap": 0.05, "in_time": 0.5, "out_time": 0.25, "from_y": 0.6, "to_y": -0.7, "ease": {"settle": 0.1}, "trail": 0.04, "from_turn": 6, "fade": false, "motion_blur": 0.5}`
- A line typed letter by letter: `{"piece": "letter", "gap": 0.05, "fade": false}`
- A masked title, the words rising from behind the edge of their own line: `{"piece": "line", "gap": 0.1, "in_time": 0.4, "out_time": 0.3, "reveal_in": "up", "reveal_out": "up", "fade": false}`
- A title tracked in, its letters spreading while it holds (give `at` as reel times inside the effect): `{"spacing": [{"at": 2.0, "value": -0.05}, {"at": 4.0, "value": 0.25, "ease": "cubic-out"}], "in_time": 0.3}`; keep it short or small enough to fit at its widest
- A label on a plate: `{"plate": "black", "plate_opacity": 0.7, "plate_corner": 0.2, "plate_in": 0.3, "plate_out": 0.3}`
- A highlighter wiped on behind each line once the words are read: `{"plate": "#ffd400", "plate_for": "line", "plate_height": 0.4, "plate_delay": 1, "plate_in": 0.5}`; break the lines with `\n`
- A counter (the number goes where the words say {number}; give `at` as reel times inside the effect): `{"words": "{number} km", "number": [{"at": 2.0, "value": 0}, {"at": 4.0, "value": 12.4, "ease": "cubic-out"}], "decimals": 1}`
- An arched title with an outline: `{"curve": 90, "outline": 0.03, "spacing": 0.1}`
- Liquid Glass letters that the shot shows through: `{"glass": true}`, and over busy footage softer: `{"glass": true, "glass_frost": 0.022, "glass_tint": 0.16}`; choose the font as for any text; `colour`, `colour_to` and `outline` show only as strongly as `glass_tint`; pick a thick, rounded font and a large size
- A caption near the bottom: `{"y": 0.85, "size": 0.04, "shadow": 0.6, "in_time": 0.2, "out_time": 0.2}`

## Motion graphics

Moving graphics are made from general effects, layered in the order they are listed: `flat`
fills the frame or a box with one colour, `shape` draws a box or an ellipse that can move,
grow, turn, draw itself on with `sweep` or be only a line, `paper` lays a sheet with torn
edges under words or round a picture, `path` draws a line through any
points (straight or curved, closed or filled, with arrows or dots, dashes and a hand-drawn
wobble, drawing itself on with `draw_to`), `text` brings words in and out,
and `overlay` places a picture from `pmag pictures`. `pmag effects shape` gives its
settings. Its `width` and `height` are parts of the frame's height, so a circle stays round
in every format, and `anchor` is the point that stays put while it grows. Key numbers with
reel times, as in the recipes below. `motion_fps` on `shape` and `path`, such as 12, holds each
picture for stepped motion. Combine them with the `frame` move on the shot under
them for a fast camera move.

Every effect also takes `mask` and `blend`. `mask` is `{"matte": "tiles", "settings": {...},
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

These recipes are starting points, not styles: change the words, colours, places, sizes and
times to fit the reel, or build something else from the same effects.

- A lower third, a name on a plate that fits it, wiped on with the words rising out of it. Keep a lower third on screen long enough to read it twice: `[{"effect": "text", "from": 2.0, "to": 5.5, "settings": {"words": "Name", "font": "Inter SemiBold", "size": 0.035, "colour": "black", "x": 0.3, "y": 0.82, "plate": "white", "plate_corner": 0.2, "plate_in": 0.4, "plate_out": 0.4, "delay": 0.3, "in_time": 0.3, "out_time": 0.2, "reveal_in": "up", "reveal_out": "down", "fade": false}}]`
- A logo sting, a ring that draws itself on and grows while the logo pops in: `[{"effect": "shape", "from": 0, "to": 1.5, "settings": {"shape": "ellipse", "fill": false, "line": 0.01, "colour": "white", "width": [{"at": 0, "value": 0.2}, {"at": 1.5, "value": 0.5, "ease": "cubic-out"}], "height": [{"at": 0, "value": 0.2}, {"at": 1.5, "value": 0.5, "ease": "cubic-out"}], "sweep": [{"at": 0, "value": 0}, {"at": 0.6, "value": 1, "ease": "cubic-in-out"}], "opacity": [{"at": 1.0, "value": 1}, {"at": 1.5, "value": 0}]}}, {"effect": "overlay", "from": 0.4, "to": 2.0, "settings": {"picture": "logo", "width": [{"at": 0.4, "value": 0.01}, {"at": 0.7, "value": 0.3, "ease": [0.3, 1.6, 0.6, 1]}], "fade_in": 0.2}}]`
- A clock wipe to a colour scene with large type: `[{"effect": "shape", "from": 3.0, "to": 6.0, "settings": {"width": 2, "height": 2, "colour": "#111111", "sweep": [{"at": 3.0, "value": 0}, {"at": 3.5, "value": 1, "ease": "cubic-in-out"}]}}, {"effect": "text", "from": 3.5, "to": 6.0, "settings": {"words": "DAY TWO", "font": "Anton", "size": 0.12, "colour": "white", "piece": "letter", "gap": 0.04, "in_time": 0.2, "from_y": 0.05}}]`
- A dot that beats in a corner: `[{"effect": "shape", "from": 8.0, "to": 10.0, "settings": {"shape": "ellipse", "x": 0.88, "y": 0.08, "colour": "#ff3000", "softness": 0.01, "width": [{"at": 8.0, "value": 0.03}, {"at": 8.5, "value": 0.05, "ease": "hold"}, {"at": 9.0, "value": 0.03, "ease": "hold"}, {"at": 9.5, "value": 0.05, "ease": "hold"}], "height": [{"at": 8.0, "value": 0.03}, {"at": 8.5, "value": 0.05, "ease": "hold"}, {"at": 9.0, "value": 0.03, "ease": "hold"}, {"at": 9.5, "value": 0.05, "ease": "hold"}]}}]`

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
   edge (see the effects skill, **Rounded frame**).
2. Grade every shot and give the reel its look (grade), if that isn't done.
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

## Make it again on new footage

For a video of this folder that has a recipe (`pmag recipe list`), `pmag recipe apply
<video> --json` makes a draft of the new footage with the recipe's song, settings, effects,
sounds, mix, transitions and moves, and never makes a final. For a recipe from another
folder, ask the user to run `pmag recipe apply <path>`. It lays the recipe on the cut that
assemble makes for this footage; the instructions list the shots that were picked by hand.
Use `--dry-run` first to see the steps and instructions.

1. Tell the user what was `dropped` and why: a drop is an effect, sound, transition or
   move that had no place on this footage. An effect that ran to the end of the old reel
   runs to the end of the new one; nothing else was moved to fit.
2. Each `instructions` entry is a choice the recipe tied to its own footage: `rule` says
   what it was, `original` has the values (shot, in, out, speed, why, reel times). The shot
   ids are those of the recipe's folder, so never reuse them. Find a shot of this footage
   that fits the rule from the notes and moments (study-clips, and look only once), and
   place it at the same reel times with `pmag edit swap` or `pmag edit trim`. Insets and
   collage cells have no edit command: re-pick them with `pmag build`, which changes
   several parts at once (start from the edit that `pmag build` prints).
3. Render a draft and use judge-draft. For a final, run `pmag render --final` when the user asks.
