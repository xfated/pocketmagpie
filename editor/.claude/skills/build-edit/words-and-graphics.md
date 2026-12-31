# Words and graphics

## Choosing fonts

`font` is a name from the font set, such as `Montserrat Black`, or an installed font. Run
`pmag fonts <mood, kind, language or paid name> --json`, such as `pmag fonts cursive --json`.
A search that finds many answers with names by kind and the moods to narrow it by.

- One font for titles and one for captions and small text make a video look like one hand made it. A third mostly looks like an accident,
  unless changing fonts is the idea. `pairs` lists fonts that go together. Another
  style of the same family counts as the same font. Keep them for the whole video and note
  them. Leave a font whose `use` says "only when asked" unless the user asks for that look.
- Words have class when they look made for this video, so ask what it feels like, from its footage, its song and its
  motion style, not from habit, and what a designer with good taste would do there. Quiet, thin
  letters can be right for a slow evening and lifeless in a silly one; fat, bouncing letters the other way round. Letters look comical when their
  mood fights the picture's, and cheap when they look like an accident: badly drawn, squeezed in, a little off.
- Where words sit is part of the picture. They can run along a road, a horizon or a roof edge, lie on or behind a thing, rest in empty sky, or
  stand in the middle. A place convinces when a viewer sees why the words are there: along a line, they share its angle and depth (`angle`,
  `tilt_x`, `tilt_y`, `curve`) and stay with it while the camera moves. In the effects skill, **Words on a surface** lays words
  down, **Call-out** ties a name to a thing and **Title behind something** puts words behind one.
- The eye catches a small miss at once: words nearly in the middle, or nearly on a line, look like a mistake, while words clearly
  elsewhere look chosen. So measure on a still once they have landed: the space on both sides of a centred line, or the gap and angle to the line they follow. Read each letter there too: one that has lost its foot can make another word. A centred line that builds slowly, word by word, sits off the middle until its last word
  is there; it can come in whole, or show each word alone in the middle (`one_at_a_time`).
- Cursive: one to three words, large, in mixed case. Never all capitals or letter-spaced (it
  breaks the joins), no `piece: letter`, and not for spoken captions.
- Thin fonts, most cursive ones too, get lost over snow, leaves, rock and other busy or
  bright footage. Put them over a dark or calm area, or pick a heavier one, such as
  Yellowtail for cursive. Check in `pmag frames` that every word is readable at the size of a phone.
- In an upright video, the app it is posted in draws its own buttons and caption over the picture, mostly
  low down and on the right. Keep words clear of them and of faces.
- Captions: a `sans` or `rounded` font, or Barlow Condensed.
- Other languages: pick a font whose `languages` lists it, or missing letters fall back to
  another font. French, German, Spanish and the like are listed as `Western European`; Polish,
  Czech, Turkish and the like as `Central European`.
- `thick` fonts suit glass, text mattes with footage inside, and hollow letters.
- If the user names a paid font, find it by name and say in one line which free one you use
  instead. An installed copy can be used if the user's licence allows it.
- For a font in `not_fetched`, run `pmag fetch-fonts "<name>"`. Without a name it skips the
  large ones, mostly Chinese, Japanese and Korean (up to 15 MB each).

## Text presets

Starting points for the settings of a `text` effect. Add `words`, `font`, `size` and `colour`,
which have no default. Every value can be changed, and none is used unless you choose it.
When the video has a motion style (motion-styles), its recipe and its times come first.
The times must fit inside the effect's length, or the render says how long it needs to be.

- Words rising one by one: `{"piece": "word", "gap": 0.15, "in_time": 0.4, "from_y": 0.04, "ease": "power3"}`
- A title that fades in, holds, then slides up and out: `{"in_time": 0.6, "out_time": 0.6, "from_y": 0.03, "to_y": -0.03}`
- A title with weight, each word passing its place a little and settling, then leaving faster than it came: `{"piece": "word", "gap": 0.05, "in_time": 0.5, "out_time": 0.25, "from_y": 0.6, "to_y": -0.7, "ease": {"settle": 0.1}, "trail": 0.04, "from_turn": 6, "fade": false, "motion_blur": 0.5}`
- A line typed letter by letter: `{"piece": "letter", "gap": 0.05, "fade": false}`
- A masked title, the words rising from behind the edge of their own line: `{"piece": "line", "gap": 0.1, "in_time": 0.4, "out_time": 0.3, "reveal_in": "up", "reveal_out": "up", "fade": false}`
- A title tracked in, its letters spreading while it holds (give `at` as reel times inside the effect): `{"spacing": [{"at": 2.0, "value": -0.05}, {"at": 4.0, "value": 0.25, "ease": "cubic-out"}], "in_time": 0.3}`; keep it short or small enough to fit at its widest
- A label on a plate: `{"plate": "black", "plate_opacity": 0.7, "plate_corner": 0.2, "plate_in": 0.3, "plate_out": 0.3}`
- A highlighter wiped on behind each line once the words are read: `{"plate": "#ffd400", "plate_for": "line", "plate_height": 0.4, "plate_delay": 1, "plate_in": 0.5}`; break the lines with `\n`
- A counter (the number goes where the words say {number}; give `at` as reel times inside the effect): `{"words": "{number} km", "number": [{"at": 2.0, "value": 0}, {"at": 4.0, "value": 12.4, "ease": "cubic-out"}], "decimals": 1}`
- Digits that spin and land one after another, each passing its place a little (for names and countdowns see **Rolling into place** in Title reveal): `{"words": "2026", "piece": "letter", "gap": 0.5, "roll": {"through": "digits", "bounce": 0.3}}`
- An arched title with an outline: `{"curve": 90, "outline": 0.03, "spacing": 0.1}`
- Liquid Glass letters that the shot shows through: `{"glass": true}`, and over busy footage softer: `{"glass": true, "glass_frost": 0.022, "glass_tint": 0.16}`; choose the font as for any text; `colour`, `colour_to` and `outline` show only as strongly as `glass_tint`; pick a thick, rounded font and a large size
- A caption near the bottom: `{"y": 0.85, "size": 0.04, "shadow": 0.6, "in_time": 0.2, "out_time": 0.2}`

