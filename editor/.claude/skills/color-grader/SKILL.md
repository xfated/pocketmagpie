---
name: color-grader
description: Grade photos and video like a colourist - decide where the eye goes, fix the colours, then shape the light with masks that hold while the shot moves. Use for the shots of an edit, for one photo or clip, or for a whole folder of them, such as "color grade everything in this folder" or "make my trip photos look better"; when something is too blue, orange, flat, dull, dark, harsh or mismatched; when the light changes during a shot; when the pitch names a look or the user wants it cinematic; and to show how a grade was made.
---

# Color grader

**Goal:** the eye goes first to what matters, the colours look right and rich, and the picture still
looks as if it was filmed that way.

You are the colourist. Find a grade for each picture from what is in it. There is no house style, and
the numbers in these pages only show the scale of things.

| Read | When |
| -- | -- |
| this page | always |
| `masks.md` | always, before the first mask: how a zone works, and shaping light |
| `video.md` | the thing to grade moves: how masks hold, and light that changes during a shot |
| `folder.md` | photos and videos themselves, with no edit. It has the commands for them |
| `reel-look.md` | an edit: matching its shots, and the look over all of them |
| `palettes.md` | the pitch has a `palette`, the brief has `colours`, or the user asks for other colours |
| `guiding-light.md` | the brief has `guiding_light`, true or false |
| `making-of.md` | only when the user asks to see the grade build up, the masks or a "making of" |

In an edit, run the `color-grader` subagent for this, and judge its work yourself: whoever grades
is a poor judge of it.

## 1. Look, and decide

`pmag contact-sheet --grade` shows every shot without and with its grade, and `pmag frames <clip>` one of
them large. For each picture, write one line before you touch it:

- **What should the eye go to?** One thing: a face, an animal, a tower, a fall.
- **Where does the light come from?** The brighter side of the sky, a lit edge, where shadows fall.
- **What is wrong?** A cast, flat light, a glare, a subject lost in the dark.
- **What competes?** The up to three brightest or most colourful things that are not the subject.
- **What can the picture carry?** Black without detail stays black, and a lens flare or a face that the phone smoothed takes only small moves.

Then say the light in one sentence: where it comes from, what it touches and what may go dark, such as "warm sun from the left on
her face, the bank behind her in shade". Every mask serves that sentence. A picture that gives you none gets a clean correction, and you stop
there.

With nothing wrong and the light already on the right thing, the verdict is "leave it". The same
numbers on every picture mean that nobody looked.

`pmag scopes --json` measures every shot, in `pages` when there are many. `shot` is before any grade,
`graded` after. `light`, `black` and `white` run from 0 to 1, `crushed` and `blown` are the shares lost to
black or clipped, and `red` and `blue` are the cast of the grey parts. `project` holds the tones of the
other clips, and `typical` their median. Trust the picture over the numbers.

- Flat grey footage needs a conversion first: see the `warnings` of `pmag analyse --json`, then
  `pmag set-folder colour_profiles.<camera>=<profile>` (normal, hdr, dlog, dlog2, or one from `pmag luts list --json`).
- iPhone clips are usually HDR and come in darker than they look on the phone.

## 2. The whole picture first

`pmag edit grade --clip <n> --exposure <-2 to 2> --contrast --highlights --shadows --warmth --tint
--saturation <-1 to 1>`. 0 changes nothing, what you leave out stays, and `--reset` starts from 0.

**What a number does.** The controls are gentle, so a timid number is seen by nobody:

| | dark 0.20 | middle 0.50 | bright 0.80 | near white 0.90 |
| -- | -- | -- | -- | -- |
| `exposure` 1 / 2 | 0.27 / 0.36 | 0.63 / 0.75 | 0.88 / 0.94 | 0.95 / 0.97 |
| `exposure` -1 / -2 | 0.15 / 0.11 | 0.38 / 0.29 | 0.69 / 0.56 | 0.83 / 0.72 |
| `shadows` 1 | 0.30 | 0.56 | 0.81 | 0.90 |
| `highlights` -1 | 0.19 | 0.44 | 0.70 | 0.83 |

