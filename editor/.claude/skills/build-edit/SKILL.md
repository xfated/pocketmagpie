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
- `steady` smooths the shake of a handheld shot. Both settings are required. `smoothing` is
  seconds of the reel, 0.1 to 5: more removes slower sway but follows the camera less.
  `edges` is what shows where the picture was moved: `zoom` enlarges the whole shot a fixed
  amount, `follow` enlarges it only as much as each moment needs, `black` leaves black edges.
  The first render of a shot measures it once, and a new setting does not measure it again.
  The values are not yet measured on real clips, so judge the draft, and leave `steady` out
  of a shot that is steady already or that pans on purpose.
- `then` is how the shot goes into the next one. Left out, it is a cut. `mix` and `reveal`
  need spare footage on both sides of the cut, and `build` says how much is missing. The last
  shot can only cut or dip.
- Send only `clips`, or only `effects`, to keep the other part as it is.
- `pmag effects <name>` and `pmag transitions <name>` give the settings. A setting marked
  `keyed` can move over time with keys.
- `build` saves nothing when a shot is wrong, and says what to fix. Its answer lists the
  `cuts` and the `bars`.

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

## After building

1. `pmag sizes --json` if the edit has more than one format, and `pmag edit crop` where a
   subject is cut off.
2. `pmag render --draft --json`, then judge-draft.
