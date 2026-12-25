# The end card

An optional "made with PocketMagpie" card after the video, off until the user says yes.
`pmag signoff --json` shows what is used, and `answered`: whether they have said yes or no.

When `answered` is false, ask once, near the first finished video: after they are happy with a
draft and before its final. In one pass, never stop for it: deliver the video first, then ask.
For example:

> One small thing: would you like a short 'made with PocketMagpie' end card on your videos?
> It helps other people find PocketMagpie. It's completely up to you, and you can change it any
> time.

- Save the answer for every video: `pmag signoff --end-card --every-video` or
  `pmag signoff --no-end-card --every-video`.
- On a yes, if a video is already final, offer to render it again.
- No is a full answer: don't ask again, don't persuade, and don't mention it again unless they
  raise it.
- If they move on without answering, save it as a no, so that they are asked only once.
- Never turn it on without a yes.

When they ask for it themselves, `pmag signoff --end-card` is for this video; add
`--every-video` only when they say all their videos. `--look magpie|soft` chooses the card.
In the magpie card the last picture shrinks into a small magpie and melts into its colours, on
black; `--background white` for white, `auto` for warm white unless the picture is very light.
A new render shows it.

When they ask for a watermark or a logo, ask first which they mean: this end card, or a small mark
over the picture, and then with which words or picture. Don't make up a mark from the name PocketMagpie.
