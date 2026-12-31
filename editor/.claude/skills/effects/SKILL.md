---
name: effects
description: What each technique is for, what sound sells it, and a recipe that pmag build reads. Use once the plan of the video exists, to find what makes each planned move, and when building the edit.
---

# Effects that make a reel lively

The plan says what happens (pitch). Look here for what can make it: one recipe, a changed one, or
several together. These are recipes to change, not styles, and a move that none of them has can
still be built from cut-outs, mattes, drawn shapes and insets. Every `at`, `from`, `to` and `length` is the reel's time. A transition's
`length` can be left out, and is then its default, which `pmag transitions` shows.

## How to choose

- The plan's goal comes first: what the video is for, and its star. Run the effects menu once (`menu.md`), unless an `editing-planner`, `ad-planner` or `calm-film-planner` made the plan:
  something on it may make the star bigger.
- Then go through the plan one move at a time: what turns into what, and what carries the eye? What the
  lists below say an effect is for is a use that worked, not a limit.
- Make the plan's special moments as they are described, from **The parts** when no recipe does it, and look at
  them. Never swap one for a blur, a fade or a plain cut because that is easier. For the rest, ready
  transitions are fine (a `calm_film` keeps plain cuts).
- Put sounds only where they belong (see **When a sound belongs**). `"align": "peak"` on
  a whoosh, a riser, a whoomp or any kit sound lands its `peak` on `at`.
- Prefer cleared sounds (`cleared` in `pmag sounds list --json`). Render warns about a
  sound that is reference only (not cleared). To match the sound of a reference, cut it with
  `pmag sounds extract`, then use the cleared sound from its `closest` list, or make one
  with the `make` kind and length it gives.
- To copy a technique from a reference, read `pmag reference <name> --json`: it names the
  tiles, wipes, zooms and whips, the cut-outs and the sounds that line up with a change.
- `pmag fits --clip <clip> --json` says what a clip allows for a move that the plan has, such as a still shot
  with a clear subject, the same framing as another shot, or the song's gaps.
- Read a still's `cut_out` as facts to judge by. A `matte_share` close to 1
  suggests the subject can take **Clones**, **Appear or vanish** or
  **Title behind something**. A `free` side with
  low `detail` (sky or a wall) may take a title. `of: things` with a large `cover` is one
  clear close object, which may suit **Color pop**, **Flash** on that thing alone,
  **Light sweep** or **Sticker or photo card**.
  `busy_scenery: true` means no frame has a clear subject: propose no cut-out effect there.
  `pmag cutouts` with the same `clip`, `start`, `end` and `of` gives the matte (cached).
- A `crossings` entry is a foreground object that enters across one edge and leaves across
  the opposite one (two crossers that overlap in the frame may be missed); its `widest`
  moment may suit **Something passes and wipes** into the next shot, with a whoosh whose `pan` goes from
  its `entry` side to its `exit` side (left to right is `[-0.5, 0.5]`), or
  **Something drags the lines**.
- `pmag hits --json` lists the song's hits in reel seconds with their names (`12.25b`) when they land on
  a step of a beat, and `busy` in `pmag fits --json` where they come fast.
- A change under singing lands on the start of the word it belongs to (`words` in
  `pmag song --json`, after `pmag songs lyrics`; a word's reel time is its line's `at` + the
  word's `start` - the line's `start`; with a reference on the same song, its caption times come
  first, see follow-reference). An effect that builds up, such as a bloom, reaches its
  peak there, with the cut on the same time. Where the song has neither words nor beats at
  that moment, don't pick a round second in silence: say that the time is a guess and ask the
  owner which word or moment it should hit.
- Cost: `mix`, `reveal`, `zoom` and `push` need spare footage on both sides of the cut and
  take longer to render than a cut. Try them on a draft first.

## When a sound belongs

The plan, the brief and the taste notes decide which moments get a sound, and no added sound at
all can be right. Each sound goes with something that the viewer sees. If the clip's own sound is good, keep that.

