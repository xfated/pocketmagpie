# The "made with PocketMagpie" sign-off

An optional short card after the video, off until the user says yes. `pmag signoff --json`
shows what is used, and `answered`: whether they have said yes or no.

When `answered` is false, ask once, near the first finished video: after they are happy with a
draft and before its final. In one pass, never stop for it: deliver the video first, then ask.
For example:

> One small thing: would you like your videos to end on a short 'made with PocketMagpie' card?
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
`--every-video` only when they say all their videos. `--look magpie|soft` chooses the card
and `--background auto|white|black` what is behind the magpie. A new render shows it.
