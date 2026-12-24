# The hidden magpie

An easter egg, off unless the user turns it on: in one scene of the video a black magpie
flies in from outside the picture, lands on a perch, looks around and, when there is time,
flies out. It is small, quick and soft with motion, one flat colour.
`pmag magpie --json` shows whether `hidden_in_videos` is on, and `placed`: where the cut has
one. Never offer it or turn it on unasked. When they ask for it, `pmag magpie --hide` is for
this video; add `--every-video` only when they say all their videos. `--no-hide` leaves it
out of the next render, with no rebuild.

While it is on, place one per video, no more, with the `magpie` effect
(`pmag effects magpie`), near the end of the work, when the shots are settled:

- Choose a real perch in the shot: the top of a rock, post, roof or railing, or a branch end.
  It needs clear sky, water or plain ground behind it, because black gets lost against
  branches, cars and dark buildings. Keep it off faces, titles and the shot's subject.
- `x` and `y` are the point its feet hold, read off a frame at the effect's start.
- It touches down within 0.75 s of the effect's start and, when it leaves, is gone within
  0.6 s of taking off. A short shot (1.2 s or more): it lands and stays. About 2.1 s or
  more: it sits for at least 0.7 s and flies out. A render that says it is too short names
  the seconds it needs.
- It moves only as its perch moves: a camera that pulls back or turns doesn't shrink or tilt
  it.
- Keep the effect inside the shot, unless `follow` is `none`. With the default `here` the
  perch moves with the picture around it.
- Vary the perch, `comes_from`, `sits` and `seed` from the earlier videos.
- Look at a sheet of the frames. The feet must be on the perch and nothing of the bird cut
  off or hidden behind something in front of it. Otherwise move it.
- If no shot suits, leave it out and say so.

In the draft message, say where it is in one line.
