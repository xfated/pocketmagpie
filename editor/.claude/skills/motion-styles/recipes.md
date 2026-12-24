# Recipes for the motion styles

Each recipe is a small edit of its own that starts at 0, for a vertical video. Move its times to
their place in the reel, put your own clips in, and add its `effects` and `insets` to those the edit
already has, with `insert` changes of `pmag build --changes`: a whole list replaces the old one. Change the words and colours, and set numbers such as a `y` or a point from your own sheets.

## Quiet

`{"clips": [{"clip": "c001", "in": 0, "until": 2.5, "then": {"transition": "reveal", "length": 1.0, "settings": {"matte": {"matte": "band", "settings": {"angle": 90, "y": 0.5, "ease": "cubic-in-out"}}}}}, {"clip": "c002", "in": 1.0, "until": 5.0}], "effects": [{"effect": "shape", "from": 1.0, "to": 2.96, "settings": {"colour": "white", "height": 0.0016, "width": [{"at": 1.0, "value": 0}, {"at": 2.0, "value": 0.6, "ease": "cubic-in-out"}], "y": [{"at": 2.0, "value": 0.5}, {"at": 2.96, "value": 0, "ease": "cubic-in-out"}]}}, {"effect": "shape", "from": 1.0, "to": 2.96, "settings": {"colour": "white", "height": 0.0016, "width": [{"at": 1.0, "value": 0}, {"at": 2.0, "value": 0.6, "ease": "cubic-in-out"}], "y": [{"at": 2.0, "value": 0.5}, {"at": 2.96, "value": 1, "ease": "cubic-in-out"}]}}, {"effect": "text", "from": 0.15, "to": 2.3, "settings": {"words": "first light", "size": 0.115, "y": 0.42, "spacing": [{"at": 0.15, "value": 0}, {"at": 2.3, "value": 0.03}], "out_time": 0.45, "out_ease": "cubic-in", "to_y": -0.012, "font": "Instrument Serif Italic", "colour": "white", "piece": "letter", "gap": 0.06, "in_time": 0.9, "ease": [0.16, 1, 0.3, 1], "from_y": 0.02, "shadow": 0.35, "shadow_y": 0, "shadow_blur": 0.02}}, {"effect": "text", "from": 2.95, "to": 5.0, "settings": {"words": "on the lake", "size": 0.105, "y": 0.2, "spacing": [{"at": 2.95, "value": 0}, {"at": 5.0, "value": 0.03}], "font": "Instrument Serif Italic", "colour": "white", "piece": "letter", "gap": 0.06, "in_time": 0.9, "ease": [0.16, 1, 0.3, 1], "from_y": 0.02, "shadow": 0.35, "shadow_y": 0, "shadow_blur": 0.02}}]}`

- The line grows as the title is read, then parts with the picture. A transition is centred on its cut, so
  `length` 1.0 at 2.5 runs from 2.0 to 3.0. The matte is fully open on its last frame, so the
  last `y` key is one frame before the end, 2.96 at 30 fps.
- The line's `width` is a part of the height: 0.6 crosses a 9:16 video, and a wide one needs 1.8.
- Best when the line lies on something level in both shots, such as a horizon. Give both
  shapes, the matte and that horizon one `y`.
- In the draft: the lines sit on the edge of the opening on every frame, and the first title is
  gone before the picture has opened far.

## Snap

`{"clips": [{"clip": "c001", "in": 1.0, "until": 0.8, "then": {"transition": "push", "length": 0.26, "settings": {"angle": 270, "blur": 0.7}}}, {"clip": "c002", "in": 1.0, "until": 2.0}], "effects": [{"effect": "text", "from": 0, "to": 0.77, "settings": {"words": "GO", "size": 0.4, "from_x": -1.1, "to_y": -1, "out_time": 0.13, "out_ease": "cubic-in", "font": "Anton", "colour": "white", "in_time": 0.42, "ease": {"settle": 0.09}, "fade": false, "motion_blur": 0.6, "shadow": 0.35, "shadow_y": 0, "shadow_blur": 0.02}}, {"effect": "text", "from": 0.74, "to": 2.0, "settings": {"words": "UP", "size": 0.4, "from_y": 1, "font": "Anton", "colour": "white", "in_time": 0.42, "ease": {"settle": 0.09}, "fade": false, "motion_blur": 0.6, "shadow": 0.35, "shadow_y": 0, "shadow_blur": 0.02}}]}`

