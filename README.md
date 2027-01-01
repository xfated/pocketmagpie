<h1 align="center">PocketMagpie</h1>

<p align="center">
  <strong>An AI-native video editing engine. You and Claude decide what the video should be,
  and PocketMagpie makes it.</strong>
</p>

<p align="center">
  Turn a folder of clips and a song into an edited video, by chatting. PocketMagpie (or
  Pocket Magpie) isn't an AI video editor that makes every choice itself: those stay with you and
  Claude. It is free, open source and runs on your Mac. Your original files are never changed.
</p>

<p align="center">
  <img src="docs/screenshots/demo.webp" alt="A reel made with PocketMagpie: a title over a misty ridge, then hiking shots joined by wipes and mixes" width="720" />
  <br />
  <sub>Made from seven stock clips, with a title, a film look and cuts on the beat.</sub>
</p>

I had far too many videos and never the time to edit them, so I made this. It is young and
changes often, so expect some rough edges.

## Who does what

| | Does |
| --- | --- |
| **You** | Say what you want, give notes, and decide when it is done |
| **Claude** | Finds the idea, picks the shots and their order, and chooses the pace, words, colours and effects |
| **PocketMagpie** | Finds the beats, times every cut to the frame, cuts out people and things, draws, mixes the sound and renders. It also checks each draft for faults it can count, such as a sound nobody can hear |