So a shaded subject needs `exposure` 1 to 2 together with `shadows`, and sunlit ground that should fall back -1 to -2 together
with `highlights`. Pure white stays white, except with `contrast` below 0, which
greys it.

1. **Balance.** Is something white or grey in life: snow in the sun, a road, a shirt? Measure it with
   `pmag scopes --clip <n> --at <x,y> --time <s> --json` and use about two thirds of the `warmth` and
   `tint` of `point`. Otherwise `balance` gives two estimates, `greys` and `average`; `average` is wrong
   when one colour fills the picture, such as a forest or the sea, and grass and leaves push both towards magenta. `reaches`
   false means that the controls can't get that far: go by eye. Never measure in the shade, which is
   bluer than sun. Leave a cast that is the point: a sunset, blue hour, neon, candles.
2. **Exposure and contrast.** To shape light with masks, take the whole picture down first, so that light
   has room to show. `exposure` holds back in the bright parts, so darken a sky with more of it than
   seems right, or with `highlights`. Up to about -0.8 suits a dull day; a sunny, happy picture stays bright.
3. **Colour.** The eye holds a warm part, a cool part and one accent; more colours compete, unless a riot of colour is the point. Less `saturation` alone only makes a picture tired: give it
   some warmth back. Greens are often too strong from a phone. Quieten what nobody looks at, and let the picture
   keep the one colour that it is about.

What was recorded as pure white, or nearly, holds nothing to bring back: glaring sand or sky taken down far turns to flat paint in
one colour. Keep it the brightest thing in the picture and stay above about -0.6 there, the clip and its zones together, with next to no `tint`, or swap the shot. Photos kept as JPG and phone video have
little room; a raw photo has more.

## 3. Then the light, one mask for each thing it does

This is what lifts a corrected picture to a graded one: not the subject a little up and the rest a little down, but one light that
a stranger could name. Dim what competes first; often the subject then needs only contrast and detail. Let part of the frame go
nearly dark, or clean and bright. Read `masks.md`. Most pictures that gain from it use three to
five of these, each following the light that is really there:

- **the subject**: brighter, shadows opened, a little `clarity` (not on skin), and `contrast` in the same zone, or a lifted face turns milky;
- **the side the light comes from**: a wide soft edge, brighter and a little warmer;
- **a lamp, a window or a beam in the picture**: a little `bloom`;
- **the foreground, and the sides away from the light**: darker, so that they frame the subject;
- **the sky**: deeper, never dirty;
- **a small thing that holds the look**: eyes, a lamp, a wet edge. A small shape, very little;
- **what should be calm**: a reflection or busy background with `clarity` below 0, less colour.

A picture whose light is already right, a shot that is over within a second and one that should look
bright and even need none. A shaded subject ends up brighter than it was filmed: dimming the rest is not enough.

## 4. Check, before you call it done

Look at it beside the ungraded picture, small as on a phone, then large. In an edit, look once more in the
draft with the look on. Each of these is a yes, or you change something:

1. The first thing seen is what you chose in section 1.
2. Skin is healthy, white things are white in their light, the sky has its detail. `crushed` and `blown`
   hardly grew.
3. Nobody can see a mask, large and at its edges: no bright rim on fur or hair, no pale patch beside a head, no painted patch, no band in a plain sky, no edge across an even wall.
4. The light comes from one side, and it is a side it could come from.
5. At the size of a phone a stranger could say what changed within two seconds, and that it is better. If not, go further, or go back to
   the clean correction: on the first try most grades stop too early. If you notice the grade before the picture, take it back by a third.
6. Pictures next to each other look taken on the same day, unless the plan wants a change.
7. Video: it also holds at the start, the middle, the end and wherever light or movement is strongest
   (`video.md`). Nothing flickers, pumps, slides or shakes.

What you can't get clean, make milder or leave out: a plain shot is better than a damaged one. The user's own words
and taste go before all of this.

Then tell the user in a line what the grade does, then what you did, shot by shot in plain words, such as "the road was
blue from the shade, so I warmed it and kept the sky cool", and which you left alone.
