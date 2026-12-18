---
name: build-edit
description: Turn the chosen pitch into exact shots, transitions, effects and sounds with `pmag build`. Use once the user has picked a pitch, and for any change bigger than one edit command.
---

# Building the edit

## Two ways in

Read the chosen pitch first with `pmag pitch show <id> --json`.

- **Let the app cut, then adjust.** `pmag set vibe=<vibe> length=<seconds> formats=<name>`,
  then `pmag assemble --json`. Change single clips with `pmag edit swap`, `pmag edit trim`,
  `pmag edit move`, `pmag edit speed`, `pmag edit hero` and `pmag edit crop`.
- **Give the exact edit.** `pmag build` alone prints the current edit. Change it and send it
  back whole with `pmag build '<json>' --json`.

## The edit

The values here are made up. Only the keys are fixed.

```json
{
  "song_start": 12.0,
  "clips": [
    {"clip": "c004", "in": 1.2, "until": "8b", "why": "opens on the wave",
     "steady": {"smoothing": 1.0, "edges": "zoom"},
     "then": {"transition": "mix", "length": 0.5}},
    {"clip": "c011", "in": 0.0, "until": "16b", "speed": 0.5, "sound": -12,
     "then": {"transition": "dip", "length": 1.0}}
  ],
  "effects": [{"effect": "fade", "from": 0, "to": 1.0, "settings": {"way": "in"}}],
  "sounds": [{"sound": "whoosh", "at": "8b", "volume": -6}]
}
```

- `in` is seconds into the clip. `until` is where the shot ends in the reel, in seconds or
  as a beat such as `8b`.
- A shot can be `{"moment": "m7", "until": "8b"}`: it starts where the moment starts.
- `why` says why the shot is there. The app shows it, and it helps the next change.
- `sound` is the level in dB of the clip's own sound. Left out, the clip is silent.
- `clean` (1 to 40, with `sound`) is the dB of noise taken out of the clip's own sound
  before its level. You cannot listen, so ask the user how a draft sounds.
- `low_cut` (40 to 300 Hz, with `sound`) cuts the clip's own sound below that frequency.
  For wind and traffic rumble, start at 120, and ask the user how it sounds.
- `mix` is `{"song_volume": ..., "duck": {...}}`. `song_volume` is the song's level in dB
  (-60 to 6), a number or keys `[{"at": "9b", "value": -12}]` in reel time: lower it by hand
  for a line of speech. `duck` is `{"threshold", "ratio", "attack", "release"}` and lowers
  the song by itself while the clips' own sound is loud. It follows loudness only, so wind
  ducks the song as much as speech does: on a windy shot, lower `song_volume` with keys
  under the speech instead. Send `"mix": {}` to clear it. No value is measured on real
  speech yet, so choose with the user.
- `steady` smooths the shake of a handheld shot. Both settings are required. `smoothing` is
  seconds of the reel, 0.1 to 5: more removes slower sway but follows the camera less.
  `edges` is what shows where the picture was moved: `zoom` enlarges the whole shot a fixed
  amount, `follow` enlarges it only as much as each moment needs, `black` leaves black edges.
  The first render of a shot measures it once, and a new setting does not measure it again.
  The values are not tuned on badly shaky footage, so judge the draft. Leave `steady` out of a
  shot that is steady already or that pans on purpose, and of one taken from a moving vehicle
  or with things passing close by: there it can add shake.
- `then` is how the shot goes into the next one. Left out, it is a cut. `mix` and `reveal`
  need spare footage on both sides of the cut, and `build` says how much is missing. The last
  shot can only cut or dip.
- Send only `clips`, or only `effects`, or only `mix`, to keep the other part as it is.
- `pmag effects <name>` and `pmag transitions <name>` give the settings. A setting marked
  `keyed` can move over time with keys.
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
`width` and `height` (parts of the frame, so its shape is fixed), `scale` and `opacity`. `x`,
`y`, `scale` and `opacity` can be keys in reel times. The clip fills the box around its
subject and is never stretched. Insets are over the shots and transitions, and effects such
as text are over the insets. No layout is built in: these are all just boxes.