The effects and transitions are parts that Claude can combine and change, not templates. When an
idea needs a tool that is missing, Claude can [write down what it needs](#contributing).

You can also [make a video without Claude](#without-claude).

## What you need

- A Mac with Apple silicon (M1 or later) and macOS 15 or later. It doesn't run on Windows or
  Intel Macs. It also works on Linux x86_64, where other models that run on the processor
  stand in for Apple's: llama.cpp watches clips, D-FINE and SAM 2.1 find and cut out people
  and things, RapidOCR reads text on screen and YAMNet names sounds. They find less than on a
  Mac (no faces for framing, for one), and watching takes a minute or two for each part of
  a clip. The app and `pmag chat` are still written for a Mac.
- A paid Claude plan (Pro, Max or Team, for example) or an Anthropic API account. Claude does
  the editing through [Claude Code](https://code.claude.com/docs/en/setup), which the free
  plan doesn't include.
- [Homebrew](https://brew.sh)
- About 10 GB of free disk, plus room for your videos. About 4 GB of that is
  models that run on your Mac.

You type a few commands in Terminal to set it up. After that you mostly just chat.

## Install

**1. Get Claude Code and sign in.** Skip this if you already use it.

```bash
brew install --cask claude-code
claude
```

Follow the sign-in steps, then type `/exit`.

**2. Get PocketMagpie.**

```bash
git clone https://github.com/xfated/pocketmagpie.git
cd pocketmagpie
(command -v just || HOMEBREW_NO_INSTALL_CLEANUP=1 brew install just) && just setup
```

The first time takes a while, because it downloads the tools and models. It ends with a check
of your Mac and says how to fix anything that is wrong. If a step fails, run `just setup` again.

**3. Make `pmag` work from any folder.** Run this once, still in the `pocketmagpie` folder:

```bash
echo "alias pmag='uv run --project \"$PWD\" pmag'" >> ~/.zshrc && source ~/.zshrc
```

### On Linux

On Linux x86_64, install [Homebrew](https://docs.brew.sh/Homebrew-on-Linux) and follow step 2
above, which runs `just setup`. Install Claude Code as
[its own docs](https://code.claude.com/docs/en/setup) say.

On a computer with 14 GB of memory or more, `just setup` also downloads BiRefNet (about 1 GB),
which finds a thing that stands out, such as a tree or a tower, when you cut one out without
pointing at it. To choose yourself, set `"models"` to `"strong"` or `"light"` in
`~/.pocketmagpie/config.json` (`"auto"` goes by the memory), then run
`pmag models fetch subjects`.

## Make your first video

Put your clips and a song in one folder, then:

```bash
pmag chat ~/Movies/"My trip"
```

The first time, Claude Code asks whether to trust a folder called `editor`. That is where
PocketMagpie keeps Claude's instructions. Say yes, or Claude can't run anything.
Then tell Claude what you want, in your own words:

> Make a 30 second vertical video of this trip. Upbeat, and use song.mp3. Do it in one pass
> and show me when you're happy with it.

If you'd rather decide along the way, leave out the last sentence. Claude then asks a few
questions and shows you some ideas to choose from before it edits.

The app opens in your browser beside the chat, so you can watch the draft there. To change
something, say it in the chat. Or open **Draft** in the app, click on the picture to leave
notes, and tell Claude you have. For example:

> The start is too slow. Drop the car park shot, and hold the lake a bit longer.

When you like it, ask for the final. It goes in an `Exports` folder inside your clips folder.

Two things to know:

- **The first look at a folder is slow.** A small model on your Mac watches every clip, one at a
  time. About 50 clips can take over an hour. It only happens once per clip.
- **You can stop and come back.** Run `pmag chat` on the same folder and it carries on.

Other things you can ask for:

- "Colour grade all the photos and videos in this folder." ([more](#grade-a-whole-folder))
- "Make it feel like a video I love." Claude tells you how to add that video.
- "Get creative." Claude names the edit most people would make, then looks for something only
  your clips have. It lasts for that video.
- "Give me a square version too."
- "Slow the jump down and put a whoosh on it."
- "Which song would suit this video?" Claude searches the web for songs by what they are about,
  their lyrics or what is trending. Put a recording of the one you like in your folder.

## Five directors

Claude plans each video in one of five ways. Say which you want, or Claude asks:

- **Highlights director** tells a story from your best shots and what happened, with a few big moments and mostly clean cuts between. Good for
  memories, people and real moments. Any clips will do.
- **Flashy edit director** runs one editing idea through the video, such as places that arrive piece by piece, and picks only the shots that suit it.
  Nearly every join is special and different, in time with the song. Good for showing off a trip with an edit that people watch twice. It needs
  clips held still, with clear things in them: windows, boats, towers, people.
- **Movie director** has one visual idea that keeps coming back and grows, and sets rushes of quick glimpses against long looks, all
  in one look of its own. Many quick cuts are tied together by one material, such as burning light or handwriting, with a few bold moments. Good
  for a catchy video that people watch to the end, even without sound. It needs many different clips, and a song with quiet parts and a lift helps.
- **TV ad director** takes one idea that your clips already show, such as two people who always move together, and builds strong, simple pictures
  around it: two moments side by side, one bowl on a plain background, or a person in front of big words. Good for a trip, a place, a meal or
  something you made that should look as strong as a great ad. It doesn't sell or boast. It needs clips in which people or things stand out
  clearly, and a song with a strong beat and quiet parts helps.
- **Cinematic director** is calm and does little to your clips: only your most beautiful shots, the same colours throughout, as in a film, and mostly plain cuts
  that follow the light of the day. Good for a quiet trip or day that should feel like a film. It needs clips held still with one clear thing in
  them, best with soft or low light. Words are few.

With the Movie director, Claude first offers you up to three stories that your clips can show, such as the day as it was, a couple from
first love to marriage, or a tale everybody knows. You pick one and change it together, and Claude builds only once you both like it.

The Highlights director is what you get when you don't choose. The Flashy edit director learns most from videos you like, so
add one or two.

## Several videos from the same clips

A workflow is one direction for your footage, such as a quiet story of two people or a fast, grand
scenic reel. Each workflow has its own brief (with the inspiration video it follows), song, settings,
pitches, cut and drafts. The reference videos you added, and what was seen in your clips, are
shared, so nothing is watched or measured twice.

Claude can also keep the best parts of a video you like, such as how one shot turns into the next,
as examples for every folder. Each is a sheet of stills and a few words, with no video, in
`~/.pocketmagpie/reference-parts`. `pmag reference parts` lists them, and
`pmag reference forget <name>` removes one.

To make a second video, choose **Make another video** on the page's home, or ask Claude. The name
beside your trip then shows the open workflow: choose it to switch or to start more. In the `pmag`
pane beside the chat, `/workflow new "Grand scenic"` makes one (add `--copy` to start from where you
are), `/workflow` lists them and `/workflow switch <name>` moves between them. If you switch while
Claude is working, it carries on in the workflow it was in.

## What leaves your Mac

Your video files are never uploaded, and everything is rendered on your Mac. Claude is sent
small sheets of stills from your clips and text about them, and the words heard in your song, so
that it can choose pictures that fit them. It isn't sent the location saved
in your clips. To suggest songs, Claude searches the web with general words, such as a mood or an
artist. It is told to leave out the people in your clips, file names and any place you didn't name. When you ask
Claude to learn your style, it also reads what you wrote about your videos in the last ten folders
you opened, with those folders' names. PocketMagpie has no account and no usage tracking of its own.
The Effects page, and a question of Claude's that shows an effect, fetch short example videos from
pocketmagpie.com, each once. Nothing about you, your clips or your answers is sent.

## More in this page

[Grade a whole folder](#grade-a-whole-folder) · [The app](#a-tour-of-the-app) ·
[Settings, colour, sounds and maps](#make-it-yours) · [Without Claude](#without-claude) ·
[More about `pmag chat`](#more-about-pmag-chat) · [The shell](#the-shell) ·
[More about the install](#more-about-the-install) · [Commands](#command-cheat-sheet) ·
[Questions](#faq)

## Grade a whole folder

To get graded copies of your photos and videos, without making a video of them, start
`pmag chat <folder>` and ask: "Colour grade all the photos and videos in this folder." You need no
song and no settings. Claude looks at every file, fixes its colours, lights parts of it with masks
where that helps, and makes files from the same place match. It shows you before and after, and
asks once before it writes the copies.

The copies go to `Exports/Graded` in your folder, with the same names, ending in
.jpg or .mp4. Photos keep their full size, and videos their size, length and sound. Your
originals never change, and the copies hold no location. HDR videos come out in normal colour. RAW photos (DNG) can't be graded yet.

Not happy with some? Say so, such as "the beach ones are too warm", and only those are made again.

To ask from Claude Code itself instead, run `pmag claude-skill` once. Then open Claude Code in any
folder and ask: "color grade everything in this folder". `pmag claude-skill --remove` takes it away.

## A tour of the app

The app is a page in Chrome, on your Mac. `pmag chat` opens it, or run `pmag app`. Everything
you need while making a video is on it. When you use `pmag chat`, what you ask Claude on the page
goes to that chat.

**Home** is where you start: your clips, then your videos. A video you are working on has a card
with four steps, **Scenes**, **Idea**, **Draft** and **Export**, and what to do next. A step with a
dashed line isn't ready yet.
The magpie sits at the step that comes next. It hovers when it is your turn, and circles while
Claude or your Mac is working. Press the name of your trip on any page to come back here.
**Your trips** opens another folder.

**Ask Claude** is on every page. Write what you want, such as "add more animals", and Claude does
it while you watch. The **+** adds a song, a video you love, that video's song, or more clips. **A song you've used**
there takes one from an earlier video.
This uses your own Claude Code, so sign in to it once first. If Claude is open in `pmag chat`,
it answers there. To move the conversation to the page instead, press **Bring Claude here**: Claude
then stops in Terminal.

### Your idea: say what you want

Once your clips are ready, **Describe your video** opens one page for it: what it should feel like,
your director, the song and inspo, the length, the colours and light that guides the eye. All of it
is optional and saved as you choose it, and **Make my video** asks Claude for a first draft. After
a draft, the **Idea** step opens the same page: what you change there, the song and
inspo too, says that it isn't in your draft yet, and **Make draft** brings it in.

With the Movie director, Claude suggests up to three stories from your clips on the same page. Pick
one with **Use this story**, or write what you would like and Claude writes that version for your
yes. The film is only made once you agree. **Change it** offers the choice again later. While stories
wait for you, the other pages lead there with **Pick your story**.

### Clips: everything in your folder

Every video and photo in your folder, by the day it was filmed and under its own file name, with
what is still getting ready and which files can't be used. Press one to play it. **Add clips** opens
the folder, and **Look for new clips** then finds what you put there.

### Scenes: choose what goes in

Every scene of your trip, grouped by what is in it. A tick means that it is in the video, and a ★
marks a good moment, used or not. Claude ticks first, then you change what you like: one scene or
a whole group. Claude never undoes your ticks unless you ask, and when it changes some, the page
says how many and offers **Undo**. Unticking a scene that the draft shows takes it out of the next
draft. To keep a scene out of the video for good, press it and then **Don't use this scene**.

Fold a group down to its title when you don't need it. The magnifier searches, and groups the
scenes by day. Press a scene to play it, choose the part to use, change its tags, or correct what
Claude thinks it shows.

What you changed waits in the bar at the top. **Make draft** asks Claude for a new draft with it.

### Draft: see it and say what to change

Drag along the timeline to move through the draft. Whenever it stands still, the page lists what is
in the picture and the sound at that moment. Press what you mean, or just write. **Look** also shows
the shot before and after its colours and effects, with a line to slide between them.

**Change this** asks for a change in this video. **Love this** keeps it, and Claude learns from it for
your next videos. The × beside **You love this** takes it back, unless you said why: then you change
or remove it in the list. You can also write a note on the whole video, or press the picture to leave
one on a spot. With the cursor in the note box, **From here to…** marks a longer part, and **Keep
this bit** tells Claude to leave something as it is. The × at the top drops a note that you started
by accident.

**Do it yourself.** Pick a clip and press **Swap this clip** to use another moment or another scene, or pick
words and press **Change the words**. **Make draft** then draws it on your Mac without Claude, in the same
place and just as long. Some shots are made to fit their moment, such as one that flows into the next. The
page says so, and Claude can change those.

The menu on the draft's name holds every earlier draft, and your ideas for other videos.

The button on the picture's corner shows the draft on the full screen. There, a press on the
picture plays or pauses.

**Frame by frame** lays out the real frames of the draft, with your inspiration video at the same
moment beside it.

| Key | What it does |
| --- | --- |
| Space | Play or pause |
| ← → | The beat before or after |
| , . | One frame back or forward |
| [ ] | The shot before or after |
| L | Full screen |
| F | Frame by frame |
| C | Write a note |
| X | Take this shot out |
| K | Keep this bit |
| R (hold) | Your inspiration video over the draft |
| Esc | Leave the note box, then what you picked, then frame by frame. Also leaves full screen |
| ? | Show this list |

**Save this video** makes the finished video in full quality.

### Export: your videos

When your newest draft is ready to save, **Save this video** is here too. A video you just
finished plays at the top, with **Show it in Finder** and **Change something**. Under it are your
other finished videos. A new one never replaces an old one. A horizontal one can be saved as a
copy in another shape, with the whole picture and black bars.

### Effects: what to use and what never to

Short examples of the effects and transitions. Tap a heart, and Claude uses it where it fits; tap
thumb down, and it leaves it out. Open one to say when or why, or that you like it only sometimes.
Search them, or look through one kind. The examples need the internet the first time each is shown,
or get them all beforehand with `pmag effect-examples fetch`.

### My style: what Claude thinks you like

What Claude learned about your taste, and where from. It counts for every trip. Correct it, remove
it, add to it, or answer what Claude isn't sure about. The effects you love, love only sometimes or
don't want are here too, and the looks you saved.

Press **Learn my style** there or on the Effects page, or say "learn my style" to Claude, and it asks a question or two, then shows you things to tick.
What you tick is kept here.

**Songs you've used** lists, for each video idea, the part of the song that its newest draft or final
plays, without any other sound. Play, rename or delete them. The most saved is 300: change it with
`most_used_songs` in `~/.pocketmagpie/config.json` (0 saves none).

Say "tidy my preferences" in the chat, and Claude merges the ones that say the same and asks you
about those that contradict. Say "undo" to get them back, for up to 30 days.

## Make it yours

**Vibes.** A vibe sets the pacing, which moments win, the colour look, how closely the
colours of your clips are matched, and the song's fade.
Start from `calm`, `upbeat`, `cinematic` or `nostalgic`, then tune it:

```bash
pmag set vibe=cinematic length=45
pmag set pacing.high="1 beat"
pmag save-vibe my_style        # keep these settings for every folder
```

To leave whole clips out of the cut, list them in `exclude_clips`. Their places are refilled,
and any inset or collage that uses them is removed. `exclude_clips=null` brings the clips back.

```bash
pmag set exclude_clips=c014,c022
```

**Formats and sizes.** Pick any of `landscape_4k`, `landscape_1080`, `reels_vertical`,
`feed_portrait`, `square`, `portrait_3x4` (3:4), `portrait_2x3` (2:3), `landscape_3x2` (3:2),
`landscape_4x3` (4:3) and `cinema_21x9` (21:9), with `pmag set formats=...`. Run `pmag sizes` to
see the exact size and framing of each video before you render. To choose which part of a wide
shot a vertical video shows, use `pmag edit crop`. If the subject walks across a wide shot, run
`pmag set framing.follow=true` and the crop follows it, second by second.
`framing.follow_smoothing` is the number of seconds of the reel averaged around each moment
(2 means a window of two seconds, 0 means none), and `framing.follow_speed` is the fastest
the crop may move, as a part of the picture per second of the reel, whatever the speed of the
shot. An axis you set by hand with `pmag edit crop --x` or `--y` stays where you put it, and
the other axis still follows. In fit mode a shot shows the whole picture and has nothing to
follow, unless you set a crop on it. Following applies to shots, reversed shots and insets
(inside the inset's box), but not to frozen shots. The two defaults were measured on a few
real clips, but how the movement looks has not been judged by eye, so watch the draft.

**Colour.** Use a built-in look (`pmag luts list`) or add your own LUT with
`pmag luts add`. Shot in log? Tell PocketMagpie once per camera with
`pmag set-folder`, and every clip is converted for you.

**Your own touches.** Add a logo or watermark with `pmag pictures add`, or turn a thing in one
of your clips into a sticker with `pmag pictures from-clip`. Add sound effects
with `pmag sounds add`, or make some with `pmag sounds make whoosh --name whoosh1` (no
licence question). `pmag sounds kinds` lists what it can make: trailer hits and builds, vlog
and retro sounds, weather and nature. Free packs such as Kenney's Interface Sounds (CC0)
work with `pmag sounds add`; keep any pack on your own Mac, never in the repo.
`pmag sounds kit` holds 320 effects such as whooshes, hits, pops and clicks from
[Wyzowl's SFX Kit](https://github.com/wyzowl/sfx-kit) (CC0, no credit needed), each with what it
fits and what to avoid. The first `pmag sounds get kit:<id>` downloads the whole kit (24 MB) and
keeps it in `~/.pocketmagpie/downloads`; after that Claude can use any of them without asking.
`pmag sounds pair Whip` suggests sounds that go well with an effect, and why.
`pmag sounds find <words>` looks for sounds you may use. Real recordings of nature
and places come first, such as birds, rain, thunder, waves and a coffee shop. `pmag sounds get`
fetches them from Ubuntu's copy of [Blanket](https://github.com/rafaelmardojai/blanket)'s
sounds or from the [US National Park Service](https://www.nps.gov/subjects/sound/gallery.htm)
(up to 43 MB each time). After the recordings, `find` looks on Openverse and, with a free key in
`~/.pocketmagpie/config.json` as `freesound_key`, Freesound. It shows only sounds that need no credit.
`--licence any` adds CC BY ones, whose credit must go in your caption; `pmag render` prints it. Claude asks you to run `pmag approve` before it
downloads one with `pmag sounds get`; the request names the sound and its licence.

A sound cut from a reference with `pmag sounds extract` is reference only: never for a posted video, and render
warns if one is in your cut. With `--from-song` it cuts a part of a kept song instead, such as its spoken part, and
that may be posted if the song may. Sounds you make are your own. Place any of them in the edit with
`pmag build`. See what an edit can use with `pmag effects`, and the cuts, dips, mixes and
wipes between shots with `pmag transitions`. A shot can also zoom, push, pan or turn inside its own picture:
`pmag moves` lists how. A second clip can play over the first: a picture in a picture,
two clips side by side, or one above the other (`insets` in `pmag build`), and one can
freeze while the other plays. Draw a map with the `map`
effect: countries, states, towns and lakes, with routes, pins and zooms, but no streets. It
uses only the places you name, never the location in your clips; `pmag maps find` looks one
up. Add words to the picture with the `text` effect: a font from the font set, cursive ones
included, or one installed on your Mac (`pmag fonts`), any size and colour, and optionally an outline, a shadow, a curve, and words
or letters that arrive one by one. Every look is a setting and no style is applied unless you
choose it: `pmag effects text` lists every setting.

**The hidden magpie.** An easter egg, off unless you turn it on: with `pmag magpie --hide`,
the edit has a black magpie fly into one scene of each video, land on a rock, post, roof or
railing, look around and, when the shot is long enough, fly out again. It enters from outside
the picture, and its feet stay on the perch as the camera moves.
The command changes this folder's video; add `--every-video` for all of yours. Turn it off
with `--no-hide`, then render again: the edit stays as it is.

**The end card.** If you want to say what you edited with, `pmag signoff --end-card`
adds a short "made with PocketMagpie" card after your reel, in silence (1.8 seconds, or 1.2 to
5 with `--seconds`). It is off unless you say yes; `pmag chat` asks you once. The command changes this folder's
video; add `--every-video` for all of yours. Turn it off with `--no-end-card`, then render again.

- `--look magpie` (the default): the last picture shrinks into a small magpie and melts into its
  colours, on black, and "made with PocketMagpie" rises below it. `--background white` for white;
  `auto` takes warm white, or black for a very light picture.
- `--look soft`: the last picture blurs and darkens, the magpie is drawn over it in white and
  the words rise below. `--background` has no effect.

**Captions.** `pmag captions` turns the speech in your clips into text, timed to the reel.
It uses the speech model that `just setup` downloads. On Linux it skips clips in which it hears
no voice and names them; `--every-clip` hears them too.

**Voiceovers.** Record your own voice and add it with `pmag sounds add` (`pmag songs add <file> --or-sound`
also takes a track that may be a song or talk, and keeps one without beats as a sound), or have your Mac say a
text in a generated English voice. That needs a model of several hundred MB, which only
`pmag models fetch voice` downloads:

```bash
pmag models fetch voice
pmag sounds voices
pmag sounds say "Next stop, the harbour." --name stop1 --voice george
pmag sounds say "Next stop, the harbour." --name stop2 --style announcer
```

The voices are emma and isabella (British women), heart and bella (American women), george
(British man), and michael and fenrir (American men). Without `--voice` it is emma. The style
`plain`, the default, is the voice as it is. `announcer` puts a two-note chime before the words
and makes the voice sound as in a station hall. `--speed`, `--chime` and `--no-chime` change
either style.

Or just ask Claude for a voiceover. It can dip the song under the voice, and `pmag captions`
writes its words. The voices are the model's own fixed set, and there is no way to copy
someone's voice with them.

For your own recording, or other settings, make a treated copy of any sound: it trims low or
high sound, or adds a soft echo of a room. The original stays:

```bash
pmag sounds treat my_take --name my_take_hall --low-cut 180 --high-cut 7000 --room 0.28
```

**Alternatives.** Ask for up to three different cuts of the same footage with
`pmag assemble --alternatives 3`, then switch between them with `pmag edit pick b`.

## Without Claude

You can also make a video with commands only, with no Claude plan. PocketMagpie then picks and
cuts the shots by its own rules.

Clips can be `.mp4`, `.mov`, `.mkv`, `.insv` and more, from a phone, action camera or drone.
A GIF is a video clip too, without sound, and it plays once.
Photos (JPEG, PNG, WebP, TIFF and HEIC/HEIF) are clips too, and can be shots in a reel you build by hand. A Live Photo's HEIC is its still;
its MOV is a video clip. Other files in the folder are left alone.

**1. Open the folder and make a reel.**

```bash
pmag open ~/Movies/"The ridge"
pmag make-reel --song ~/Music/song.mp3 --vibe upbeat --length 30 --formats reels_vertical,square
```

`pmag open` says which folder it works on, how many videos the last scan found, and what
to run next. `pmag active` shows that folder again with the settings in use. Most commands that work on
the folder start with a `Folder:` line, so you can check each time that it works on the right
one. Commands that don't depend on a folder, such as `taste`, `sounds`, `effects` or `docs`, have
no such line.

`make-reel` runs every step for you: it makes small playable copies of your clips, finds
their best moments, studies the song, cuts the reel and renders a draft of each format.

**2. Watch it in the app.**

```bash
pmag app
```

The app opens in Chrome on your project. Go to **Draft** to play it, step through it shot by
shot, and see why each shot was chosen. **Clips** shows everything in your folder.

**3. Change what you don't like.** For example:

```bash
pmag edit pace high "2 beats"   # cut less often in the loud parts
pmag edit swap 3 c004_w02       # show another shot in place of clip 3
pmag edit look warm_film --strength 0.6
pmag edit grade --clip 2 --exposure 0.3   # brighten clip 2 (omit --clip for the whole reel)
pmag scopes --clip 2                      # measure its light and colour, and its white balance
pmag colours c003 c014                    # which colours those clips hold
pmag edit zones 2 '[{"grade": {"exposure": -0.5}, "key": {"light": [0.7, 1]}, "invert": true}]'
                                # darken all but the light parts of clip 2
pmag by-hand                    # list the shots and words you can change in place
pmag by-hand '[{"part": "clips/3", "clip": "c004", "at": 12.5}]'   # another moment, and a new draft
pmag edit undo                  # changed your mind
pmag render                     # a new draft of the latest cut
```

Every change is a new revision, so you can always go back with `pmag edit undo` or
`pmag edit restore`.

To stop a render, press **Stop** in the app or run `pmag render --cancel`. It stops the render
of the open workflow, wherever it was started, and returns once it has ended. Finished videos
stay.

**4. Save it.** Press **Save this video** under Draft or Export, or run
`pmag render --final`. The finished videos go in an `Exports` folder inside your project
folder, ready to post. For another shape with nothing cut off, `pmag black-bars <video>` lists
the shapes, and `--formats` saves them with black bars.

## More about `pmag chat`

**Choosing a folder.** Without a folder, `pmag chat` asks which one: it lists your recent
folders (type a number), or you type a folder path (Tab completes it). Ctrl+C or Ctrl+D at the
question starts nothing. A folder that has never been scanned starts a new project, and a
folder you used before carries on where it stopped. Where there is no terminal to ask in, `pmag
chat` uses the open folder. If a chat is already running in tmux on another folder, `pmag chat
<folder>` refuses with "A chat is already running on <folder>" and tells you to quit it first.

**What it starts.** It installs Claude's editing kit in `~/.pocketmagpie/editor/`, starts the
app (`--port <number>` to change it), prints the link to it and starts Claude Code there.
Claude greets you and starts. The app stops when you leave the chat. If another program already
uses the port, `pmag chat` says so and starts Claude without the app. Claude Code asks once
whether to trust that folder, and every `pmag` command is refused until you say yes.

**One chat at a time.** Only one chat runs at a time. If the running chat is in tmux, `pmag
chat` switches to it. If it runs outside tmux, `pmag chat` tells you to go back to that
terminal.

**If it stops at once.** A chat needs a folder and Claude Code: without Claude Code, or with no
terminal to ask in and no open folder, `pmag chat` stops before anything starts and says what
to do. The kit folder keeps only its own Claude files: a file of yours there that Claude Code
would load, such as `CLAUDE.local.md`, is removed, and `pmag chat` names it.

**The app on its own.** `pmag app` opens Chrome, or your default browser when Chrome can't
open. If no browser opens, it keeps running and prints the link to open yourself. That page can
only look; start the app again once a browser can open to make changes. If the app already runs,
`pmag app` opens its page again, with the key to make changes, instead of failing on the port.
If it crashed or hangs, `pmag app --restart` stops the one on the port and starts it again. It
only stops a PocketMagpie app, and says so otherwise.

**Who studies the clips.** The video model on your Mac watches them first, and Claude reads
what it wrote and checks the moments it wants to use on stills. With many clips, Claude may
offer a cheaper Claude model for the first pass.

In its editing session, Claude works under firm rules:

- It runs only `pmag` commands, can't change files, and looks only at the sheets of stills that
  `pmag` makes. Apart from what `pmag` fetches, it can only search the web, not open pages, and is
  told to search only to suggest songs.
- A final render names the cut it rendered, by its revision.
- Notes, comments and the brief never say where your clips were filmed.
- It always says no when any tool offers to send usage data.

## Find clips by what is in them

`pmag tags groups` lists what your clips show, such as cars, trains, waterfalls, trails or
walking, and which clips have each. `pmag tags find waterfall walking` lists the clips that have
all the words. A clip can have several tags. The tags come from the text already saved: what the
video model wrote, your moments and notes. Nothing is watched again, and clips not watched yet
have few tags until `pmag watch --all --background` has read them.

Tags are hints and can be wrong, so check a shot before you use it. Fix one with
`pmag tags add waterfall c014` or `pmag tags remove car c014`. When your own
description of a clip (`pmag notes set`) names something that can be tagged, its words replace the
video model's for that clip.

## The shell

Type `pmag` on its own in a terminal to open the shell. It first asks which folder to work
on, listing recent ones; `pmag shell <folder>` skips the question, and `pmag shell --watch`
never asks. It stays open. The top shows the
folder you work on, the status of each step, the next command, your brief, the current
revision, anything waiting for your approval, whether the app is running and the last few
commands, with who ran each. It refreshes every second. If the folder has moved, is on a
drive that isn't connected or can't be read, the top says so and how to fix it.

Type a command with a `/` in front to run it: `/scan` runs `pmag scan`, and `/status --json`
runs `pmag status --json`. Type `/` to see the commands, Tab to complete the one you are
typing, `/help` to list them and `/help <command>` for one of them. Inside the shell,
next steps and fixes name commands as you type them there, such as `/scan`.
`/app` starts the app, and it stops when you quit. When the app already runs, `/app` opens its
page again; if it hangs, `/app restart` stops it and starts it again.
Its errors go to `~/.pocketmagpie/app.log`; if it stops at once, no browser opens or another
program uses the port, the shell says what to do. If the shell itself crashes, it writes the
error to `~/.pocketmagpie/shell.log` and opens again; if it crashes within 10 seconds of
opening, it stays closed so that it can't loop.
`pmag app` does not run inside the shell; use `/app`. `/clear` clears the output and
`/quit` leaves. While a command is running, `/quit` and `/ai` are refused until it
finishes. Ctrl+C stops the running command, and Ctrl+Q stops it and quits. To copy text, such as an
error, drag over it with the mouse; it is on the clipboard as soon as you let go. Holding still for
about a second ends the drag and copies too.

Tab also completes folders and files: after `/open ~/Mo`, Tab gives `/open ~/Movies/`, and
when several names fit it fills the shared start and lists them under the line. After an
opening quote, such as `!ls "my`, Tab completes inside the quote and closes it after a
file. Start a line with `!` to run a terminal command without leaving the shell: `!ls`,
`!pwd`. `!cd <folder>` changes the folder that terminal commands and pmag commands run in;
it works only on its own line, and a folder name with spaces needs quotes. `!pmag
<command>` is refused and names the `/` command to type instead. The line gets a yellow
border while it starts with `!`. Programs that take over the screen, such as `vim` and
`less`, don't work here. A job left running with `&` is stopped when its command ends.
Terminal commands other than `pmag` are not written to the activity log, and Claude can't
use them.

Type `/ai` (or run `pmag chat`) to talk to Claude. With tmux, the window splits: Claude on
the left (about two thirds of the width) and the shell on the right. It shows each command
Claude runs and the result, and it takes your commands while Claude works: type
`/reference add <file>`, `/song <file>` or `!ls` there. `/ai`, `/chat` and `/quit` are
refused there until Claude exits. Press Ctrl+B then the left or right arrow to move between
Claude and the shell. In the tmux session pmag makes for you, clicking a pane works too.
Claude's pane has the focus. If Claude stops with an error, for example when it is not
signed in, the Claude pane stays open with a note
until you press Enter. Without tmux, Claude runs in the terminal as before, and `pmag shell --watch`
in a second terminal gives a read-only view of what Claude runs; if Claude stops with an error
there, the note waits for Enter before the shell comes back. If tmux can't split the window
(too narrow, or tmux before 3.1), Claude runs in the same terminal. If you detach from tmux
while Claude runs, `pmag chat` takes you back to it. In the tmux session pmag made, if the
shell pane beside Claude has closed, `pmag chat` opens it again before it takes you back.

## Move to another Mac

Everything you made or kept in PocketMagpie, such as your taste, songs, sounds, pictures, LUTs,
saved techniques, parts of reference videos, lives in `~/.pocketmagpie`. The chats with Claude are kept by Claude Code in
`~/.claude/projects`. To take it all with you:

1. On the old Mac, run `pmag export`. It writes `~/Downloads/pocketmagpie-<date>.zip`.
   Add `--project` to include the notes and edits of the open folder.
2. Copy the zip to the new Mac, install PocketMagpie there, and run `pmag import <zip>`.
   Add `--project` after `pmag open <folder>` to bring the project's files, if the new Mac has
   the same footage.

Import only adds. A file that is already there and differs stays as it is, and the answer lists
it. Run again with `--replace` to use the zip's file: the old one is first copied to
`~/.pocketmagpie/backups`. `--dry-run` shows what would happen and changes nothing.

The example videos of effects don't go in either: the new Mac fetches them again. The small
copies, caches and drafts of a project stay out of the zip unless you
add `--everything`, which needs `--project`. Models and fonts never go in: `pmag models fetch` and
`pmag fetch-fonts` download them again and check them. The paths of this Mac, the programs it uses and your Freesound
key are never written, and the new Mac keeps its own. Only you can import: Claude can export,
but only to `~/Downloads`.

## More about the install

`just setup` installs only what is missing and never upgrades tools you already have. Models are
downloaded once and then work offline. Run the check of your Mac again at any time with
`just doctor`. `pmag models fetch` gets any model, or part that draws text, that is missing,
except the voice model (`pmag models fetch voice`), the song splitting models
(`pmag models fetch stems`, about 1 GB, for one song's voice over another's band and for taking
voices out of a clip's sound) and the larger
cut-out model (`pmag models fetch cutouts-large`).

<details>
<summary>What gets installed, and why</summary>

| What | Why |
| --- | --- |
| [just](https://just.systems) | Runs the project's commands, such as `just setup` |
| ffmpeg-full | Reads and renders video. The standard `ffmpeg` lacks a filter we need |
| whisper.cpp | Turns speech and song lyrics into text, with the time of each word |
| node@24 | Runs the program that draws text. Kept apart from any Node you have |
| exiftool | Reads the camera and lens details of a clip |
| tmux | Splits the terminal, so you can watch Claude work beside it |
| uv | Installs Python 3.12 and the exact package versions in `uv.lock` |
| Google Chrome | Shows the app |
| Git hooks | Check every commit for errors and forbidden files |
| Beat model | Finds the beats in a song |
| Speech models | Turn speech into text, for captions, and find its language |
| Video model | Watches your clips and writes down what happens (about 3 GB; run by llama.cpp on Linux) |
| Cut-out model | Cuts out and follows things in a shot |
| Larger cut-out model (only with `pmag models fetch cutouts-large`) | Can find more of an object from one point, and is slower (about 320 MB). Turn it on with `pmag set-folder cutouts.model=large` |
| Subject finder and sound model (Linux only) | Find people and things, name sounds, and tell whether a clip has a voice; a Mac has Apple's own |
| Stand-out model (Linux with 14 GB of memory or more) | Finds what stands out in a shot, such as a tree or a tower, to cut it out (about 1 GB) |
| Voice model (only with `pmag models fetch voice`) | Says a text for a voiceover |
| Voice cleaner | Keeps only a voice close to the camera in a clip's sound, and takes away hiss, hum and wind (about 9 MB) |
| Song splitting models (only with `pmag models fetch stems`) | Split the voice, drums and bass off songs, when a mix uses two or more, and take voices out of a clip's own sound (about 1 GB) |
| HyperFrames | Draws titles and other text, with a small browser of its own (about 400 MB together) |
| Font set | Fonts for text, from Google Fonts (about 20 MB). Downloaded once into `~/.pocketmagpie/fonts`, not installed on your Mac |

ffmpeg-full brings about 100 Homebrew libraries and updates shared ones, which can break
older Homebrew tools that rely on them.

To draw maps from place names, run `pmag maps fetch` once. It downloads the public-domain
[Natural Earth](https://www.naturalearthdata.com/) map data (about 80 MB) and keeps a 28 MB
copy in `~/.pocketmagpie/maps`.

`just setup` runs `pmag fetch-fonts`, which downloads the font set. Fonts over 1.4 MB, mostly
Chinese, Japanese and Korean ones, are left out; get them by name or language, such as
`pmag fetch-fonts japanese`. A font of the set is always drawn from this download, also when
your Mac has one with the same name. All are under the SIL Open Font License or Apache 2.0, so they are
free to use in videos you post.

`pmag chat` has the video model watch your clips. To start that yourself, run `pmag watch --all
--background`. It watches the best part of every clip first, then the rest, and `pmag watch
--progress` shows how far it is. Claude then reads what the video model wrote instead of
watching the clips itself. A clip is watched in parts of a few seconds, two at once. More at
once can be faster but needs more memory: `pmag set-folder health.parts_at_once=3`.

The video model, renders and proxies wait while your Mac reports that memory is short,
and stop with an error if it stays short. The video model's run also ends when the Mac
reports critical pressure; set `health.stop_at_critical=false` to turn that off.
`pmag health` shows what the Mac reports. The limits are the `health` settings of the
folder (`pmag set-folder`), which are placeholders until they are measured on a Mac.

</details>

### Titles and text

Words on a video are drawn by [HyperFrames](https://github.com/heygen-com/hyperframes), with its
usage reports turned off. `just setup` installs it. If a shot with text says that something is
missing, the message says how to fix it. To use your own copies, set `graphics_launcher`,
`graphics_node` (22.19 or newer) and `graphics_browser` in `~/.pocketmagpie/config.json`.

## Command cheat sheet

| Command | What it does |
| --- | --- |
| `pmag open <folder>` | Choose the folder to work on |
| `pmag active` | Show the folder and the settings in use |
| `pmag workflow` | List the workflows of the folder. `new <name> [--copy]`, `switch`, `rename`, `remove` (deletes nothing) and `restore` |
| `pmag status` | Show each step and the next command to run |
| `pmag make-reel --song <file>` | Run every step, from clips and a song to a draft |
| `pmag songs` | List the songs kept in `~/.pocketmagpie/songs`. Use one again with `pmag song --kept <name>`, and say where one may be posted with `pmag songs set` |
| `pmag songs used` | List the parts of songs that your videos played. Use one again with `pmag song --used <id>`; rename or remove one with `pmag songs used rename` and `remove` |
| `pmag songs match <song> [<other>]` | Find bars where one kept song, or two, can be stitched |
| `pmag songs join <part> <part>...` | Join parts such as `name:-42.5 other:12-` on the beat into a new kept song |
| `pmag songs over <voice> <band>` | Find where one kept song's band fits under another's voice |
| `pmag songs mix <json>` | Lay parts of kept songs, or their voice, drums, bass or other stems, over each other on one beat grid into a new kept song |
| `pmag effect-choice like\|sometimes\|dislike <name>`, `list`, `forget <name>` | Keep which effects and transitions you love, love only under a `--condition`, or don't want. One that Claude made up is kept with a guide to make it again. `pmag effects-fit` never suggests one you don't want. `--video-type` keeps it for one kind of video |
| `pmag effect-examples`, `fetch [<name>...]` | List the example videos of effects, or fetch them from pocketmagpie.com to have them without internet |
| `pmag export [zip]` | Write your settings, taste, effect likes and dislikes, songs, sounds, pictures, LUTs, techniques, parts of reference videos and Claude chats to one zip. `--project` adds the open folder's notes and edits |
| `pmag maps fetch`, `find`, `positions` | Get the map data once, look up a place, and tell where a map's places are in the frame |
| `pmag import <zip>` | Add what a zip holds. Files that differ stay as they are unless `--replace`, which keeps a backup. `--dry-run` shows the plan |
| `pmag app` | Open the app in Chrome |
| `pmag` | Ask for a folder, then open the shell: the folder's state and a line for commands |
| `pmag chat` | Edit with Claude |
| `pmag claude-skill` | Let Claude Code, opened in any folder, grade its photos and videos |
| `pmag set key=value` | Change settings, such as `vibe=calm length=20` |
| `pmag scopes` | Measure the light and colour of the clips, before and after their grade, and the warmth and tint that would make a grey neutral |
| `pmag colours` | Measure which colours the clips hold, each one's main colours and those of the project |
| `pmag edit <change>` | Change the cut: `swap`, `move`, `trim`, `pace`, `hero`, `look`, `grade`, `speed`, `crop`, `zones`, `pin`, `unpin`, `fork`, `pick`, `undo`, `redo`, `restore` |
| `pmag place <json>` | Work out crops that put a subject, a horizon or an inset at a wanted place and size. Changes nothing |
| `pmag grades` | Grade every photo and video of the folder by itself, with no edit: `set`, `list`, `sheet` (before and after), `moving` (a graded video, moment by moment), `scopes`, `export` (graded copies) |
| `pmag render [--final]` | Make a quick draft, or the final videos in `Exports` |
| `pmag render --cancel` | Stop the render that is running or waiting |
| `pmag sizes` | Show the size and framing of each video |
| `pmag black-bars <video> [--formats ...]` | Save a finished horizontal video in other shapes, with black bars |
| `pmag screens draw`, `list` | Draw a made-up chat, folder of clips or timeline as a clip in `Exports/Screens`, to show how something is done |
| `pmag signoff` | Add or remove the "made with PocketMagpie" end card (off by default) |
| `pmag magpie` | A magpie flies into one scene of each video and perches (off by default) |
| `pmag fonts [<find>]` | List the fonts that text can use: the font set by kind, mood, language or paid name, and the installed ones |
| `pmag fetch-fonts [<find>]` | Download the font set once, or the fonts that match |
| `pmag contact-sheet` | One picture of the best moments, numbered |
| `pmag tags find <words>` | Find clips by what is in them. Also `tags list`, `groups`, `add` and `remove` |
| `pmag why <step>` | Explain why a step is out of date |
| `pmag tool-requests` | List the tools that were asked for, and whether each was sent |
| `pmag send-request <number>` | Preview a tool request, then send it with `--yes` as a public GitHub issue |
| `pmag clean [proxies] [cache] [renders]` | Free space by deleting small copies, caches and drafts (all three by default). Your clips and `Exports` are never touched. `--dry-run` shows the sizes |

Every command has `--help`, and many have `--dry-run` to show what they would do. Add
`--json` for output a script can read.

## FAQ

**Does PocketMagpie change or move my videos?**
Never. It reads your originals and writes only inside a hidden `.pocketmagpie` folder and the
`Exports` folder in your project folder.

**Does my footage leave my Mac?**
No. Everything is rendered on your Mac. When Claude edits, it is sent small sheets of stills
and text summaries, never the video files, and never their location data.

**What does it cost?**
PocketMagpie is free and open source. `pmag chat` uses your own Claude plan and counts towards
its limits.

**Something isn't working.**
Run `just doctor` to check your Mac and tools, and `pmag status` to see where the project is
stuck. `pmag why <step>` explains what changed. If you're still stuck,
[open an issue](https://github.com/xfated/pocketmagpie/issues).

## Contributing

Ideas and bug reports are welcome as [issues](https://github.com/xfated/pocketmagpie/issues).

To get a tool that PocketMagpie lacks:

1. **Request it.** `pmag request-tool "<what it must do>" --why "<the idea that needs it>"`
   saves it on your Mac (Claude can do this for you). `pmag send-request <number>` shows the
   public issue it would make, and `--yes` sends it. With [`gh`](https://cli.github.com) signed
   in, pmag posts it. Otherwise GitHub opens in your browser and you press Create.
2. **Build it**, if you like. Anyone can: fork the repository, work on a branch and open a pull
   request with `Closes #<issue>` in its description.

To work on the code, read [`CLAUDE.md`](CLAUDE.md) and [`DEPENDENCIES.md`](DEPENDENCIES.md)
first, and run the tests with `just test`. `just screenshots` remakes the reel and pictures
above.

The demo footage is free stock video from [Pexels](https://www.pexels.com/license/):
[1](https://www.pexels.com/video/15422498/), [2](https://www.pexels.com/video/28267635/),
[3](https://www.pexels.com/video/18206418/), [4](https://www.pexels.com/video/12976585/),
[5](https://www.pexels.com/video/18132576/), [6](https://www.pexels.com/video/7815657/) and
[7](https://www.pexels.com/video/4763911/). Thank you to their filmmakers.

## Licence

[MIT](LICENSE). Made by Kai Yang Tay. Not affiliated with or endorsed by DJI.
