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

- The plan's goal comes first: what the video is for, and its star. Run the effects menu once (`menu.md`), unless an `editing-planner` made the plan:
  something on it may make the star bigger.
- Then go through the plan one move at a time: what turns into what, and what carries the eye? What the
  lists below say an effect is for is a use that worked, not a limit.
- Make the plan's special moments as they are described, from **The parts** when no recipe does it, and look at
  them. Never swap one for a blur, a fade or a plain cut because that is easier. For the rest, ready
  transitions are fine.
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
  suggests the subject can take **Clones**, **Vanish on the beat**, **Appear on the beat** or
  **Title behind a person**. A `free` side with
  low `detail` (sky or a wall) may take a title. `of: things` with a large `cover` is one
  clear close object, which may suit **Cut-out on a colour**, **Silhouette flash**, **Glint on
  an object** or **Sticker from the footage**.
  `busy_scenery: true` means no frame has a clear subject: propose no cut-out effect there.
  `pmag cutouts` with the same `clip`, `start`, `end` and `of` gives the matte (cached).
- A `crossings` entry is a foreground object that enters across one edge and leaves across
  the opposite one (two crossers that overlap in the frame may be missed); its `widest`
  moment may suit a **Passer-by wipe** into the next shot, with a whoosh whose `pan` goes from
  its `entry` side to its `exit` side (left to right is `[-0.5, 0.5]`), a **Dragged line**
  or **Plucked lines**.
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

A transition's whoosh or swish stays under the song: felt with the cut, not heard over it.
The volumes in the recipes are starting points. In `pmag sound-levels --json`, `louder` above
0 means that it is over the reel's usual level: go lower, and lower still where the song is
quiet. `problem` says `loud` only when it is far over. You can't hear them, so tell the user which
moments got a sound and ask how they sound.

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
words, such as `recipes/colour-pop-object-by-object.md`. It holds the edit to paste, what to change and what to
look for. Read the files of all the recipes you mean to use in one go.

### The parts

`pmag effects <name> --json` gives the settings of one, `pmag transitions <name> --json` those of a
transition or a matte, and `pmag moves <name> --json` those of a move. What `shared_settings`
names is explained in the list, `pmag effects` or `pmag transitions`.

- **Transitions:** cut, dip, burn, dive, drops, front_page, lift, lights, mix, outlines, over, paper_layers, pass_light,
  planet, push, reveal (a matte), open_along_lines, silk, slide, strips, tear, through, tide, wall, zoom.
- **Mattes**, for a reveal, an inset or an effect's `mask`: band (a bar or a door), gate (round
  corners), noise (ink, a brush), shape (circle or box), text (letters), tiles, wipe (an edge). For an
  inset only: string (a line that something pulls), subject (a real object) and tones (the bright,
  dark or one-coloured parts of its picture, such as all but the sky).
- **What stands before a sky:** for a mountain, building or trees before an even, clear sky, try tones by
  colour first, with `invert`. With clouds, or a thing coloured like its background, let a subject cut-out
  lead. For one tree, use both: subject as `matte`, tones with `invert` as `within`, so that the sky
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

