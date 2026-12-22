---
name: tutorial
description: How to show how something is done, with screen recordings or drawn screens, zooms that follow typing, key taps and picked clips. Use when the video is a tutorial, an app demo, a how-it's-made or a behind-the-scenes, or when a clip is a screen recording.
---

# Tutorials and how it's made

The viewer should be able to do something, or understand something, that they couldn't before.
Everything on the screen serves that. The recipes named here are in the effects skill, under
**Screens and how it is made**.

## When these fit

- A tutorial, an app demo, a how-it's-made, or a short "here is how I did it" inside another
  reel: yes.
- A trip, a party, people, a mood: no. A window, a key tap or a "sped up" label there turns a
  memory into an advert. **Picked clips** can still suit such a reel, as a look at everything
  filmed before the best of it.
- Key taps only while the viewer sees typing. A zoom only onto what is being talked about.

## 1. Brief

Ask what the viewer should be able to do at the end, who they are, and what they know already.
Then get the steps in order and cut every one that the viewer doesn't need. Start with the
result, so they know why to stay, then show how.

## 2. What is on the screen

- Look at `pmag frames` of the whole recording before you use it. Names, faces, addresses, mail,
  messages, file paths, keys, passwords, maps and places can show for one frame only. Tell the
  user what you saw and where, and leave that part out unless they say it may stay. A crop or a
  zoom hides only what is outside it at every moment.
- With no recording, or one that shows too much, draw the screen: `pmag screens draw` makes a
  chat, a folder of clips or a timeline as a clip. Draw it about twice as wide as it shows, so
  that a zoom stays sharp.
- A drawing isn't a recording. Ask the user once how they want to tell viewers: in the post's
  caption, which keeps the video clean, or on the video, as the window's `title` or a small line.
  Suggest the caption, and don't add a label they didn't ask for. Give a drawing no numbers,
  names or replies that aren't true.
- Waiting that you cut or speed up gets a label (**Sped-up label**). If the wait is long, say how
  long it really took: a viewer who tries it will find out.

## 3. Build it

- Upright video, wide screen: show the recording as a **Floating window**, and zoom with
  `pmag edit typing <inset> --inset`. A recording that fills the frame: `pmag edit typing <clip>`.
- It must read on a phone. While someone reads, small text needs about 3% of the frame's height,
  so zoom until it has that. Let a line stay for as long as it takes to read it aloud.
- One zoom for each idea, then back out, so the viewer knows where they are. Two in a row with
  nothing between make people dizzy: `pmag edit typing` stays close when lines follow each other.
- Everything that moves arrives in the same way: one entrance, one speed, one accent colour.
- Taps are quiet, under the voice or the song, with two or three different key sounds so they
  don't sound like a machine. One firmer key for sending. No other clicks at the same time.
- Between the screens, show the real thing. The viewer came for the result, not the window.

## 4. Check it

- `pmag typing <clip> --json` finds typing by how the picture changes. A progress bar or a reply
  that streams in can look the same: check its times on `pmag frames`. If it found nothing,
  zoom by hand with `moves` or the box's keys.
- After `pmag edit typing`, look at the first key, the middle of the line and the send in the
  draft: the caret is in view, and the words are sharp.
- You can't hear the taps. Ask the user whether they are too loud.
- Watch it as someone who has never seen the app: is each step clear with the sound off?
