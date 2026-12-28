# When the picture moves

A grade that looks right on one frame can fail on the next. Three things move: the camera, the subject and
the light.

## Masks that hold

- `follow` of a shape: `scene` moves with the camera (the default: the ground, a sky, a building), `inside` with what is in it (a
  person, a boat), `none` stays on the screen (dirt on the glass, a side that is always darker).
- `inside` drifts on a thing smaller than a twentieth of the picture's width, and on one that turns or is covered. Use an
  `object` there, or a key within a loose shape that covers all the places it goes to, with `follow` `none`.
- A subject that changes its pose, such as an animal that turns, takes two shapes with `inside`, one drawn on each pose. While it
  turns, `amount` goes from 1 to 0 on the first and from 0 to 1 on the second, and
  the same for what is graded around it, or the ground pulses.
- When the camera pans, draw a sky or a side far past the picture, to -1 and 2, or it runs out.
- A `key` picks anew on every frame, so it can't slide. But it grows and shrinks as the light changes, and
  shimmers on grass, leaves, water and grain: give it more `soft`, and stay mild.
- `lost` above 0.1 on the sheet means that a shape lost its place while its zone was on. Draw it at another `at`, near the middle of the shot,
  or use a key or an object.
- Small bright masks, such as eyes, only where they hold on every frame. A lit spot that slides off an eye is worse than none.

- **A pan** from one thing to another: a fast one is blur in the middle, and no mask is seen there. Grade the calm stretch at each end for what the eye should go to, and let `amount` take
  one over from the other during the pan.

## Light that changes during the shot

From shade into sun, out of a cave, a cloud, a phone that brightens or changes its white balance by itself. Look at the shot
with `pmag frames <clip> --count 8` and ask at each end: is one grade right for both?

- **Often it is.** Walking out into the light is the story: keep it, and choose the grade for the part that matters most. Try this first.
- **Think of what the change should feel like.** Coming out of the dark should open up: never let the way out end darker than it was filmed.
- **When one end fails**, such as a face lost at the start or a sky that burns at the end, give a zone keys in `amount`.
  `at` is the second of the clip's own footage, as in `pmag frames`, so it stays right when the shot is trimmed or slowed. Without `key`, `shape` and `object`, a zone
  with keys is the whole picture. What both ends share goes in the clip's own grade, and each zone holds only
  what its end needs on top: `[{"name": "inside the cave", "amount": [{"at": 6.0, "value": 1}, {"at": 9.5, "value": 0}], "grade": {"exposure": 0.6, "shadows": 0.3}}, {"name": "out in the sun", "amount": [{"at": 7.0, "value": 0}, {"at": 9.5, "value": 1}], "grade": {"exposure": -0.5, "highlights": -0.4}}]`
- Any mask takes `amount` too: a face that is lifted only while it is in the shade.
- **Follow the light, a little later and slower than it changes.** Start the keys where the light starts to change in the frames and end them where it settles. A change with
  no reason in the picture is seen as a mistake.
- Two to four keys, one direction at a time, and rarely quicker than a second unless the light itself jumps. Never chase the light frame by
  frame: that is what pumps. Lamps that flicker are for `pmag flicker`, not for keys.

## Look at it moving

- `pmag contact-sheet --grade --clip <n> --count 6 --json`: the mask stays on its thing in every column. A zone with keys says
  how much of it is on.
- Then the shot itself after `pmag draft`: `pmag frames --draft --start <s> --end <s> --count 24 --json` over each stretch where
  the light changes, a mask moves fast or something crosses it. Next to each other, the frames change as evenly as the ungraded ones.
- What you see jump, slide or pulse, fix in this order: a softer edge, a milder grade, another way of picking, no mask.