### Joins that take under a second
- **Whip**: a push with heavy blur. From a shot that moves or looks one way, into one that moves the same way
- **Negative whip**: a slanted whip with two negative frames. For a hard hit between two busy shots
- **Zoom-through**: into a point and out of it in the next shot. From an opening, a sign or a far thing, into a new place
- **Pull-out**: the shot shrinks away and the next lands from far. From a detail, into the wide view that holds it
- **Flash cut**: a white dip on a downbeat with a hit
- **White flash cut**: jumps to white on the cut, and the next shot comes out of it fast
- **Flash hold**: white that stays a beat. Leaves an empty frame in which a word or an object can land
- **Burnt-out arrival**: the next shot starts white-hot and settles. Into a bright day
- **Bloom to white**: the bright parts blow out until the cut. From sky, snow or windows, into anything bright
- **Flare over a cut**: a light swells as it crosses and hides the cut. From a sun or a lamp
- **Film burn**: heat grows in from the edges, hides the cut and dies away over the next shot
- **Pixel burst into a cut**: the picture breaks into blocks and comes back as the next shot
- **Rack focus**: one shot goes soft into the cut, the next comes sharp out of it
- **Luma fade**: the bright parts turn into the next shot first. From a shot with clear light and dark, such as a view out of a cave or doorway
- **Slide over**: the next shot slides over this one, which holds still. Leaves an edge that a line can carry on
- **Strip widens**: the next shot opens from a thin upright strip. From a door, a gap, a pole or a line
- **Bar opening**: a thin bar across black opens to the whole frame. For the first shot of a reel or part
- **Ink reveal**: the next shot spreads like ink from a point. From water, smoke or a dark spot
- **Torn edge**: this shot is torn away with a ragged edge
- **Tear to the next place**: this shot is ripped in two like paper, with the next under it
- **Tile change**: tiles turn over in random order. Says "another place, same trip"
- **Flashing tiles**: each tile lights up, then shows the next shot. On a strong part of the song
- **Checker**: small squares into the next shot
- **Tiles in your own order**: tiles turn in the order you give, a chosen one first
- **Tiles from a point**: the next shot spreads from where something happens in this one
- **Scattered block reveal**: blocks of random sizes pop in until the next shot covers the frame
- **Same-framing swap**: two shots with the same framing swap on the beats, such as day and night
- **Match cut**: one simple shape or movement stays in place while the world round it changes. For two shots that share a shape, such as a balloon, sun, wheel or plate
- **Over the top**: the view climbs, hangs for a moment and drops into the next shot. For two shots with sky at the top, such as a hill and then the sea
- **Daylight goes out**: the light of this shot dies away and the next one lights up. From day into dusk, night or a dim room
- **Soft lift**: this place sinks away and the next comes in from above. From the ground into the sky, between calm shots
- **Spin through**: turns and dives into something round, and out of the next shot still turning. From a wheel, a plate, a drink or a balloon

### The next shot opens inside this one
For flying into a real object, or out into one, use the first. The others are an inset of the next clip, then a cut to that clip at the clip time the inset reached, so nobody sees the cut.
- **Fly through an object**: the next shot opens inside a balloon, window, screen or arch and the view flies in, or back out into an object of the next shot
- **Open along lines**: light runs out along real lines of a held shot, such as seams or spokes, the areas between them open onto the next shot and the lines fly off
- **Iris open**: the next place opens in a circle from a point in this shot, such as a sun, a wheel or a face
- **Iris to a picture**: a circle grows and holds, so a picture sits in a round window
- **Through an opening**: the next place shows inside an eye, a window or a clock face, and the view flies in
- **Word opens into the next shot**: a word with the next clip inside it grows until it is the whole frame
- **Block reveal**: pieces of the next shot (blocks, strips, rows, a grid) switch on in their places until it covers the frame. One command, with many mixes: `joins-from-blocks.md`
- **Window tiles**: one part of the next shot turns over tile by tile inside this one
- **Strip tiles in bursts**: small tiles that open in thin strips, a quarter of them at a time
- **Grid cells that follow**: only the cells that something of the next shot touches show that shot, and they follow it: a person, an animal, a car, any one thing
- **Snap-in**: the next shot, frozen, arrives object by object on the beat, then runs. A piece says most where this shot makes sense of it: beside a person, on the ground, on a line
- **Snap-in in groups**: the same with pieces that land together
- **Flash, then snap**: an object of the next shot lands as a white shape, then as itself
- **Silhouette flicker**: the white shape of the next person or thing blinks before it is there
- **Dull pieces, then colour**: a snap-in whose pieces land dull and then get their colour
- **Object on a colour, with blocks**: only the object stays on a flat colour, while blocks of its real scene come and go
- **Sketch, then pop**: a quick drawing of the next shot's main thing over this shot, which pops into the real one
- **Drawn on a blank page**: the same on paper, with this shot hidden
- **Full painting**: pencil, then paint, then the whole picture turns real. For the opening of a reel or chapter

