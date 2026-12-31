# Colours that belong together

A palette is a few colours that come back through the whole video. It guides the grade, the choice between two
equally good shots, and the colours of titles and lines. It is optional: a video without one is graded as
`SKILL.md` says. Don't ask the user to choose one, and never wait for it.

## Find it in the clips

- `pmag colours --json` measures what the clips hold. `project` lists the strong and frequent colours first, with the
  `clips` that hold each, even a little. `clips` has each clip's own colours, where a dark blue still shows that `project`
  joined with black. Look at the clips too (`pmag highlights`): a number doesn't know a sky from a jacket.
- Take what is there, and see how it could belong together. Some ways: neighbours on the colour circle, opposites, one hue
  from dark to light, warm light against cool shade, soft and pale, earthy, glowing at night, or one strong colour in
  a quiet picture. Mix them, or find your own. They are ideas, not a menu.
- Most of the shots should carry it with little pushing. When they don't, use no palette, or one for a part of the video.
- When the user wants to choose, or asks for other colours, offer two or three that differ clearly. Say each in the
  words of what they filmed, such as "warm sand and blue sea", with the shots that carry it and those that don't.
  Never say complementary, analogous or hex. What they or their taste notes say about colour goes first.

Write the colours you are aiming for as `palette` in the pitch, at most six, with what each colour is for in `look`.

## Their choice in the brief

`colours` in the brief is what they chose: `warm_and_cool` is warm light against cool shade,
`soft_and_pale` is soft and pale, `one_bright_colour` is one bright colour in a quiet picture.
Which colours exactly comes from the clips. When they take it back (`claude_picks`, so the brief
names none), grade as suits the clips. When they ask in the chat for choices,
`pmag colours --choices --json` gives the ones these clips can carry.

## Grade towards it

1. Bring one strong shot to the palette. Then move each other shot from its own colours, with its own numbers. The same numbers
   on every shot look like a filter.
2. Move a colour with a zone that has a `key` on its hue, and `warmth` and `tint` in its grade: a blue sky goes towards teal
   with `warmth` up and `tint` down, green water with `warmth` down and `tint` up, green grass towards gold with both up. One zone
   turns a strong colour by about 10 to 15 degrees and a pale one by more, so don't plan on red leaves from green ones. A colour that
   should step back loses some `saturation`, not all: with a quarter or more left it still looks filmed.
3. Skin, white things, foam, clouds and food keep believable colours, whatever the palette.
4. A shot that doesn't carry it stays calm in its own colours, or gives its place to another. Never drop the strongest moment for its
   colours.

Look for these on the sheets:

- Leaves against the sky turn frosty when the sky's key catches them. Raise the low end of its `saturation`.
- A mask round an animal or a person glows in the colour of the ground. Quieten the ground by its hue first,
  then use the shape gently.
- Orange that is made lighter turns lemon. Take `saturation` down, `tint` up, and lift it less.
- In a quiet picture, all the greys lean the same way. One slate blue sky among warm greys is a second colour.
- Put all the shots side by side, small: they should look like one video, and the strongest colour should not jump.

## Titles and lines

Take them from the palette. Filmed colours are often too dull or too dark for letters: go lighter or darker within the
same hue until they are easy to read on every shot they cross.