## Motion graphics

Moving graphics are made from general effects, layered in the order they are listed: `flat`
fills the frame or a box with one colour, `shape` draws a box or an ellipse that can move,
grow, turn, draw itself on with `sweep` or be only a line, `paper` lays a sheet with torn
edges under words or round a picture, `path` draws a line through any
points (straight or curved, closed or filled, with arrows or dots, dashes and a hand-drawn
wobble, drawing itself on with `draw_to`), `text` brings words in and out,
and `overlay` places a picture from `pmag pictures`. `pmag effects shape` gives its
settings. Its `width` and `height` are parts of the frame's height, so a circle stays round
in every format, and `anchor` is the point that stays put while it grows. Key numbers with
reel times, as in the recipes below. `motion_fps` on `shape` and `path`, such as 12, holds each
picture for stepped motion. Combine them with the `frame` move on the shot under
them for a fast camera move.

These recipes are starting points, not styles: change the words, colours, places, sizes and
times to fit the reel, or build something else from the same effects.

- A lower third, a name on a plate that fits it, wiped on with the words rising out of it. Keep a lower third on screen long enough to read it twice: `[{"effect": "text", "from": 2.0, "to": 5.5, "settings": {"words": "Name", "font": "Inter SemiBold", "size": 0.035, "colour": "black", "x": 0.3, "y": 0.82, "plate": "white", "plate_corner": 0.2, "plate_in": 0.4, "plate_out": 0.4, "delay": 0.3, "in_time": 0.3, "out_time": 0.2, "reveal_in": "up", "reveal_out": "down", "fade": false}}]`
- A logo sting, a ring that draws itself on and grows while the logo pops in: `[{"effect": "shape", "from": 0, "to": 1.5, "settings": {"shape": "ellipse", "fill": false, "line": 0.01, "colour": "white", "width": [{"at": 0, "value": 0.2}, {"at": 1.5, "value": 0.5, "ease": "cubic-out"}], "height": [{"at": 0, "value": 0.2}, {"at": 1.5, "value": 0.5, "ease": "cubic-out"}], "sweep": [{"at": 0, "value": 0}, {"at": 0.6, "value": 1, "ease": "cubic-in-out"}], "opacity": [{"at": 1.0, "value": 1}, {"at": 1.5, "value": 0}]}}, {"effect": "overlay", "from": 0.4, "to": 2.0, "settings": {"picture": "logo", "width": [{"at": 0.4, "value": 0.01}, {"at": 0.7, "value": 0.3, "ease": [0.3, 1.6, 0.6, 1]}], "fade_in": 0.2}}]`
- A clock wipe to a colour scene with large type: `[{"effect": "shape", "from": 3.0, "to": 6.0, "settings": {"width": 2, "height": 2, "colour": "#111111", "sweep": [{"at": 3.0, "value": 0}, {"at": 3.5, "value": 1, "ease": "cubic-in-out"}]}}, {"effect": "text", "from": 3.5, "to": 6.0, "settings": {"words": "DAY TWO", "font": "Anton", "size": 0.12, "colour": "white", "piece": "letter", "gap": 0.04, "in_time": 0.2, "from_y": 0.05}}]`
- A dot that beats in a corner: `[{"effect": "shape", "from": 8.0, "to": 10.0, "settings": {"shape": "ellipse", "x": 0.88, "y": 0.08, "colour": "#ff3000", "softness": 0.01, "width": [{"at": 8.0, "value": 0.03}, {"at": 8.5, "value": 0.05, "ease": "hold"}, {"at": 9.0, "value": 0.03, "ease": "hold"}, {"at": 9.5, "value": 0.05, "ease": "hold"}], "height": [{"at": 8.0, "value": 0.03}, {"at": 8.5, "value": 0.05, "ease": "hold"}, {"at": 9.0, "value": 0.03, "ease": "hold"}, {"at": 9.5, "value": 0.05, "ease": "hold"}]}}]`