### Joins that need the right two shots
Showpieces of 1 to 3 seconds. Read `joins.md` before you pick one, and check the **Needs** in its file.
- **Silk threads**: a line of the shot is drawn out into swaying threads. From and into rows of many colours
- **Raindrops**: puddles open the next shot. Into or out of rain, mist, lakes or wet streets
- **Tiny planet**: the shot curls into a small world and unrolls. From and into wide views with a level horizon
- **Tide**: water rises with the next shot under it. Into water
- **Rising drink**: a drink is poured and fills the frame from below, with the next shot in it. For bars, cafés and dinners
- **Glowing outlines**: this shot's outlines turn into those of the next. From and into strong, clean shapes
- **Passing the light**: this shot's light turns into the next one's, then it melts in. For time going by, with layouts that agree
- **Reflection dive**: the reflection becomes the next place and the camera rolls into it. From still water
- **Memory wall**: the shot shrinks onto a wall of the reel's earlier shots, which becomes the next. For the ending
- **Rising peak**: the next mountain or skyline rises behind this one. From and into clear skylines
- **Sky changes first**: the sky becomes the next place while the bridge or trees before it stay. From a clear sky behind fine shapes
- **Passer-by wipe**: behind someone or something that crosses is the next shot. From a close crosser, into anything
- **Dragged line**: the line of a split screen catches on whoever or whatever crosses it and opens the scene behind. Leaves a split screen
- **Plucked lines**: something that flies, runs or rolls through a grid of scenes bends its lines. Leaves a grid
- **Spray lifts the scene**: a geyser below pushes the upper scene out. From a calm place to a wild one
- **Balloon lifts the scene**: something that rises, such as a balloon, pushes the old scene up and out. Into what lies under it
- **Water fills the next scene**: a waterfall pours into the lower scene until the frame is under water
- **Caught on a head**: the next scene comes down like a blind and drapes over a head, a statue or a tower, which is left standing in it
- **Flying light**: the subject shrinks to a spark that flies and grows into the next subject. From and into clear outlines
- **Torn opening**: paper sheets pop up behind a person or thing, and the next shot opens through them. From a subject near the camera, into a very different place
- **Paper stars behind a newsprint cut-out**: the subject freezes as a newspaper picture while torn stars open the next shot. From an animal or a pose, on a strong beat
- **Torn newspaper strips**: the next shot arrives as torn strips of newsprint, then turns to colour. Into one clear subject
- **Front page**: the shot becomes a photo in a newspaper, and the view dives into another photo. For news the story has, such as an arrival

### With a person or thing cut out
Read `cut-outs.md` first.
- **Title behind a person**: big words between the subject, a person or a thing, and the scene. The words can stay up over the cut
- **Title behind branches or steel**: big words in the sky behind a bridge, trees or masts. From a clear sky
- **Title inside a window**: words behind a mirror, a shop window or a car window
- **Bars close behind the subject**: cinema bars shut while the subject stays in front. They can open again in a later shot
- **New places behind a person**: strips of other shots replace the background while the person or thing stays. Leaves it in a new place
- **Cut-out on a colour**: the subject alone on a flat colour. Leaves a plain colour that the next shot can start from
- **Silhouette flash**: the subject as a white shape for an instant before it is seen
- **Vanish on the beat**: someone or something is gone while the scene plays on. Leaves the empty place
- **Appear on the beat**: the empty place, and on the beat someone or something is there
- **Freeze and introduce**: the shot stops and goes dim, and people or things step out one by one with their names. Near the start of a video
- **Clones**: one person or thing two to four times in the same place, also when the camera moved
- **Clones of light**: the copies as glowing outlines, lines that become the real one, or fading echoes
- **Colour follows someone**: grey ahead of whatever crosses the frame, colour behind
- **Colour pop, object by object**: parts of a dull shot get their colour, lose it and get it back, some in, some out, until all is back. One command: `pmag edit pop`
- **Things light up one by one**: each object glares and settles. Good right before **Flying light**
- **Lights go out one by one**: signs, lamps or candles go dark on the beats, and the next shot comes on. For the end of an evening
- **Sharp vehicle**: what moves, such as a car, a runner or a boat, stays sharp while all round it streaks. Makes a slow ride look fast
- **Glint on an object**: a bar of light that crosses only the object
- **Trace**: a line along the edge of a real thing. Leaves an outline that can become a line, a frame or the next shape
- **Skyline light**: a glowing line runs over a whole landmark from end to end, then goes out, or its lines become three pictures that land on the beats
- **Call-out that follows**: a dot, a leader line and a name that stay with a moving thing
- **Sticker from the footage**: a thing out of a clip as a picture of its own

### Text styles
How the letters look. One for a title, on any font. It can go with a text animation: put the settings of both in one `text`,
or in each one where the recipe has several. **Knockout stack** uses `mask`, so nothing that wipes goes with it, and glass
and neon turn only with `depth` 0.
- **Hollow echo**: hollow copies stack above and below a filled word
- **Inverting word**: letters that turn the picture behind them to its opposite
- **Gradient word**: a word that fades from one colour to another
- **Liquid Glass title**: clear glass letters that bend the shot
- **Softer Liquid Glass title**: the same for busy footage
- **Neon title**: letters blink on like a neon sign, then glow. Over a dark or dim shot
- **Knockout stack**: one word with another cut out of it
- **Highlighter**: a marker stroke under words once they are read
- **Paper label**: words on a torn strip of paper

