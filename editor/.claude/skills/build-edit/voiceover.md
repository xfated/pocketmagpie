# Voiceover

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
  in `mix`, then its depth by `over_song`: `clip-sound.md`) and `pmag captions` writes its words.
- Keep any treatment light, so that the voice stays clean. For the user's own
  recording, or for other settings than a style's, `pmag sounds treat <sound> --name <new>`
  makes a treated copy and keeps the original: `--low-cut` and `--high-cut` (Hz) trim the low and high
  sound, and `--room` (0 to 1, keep it low) adds a room's soft echo that fades over
  `--room-seconds` (0.2 to 3, default 0.7). Place the new sound, not the original. To change
  the treatment, treat the original again under another name.
- You can't hear it. Ask the user how it sounds: whether it is clean, the voice, the names
  and the level.

## A track that is someone talking

A recording of someone talking can arrive where songs do.

- **How to tell:** `pmag songs listen <name>` hears Speech, `pmag songs lyrics <name>` gives
  sentences and not verses, and there are few or no beats. These are guesses, so ask the owner
  when it isn't clear. A track that `pmag sounds list` already has needs no cutting.
- **Why it is no song:** a mix stretches its parts to one beat. Speech has none, so people
  would hear it dragged or rushed. Placed over the song, it keeps its own speed.
- **Take the spoken part** of a kept song with `pmag sounds extract <song> --from-song --start
  <s> --end <s> --name <name>`, up to 10 minutes. Cut in the pauses that the lyric times show. If
  music follows the speech, end before it, or two songs play at once.
- **Place it** with `"voice": true` and the dip from `clip-sound.md`.
  Recordings differ in loudness, so read `over_song` in `pmag sound-levels` and set the level
  from it.
- Let what is said meet what is seen. Leave out the clips' own speech under it, as two voices
  at once are not understood.