- **Side by side:** two insets with `"box": {"x": 0.25, "y": 0.5, "width": 0.5, "height": 1}` and `"box": {"x": 0.75, "y": 0.5, "width": 0.5, "height": 1}`.
- **Top and bottom:** `"box": {"x": 0.5, "y": 0.25, "width": 1, "height": 0.5}` and the same with `"y": 0.75`.
- **Picture in a picture:** `{"clip": "c021", "in": 2.0, "from": "8b", "to": "12b", "box": {"x": 0.8, "y": 0.2, "width": 0.3, "height": 0.2}}`.
- **A pause:** play, then freeze with `follow`, so the clip stops on the frame where it was:
  `{"clip": "c030", "in": 4.0, "from": "8b", "to": "10b", "box": {"x": 0.75, "y": 0.5, "width": 0.5, "height": 1}}` and
  `{"clip": "c030", "in": "follow", "freeze": true, "from": "10b", "to": "12b", "box": {"x": 0.75, "y": 0.5, "width": 0.5, "height": 1}}`.
  The other inset keeps playing while this one holds.
- Fade an inset in or out with `opacity` keys. Send only `insets` to keep the shots as they are,
  and `"insets": []` to remove them. `pmag build` prints each inset's `out` in its clip.
- At most three insets can be on screen at the same time, a clip that is too short is refused
  with how much is missing. An inset can be `freeze`d or `reverse`d like a shot, with its
  sound backwards too.

## Speech and captions

`pmag captions --json` gives what is said, with its time in the reel. Show it, or any title,
name or date, with the `text` effect: `pmag effects text` lists its settings. Run `pmag fonts`
first, because `font` must be an installed name.

## Text presets

Starting points for the settings of a `text` effect. Add `words`, `font`, `size` and `colour`,
which have no default. Every value can be changed, and none is used unless you choose it.
The times must fit inside the effect's length, or the render says how long it needs to be.

- Words rising one by one: `{"piece": "word", "gap": 0.15, "in_time": 0.4, "from_y": 0.04, "ease": "power3"}`
- A title that fades in, holds, then slides up and out: `{"in_time": 0.6, "out_time": 0.6, "from_y": 0.03, "to_y": -0.03}`
- A line typed letter by letter: `{"piece": "letter", "gap": 0.05, "fade": false}`
- An arched title with an outline: `{"curve": 90, "outline": 0.03, "spacing": 0.1}`
- A caption near the bottom: `{"y": 0.85, "size": 0.04, "shadow": 0.6, "in_time": 0.2, "out_time": 0.2}`

## Flat colour scenes

The `flat` effect fills the frame, or a box of it, with one colour: `pmag effects flat`. Put it
under a `text` effect for a colour scene with large type, and key its `x`, `width` or `opacity`
to wipe a bar across or flash a colour on the beat. Combine it with the `frame` move on the
shot under it for a fast camera move. Nothing here is a style: the colours, times and keys are
yours to choose.

## After building

1. `pmag sizes --json` if the edit has more than one format, and `pmag edit crop` where a
   subject is cut off. For a vertical reel of horizontal clips whose subject walks, try
   `pmag set framing.follow=true`: the crop then follows the subject second by second, at
   most `framing.follow_speed` of the picture per second of the reel (whatever the speed of
   the shot), with the subject's position averaged over `framing.follow_smoothing` seconds
   of the reel. A crop axis set by hand with `pmag edit crop --x/--y` stays put while the
   other axis follows, and fit mode has nothing to follow. The defaults come from a few clips, so look at a contact
   sheet of the draft (`pmag contact-sheet --draft`) to see that the subject stays in
   view, then change them.
2. `pmag render --draft --json`, then judge-draft.