### Text animations
How words arrive or change. One for a title, if it helps. A change of colour can't be seen on clear glass or hollow letters, and it covers a gradient.
- **Words on the beats**: a name arrives word by word with a click each
- **Lyric words one at a time**: each word alone in the middle, swapped on its time
- **Title that swings in**: deep letters turn from edge-on
- **Letter flip**: each letter tips up into place
- **Title wipe**: words wiped on from the left
- **Masked title**: lines rise from behind their own edge and leave upwards
- **Words that land white and turn red**: keyed place and colour, for words that hit
- **Font flicker**: a held word swaps through fonts
- **Flying light brings in a title**: a light flies in and writes the words as it goes
- **Counter**: a number that counts up and settles
- **Race clock**: a running time and the name of the part at the top. For a race, a hike or a rapid

### Words with the shot
- **Video inside a word**: another clip plays inside a short word. Can go on as **Word opens into the next shot**
- **Light that leaves its source**: a lamp, sun or window of the shot lights up and lets a light fly. Starts any flying light
- **Underline**: a quick, uneven swipe under a word
- **Cross out**: two strokes over what is wrong
- **Button**: a plate opens as its words pop, then a tap
- **Dim for a title**: the shot dims and stays dim under the words
- **Words on the ground**: a short word lies flat on grass, sand or a road, as if painted there

### Lines, marks, numbers and maps
A line can travel: end one where the next thing starts.
- **Ring draw-on**: a ring draws itself round a subject
- **Hand-drawn circle**: drawn on, then boiling in stepped motion
- **Arrow**: drawn on to a point
- **Still call-out**: a dot, a line and a name over a shot that holds still
- **Grid lines**: draw themselves over a still shot and stay. Leaves cells that clips can land in
- **Dividers only**: lines between panels with no outer edge
- **Bar chart**: bars grow while their numbers count
- **Percent ring**: a ring fills to a share
- **Line chart**: a line draws on through its values
- **Route**: a dashed line travels to a dot
- **Route map**: a map whose line draws on from town to town
- **Zoom to a town**: a country, then one even zoom to the town. Into the first shot of that place
- **Map over footage**: the shot blurred, showing through the water of a map

### Many clips at once
- **Clip windows**: one long shot of a person or thing fills up with small clips of the trip
- **Grid build**: a grid of short shots lands on 16th notes under a title
- **Row build**: three insets land side by side, one a beat
- **Cell swap**: one cell of a collage changes its clip while the others stay
- **Picked clips**: a grid of everything filmed, and the chosen ones get an outline
- **Picked clip opens into the shot**: then one cell grows until it is the whole frame
- **Fast-cut burst**: cuts on the song's own hits, then a hold
- **Double exposure**: a second clip shows in the dark parts of the first. From a clear dark shape
- **Rounded inset**: a picture in a picture with round corners
- **Torn photo**: a second shot in a torn paper frame
- **Floating photo card**: a picture turns slowly over the shot
- **Falling sticker**: a picture drops in, overshoots and swings to rest
- **Your own overlay clip**: a film burn or light leak the user filmed, laid over the shot

### On a hit
- **Punch on a hit**: a quick zoom that blurs outwards
- **Flash on a beat**: a white frame or two over the shot
- **Flash that turns red**: white, then red
- **Invert on a hit**: the negative for a split second
- **Glitch hit**: strips and a colour split for about 0.2 s
- **Tracking hit**: a torn band of tape noise
- **Bulge on a hit**: the picture swells and settles flat
- **Tile flash**: white lands tile by tile
- **Motion blur**: a streak that dies away as a shot lands
- **Speed ramp**: one shot runs fast, slows down on its best moment, and runs fast again. On a jump, a run or a splash
- **Snap to colour**: black and white turns to full colour at once. For arriving somewhere
- **Vignette closing in**: like an iris on the last beat of a section. Leaves a dark frame