- The push and the word share one direction: angle 270 moves up, so the first word leaves with `to_y` -1
  and the next comes from `from_y` 1. For angle 0, leave with `to_x` 1.1 and come from
  `from_x` -1.1. For 90, leave with `to_y` 1 and come from `from_y` -1.
- Each cut sits on a beat, and the next word starts about two frames before it, so that it stops
  just after the hit. Two to four words, then let a shot run without one.
- A longer word needs a smaller `size`: about 0.4 for two letters and 0.23 for four in a 9:16
  video. It should nearly fill the width.
- In the draft: nothing of a word is left when the next one stands, and no face is covered.

## Tactile

`{"clips": [{"clip": "c001", "in": 1.0, "until": 2.3, "freeze": true, "grade": {"exposure": -0.45, "saturation": -0.6}}, {"clip": "c003", "in": 2.4, "until": 4.5}], "insets": [{"clip": "c002", "in": 1.0, "from": 0.15, "to": 2.3, "box": {"width": 0.56, "height": 0.39, "x": [{"at": 0.15, "value": -0.5}, {"at": 0.45, "value": 0.33, "ease": "cubic-out"}, {"at": 1.16, "value": 0.33, "ease": "linear"}, {"at": 1.56, "value": 0.322, "ease": {"settle": 0.2}}], "y": [{"at": 0.15, "value": 0.1}, {"at": 0.45, "value": 0.3, "ease": "cubic-out"}, {"at": 1.16, "value": 0.3, "ease": "linear"}, {"at": 1.56, "value": 0.293, "ease": {"settle": 0.2}}], "rotation": [{"at": 0.15, "value": -29}, {"at": 0.75, "value": -7, "ease": {"settle": 0.12}}], "scale": [{"at": 0.15, "value": 1.35}, {"at": 0.45, "value": 0.97, "ease": "cubic-in-out"}, {"at": 0.8, "value": 1, "ease": {"settle": 0.2}}], "motion_blur": 0.5}, "matte": {"matte": "gate", "settings": {"round": 0.05}}, "shadow": {"size": 0.04, "opacity": 0.45, "y": 0.014}}, {"clip": "c003", "in": 1.0, "from": 0.9, "to": 2.5, "box": {"width": 1, "height": 1, "x": [{"at": 0.9, "value": 0.8}, {"at": 1.2, "value": 0.6, "ease": "cubic-out"}, {"at": 1.9, "value": 0.6, "ease": "linear"}, {"at": 2.5, "value": 0.5, "ease": [0.7, 0, 0.2, 1]}], "y": [{"at": 0.9, "value": 1.45}, {"at": 1.2, "value": 0.6, "ease": "cubic-out"}, {"at": 1.9, "value": 0.6, "ease": "linear"}, {"at": 2.5, "value": 0.5, "ease": [0.7, 0, 0.2, 1]}], "rotation": [{"at": 0.9, "value": 27}, {"at": 1.5, "value": 5, "ease": {"settle": 0.12}}, {"at": 1.9, "value": 5, "ease": "linear"}, {"at": 2.5, "value": 0, "ease": [0.7, 0, 0.2, 1]}], "scale": [{"at": 0.9, "value": 0.6}, {"at": 1.2, "value": 0.44, "ease": "cubic-in-out"}, {"at": 1.55, "value": 0.45, "ease": {"settle": 0.2}}, {"at": 1.9, "value": 0.45, "ease": "linear"}, {"at": 2.5, "value": 1, "ease": [0.7, 0, 0.2, 1]}], "motion_blur": 0.5}, "matte": {"matte": "gate", "settings": {"round": 0.05}}, "shadow": {"size": 0.04, "opacity": 0.45, "y": 0.014}}], "effects": [{"effect": "text", "from": 2.45, "to": 4.5, "settings": {"words": "good days", "font": "Bricolage Grotesque ExtraBold", "size": 0.09, "colour": "white", "piece": "letter", "gap": 0.035, "in_time": 0.6, "from_y": 0.62, "from_turn": 14, "trail": 0.05, "ease": {"settle": 0.14}, "fade": false, "motion_blur": 0.5, "shadow": 0.35, "shadow_y": 0.003, "shadow_blur": 0.015}}]}`

