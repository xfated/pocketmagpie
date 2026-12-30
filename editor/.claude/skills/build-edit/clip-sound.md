# A clip's own sound and the song under it

- `sound_before` and `sound_after` (with `sound`, in seconds of the reel or beats such as
  `"2 beats"`) make J and L cuts: the shot's own sound starts that long before its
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
- Strangers' voices in a sound you want: `clean` and `low_cut` don't take them out. Use other seconds, another
  clip, or, where the user can approve a download, a recording of the same thing (`pmag sounds find`) under the
  picture that makes it, or let the song cover them.
- `low_cut` (40 to 300 Hz, with `sound`) cuts the clip's own sound below that frequency.
  For the rumble of a car or the inside of a train, start at 200, unless that sound is part
  of the moment: then leave it in. Tell the user which you chose. For wind, start at 120, and
  ask the user how it sounds. Where `pmag sound-timeline` hears `wind_noise`, wind is
  blowing on the microphone: start with `low_cut` and `clean`, and if the user still hears a
  roar, leave that shot's sound out.
  `wind` alone can be worth keeping. `wind` in the same seconds as `wind_noise` is the
  microphone.
- `mix` is `{"song_volume": ..., "song_muffled": ..., "duck": {...}}`. `song_volume` is the song's
  level in dB (-60 to 6), a number or keys `[{"at": "9b", "value": -12}]` in reel time: lower it by
  hand for a line of speech. A level holds before the first key and after the last, and glides
  between keys, so silence takes four, such as `[{"at": 8.6, "value": 0}, {"at": 8.7, "value": -60},
  {"at": 9.5, "value": -60}, {"at": 9.52, "value": 0}]`. The finished video is brought to its
  loudness with one gain for the whole, so silence stays silent, and a quiet clip heard alone stays
  quiet: raise its `sound`. `duck` is `{"threshold", "ratio", "attack", "release", "lead"}` and
  lowers the song by itself while the clips' own sound, or a placed sound with `"voice": true`, is
  loud. It follows loudness only, so wind ducks the song as much as speech does: on a windy shot,
  lower `song_volume` with keys under the speech instead. Send `"mix": {}` to clear it. `lead` (0 to
  2 s, default 0) starts the dip up to that long before the sound, and keeps the song low across
  pauses shorter than that. With a slow attack, a lead also makes the dip about 5 dB deeper: raise
  `threshold` if the song gets too quiet. Attack 0.05 with release 0.5 and no lead sounded abrupt.
  `attack` 1.5, `release` 1.5 and `lead` 0.5 sounded great under one voice, so start near them.
  That is the timing only. Where no line has to be heard clearly, a steady lower `song_volume`
  is enough.
- **How far the song goes down** is a choice apart from the timing. The viewer hears a line once,
  with no second try, and a song hides words long before it drowns them. `over_song` in
  `pmag sound-levels --json` is how many dB a voice is over the song while words are heard. 8 was
  too loud a song for the owner. `to_fix` names less than `checks.song_near_voice`.
  - Set the voice's own level first (`volume`, or `sound` of the shot). The dip follows that
    level, so a quieter voice also lowers the song less: at `ratio` 4, 1 dB less voice costs
    about 1.75 dB of the gap.
  - Then read `over_song` and move `threshold`: at `ratio` 4, 4 dB lower gives about 3 dB more.
    Measure again, it needs no render. A threshold from another edit fits only a recording as
    loud as that one.
  - A steady lower `song_volume`, or keys under the line, works as well, and is calmer where
    people talk most of the time or wind would drive the dip.
  - Give more room when the song is sung there, as two sets of words compete. Words that are
    only colour, such as a laugh or a call across a market, can sit closer: that is a reason to
    leave the entry.
  - Shots are measured once `pmag captions` has listened to them. Insets aren't measured: set a
    talking one like a talking shot.
- `song_muffled` (0 to 1, a number or keys in reel time) is the song as heard under water or
  behind a door: at 1 nothing above `muffled_above` (200 to 2000 Hz, default 500) is left. The
  clips' sound and the sound effects stay clear:
  `"mix": {"song_muffled": [{"at": 9.0, "value": 1}, {"at": 9.4, "value": 0}]}`
