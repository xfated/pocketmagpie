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
  in `mix`) and `pmag captions` writes its words.
- Keep any treatment light, so that the voice stays clean. For the user's own
  recording, or for other settings than a style's, `pmag sounds treat <sound> --name <new>`
  makes a treated copy and keeps the original: `--low-cut` and `--high-cut` (Hz) trim the low and high
  sound, and `--room` (0 to 1, keep it low) adds a room's soft echo that fades over
  `--room-seconds` (0.2 to 3, default 0.7). Place the new sound, not the original. To change
  the treatment, treat the original again under another name.
- You can't hear it. Ask the user how it sounds: whether it is clean, the voice, the names
  and the level.