- The first shot is the table: still, plain, darker and less colourful than the pictures. The
  picture that lands last grows into the next shot: the shot under it is the same clip, cut in 0.2 s before
  the end of the growth and with an `in` that shows the same moment (inset `in` + the time since its `from`).
- When a picture lands, the ones beside it move away by about 0.01 (the keys at 1.16). Smaller
  is better than more.
- Turn them different ways, 3 to 8 degrees, and overlap the corners. At most six insets are on
  screen at once: end one before a seventh.
- In the draft: each picture reads at phone size, the subject is not under another picture, and
  nothing jumps where the growing picture becomes the shot.

## Precise

`{"clips": [{"clip": "c001", "in": 0, "until": 2.2}, {"clip": "c005", "in": 0, "until": 4.5}], "insets": [{"clip": "c002", "in": 0, "from": 0.4, "to": 3.1, "box": {"width": 1, "height": 0.3353, "x": [{"at": 0.4, "value": 1.5}, {"at": 1.0, "value": 0.5, "ease": [0.76, 0, 0.16, 1]}, {"at": 2.5, "value": 0.5, "ease": "linear"}, {"at": 3.1, "value": -0.5, "ease": [0.76, 0, 0.16, 1]}], "y": 0.1667, "motion_blur": 0.5}}, {"clip": "c003", "in": 0, "from": 0.8, "to": 3.15, "box": {"width": 1, "height": 0.3353, "x": [{"at": 0.8, "value": 1.5}, {"at": 1.4, "value": 0.5, "ease": [0.76, 0, 0.16, 1]}, {"at": 2.55, "value": 0.5, "ease": "linear"}, {"at": 3.15, "value": -0.5, "ease": [0.76, 0, 0.16, 1]}], "y": 0.5, "motion_blur": 0.5}}, {"clip": "c004", "in": 0, "from": 1.2, "to": 3.2, "box": {"width": 1, "height": 0.3353, "x": [{"at": 1.2, "value": 1.5}, {"at": 1.8, "value": 0.5, "ease": [0.76, 0, 0.16, 1]}, {"at": 2.6, "value": 0.5, "ease": "linear"}, {"at": 3.2, "value": -0.5, "ease": [0.76, 0, 0.16, 1]}], "y": 0.8333, "motion_blur": 0.5}}], "effects": [{"effect": "shape", "from": 0.4, "to": 3.1, "settings": {"colour": "#0e0e0f", "width": 0.5625, "height": 0.0035, "x": [{"at": 0.4, "value": 1.5}, {"at": 1.0, "value": 0.5, "ease": [0.76, 0, 0.16, 1]}, {"at": 2.5, "value": 0.5, "ease": "linear"}, {"at": 3.1, "value": -0.5, "ease": [0.76, 0, 0.16, 1]}], "y": 0.333, "motion_blur": 0.5}}, {"effect": "text", "from": 0.75, "to": 2.62, "settings": {"words": "City", "font": "Geist SemiBold", "size": 0.052, "x": 0.15, "y": 0.293, "colour": "white", "in_time": 0.5, "out_time": 0.3, "reveal_in": "up", "reveal_out": "up", "fade": false, "ease": [0.16, 1, 0.3, 1], "out_ease": "cubic-in", "shadow": 0.35, "shadow_y": 0, "shadow_blur": 0.012}}, {"effect": "text", "from": 0.83, "to": 2.62, "settings": {"words": "01", "font": "DM Mono Medium", "size": 0.024, "x": 0.92, "y": 0.299, "colour": "white", "in_time": 0.5, "out_time": 0.3, "reveal_in": "up", "reveal_out": "up", "fade": false, "ease": [0.16, 1, 0.3, 1], "out_ease": "cubic-in", "shadow": 0.35, "shadow_y": 0, "shadow_blur": 0.012}}, {"effect": "shape", "from": 0.8, "to": 3.15, "settings": {"colour": "#0e0e0f", "width": 0.5625, "height": 0.0035, "x": [{"at": 0.8, "value": 1.5}, {"at": 1.4, "value": 0.5, "ease": [0.76, 0, 0.16, 1]}, {"at": 2.55, "value": 0.5, "ease": "linear"}, {"at": 3.15, "value": -0.5, "ease": [0.76, 0, 0.16, 1]}], "y": 0.667, "motion_blur": 0.5}}, {"effect": "text", "from": 1.15, "to": 2.67, "settings": {"words": "Harbour", "font": "Geist SemiBold", "size": 0.052, "x": 0.235, "y": 0.627, "colour": "white", "in_time": 0.5, "out_time": 0.3, "reveal_in": "up", "reveal_out": "up", "fade": false, "ease": [0.16, 1, 0.3, 1], "out_ease": "cubic-in", "shadow": 0.35, "shadow_y": 0, "shadow_blur": 0.012}}, {"effect": "text", "from": 1.23, "to": 2.67, "settings": {"words": "02", "font": "DM Mono Medium", "size": 0.024, "x": 0.92, "y": 0.633, "colour": "white", "in_time": 0.5, "out_time": 0.3, "reveal_in": "up", "reveal_out": "up", "fade": false, "ease": [0.16, 1, 0.3, 1], "out_ease": "cubic-in", "shadow": 0.35, "shadow_y": 0, "shadow_blur": 0.012}}, {"effect": "text", "from": 1.55, "to": 2.72, "settings": {"words": "Garden", "font": "Geist SemiBold", "size": 0.052, "x": 0.22, "y": 0.96, "colour": "white", "in_time": 0.5, "out_time": 0.3, "reveal_in": "up", "reveal_out": "up", "fade": false, "ease": [0.16, 1, 0.3, 1], "out_ease": "cubic-in", "shadow": 0.35, "shadow_y": 0, "shadow_blur": 0.012}}, {"effect": "text", "from": 1.63, "to": 2.72, "settings": {"words": "03", "font": "DM Mono Medium", "size": 0.024, "x": 0.92, "y": 0.966, "colour": "white", "in_time": 0.5, "out_time": 0.3, "reveal_in": "up", "reveal_out": "up", "fade": false, "ease": [0.16, 1, 0.3, 1], "out_ease": "cubic-in", "shadow": 0.35, "shadow_y": 0, "shadow_blur": 0.012}}]}`