`sounds` in the answer of `pmag effects-fit` are sounds that go well with an effect, each with why.
For moves that the plan names, ask with `pmag sounds pair "Whip" "Flash" --json`. They are ideas:
take one when its reason is true of your shot, find another by the same thinking, or add none. Most
moments are fine with none. An effect without a pair has no sound that came naturally: none is
missing, and none is forbidden. A plain name is for `pmag sounds make`, `kit:` and `recorded:` are
for `pmag sounds get`. Where nothing can be fetched, make the nearest kind, such as a `whoosh` for a
kit whoosh, or leave it silent; for nature, leave it silent.

A transition's whoosh or swish stays under the song: felt with the cut, not heard over it.
The volumes in the recipes are starting points. In `pmag sound-levels --json`, `louder` above
0 means that it is over the reel's usual level: go lower, and lower still where the song is
quiet. `problem` says `loud` only when it is far over. You can't hear them, so tell the user which
moments got a sound and ask how they sound. This is for effects. A voice is meant to be over the
song: read its `over_song`.

## Read before you use them

| For | Read |
|---|---|
| any sound: the kit of 320 effects, the kinds you can make, recordings, copying a reference's sounds | `sounds.md` |
| anything with a cut-out, an `object` or a `subject` matte | `cut-outs.md` |
| a join in which the next shot arrives in pieces, or something stays while the place changes | `joins-from-blocks.md` |
| the joins of 1 to 3 seconds | `joins.md` |
| looks through a camera | `camera-looks.md` |
| maps from place names | `maps.md` |
| parts of the user's own edits, saved by name | `saved-techniques.md` |

## Find the right one

The list has one line for each recipe there is, by what happens on the screen. Before you use one, read its
file, `recipes/<name>.md`, with the name in lower case and one dash for all that stands between two
words, such as `recipes/one-part-changes-first.md`. It holds the edit to paste, what to change and what to
look for. Read the files of all the recipes you mean to use in one go.

### The parts

`pmag effects <name> --json` gives the settings of one, `pmag transitions <name> --json` those of a
transition or a matte, and `pmag moves <name> --json` those of a move. What `shared_settings`
names is explained in the list, `pmag effects` or `pmag transitions`.

- **Transitions:** cut, dip, burn, dive, drops, front_page, lift, lights, mix, outlines, over, paper_layers, pass_light,
  planet, push, reveal (a matte), open_along_lines, silk, slide, strips, tear, through, tide, turn_over, wall, zoom.
- **Mattes**, for a reveal, an inset or an effect's `mask`: band (a bar, a door or blinds), gate (round
  corners), noise (ink, a brush), shape (circle, box, star, heart, eye), text (letters), tiles, wipe (an edge or a clock hand). For an
  inset only: string (a line that something pulls), subject (a real object) and tones (the bright,
  dark or one-coloured parts of its picture, such as all but the sky).
- **What stands before a sky:** for a mountain, building or trees before an even, clear sky, try tones by
  colour first, with `invert`. With clouds, or a thing coloured like its background, use a subject
  cut-out. For one tree, use both: subject as `matte`, tones with `invert` as `within`, so that the sky
  between its leaves goes too.
- **Drawn over the shot:** flare, flat (a colour), gate, grid, light_leak, magpie, map, overlay (a
  picture), paper, path (any line), rain, screen, shape, text, trace (the outline of a real thing).
- **Change the picture:** blur, colour_map, echo, erase, fade, flicker, glitch, glow, grain, halftone, lens,
  mirror, pixelate, rays, rgb_split, step, tape, tone, vignette, zoom_blur.
