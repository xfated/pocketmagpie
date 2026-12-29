---
name: motion-styles
description: Choose how titles, lines and pictures move in a video, from five motion styles with a recipe each, and keep to it. Use when the plan leaves open how titles, labels, pictures or lines move, and when the user finds the text or graphics stiff, plain or dated.
---

# Motion styles

A motion style is one way of moving that a whole video keeps: how fast things come, how they
stop and how they leave. Choose it in the pitch, name it in the pitch's `look` ("Motion:
Quiet, because ...") and build everything that moves with it.

## Choose

What the plan or the taste notes say comes first. The table shows uses that worked. What the video is
about decides, not which style looks most impressive.

| Style | What the viewer sees | Suits | Needs | Not when |
| -- | -- | -- | -- | -- |
| **Quiet** | Letters fade up slowly, one after another. A hairline grows, then parts and opens the next shot. Nothing bounces | Slow or tender songs, landscapes, weddings, looking back, films with few words | Shots held 2 s or longer, one title at a time, calm space behind it | Shots under 1 s, jokes, a hard beat |
| **Snap** | One huge word on a shot flies in, passes its place a little, stops, and leaves with the push into the next shot | Sport, cars, city, hype, a hook, songs with hard hits | Words of one or two syllables that say what the shot does (yours to write, shown in the pitch), a strong beat, spare footage on both sides of each cut | Tender or sad moments, sentences, faces that the word would cover |
| **Tactile** | Pictures land on a surface like prints on a table, turn as they stop and lie a little crooked. Letters bounce in | Friends, family, food, pets, birthdays, trip memories, anything warm and playful | Three to six pictures that read when small, and a calm shot as the table | Serious or elegant briefs, wide views that need the whole screen |
| **Precise** | Full-width panels slide in on one curve, with thin gaps, small labels and numbers, then leave together | Lists, days, places, routes, before and after, architecture, products, how-to | Three or more things of one kind, or two or three pairs of before and after, shots that work as wide strips, steady footage | A single story moment, emotion, shaky footage |
| **One line** | One drawn stroke crosses the shot, underlines the title, gathers into a dot and opens the next shot from it | A journey, a story told in one thread, an opening or a change of chapter | A calm area for the stroke, and one accent colour that shows against both shots | Busy shots, many cuts a bar, more than about three uses in a video |

When two fit:

- The song wins over the subject: a car in slow evening light is Quiet, a lake cut to a hard
  beat is Snap.
- Then the material: many pictures of equal weight lean to Tactile when they are memories, and
  to Precise when they are items.
- A soft or mid-tempo song decides nothing by itself: go by the material and the story.
- Still two? Take the one that needs less on screen.

**No style** can be right. A video with no text or graphics needs none, and one small caption
or a name needs only a plain fade. A title is worth a style when the video opens, turns or ends
on it. A full sentence, such as something a person said, fades in whole or line by line,
also in Quiet. A look that the user showed or saved in taste comes before
this table: write "Motion: the user's own captions", and let nothing move in a way they ruled out,
pictures included. For each new video choose again from its own brief,
and when the user's last video had the same style, check that this one really asks for it.

## Keep to it

- One style per video. Two ways of stopping, such as a bounce in one title and a slow fade in
  the next, look like two templates. A big change of part can go calmer or stronger inside the
  same style.
- The style is for the few places where something has to move: the opening, a change of part,
  the end, or the same label on each place. A set of 25 pictures
  lands only a few at a time in one or two places.
- One font, or two that build-edit's `words-and-graphics.md` allows, one accent colour and one set of times mostly make a whole video look like one hand made it. The fonts in the
  recipes only show the kind of letter that suits the style: choose from `pmag fonts`.
- What moves has a reason to come from where it comes from: the way the camera goes, the side
  the next shot enters, the line that it underlines.

## Movement that looks made, not default

What mostly makes it so, in any style:

- **Settle only what has weight.** `"ease": {"settle": 0.1}` passes the end by a tenth of the move and
  comes back. Snap, Tactile and One line use it, 0.05 to 0.15 for long moves and up to 0.3 for a
  small one, such as a nudge or a dot. Quiet and Precise never do: use
  `[0.16, 1, 0.3, 1]` for letters, and `[0.76, 0, 0.16, 1]` for panels.
- **Fly along a curve.** For a bird, a plane or a sticker that moves through three or more points,
  give `x` and `y` keys at the same times with `"ease": "smooth"`: it passes every point with no
  corner, swinging a little wide in a sharp turn. `y` keys of 0.8, 0.3, 0.8 are a throw. A round loop
  needs 8 points and then the first again.
- **Leave faster than you came.** `out_time` is about half of `in_time`, with
  `"out_ease": "cubic-in"`.
- **Overlap.** Start the next letter, line or picture before the last one has stopped: a `gap` of
  0.03 to 0.06 s for letters. `trail` lets turn and size follow a little after the position.
- **Blur what is fast.** `"motion_blur": 0.5` on `text`, `shape` and an inset's `box`, on moves
  of about a third of the frame or more. Slow moves don't need it.
- **Come from outside or from behind something.** With `fade` false, start off the frame
  (`from_x`, `from_y` of 0.6 or more) or use `reveal_in`. Otherwise the piece pops up in the
  middle of the picture.
- **Don't freeze.** A title that is held keeps a very small drift, such as `spacing` keys from 0 to 0.03.

## Build it

Read only your style's section in [recipes.md](recipes.md): a recipe that `pmag build` reads, how
its times hang together and what to look at in the draft. When the style needs something the footage doesn't have,
go back to the table instead of forcing it.