- Everything uses one curve and one length, 0.6 s. Only the start differs: 0.4 s, or a beat,
  between panels as they come, so that each one stops on a beat, and 0.05 s as they leave.
- More than three things come in sets of three, and the last one or two get the whole screen with
  the same label. For before and after, a panel of the new state slides over the old one.
- The three panels fill the frame, so the shot under them is changed at 2.2, unseen, and they leave
  on the next place.
- The thin dark `shape` moves with the keys of its panel. `x` is the middle of a
  word: shift each label until their left edges line up on the sheet.
- For a wide video make the panels columns: `width` 0.335, `height` 1, a fixed `x` of 0.1667, 0.5
  and 0.8333, and the keys on `y`. The dark shapes turn with them: `width` 0.0035, `height` 1, `x`
  0.333 and 0.667, and the same `y` keys. Put the labels near the bottom of their column.
- In the draft: the subject of each strip is inside it (set `crops`), and labels line up.

## One line

`{"clips": [{"clip": "c001", "in": 0, "until": 2.55, "then": {"transition": "reveal", "length": 0.82, "settings": {"matte": {"matte": "shape", "settings": {"shape": "circle", "x": 0.5, "y": 0.63, "ease": [0.6, 0, 0.3, 1]}}}}}, {"clip": "c002", "in": 1.0, "until": 4.6}], "effects": [{"effect": "path", "from": 0.1, "to": 1.7, "settings": {"points": [[-0.05, 0.2], [0.3, 0.13], [0.7, 0.14], [0.92, 0.27], [0.86, 0.42], [0.6, 0.51], [0.3, 0.525], [0.13, 0.525]], "smooth": true, "line": 0.013, "taper": 0.75, "colour": "#ffb04a", "draw_to": [{"at": 0.1, "value": 0}, {"at": 1.3, "value": 1, "ease": [0.45, 0.05, 0.25, 1]}], "draw_from": [{"at": 0.5, "value": 0}, {"at": 1.7, "value": 0.985, "ease": [0.45, 0.05, 0.25, 1]}]}}, {"effect": "shape", "from": 1.25, "to": 2.18, "settings": {"shape": "ellipse", "colour": "#ffb04a", "x": [{"at": 1.25, "value": 0.13}, {"at": 1.55, "value": 0.13, "ease": "linear"}, {"at": 2.14, "value": 0.5, "ease": [0.5, 0, 0.2, 1]}], "y": [{"at": 1.25, "value": 0.525}, {"at": 1.55, "value": 0.525, "ease": "linear"}, {"at": 2.14, "value": 0.63, "ease": [0.5, 0, 0.7, 0.6]}], "width": [{"at": 1.25, "value": 0.012}, {"at": 1.7, "value": 0.034, "ease": {"settle": 0.3}}], "height": [{"at": 1.25, "value": 0.012}, {"at": 1.7, "value": 0.034, "ease": {"settle": 0.3}}], "motion_blur": 0.5}}, {"effect": "shape", "from": 2.14, "to": 2.92, "settings": {"shape": "ellipse", "fill": false, "colour": "#ffb04a", "x": 0.5, "y": 0.63, "line": 0.013, "width": [{"at": 2.14, "value": 0.034}, {"at": 2.92, "value": 1.41, "ease": [0.6, 0, 0.3, 1]}], "height": [{"at": 2.14, "value": 0.034}, {"at": 2.92, "value": 1.41, "ease": [0.6, 0, 0.3, 1]}]}}, {"effect": "text", "from": 0.7, "to": 2.48, "settings": {"words": "north", "y": 0.455, "gap": 0.055, "order": "backward", "out_time": 0.25, "out_ease": "cubic-in", "reveal_out": "up", "font": "Syne ExtraBold", "size": 0.115, "colour": "white", "piece": "letter", "in_time": 0.55, "reveal_in": "up", "fade": false, "ease": {"settle": 0.08}, "trail": 0.03, "shadow": 0.35, "shadow_y": 0, "shadow_blur": 0.02}}, {"effect": "text", "from": 2.7, "to": 4.6, "settings": {"words": "still", "y": 0.29, "gap": 0.05, "font": "Syne ExtraBold", "size": 0.115, "colour": "white", "piece": "letter", "in_time": 0.55, "reveal_in": "up", "fade": false, "ease": {"settle": 0.08}, "trail": 0.03, "shadow": 0.35, "shadow_y": 0, "shadow_blur": 0.02}}]}`

- The path ends under the first letter of the title, and the letters rise over it from the side
  where the stroke arrives, so `order` is backward here. Draw the path over calm parts of the
  shot, never through a face.
- The dot starts where the path ends, moves under the title, not across it, and stops on the matte's `x`
  and `y`. The ring has the matte's `ease` and ends one frame before the transition does. Its last `width`
  is twice the distance from that point to the farthest corner plus twice its `line`, in parts of
  the height: 1.41 here.
- Put the point on what matters in the next shot. When the stroke comes back later, keep its
  colour and thickness.
- In the draft: stroke, dot and ring read as one thing that never stops, and the colour shows against
  both shots.
