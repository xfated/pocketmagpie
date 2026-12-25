# Making of

## 7. Show how it was made, only when asked

Do this when the user wants to see the grade build up, the masks or a "making of". It is never
part of a normal grade. Finish and judge the grade first, then
`pmag edit making-of <n> '<json>'` shows it on that clip; `null` takes it off. Three options,
each off until you ask for it, work alone or together:

- `steps`: the ungraded shot, then the clip's grade, then its zones one at a time.
- `outlines`: a thin line round each zone's shape or object just before it lands.
- `labels`: words for each step, taken from the `name` of each zone. Name the zones for the
  viewer: "sun in the mist", not "zone 2".

Give what the user named and no more: "build up the grade" is `{"steps": true}`, "show the
masks" is `{"steps": true, "outlines": {}}`, and a tutorial is `{"steps": true, "outlines": {}, "labels": {}}`.
A custom one, with thicker yellow lines, on beats: `{"steps": true, "outlines": {"line": 0.004, "colour": "#ffd60a"}, "start": "2 beats", "every": "1 beat"}`.

- A key alone has no outline. Give such a zone a loose shape when its outline should show.
  A shot with `moves` or `steady` can't have outlines.
- The last step lands at `start` + zones × `every` seconds, both 0.7 by default. Leave about
  `every` more of the shot after it, so that it is seen. With a song, use whole beats, on a shot that starts on a beat.
- **Hold, then play** is the clearest: put the clip in the reel twice, with the same `in`,
  `grade` and `zones`. The first has `"freeze": true` and the making-of, the second plays the
  finished shot. For a moving build-up, use one long, calm shot.
- One or two shots make the point. On every shot of a reel it gets slow.
- Judge it on `pmag frames --draft`, with one frame inside each step: a step that changes
  nothing you can see is a zone to make stronger or to take out.