- **Moves of the view:** frame (zoom, pan, turn), lean (towards a spot, never shows the picture's edge), shake.
- **Most settings take keys**, an effect can have a `mask`, and an inset can have two mattes at once. In a
  chain, the next move starts from what the last one left: the same place, direction and speed.
- **Layers:** an inset is a clip over the shot in a box that can move, turn, be cut out, filled or
  painted; a collage is many clips at once. Any effect can keep to one real thing with `object`.

## Recipes

Each recipe is a fragment of what `pmag build` takes: a shot's `then`, a list of `effects`,
`sounds`, `clips` or `insets`, or the song's `mix`. Put it where it belongs in the whole edit.
Where a recipe has **Look for** points, check them in the frames of the draft.

An effect is a move, not a style. **Choose for this video** names what is yours to decide: the subject, the
number, the order, the colors, the times. Pick them from the shots and the song, and pick others the next time.
Several edits in one recipe are ways to start: take the closest and change it, or mix them.

A transition has one of nine types, which are the headings below. Two effects can also go together:

- **In succession:** one leads into the other, such as a **Trace** whose lines become a **Grid build**, or a
  **Snap-in** and then a **Color pop**. The second starts from what the first left.
- **Stacked:** both at once, such as a **Whip** with a negative **Flash** in its middle, or a **Flash** with a riser
  and a deep hit under it. One of them leads and the other helps. Two loud ones hide each other.

### Transitions: a cut
The picture changes at once. The match is what one sees.
- **Match cut**: one simple shape or movement stays in place while the world round it changes, once or as a chain of shots, or from the last shot into the first, so that the video loops. For shots that share a shape, such as a balloon, sun, wheel or plate
- **Same-framing swap**: one view at several times, such as day and night, flips on the beats or stands side by side in slices. Also inside a stretch, back and forth

### Transitions: a move of the camera
The whole view moves away or in.
- **Whip**: a push with heavy blur, straight or slanted, also with negative frames in the middle. From a shot that moves or looks one way, into one that moves the same way
- **Zoom through**: into a point and out of it in the next shot, or away from it, also turning, once or on and on through several shots. From an opening, a sign, a detail or something round, into a new place
- **Over the top**: the view climbs, hangs for a moment and drops into the next shot. For two shots with sky at the top, such as a hill and then the sea
- **Turn over**: the picture turns in space and the next shot is on its other side: as a card, as the next face of a cube, or behind two doors that swing open
- **Slide over**: the next shot slides over this one, which holds still. Leaves an edge that a line can carry on

### Transitions: light
A flash, a glow, the dark or noise covers the change. **Flash**, **Glitch hit**, **Lens flare**, **Light sweep**, **Lights one by one** and **Flying light** also work inside one shot.
- **Flash**: white, a color or the negative over the whole picture, a half, one thing, a box or tiles for a moment, once or several times. Over a cut or inside a shot, on a hit, also with a build and a deep hit as in a trailer
- **Bloom to white**: the bright parts of the shot blow out until the cut, or the next shot starts white-hot and settles. From or into sky, snow, windows or a bright day
- **Lens flare**: a light crosses the picture, and can hide a cut as it swells. From a sun or a lamp, or into a move the same way
- **Light sweep**: soft light in one color or several glides across: over a cut, the shot or one thing in it, or slowly over the last shot while it fades. Also a warm leak from one side
- **Film burn**: heat grows in from the edges, hides the cut and dies away over the next shot, also with tape, film holes and dust
- **Fade through a color**: the picture goes to black or another color and the next one comes out of it, evenly or with the lamps last. For a new day or place, into night, or as the end
- **Passing the light**: this shot's light turns into the next one's, then it melts in. For time going by, with layouts that agree
- **Lights one by one**: separate things glare and settle, or go dark, one after another on the beats, also until all is dark and the next shot comes on
- **Flying light**: a light leaves something, flies in an arc and lands as the next subject, as words or as a picture. From a clear outline, a lamp or the sun
- **Glitch hit**: the picture breaks for a moment on a hit, as strips with a color split or as a torn band of tape noise, or is lost in noise over a cut

### Transitions: a blend
One picture melts or focuses into the other.
- **Rack focus**: one shot goes soft into the cut and the next comes sharp out of it, or the focus moves from one thing to another inside a shot
- **Blend**: one shot melts into the next, all at once, or its bright or dark parts first. For calm shots, a memory or time going by
- **Soft lift**: this place sinks away and the next comes in from above. From the ground into the sky, between calm shots

### Transitions: an opening
The next shot opens inside this one and grows. Many are an inset of the next clip, then a cut to that clip at the clip time the inset reached, so nobody sees the cut.
- **Shape opens**: the next shot opens in a shape that grows: a circle, a star, a heart, an eye or a box from a point, a strip, a bar, blinds or a clock hand, to the whole frame or to a window that stays. From a sun, a wheel, a door, a gap or a line, or out of black
- **Fly through something**: the next shot opens inside a thing or an opening of this one and the view flies in, or back out into a thing of the next shot. From a balloon, window, screen, arch, eye or clock face
- **Open along lines**: light runs out along real lines of a held shot, such as seams or spokes, the areas between them open onto the next shot and the lines fly off
- **Ink reveal**: the next shot spreads like ink from a point, or opens quickly as a soft cloud. From water, smoke or a dark spot
- **Video inside a word**: another clip plays inside a short word, which can grow until that clip is the next shot

### Transitions: pieces
The next shot comes in tiles, strips or cut-out things. `pmag edit join` makes most of them: `joins-from-blocks.md`.
- **Tile reveal**: the next shot appears in pieces, each already in its place: tiles, strips, rows, bricks or blocks, in any order. One command, with many mixes: `joins-from-blocks.md`
- **Snap-in**: the next shot, frozen, arrives thing by thing on the beat, one at a time or in groups, then runs. A piece says most where this shot makes sense of it: beside someone, on the ground, on a line
- **Grid cells that follow**: only the cells that something of the next shot touches show that shot, and they follow it: a person, an animal, a car, any one thing
- **Pixel burst**: the picture breaks into big blocks and comes back, as the next shot or as itself

### Transitions: a thing in the shot
Something in the picture brings the next shot. Read `joins.md` before you pick one, and check the **Needs** in its file.
- **Something passes and wipes**: behind something that crosses close to the camera is the next shot: a passer-by, a bus, a pillar. From a close crosser, into anything
- **Something lifts the scene**: something that rises pushes the old scene up and out, over the whole frame or in a split screen. Into what lies under it, or from a calm place to a wild one
- **Next scene drapes over something**: the next scene comes down like a blind and drapes over the outline of something, which is left standing in it: a head, a statue, a tower, a tree top
- **Rises from behind**: what is next rises behind what stands here, which sinks away: a mountain, a skyline, a tower. From and into clear outlines against the sky
- **One part changes first**: one part of the shot, such as the sky, turns into the next place while the rest stays, then the rest follows. From a part that differs clearly in color or light

### Transitions: a material
Paper, a liquid, threads or a drawing takes over. Most last 1 to 3 seconds: read `joins.md` before you pick one, and check the **Needs** in its file.
- **Rising liquid**: water or a drink rises, or pours in and then rises, with the next shot under its surface. Into water, or from a glass that is being filled
- **Raindrops**: puddles open the next shot. Into or out of rain, mist, lakes or wet streets
- **Reflection dive**: the reflection becomes the next place and the camera rolls into it. From still water
- **Silk threads**: a line of the shot is drawn out into swaying threads. From and into rows of at least four clear colors
- **Glowing outlines**: this shot's outlines turn into those of the next. From and into strong, clean shapes
- **Tiny planet**: the shot curls into a small world and unrolls. From and into wide views with a level horizon
- **Paper tear**: this shot is torn away like a sheet of paper, whole or ripped in two, with the next under it
- **Paper opening**: sheets or shapes of paper pop up and the next shot opens through them, also behind a subject that stays in front as itself or as a newspaper picture. Into a very different place, on a strong beat
- **Paper strips**: the next shot arrives as torn strips of newsprint or color, then settles. Into one clear subject
- **Front page**: the shot becomes a photo in a newspaper, and the view dives into another photo. For news the story has, such as an arrival
- **Drawn, then real**: the next shot is drawn or painted, quickly over this shot or slowly on paper, and pops into the real one. For one clear subject, or the opening of a chapter

### Transitions: a collage
Several shots at once lead into one.
- **Picked clips**: a grid of many clips, the chosen ones get an outline, and one can grow until it is the next shot
- **Memory wall**: the shot shrinks onto a wall of the reel's earlier shots, which becomes the next. For the ending

### Effects with something cut out
Read `cut-outs.md` first.
- **Color pop**: parts of a dull, grey, dark or single-color picture get their color, in a rhythm: things, one color, boxes, strips or cells, some in, some out. One command: `pmag edit pop`
- **Color comes back**: the whole picture is grey and gets its color at once on a beat, slowly, or behind something that crosses it. For arriving somewhere
- **Title behind something**: big words between the scene and what stands in front: a cut-out subject, fine branches or steel, or the frame of a window or mirror. The words can stay up over the cut
- **New places behind something**: other places replace the background in pieces while the subject stays, or it stands in a place much too large or small. Leaves it in a new place
- **Appear or vanish**: one thing or person is suddenly there, or gone, while the scene plays on. Leaves the empty place, or fills it
- **Clones**: one subject two to four times in the same place, as itself, as a line of light, a glow or a fading echo, also when the camera moved
- **Freeze and introduce**: the shot stops and goes dim, and people or things step out one by one with their names. Stacked: **Held picture**, **Color pop**, **Push in** and a title. Near the start of a video
- **Trace**: a line or a light runs along the edge of a real thing, all round or only over its top. Leaves an outline that can become a line, a frame or the next shape: its lines can turn into a **Grid build**

### Text styles
How the letters look. One for a title, on any font. It can go with a text animation: put the settings of both in one `text`,
or in each one where the recipe has several. **Knockout stack** uses `mask`, so nothing that wipes goes with it, and glass
and neon turn only with `depth` 0.
- **Hollow echo**: hollow copies stack above and below a filled word
- **Inverting word**: letters that turn the picture behind them to its opposite
- **Gradient word**: a word that fades from one colour to another
- **Glass title**: glass letters that bend the shot behind them, clear, or frosted for busy footage
- **Neon title**: letters blink on like a neon sign, then glow. Over a dark or dim shot
- **Knockout stack**: one word with another cut out of it
- **Highlighter**: a marker stroke under words once they are read
- **Paper label**: words on a torn strip of paper

### Text animations
How words arrive or change. One for a title, if it helps. A change of colour can't be seen on clear glass or hollow letters, and it covers a gradient. **Flying light** can write words too.
- **Words on the beats**: words arrive one after another on their times, and stay or make place for the next
- **Letters swing in**: deep letters turn into place, the whole word or one letter after another
- **Title reveal**: words are wiped on, rise line by line from behind an edge, are typed letter by letter, roll through numbers or names into place, or run past like credits
- **Words that change color**: words land in one color and jump to another, all at once or one by one
- **Font flicker**: a held word swaps through fonts
- **Counter**: a number, a clock or a day counts up, also with the name of the part over it

### Words with the shot
- **Button**: a plate opens as its words pop, then a tap
- **Dim for a title**: the shot dims and stays dim under the words
- **Words on a surface**: a short word lies on grass, sand, a road or a wall, as if painted there

### Lines, marks, numbers and maps
A line can travel: end one where the next thing starts.
- **Something drags the lines**: the lines of a split screen or a grid catch on whatever crosses them, bend, slip off and settle. Leaves the split screen
- **Drawn mark**: a ring, circle, arrow, underline or cross draws itself on, clean or by hand
- **Call-out**: a dot, a line and a name on something, which stay with it when it or the camera moves
- **Grid lines**: thin lines draw themselves over a shot and stay, or part panels side by side. Leaves cells that clips can land in
- **Chart**: bars, a line or a ring grow to their values while the numbers count
- **Route on a map**: a line travels from place to place, on a drawn map, on a map picture or over the shot itself
- **Map zoom**: from a country, one even zoom down to a place in it. Into the first shot of that place

### Many clips at once
- **Clip windows**: small clips of the trip land round one person or thing in a long shot, leaving it room or filling the frame, or fall onto a pile like printed photos. Also with soft edges, in the shape of what they show, or behind the subject
- **Grid build**: short shots land one after another in a grid or a row, on the beats, also under a title. Later a cell can change its clip while the others stay
- **Burst of cuts**: cuts on the song's own hits, then a hold. In succession: plain cuts, with a **Whip** or a **Flash** between some
- **Double exposure**: a second clip shows in the dark parts of the first. From a clear dark shape
- **Picture in picture**: a second shot in a smaller frame over the first, with round corners or in torn paper, or several in succession, each larger. Its main thing can reach out of the frame
- **Sticker or photo card**: a picture, or a thing cut out of a clip, drops in, floats or sits over the shot
- **Your own overlay clip**: a film burn, light leak, snow or shadows the user filmed, laid over the shot

### On a hit
**Flash** and **Glitch hit** belong here too.
- **Punch on a hit**: the view jumps on a beat and settles: a quick zoom, a burst of light with a negative before it, or a shake
- **Lens bend**: the picture bends as if seen through a lens or water: it bulges, ripples outwards from a point or swirls round it, all the time or on a hit, also over a cut
- **Speed streaks**: the picture streaks along one line, as a shot lands or all round something that stays sharp. Makes a slow move look fast
- **Speed ramp**: one shot runs fast, slows down on its best moment, and runs fast again, or a long clip runs very fast all the way. On a jump, a run or a splash, or for clouds, streets and drives
- **Vignette closing in**: like an iris on the last beat of a section. Leaves a dark frame

### Small camera moves inside a shot
- **Snap zoom**: the view jumps to one spot on a beat, and stands still there or lets go again. In shots from 0.8 s
- **Push in**: the view leans in over the whole shot, evenly or faster towards the cut along lines, or with depth: the thing grows while the place behind it moves away. For a quiet moment, the last shot, or a road that leads on
- **Follow something**: the view stays with an animal, a boat or a balloon while the world slides past
- **Held picture**: everything stops for 0.2 s on a beat, then goes on, or one thing goes on moving in a picture that stands still. On a jump, a stroke or a splash, or for a flame, a waterfall or a flag
- **Replay**: one short moment plays two or three times on the beat, backwards, or forth and back. On hands that meet, a splash or a clink

### Light and colour
- **Soft glow**: bright parts spill soft light, close round them or over a wide area, or get the red-orange fringe of film
- **Light streaks**: each small bright light gets a long line or a star. For lamps, car lights and glints at night
- **Sun rays**: light streams from the sun through trees or clouds
- **Tint**: a gentle color that keeps light and shade, over all or climbing from one side
- **Two-tone color**: one color for the shadows and one for the bright parts, as a tint or in place of all others

### Looks for a shot or a stretch
- **Old film**: black and white, flicker, dust and grain
- **Super 8**: an old home film: faded color, few pictures a second, grain, a rounded window, a slight drift. Each part also works alone. For memories
- **VHS camcorder**: smeared color, wobbling lines and noise of a tape, light or heavy, also with the date and time of a camcorder. For people and trips
- **Motion trails**: what moves leaves soft ghosts, or lights leave a fading tail against dark
- **Stepped motion**: the picture moves in a few steps a second, sharp, blurred or as smooth streaks
- **Tilt-shift**: a wide view looks like a model
- **Lens fringe**: red and blue part slightly at the edges
- **Mirror**: the picture reflected in itself: one half over the other, four ways, or many wedges round a point like a kaleidoscope
- **Print dots**: the shot printed in dots, one ink on paper or its own colors. For large, plain shapes
- **Film bars close in**: cinema bars slide in, over everything or behind a subject that stays in front. They can open again in a later shot
- **Rounded frame**: the shot whole with round corners and a narrow margin
- **Hide a part**: blocks over a face or a number plate
- **Hidden magpie**: only while the user has it on

### Seen through a camera
Read `camera-looks.md` first: where the parts go, and which readings are made up.
- **Camera screen**: the shot on the screen of what films it, with its readings: a video or film camera, a phone, a drone or a dashcam. For an arrival, an animal, a wide view or an everyday moment
- **Viewfinder and click**: the shot shrinks into the viewfinder of a photo or film camera, focuses, clicks, and a still is left. For one picture worth keeping
- **Instant photo**: a flash, then the still fades up on a table. Leaves a photo that the next shot can start from
- **Hidden camera**: black and white with a flash and a bar of readings, as from a trail or security camera. For animals and dark places
- **Binoculars**: a far thing between two round windows. For wildlife and far views
- **Film strip**: clips as frames of a film strip that slides. For three moments of one place or day

### Screens and how it is made
For tutorials and demos: read the tutorial skill first.
- **Floating window**: a screen recording springs in over a soft shot
- **Typing zoom**: the view follows someone's typing
- **Key taps**: one tap for each key
- **Sped-up label**: a label over a wait that runs faster
- **Drawn screens**: a chat, a folder or a timeline, drawn when there is no recording

### Sound
- **Drop-out before a hit**: the song goes quiet, sounds as if under water or slows to a stop, and returns on the downbeat
- **Sound of the place**: a recording such as surf, wind, rain or a street under the song while the place is on screen, also with a darker picture for bad weather
- **Announcer**: a chime, then a voice as in the hall of a station, an airport or a show