### Small camera moves inside a shot
- **Snap zoom**: jumps to a face or a thing on a beat and stands still. In shots from 0.8 s
- **Tug**: a short pull towards something that happens, such as hands that meet, and back
- **Slow push**: leans in over the whole shot. For a quiet moment or the last shot
- **Climb along**: runs along rails, a road or stairs, fastest at the cut
- **Follow something**: the view stays with an animal, a boat or a balloon while the world slides past
- **Held picture**: everything stops for 0.2 s on a beat, then goes on. On a jump, a stroke or a splash
- **Stutter on the beat**: one short moment plays two or three times, then the shot goes on. On hands that meet, a splash or a clink

### Light and colour
- **Halation**: the red-orange fringe of film round bright edges
- **Bloom**: bright parts spill soft light
- **Mist filter**: highlights lifted and soft over a wide area
- **Anamorphic streak**: a blue line through each small light
- **Star filter**: a star on each small light
- **Sun rays**: light streams from the sun through trees or clouds
- **Flare crossing the frame**: a flare passes from one side to the other. Into a move the same way
- **Light sweep**: a soft bar of light crosses the shot
- **Warm wash**: a colour climbs from the bottom and only lights the shot
- **Tint**: a gentle colour that keeps light and shade
- **Teal and orange split tone**: teal shadows, orange highlights
- **Duotone**: the whole shot in two colours

### Looks for a shot or a stretch
- **Old film**: black and white, flicker, dust and grain
- **Super 8**: faded colour, grain, 18 pictures a second, gate and weave
- **Super 8 gate**: only the film window with rounded corners
- **Gate weave**: the picture drifts as in a projector
- **VHS**: smeared colour, wobbling lines and noise
- **Camcorder**: a lighter tape look
- **Dream trails**: soft ghosts follow whatever moves
- **Light trails**: lamps leave a fading tail against dark
- **Stop motion**: 8 pictures a second
- **Step print**: 6 pictures a second, each a blur
- **Slow shutter**: a moving camera smears into streaks for about a second
- **Tilt-shift**: a wide view looks like a model
- **Fisheye**: the shot bulges like a wide action camera
- **Lens fringe**: red and blue part slightly at the edges
- **Mirror**: one half reflected over the other
- **Newsprint**: dots in ink on paper
- **Comic dots**: dots of the shot's own colours, for large, plain shapes
- **Letterbox closing in**: cinema bars slide in
- **Rounded frame**: the shot whole with round corners and a narrow margin
- **Rainy night**: dark, drained of colour, rain and a thunder
- **Hide a part**: blocks over a face or a number plate
- **Landing**: a two-second fade to black at the end
- **Hidden magpie**: only while the user has it on

### Seen through a camera
Read `camera-looks.md` first: where the parts go, and which readings are made up.
- **Camera screen**: a focus hunt, REC and a focus box that turns green. For an arrival or an animal
- **Home camcorder**: tape colour, blocky letters, date and time. For people and trips
- **Photo viewfinder and click**: the shot shrinks into a viewfinder and a still is left. For one picture worth keeping
- **Phone camera**: a phone filming, with a tap to focus. For everyday moments
- **Super 8 film**: a film window with sprocket holes. For memories
- **Instant photo**: a flash, then the still fades up on a table. Leaves a photo that the next shot can start from
- **Drone screen**: height, speed and a tracking box. Only for shots from the air
- **Dashcam**: date, time and speed. For driving
- **Trail camera at night**: black and white with a flash. For animals and dark woods
- **Binoculars**: a far thing between two round windows. For wildlife and far views
- **Film-style camera screen, wide**: exposure, histogram and focus over a wide picture
- **Film-style camera screen, upright**: the same on black round a wide picture
- **35mm film strip, wide**: three clips as frames of a strip that slides
- **35mm film strip, upright**: the strip turned upright
- **Film camera viewfinder, wide**: a patch brings two pictures together, a click, and a print is left
- **Film camera viewfinder, upright**: the same in an upright video

### Screens and how it is made
For tutorials and demos: read the tutorial skill first.
- **Floating window**: a screen recording springs in over a soft shot
- **Typing zoom**: the view follows someone's typing
- **Key taps**: one tap for each key
- **Sped-up label**: a label over a wait that runs faster
- **Drawn screens**: a chat, a folder or a timeline, drawn when there is no recording

### Sound
- **Drop-out before a hit**: the song falls away and returns on the downbeat
- **Trailer hit**: a build that ends on the cut, then a deep hit
- **Beach bed**: surf and wind while the sea is on screen
- **Station announcer**: two chime notes, then a voice as in a station hall
