# Sounds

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
- Their levels are already set by role, so start at `volume` 0, lower under a voice
  and for a transition's whoosh or swish.

## Sound kinds

`pmag sounds kinds --json` lists every kind with what it is for, its own length, its longest
and whether it loops. A kind that loops is a bed: make it once and place it back to back. It
also lists the recordings (`recordings`).

| Group | For | Kinds |
|---|---|---|
| motion and hits | a change in the picture: a cut, a landing, a small detail | `whoosh`, `swish`, `riser`, `rising_ring`, `whine`, `reverse_swell`, `hit`, `thump`, `boom`, `whoomp`, `tick`, `click`, `blip`, `pop`, `shutter`, `sparkle`, `ting`, `glitch` |
| cinematic | trailer weight: builds, big arrivals, falls, tension | `impact`, `braam`, `sub_drop`, `downer`, `drone`, `tonal_riser`, `reverse_cymbal`, `ping`, `sting`, `heartbeat`, `whip`, `ringing` |
| vlog and retro | jokes, on-screen text and prices, rewinds, old film and tape looks | `beep`, `scratch`, `tape_stop`, `rewind`, `typing`, `cash_register`, `buzzer`, `static`, `projector`, `vinyl`, `clock`, `shimmer`, `chime` |
| nature and people | the sound of the place, water, weather, birds and insects, a crowd's applause | `rain`, `thunder`, `waves`, `wind`, `crickets`, `drip`, `applause`, `birds`, `stream`, `waterfall`, `underwater` |

- `blip` once for each tile or piece as it switches on, at the same moment, near -6; `whine`
  during a push in or a moving map, near -22; `rising_ring` from the loudest moment of a
  whoosh, near -22. They are pure high tones, so louder soon hurts, and a phone speaker may
  play them faintly.
- Stack sounds for a big moment, as trailer editors do: a build that ends on the cut, a hit
  on it for the attack and a `sub_drop` under it for weight. Give each a job and turn the
  lower layers down; two sounds in the same band only blur each other.
- A `braam` or a `sting` is big because it is rare: a second one in a reel takes the weight from both. `buzzer`, `scratch` and
  `cash_register` are jokes, and fall flat unless the footage makes the joke too.
- `pan` on a sound follows the picture: -1 is left, 0 (left out) the middle, 1 right, and
  `[from, to]` moves it over its whole length. A whip or a car that crosses the frame goes the
  way the picture moves; a small detail sits to its side of the frame at about 0.3 to 0.5.
  Never pan a deep hit or a bed. A phone in the hand plays nearly mono, so nothing may
  depend on it.
- `beep` and `buzzer` are steady full tones, far louder than the other kinds at the same
  `volume`: start near -14.
- For places, weather, water, fire, birds and insects, use a recording, not a made sound:
  `pmag sounds find campfire`, then `pmag sounds get recorded:fireplace --name fire`. There are recordings of
  birds, a stream, a fireplace, crickets, wind, a boat, a coffee shop, rain, rain with
  thunder, thunder and waves; search online for cicadas. The made `rain` sounds
  like static. Offline, or when no download is wanted, use a made sound and say so.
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
