# PocketMagpie — shoot, let Claude direct the edit

A personal Mac app that turns a folder of clips and a song into one finished video that looks like a high-effort edit. Claude is the creative director and editor: it studies the footage, pitches ideas, and builds the one you choose. PocketMagpie does all the video work, through small tools that Claude combines. You watch drafts in the app, leave comments and export.

Status: in development. Owner: Kai Yang Tay. Licence: MIT (section 15). Not affiliated with or endorsed by DJI. Tracking: [Linear](https://linear.app/xfated/project/pocket-magpie-bd8ae4357a2f) (section 14).

## Setup

You need a Mac with Apple silicon, macOS 15 or later, and [Homebrew](https://brew.sh). Installing ffmpeg-full adds about 100 Homebrew libraries and updates shared ones, which can break older Homebrew tools that rely on them.

Run this in the repo:

```bash
(command -v just || HOMEBREW_NO_INSTALL_CLEANUP=1 brew install just) && just setup
```

It uses about 2 GB of disk, and is safe to run again if a step fails. It installs whatever is missing from this list, and doesn't upgrade the tools you already have:

| What | Why |
| --- | --- |
| [just](https://just.systems) | Runs the project's commands, such as `just setup` |
| ffmpeg-full | Reads and renders video. The standard `ffmpeg` lacks a filter we need |
| exiftool | Reads the camera and lens details of a clip |
| uv | Installs Python 3.12 and the exact package versions in `uv.lock` |
| Google Chrome | Shows the app |
| Git hooks | Check every commit for errors and forbidden files |
| Beat model | Finds the beats in a song. Downloaded once, then works offline |
| Speech model (optional) | Turns speech into captions (section 8.10). ffmpeg-full already has the `whisper` filter; `just doctor` says if it is missing. The model file goes in `~/.pocketmagpie/models/whisper/`. `pmag models fetch whisper` is a follow-up and does not exist yet |

[Claude Code](https://claude.com/claude-code) directs the edit. Without it, you can still make a rough cut and edit it with commands.

Run `just doctor` to check this Mac and its tools. It prints a fix for each problem. Start the app's commands with `uv run`, for example `uv run pmag --help`.

> **Who this README is for.** This is the build brief for a Claude Code session that builds the PocketMagpie tooling (the "builder session"). A different Claude Code session, the "editor session", later uses the finished tooling to edit videos. The editor session never reads this README; it has its own kit (section 4.4), kept in `editor/` in the repo and installed to `~/.pocketmagpie/editor/` where it runs. Builder sessions must create and maintain that kit as part of the build.

> **Build order.** M0 proves the footage facts this plan depends on (slow-mo, timing, colour) on real clips. M1 then delivers one reel end to end from the command line. The MVP milestone puts Claude in charge of the edit (section 14). Items marked **verify in M0** are assumptions, not facts.

---

## 1. Design principle: Claude directs, the app does the work, you decide

Claude never processes video itself. It looks at still frames, makes creative choices, and runs commands. Every pixel-level task is a tool in the app, written in code and running on this Mac.

| Who | Does |
| --- | --- |
| You | Give the brief, choose a pitch, comment, export |
| Claude | Studies clips, pitches ideas, chooses shots, timing, text and colour, judges its own drafts, acts on comments |
| App | Scans, makes small copies, pulls frames, finds beats, cuts, crops, grades, adds text, renders |

**Tools are general, not styles.** A tool takes settings and does one thing. It doesn't decide what looks good. A title that appears word by word is something Claude makes with the text tool, never a fixed feature.

**Looking costs tokens, so look once.** The app makes sheets of frames, and what Claude sees in a clip is saved as notes. Claude plans from the notes, and looks closely only at the clips it may use.

**The toolbox grows with the ideas.** When an idea needs a tool that doesn't exist, Claude and you discuss it, Claude records what is needed, and a builder session makes, tests and adds it. The editing Claude never runs its own code on your footage.

### 1.1 Three parts

- **The toolbox (`pmag`):** the engine and its commands. It also works from the terminal without Claude.
- **The director:** a Claude Code session that runs only `pmag` commands (section 4).
- **The app:** a local web page that shows pitches and drafts, takes comments, approves and exports.

All three share the same state files, so a change made in one shows up in the others.

### 1.2 Safety of originals (hard rules)

- PocketMagpie never moves, renames, modifies or deletes your original files. The project is a list of settings and edits kept in `.pocketmagpie/` (section 2.3); your folder layout stays exactly as you left it.
- Duplicates are only ever marked as ignored, never removed.
- Clean-up can only delete inside `.pocketmagpie/{proxies,cache,renders}`. It never touches `Exports/` or originals; this is enforced in code, not by convention.
- A test runs the full suite and asserts that every original's hash and modified time are unchanged.
- **Clip notes never say where a clip was filmed,** and never guess it.
- **Location stays private:** originals can contain GPS coordinates. Nothing the app writes includes them: saved state, proxies, exports, contact sheets, logs or `--json` output.

### 1.3 Outside engines, behind our own commands

Some tools come from other projects. The first is [HyperFrames](https://github.com/heygen-com/hyperframes) (Apache-2.0) 0.10.46, for titles and captions.

**Measured (XFA-92, 2026-12-17, on an 8-core Apple Silicon Mac with 16 GB).**
- **Graphics only, never footage.** A transparent title-and-captions layer for 60 s of a vertical reel rendered in 34–47 s as ProRes 4444 with alpha, using about 2.4 GB of memory. `--gpu` changed nothing. As WebM it took 50 s, and ffmpeg must read it with `-c:v libvpx-vp9`, or the alpha is lost. 4K 10-bit HLG footage run through HyperFrames took 6.2× real time and came out as HDR on its own, so footage never goes through it.
- **Placed exactly at one frame.** Composited with ffmpeg, a mark set for frame 90 appeared on frames 90 to 99 only, in the layer and in 5 s composites. The footage showed no visible change (one more encode, PSNR 46 dB). Layer plus composite cost about 1.4× real time.
- **Offline, partly shown.** With the network blocked it still rendered, because the fonts used and GSAP are bundled, but blocked requests added about 70 s. Its stock templates load GSAP and fonts from the internet, so our templates have no remote address, and open connections are polled during the render. That blocked run needed Chrome's own sandbox off inside macOS `sandbox-exec`, which we don't use.
- **Transitions** between shots need the footage, so they stay in ffmpeg. Only a matte drawn from a layer, such as text, comes from the layer engine (section 3.14).
- **Still open:**
  - alignment at other frames, and a long reel (cost and alignment late in it);
  - a layer for part of a reel, and at draft size;
  - fonts it doesn't bundle, such as those installed on the Mac;
  - an offline render with Chrome's sandbox on;
  - whether `HYPERFRAMES_CACHE_DIR` moves its cache, which holds its Chrome, into `.pocketmagpie/cache` safely.

- **Editing goes through `pmag` only.** An editor session never calls an engine. An engine shows up as a general tool with settings, such as an effect in the edit that `pmag effects` lists (section 3.10), never as a fixed design. A named look is a preset in the editor kit that Claude can change. Builder sessions may run an engine to measure it and to write its wrapper.
- **The engine is hidden.** A tool's settings and `--json` don't name the engine, so it can later be swapped for our own code, or the other way round. When an engine can't do something, we add our own tool in the same way.
- **One exact version.** Updates are reviewed like any package (`DEPENDENCIES.md`).
- **Local and private.** `pmag` runs an engine with usage data, update checks and auto-installs turned off, and without network access where the engine allows it. Footage is never uploaded.
- **Always refuse usage reports.** Every session, builder or editor, says no when an engine or its skills offer to send usage data, feedback or a usage check. It never runs HyperFrames' `usage`, `events`, `feedback`, `share` or `publish`; `usage` reads the Claude sign-in from the Keychain. Builder sessions start at the repo root, where `.claude/settings.json` sets the same switches and denies those commands. Editor sessions are limited to `pmag` by their own settings (section 4.4). These rules are a guard, not a security boundary. A command that only mentions those words as separate words, such as a search, is denied too: reword it.

---

## 2. How it works

### 2.1 The active folder

The **active folder** is the folder of videos you are working on, for example `~/Movies/Trip-2027`. You choose it in the app with the native macOS folder dialog (the server runs `osascript -e 'choose folder'`, because a browser cannot return a real path), or with `pmag open <path>`.

- Saved in `~/.pocketmagpie/config.json` (`active_folder`, plus recent folders).
- `pmag active` prints it.
- Each folder keeps its own state in a hidden `.pocketmagpie/` folder.

### 2.2 The flow

```
 1. You      give Claude a folder, a song (or a video to take it from) and a brief
    App      scans, makes small copies, measures the clips and the song
 2. Claude   studies the clips and the song, and saves notes
 3. Claude   pitches two or three different ideas, each with a storyboard,
             and says which one it would pick and why
 4. You      choose one, mix parts, or send them back
 5. Claude   builds a draft with the tools
 6. You      watch it in the app, and comment at moments in the video
    Claude   fixes the comments when you ask in the chat; repeat as needed
 7. You      export one video. Claude can't export without your approval
```

Steps 2 to 6 are being built (the MVP milestone, section 14).

**Rough cut without Claude.** `pmag make-reel --song ~/Music/song.mp3 --length 30 --vibe calm` runs the scan, proxies, analysis, song and assembler (section 3.3) for every clip in the folder, and renders a draft. It is a plain Python function that calls each step in order; every step skips work whose inputs have not changed.

### 2.3 One folder is one project

Organising never touches the filesystem. `scan` finds every video, photo and audio file anywhere in the active folder (including subfolders, skipping `.pocketmagpie/` and `Exports/`) and keeps them in `.pocketmagpie/library.json`. Every video and photo that it finds is a candidate for the one video that the folder makes. Nothing groups the files, by time or in any other way. To leave a clip out, use `exclude` (section 3.2) or take it out of the folder.

- The project's settings, song, shots, edits and reviews are in `.pocketmagpie/project/` (section 3.7). The project is named after the folder: "Ocean Beach" is `ocean-beach` in the names of videos.
- Claude can suggest what to look for from contact sheets (section 4.2).
- If you move or rename a file in Finder, the next `scan` finds it by its file id and updates the path. Files are never referenced by path inside analysis or edit data; they use the file id.
- **Folders from before:** earlier versions grouped files into outings by time gap (`.pocketmagpie/outings.json` and `.pocketmagpie/outings/<id>/`). The first time a command reads such a folder, with no `.pocketmagpie/project/` yet, it copies the folder of the newest outing (the one with the latest capture time of its files, or the last one listed on a tie) to `.pocketmagpie/project/`, and `outing.json` becomes `project.json`. `outings.json` and the `outings` folder are never changed or deleted. `pmag status` says how many older outings were not carried over and where they are. An approval made before this may no longer fit the cut, and Claude then asks again. Saved cuts and revisions load and render as before. The setting `clock_offsets` of `folder.json` was only used for grouping, so it is ignored.

---

## 3. Part A — PocketMagpie app

### 3.1 Built-in features

Every feature has a command, and Claude and you use the same ones. The app has controls for watching, commenting, approving and exporting. Items marked *MVP* are not built yet.

| Feature | What the app does in code | What you or Claude choose |
| --- | --- | --- |
| Scan | File ids, metadata, camera, slow-mo, exact duplicates; *later:* near-duplicate linking (4P original and Mimo copy) | Ignore a duplicate |
| Frame sheets | Stills of one clip or a part of it, each with its time, plus what was measured in each second | Clip, part, how many |
| Clip notes | Keeps what Claude saw in each clip, once, until the clip changes. Refuses places, coordinates and line breaks | The words |
| Pitches (*MVP*) | Checks and keeps each idea with its storyboard, and adds the stills (section 3.11) | Everything creative |
| Effects | One building block each (section 3.10): a fade and an overlay of your own pictures so far; *MVP:* text | Which, where and how |
| Comments (*MVP*) | Keeps your comments with their moment and revision (section 3.11) | The words |
| Tool requests (*MVP*) | Keeps a list of the tools that Claude missed | What is needed and why |
| Proxies | One proxy per clip: constant frame rate, capped fps, source shape, converted to Rec.709 if log | Proxy size (preset) |
| Take analysis | Scores sliding windows inside each take (steadiness, sharpness, exposure, motion) and keeps the best as candidate shots | Exclude a shot, star a shot |
| Subject boxes | Faces, people and salient objects per shot (Apple Vision) for automatic framing | Lock a crop by hand |
| Song analysis | Takes an audio file or the audio track of a video. Beats, downbeats, bars, energy band per bar (low, mid, high), waveform | Song, start point, fade, downbeat offset |
| Contact sheets | One image of the top shots, or one per draft: numbered thumbnails with scores | — (used by you and Claude to judge quickly) |
| Assembler | Rules engine: scores every shot against the settings and fills the song's beat grid (section 3.3) | Vibe preset or individual settings, length, hero shots, must-include and exclude |
| Formats and framing | For each chosen output format, one static crop per clip around its subject, or the centre if it has none. `framing.default_mode` is `fill` (crop) or `fit` (the whole picture with black bars); a format's own `mode` overrides it | Which formats, crop overrides |
| Colour | Per-camera log conversion, HDR tone-mapping, look LUT at a strength, automatic matching of light and white balance; *MVP:* your own LUTs, grading (section 8.7) | Camera profiles, LUT and strength, grade of the reel and of each clip |
| Edit commands | Small, precise changes that each create a revision (section 3.4) | The commands (by clicking or typing) |
| Render | Drafts from proxies, finals from originals, one file per format, hardware encoding, cached per-clip segments | Draft or final, formats, quality |

The sound of a reel is its song, with the sound of the shots that have a `sound` level and the sound effects on top (section 3.10). The song itself can come from a video's audio track (section 8.5).

### 3.2 Settings of the rough cut

These settings drive the assembler (section 3.3). Claude's own edit is an exact list of shots, effects and sounds (section 3.10), which the pacing, scores and stars don't limit. They live in the project's `project.json`:

```json
{
  "song": { "start": 12.0, "fade_out": 1.5, "downbeat_offset": 0 },
  "length": 30,
  "formats": ["reels_vertical"],
  "vibe": "calm",
  "pacing": { "low": "2 bars", "mid": "1 bar", "high": "2 beats", "max_seconds": 5 },
  "slowmo_in": ["low", "mid"],
  "weights": { "quality": 0.6, "energy": 0.4, "variety": 0.3, "rating": 0.3 },
  "ratings": { "c002_w01": 5 },
  "min_rating": 3,
  "hero_shots": ["c014_w02@high"],
  "must_include": ["c021_w01"],
  "exclude": ["c003_w04"],
  "look": { "preset": "muted_film", "strength": 0.6 },
  "framing": { "default_mode": "fill" },
  "colour_match": 0.5
}
```

- **Energy bands, not named sections.** The song analysis labels each bar low, mid or high energy; pacing and slow-mo rules key off those bands. There are no "drop" or "chorus" labels to get wrong.
- **Pacing** is `1 beat` to `3 beats`, or `1 bar` to `8 bars`. A shot that would be longer than `max_seconds` is cut again on a beat, because two bars of a slow song can last 7 s. `length` is 30 s unless you change it, or less if the song ends sooner.
- **Look:** `preset` is `muted_film`, `warm_film` or `null`. `fade_out` is in seconds.
- **Colour match:** how far the light and white balance of each clip go to the typical clip of the project, from 0 (off) to 1 (section 8.7).
- **Vibe presets** (calm, upbeat, cinematic, nostalgic…) are named bundles of the settings above, defined in `pocketmagpie/vibes.json`. Picking a vibe fills the settings; you can then change any of them. Add your own, or change these, under `vibes` in `~/.pocketmagpie/config.json`, or save the settings of the project with `pmag save-vibe`.
- **Your shots:** `hero_shots` go on the strong moments of the song. Write `@low`, `@mid`, `@high` or `@end` after one to choose its moment; the first in the list goes first. `must_include` shots appear somewhere. `exclude` shots never do, unless they are pinned. `ratings` gives shots 1 to 5 stars, and shots with fewer than `min_rating` stars aren't used. Shots without stars are. Naming a shot that doesn't exist is an error.
- **Weights:** how much quality, fit with the music, variety and your stars count, each from 0 to 1.
- **Formats:** a reel has one format unless you ask for more.
- Changing a setting and running `pmag assemble` rebuilds the cut in seconds. Pinned clips are kept (section 3.4).

### 3.3 Assembler (rules engine, no AI at run time)

The assembler makes a rough cut. Claude may start from it or ignore it. Scores are advice: a shaky or blurry moment can be what an edit needs, so Claude can use any moment of any clip.

Inputs: the candidate shots with scores, the song grid (beats, downbeats, energy band per bar) and the project settings.

1. Build slots on the beat grid from the pacing per energy band (for example one slot per 2 bars in low-energy bars). Slot boundaries are snapped to the output frame grid, so cuts do not drift.
2. Score each shot for each slot. Factors:
   - quality score and rating;
   - fit with the band's energy (motion, slow-mo);
   - variety: no two similar shots in a row, and at most one shot per few seconds of a clip;
   - hero and must-include rules.

   The weights are settings, and each vibe in `vibes.json` has its own.
3. Keep pinned clips in their slots, and place the hero and must-include shots. Fill the remaining slots in order with the best-scoring shot (greedy), then make one improvement pass that swaps pairs if the total score rises.
4. Place hero shots on the strongest moments: the first downbeat of the highest-energy run, and the final bar.
5. Trim each shot to its slot, centred on its best-scoring window.
6. Write the revision, plus a one-line reason per slot ("quality 0.94, 75% fit for a low-energy part").

Deterministic: same inputs, same cut. `--alternatives 3` uses three seeds and writes alternatives `a`, `b` and `c`. The seed adds up to 0.3 to the score of each shot, so each alternative prefers other shots. All of them keep the pinned clips of the current one, which stays the current one.

The details:
- Every bar that the pacing starts a shot on is cut at its start, and so is every change of energy band. A piece shorter than 0.25 s joins its neighbour. A slot that is longer than every clip, or than `max_seconds`, is cut again, on the beat nearest to its middle.
- **Energy fit:** the project's shots are ranked by motion times steadiness, because a shaking camera isn't lively. The calmest fits low-energy bars best, the middle one mid-energy bars, and the liveliest high-energy bars.
- **Variety:** shots are similar if they are from the same clip. Each other shot of the same clip in the reel costs `weights.variety` once. It costs that again if it is next to this one in the reel, and again if it is less than 4 s away in the clip. Two clips of the same place aren't recognised as similar.
- **Moments:** if the middle of a window was shown already, the free footage nearest to it is used. Footage of a shot that you excluded comes last of all. Quality and energy fit count only for the part inside the window. A moment is shown twice only when no free part is long enough.
- **Hero shots:** the first hero without a chosen moment gets the start of the loudest run, and the second one the end. A hero that can't have its moment goes where it fits best. Heroes get their slots before must-include shots. If one of either has no slot, the cut is refused.
- The improvement pass compares slots up to 30 apart, so a 3-minute reel with a cut on every beat and 180 shots to choose from takes about 3 s, and with 900 shots about 10 s.
- **Slow motion:** a slow-motion file (above 60 fps) plays at its slowest allowed speed (section 8.4) in the bands of `slowmo_in`, and at normal speed elsewhere. Only `edit speed` slows or speeds up other files.

### 3.4 Revisions and edit commands

Edits change only through commands; nothing rewrites the edit file by hand. The app and Claude use the same commands.

**Model**

- The project has one or more **alternatives** (`a`, `b`, `c`), each with a chain of **revisions** (`r1`, `r2`, …).
- `edits/head.json` points at the current alternative and revision.
- Each revision stores a full snapshot of the settings it was built with, so every change is reproducible and undoable, including `set` changes.
- If there is a cut, every `set` creates a new revision, also for the look or the formats. So a render always uses the settings you see, and an approval of an earlier revision no longer counts.

**Rules**

- `undo` and `redo` move the head along the chain.
- A new command after an undo starts from the head. The later revisions are kept on disk but are no longer reachable by redo.
- A manual swap, trim, crop or speed change **pins** that clip.
- Re-assemble, `edit pace` and `edit hero` re-fill only unpinned slots. `edit unpin` releases a clip.

```
pmag edit swap 4 c021_w01   replace clip 4 with a shot (pins it)
pmag edit move 7 --to 2     reorder
pmag edit trim 3 --in +0.5 --out -1beat
pmag edit speed 5 0.5       rejected if slower than the clip allows (section 8.4)
pmag edit pace high "1 beat"  re-pace a band and re-fill its unpinned slots
pmag edit hero c014_w02 --at high   or low, mid, end; left out, the app chooses
pmag edit crop 4 --format square --x 0.4 --zoom 1.2   without x, y and zoom: automatic again
pmag edit look muted_film --strength 0.5
pmag edit pin 6  /  unpin 6
pmag edit pick b            switch alternative
pmag edit undo  /  redo
pmag edit restore 3         any revision; --alternative b for another alternative
pmag build ['<json>']       the whole edit at once; without JSON, print the current one
```

Each command writes one revision, appends to `history.jsonl` and prints a one-line result. `undo`, `redo`, `pick` and `restore` go to a revision that is there already.

- A swap keeps the length of the clip. A move keeps the length of every clip. After a trim, the later clips move along, so the reel gets shorter or longer. A trim is in seconds or beats, and ends on a frame.
- A speed change keeps the length of the clip in the reel, so the clip shows less or more footage around the same moment. Trims are in seconds of the reel. A swap goes back to normal speed.
- A crop is for one clip in one format. `--x` and `--y` are the middle of the crop, from 0 (left, top) to 1. What you leave out stays automatic or as you set it before. A swap clears the crops of the clip. A clip with a crop fills the format, also in `fit` mode.
- When the reel is cut again, a pinned clip keeps its number, its moment and its exact length. The cuts after it go back to the beat. With fewer slots than before, the last pinned clips move to the end. A clip that is no longer in the folder loses its pin.
- `edit hero` puts a shot at the front of `hero_shots` and cuts the reel again. To take one out, use `pmag set`.
- A move isn't a pin: cutting again starts from the rules, so pin the clips that must stay. `make-reel` cuts again only if a setting, the shots or the song changed.
- `undo`, `redo`, `pick` and `restore` also bring back the settings that differ between the two revisions. Settings that you changed since, without a new cut, stay. They refuse to go to a reel that is longer than the song is now.
- If a setting that needs other clips changed without a new cut, for example because a command was stopped, an edit is refused until `pmag assemble` has run.

**An exact edit.** `pmag build` takes the whole list of shots and writes it as one revision. To add, remove or re-time a shot, print the edit, change it and build it again.

```json
{"song_start": 12.0,
 "clips": [
  {"clip": "c014", "in": 3.2, "until": "4b", "why": "quiet opening"},
  {"clip": "c002", "in": 0.5, "until": 3.75, "speed": 0.5, "crops": {"square": {"x": 0.4}}}]}
```

- `in` is in seconds of the clip. `until` is where the shot ends in the reel, in seconds or as a beat such as `"4b"` or `"4.5b"`. Shots follow each other without gaps, and every cut goes to the nearest frame.
- Beat 0 is the first beat from 0.1 s before the reel's start. `speed` is 1 if left out, and `song_start` stays as it is.
- Every clip is pinned, so `assemble` and `set` keep it. Any part of any clip can be used: scores, pacing, stars and `exclude` don't apply, but the project needs its shots (`pmag analyse`) and a song.
- All wrong shots are named at once, and then nothing is saved. `--dry-run` only checks. The result lists the cuts and `bars`, the beat numbers where the reel's bars start.
- `edit trim` can make a built reel shorter than its `length`, and a later cut then fills the end. Build again instead.

### 3.5 Terminal commands (authoritative list)

This table is the single source for command names; the editor kit's command reference is generated from the CLI itself (section 4.4).

| Command | Does |
| --- | --- |
| `pmag open <path>` / `active` | Set or show the active folder |
| `pmag status` | Short summary of the active folder: the step statuses of the project (section 3.9), latest revisions, pending approvals, `clips_without_notes` (`null` when `notes.json` can't be read; `pmag notes` gives the fix), next command |
| `pmag why <step>` | Explain a step's status: which input changed, when and by whom |
| `pmag scan` | Index files; update paths of moved files |
| `pmag proxies` | Make proxies |
| `pmag analyse` | Score takes, and find who or what they show |
| `pmag song [<file>] [--downbeat-offset 0]` | Copy the song into the project (or extract it, if the file is a video) and analyse it |
| `pmag shots [--top 20] [--filter …]` | Compact shot list |
| `pmag contact-sheet [--top 20 \| --draft]` | Make one numbered thumbnail image; prints its path |
| `pmag notes [--missing]` | Every clip of the project with its name, length and note, or `null`. `--missing` shows only the clips without a note. The `--json` list is never cut, because a director works through all of it |
| `pmag notes set <clip> "<text>"` | Keep what was seen in a clip, in place of its old note. One paragraph of 1 to 1,500 characters. It refuses line breaks, control characters, `°`, a compass letter (N, S, E, W) next to a number, and two numbers with 3 or more decimals up to 4 separators apart (`41.403, 2.174`), because notes never say where a clip was filmed; the refusal names which rule tripped. Any parse error under `pmag notes` gives a fixed message, and the log has `<text>` for words it doesn't know. This is a guard, not a promise: the editor's rules say it in words too |
| `pmag frames <clip> [--start s] [--end s] [--count 12]` | Make one image of stills of a clip, or of a part of it, each with its time, and give what was measured in those seconds. A short part with many stills shows camera movement and shake |
| `pmag frames --draft [--start s] [--end s] [--count 12]` | The same for the newest draft of the current revision, with no clip and in seconds of the reel, so that a transition can be checked on stills close together (section 3.14) |
| `pmag set [key=value …]` | Change the settings of the project, such as `vibe=calm pacing.high="1 beat" ratings.c014_w02=5`, or show them. `null` clears a setting, and commas separate shots and formats. If there is a cut, this makes a new revision. A change of the look, the formats, the framing or the fade-out keeps the clips; other changes cut the reel again. If the cut fails, the old settings stay. With `--dry-run`, it shows what they would become |
| `pmag set-folder [key=value …]` | The same for the folder, such as `colour_profiles.<camera>=dlog presets.defaults.formats=square` |
| `pmag save-vibe <name>` | Keep the pacing, weights, look and fade of the project as a vibe for every folder |
| `pmag build ['<json>'] [--dry-run]` | Make exactly the edit that is given (section 3.4). Without JSON, print the current edit in the same form, in full |
| `pmag captions [--language xx] [--dry-run]` | Turn the speech of the cut's clips into text with its time in the reel (section 8.10) |
| `pmag effects [<name>]` | List the effects that an edit can use, or the settings of one |
| `pmag transitions [<name>]` | List the transitions and the mattes that an edit can use, or the settings of one (section 3.14) |
| `pmag transitions [<name>]` | List the transitions and mattes that an edit can use, or the settings of one |
| `pmag sounds [--json]` | List your sound effects with their lengths. `pmag sounds add <file> [--name NAME]` checks that ffmpeg reads an audio file as sound (at most 500 MB) and copies it to `~/.pocketmagpie/sounds/`. Names are `[a-z0-9_]`, 1 to 40 long, and never reused |
| `pmag pictures [--json]` | List your pictures with their sizes. `pmag pictures add <file> [--name NAME]` checks that ffprobe reads a PNG, JPEG or WebP file as one still picture (at most 50 MB and 8192 pixels on a side) and stores it as our own PNG in `~/.pocketmagpie/pictures/`, so a render only ever reads that PNG. Conversion reads the file only as the format that was checked. Names are `[a-z0-9_-]`, 1 to 40 long, and never reused |
| `pmag assemble [--alternatives 3]` | Build the cut from settings. With `--alternatives`, also the others, to choose from with `edit pick` |
| `pmag edit <command> …` | Edit commands (section 3.4) |
| `pmag review-pack` | One composite result for a decision: settings, cut summary, reasons, beat alignment, contact sheet path |
| `pmag render --draft \| --final [--formats …]` | Render |
| `pmag make-reel --song <file> [--length] [--vibe] [--formats a,b]` | Run the whole chain to a draft, from the scan on. It keeps the song and settings that you don't give |
| `pmag approve <request-id> [--decline]` | Approve or decline a pending request from Claude (people only; section 4.4). `--decline` also takes back an approval that isn't used yet |
| `pmag request-tool "<what it must do>" --why "<the idea>"` | Record a tool that doesn't exist yet (MVP) |
| `pmag tool-requests [--built <number>]` | List the tools that were asked for, or mark one as built |
| `pmag clean [--proxies] [--cache] [--renders]` | Free space inside `.pocketmagpie/` only |
| `pmag docs [--for-editor] [--json]` | Make the command reference from the CLI itself (every command with its arguments, options, types and defaults, and the effects with their settings) and print it. `--for-editor` writes it to the editor kit instead |
| `pmag chat` | Start an editor session (section 4.4) |
| `pmag app [--port 4747]` | Start the UI |

**To come with the MVP** (names may change): `pitch`, `fonts`, `edit grade`, `luts` and `comments`.

The command is `pmag` (short for PocketMagpie); `pocketmagpie` works too.

Conventions for every command:

- `--json` prints one object with a compact result (counts, ids, paths, warnings), never whole data files. Output over 8,000 characters (about 2,000 tokens) is cut: long texts and the longest lists get shorter, and `left_out` says by how many items.
- `--dry-run`, on every command that runs a step or changes settings, shows the steps that would run and why, or the new settings, without doing it.
- Commands are idempotent: running one again skips work whose inputs have not changed.
- One-line errors with a suggested fix, and these exit codes: 0 done, 1 a problem, 2 wrong usage, 3 busy (another command is working on the same thing, so try again), 4 needs a person's approval (section 4.4).
- Long jobs print progress and can be cancelled; the UI shows the same progress.
- Every command records itself in `activity.jsonl` with its actor (`you-ui`, `you-terminal`, `claude`), taken from `PMAG_ACTOR` (default `you-terminal`; the UI server sets `you-ui`; `pmag chat` sets `claude`). Any other actor is refused. A line has the start time, the seconds it took, the actor, the command, the state files and settings it changed and when, and `ok` or the error. It goes to the folder that was active when the command started. Changes in the UI are logged as the matching command.
- All state files are written atomically (write to a temporary file, then rename).

### 3.6 The UI

`pmag app` starts a local server and opens it in Google Chrome. Start it yourself (or from a Dock shortcut later); a program started by Claude in the background can stop when the session ends.

Server: Starlette on uvicorn (Python's built-in server cannot serve the byte-range requests browsers need to seek in video). It binds to `127.0.0.1` only. Other websites can neither read from it nor change anything: every request needs the exact Host, requests that Chrome marks as coming from another site are refused (`Sec-Fetch-Site`), and every change needs the app's own Origin. A change also needs a key that is new each time the app starts and that only the page it opens gets, so another program on this Mac, such as a Claude session, can't approve its own request. (A program that controls your Chrome or reads its profile still could.) A page that you open by hand uses the key of the last start. The server serves proxies by file id and renders by name, never by path, and never originals.

Screens:

1. **Home:** active folder, **Choose folder…** (native dialog), recent folders, the status of the project, pending approvals from Claude. **Look and decide…** shows the cut that Claude wants to render: its revision, length, formats, look and a frame of each shot. An answer is always for the cut that was shown. An approval stays there with **Take back** until it is used, also when the cut is another one now. **Make playable copies** makes the proxies of the project, with progress and **Stop**. It also shows what a terminal or Claude is working on.
2. **Pitches** (*MVP*): the ideas next to each other, and the storyboard of each with its stills.
3. **Review** (*MVP*): section 7.
4. **Exports:** drafts and finals per format, **Play**, **Reveal in Finder**, **Render draft** and **Render final…**, with **Stop**. A final first shows the cut, like an approval, and renders only that cut: if it changed meanwhile, nothing starts. Videos of earlier cuts stay in the list.
6. **Details:** what is saved in the folder, and forms for the settings (section 3.8).
7. **Activity:** the last 200 commands, by whom, with results and what they changed.

Every button calls the same engine as the terminal commands, and every action is recorded as a command in the activity log.

### 3.7 Saved state (local, per folder)

```
~/.pocketmagpie/config.json            active folder, recent folders, presets, vibe presets, LUT paths, caption settings (section 8.10)
~/.pocketmagpie/sounds/                your own sound effects (section 3.10), added with `pmag sounds add`
~/.pocketmagpie/pictures/              your own pictures for overlays (section 3.10), added with `pmag pictures add`
~/.pocketmagpie/tool_requests.json     the tools that Claude missed, for all folders (MVP)
~/.pocketmagpie/editor/                installed editor kit; where editor sessions run (section 4.4)
~/Movies/Trip-2027/                   the active folder, laid out however you like; never changed
  Exports/                          final renders (the only folder PocketMagpie creates here)
  .pocketmagpie/
    folder.json                     presets and per-camera colour profiles
    library.json                    every file: id, path, camera, time, size, rotation, fps, timing facts
    notes.json                      what Claude saw in each clip, by file id. A changed clip has a new id, so no note; old notes stay
    project/
      project.json                  settings (section 3.2)
      shots.json                    candidate shots with scores and subject boxes
      audio/  beats.json  waveform.json
      sheets/                       contact sheets (top.jpg, draft.jpg) and frame sheets
      edits/<alt>/r0001.json …      revisions; edits/head.json
      jobs.jsonl                    states of its renders
      history.jsonl                 every edit command applied
      pitches/                      ideas with their storyboards (MVP)
      comments.jsonl                your comments on drafts (MVP)
      captions.json                 the speech of the cut, in reel seconds (section 8.10)
      stamps/<step>.json            input hashes and result of each step's last run (section 3.9)
    proxies/  renders/  cache/  (cache/captions/ has one transcript per clip)
    stamps/<step>.json              the same, for the scan, which is about the whole folder
    approvals.jsonl                 requests from Claude and who approved them
    activity.jsonl                  every command run, by whom
    STATE.md                        short plain summary for people (generated)
```

Each folder is self-contained. Proxies, cache and draft renders are safe to delete and are rebuilt on demand.

### 3.8 Folder details screen

The **Details** tab. What is live, such as steps and the log, is on Home and Activity instead.

| Section | Reads | Shows | Editable |
| --- | --- | --- | --- |
| Footage | `library.json` | Number of files, length, days, cameras, ignored duplicates, missing files | No |
| Project | `project.json`, `edits/head.json` | One card: number of clips, song, current revision, settings | Settings, and **Save as vibe** |
| History of the project | `history.jsonl` | Which revisions came from which command, when and by whom | **Restore** any of them |
| Settings | `folder.json`, presets | Formats and frame rate of new reels, camera colours, sizes and quality | Yes |
| Storage | sizes | Proxies, cache, drafts, exports | No |

Still to come: cleaning up with XFA-36.

A form sends only the settings that you changed, as `pmag set` and `pmag set-folder` take them, and the engine checks them. `pmag set-folder` first copies `folder.json` to `folder.bak.json`, and `pmag save-vibe` copies `config.json` to `config.bak.json`. What you typed and didn't save yet stays when something else is saved. If a terminal changed the same setting meanwhile, your save replaces it.

Every state file has a schema; a missing or hand-broken file shows a clear message in its own section, and the rest still works.

### 3.9 State model

Two kinds of state, handled differently.

**1. Pipeline steps: status is computed, never stored.**

Each step (scan, proxies, analyse, song, assemble, draft render, final render) works like `make`.

When a step runs, it writes a small stamp next to its output, for example `.pocketmagpie/project/stamps/song.json`:

```json
{ "step": "song", "ran_at": "2027-03-15T10:20:04", "actor": "you-ui",
  "inputs": { "audio/song.flac": "b2:9f1c…", "song.downbeat_offset": "0" },
  "outputs": ["beats.json"], "result": "ok" }
```

Output paths are relative to the folder that holds `stamps/`, so moving the folder of the project doesn't make its steps stale. `result` is `ok`, or the error in one line. A step's status is worked out from its stamp and the current inputs every time it is asked for:

| Status | Meaning |
| --- | --- |
| `missing` | Never run |
| `ready` | Ran, and its inputs are unchanged |
| `stale` | Ran, but an input changed or an output was deleted (the reason names which one) |
| `failed` | The last run failed (the stamp keeps the one-line error) |
| `blocked` | A step it depends on is missing, stale or failed |

Steps depend on each other:
- scan → proxies → analyse;
- song is independent;
- analyse and song (plus settings) → assemble → draft render → final render.

Staleness is tracked per file where it matters. Adding one clip makes only that clip's proxy and analysis stale.

- `pmag status --json` returns the step statuses of the project, the reason for any that are not `ready`, and one `next` command. The UI's pipeline strip and the editor session both read this; neither guesses.
- `pmag why <step>` explains a status. For example, `assemble: stale — settings.pacing changed at 10:31 by claude (edit pace high "1 beat")`. It is built from the stamps and `activity.jsonl`: for each changed input, the last command since the step ran that changed it. For a change that the log doesn't show, such as a file edited by hand, it says so.
- Nothing stores "the project is at stage X", so status cannot drift from what is on disk.

**2. Explicit state machines, for things that really have states.**

Each one is defined as a transition table in code. Any move that is not in the table raises an error and is logged.

| Machine | States and allowed moves | Rules |
| --- | --- | --- |
| Approval | `pending → approved \| declined \| expired`; `approved → used \| declined` | Only a person can approve, decline or take back an approval, which makes it `declined`. Once the render has started, the approval is `used` and can't be taken back. Requests expire after 24 hours. An approval is good for the exact command and revision it names, used once. |
| Render job | `queued → running → done \| failed \| cancelled`; `queued → failed \| cancelled`; `done → stale` when its inputs change | One running final render per project. A job left `queued` or `running` by a crash shows as `failed (interrupted)`. Ctrl+C makes it `cancelled`. |
| Revision head | `undo`: head → parent; `redo`: head → last child; `pick`: switch alternative; a new command from head → new child | Redo is unavailable after a new command from an earlier revision (section 3.4). |

Each machine's table drives its tests: one test per allowed move, and one per forbidden move (for example, Claude approving a request, or redo with no child).

### 3.10 The edit and its effects

**An edit** is a revision with a list of clips and a list of effects. Claude can write all of it at once, or change one part. Cuts are given as times or as beats, and the app puts them on exact frames. Cutting on the beat is a choice, not a rule.

**An effect** is a function with one job: video in, settings, video out. It has a name, a one-line description and checked settings. `pmag effects` lists them all, so Claude knows what it can use. Adding one means adding one function with its examples, without changing the renderer. Drafts and finals use the same code, so they differ only in size and quality. Effects are drawn into each shot after its look (section 8.7), with their times counted in the reel. So a title can cross a cut, and a change remakes only the shots under it.

Effects are part of the edit that `pmag build` takes:

```json
{"effects": [{"effect": "fade", "from": "8b", "to": 6.5, "settings": {"way": "out"}}]}
```

- `from` and `to` are times in the reel, as `until`: left out, its start and end. `build` without `clips` or without `effects` keeps the ones that there are, and `[]` removes the effects.
- Every other command keeps the effects, at the same times, so they don't move with a shot. One that starts after the end of a shortened reel is left out of the video, with a warning. The edit that `pmag build` prints caps `to` at the end of the reel and leaves out an effect that starts after it, so building it again can change a cut-short effect.
- An effect is added to each shot under it while that shot is made, so nothing is encoded twice, and only those shots are made again when it changes.

**Sound.** A reel has its song, and two things can be added to it. Both are part of the edit, so every revision keeps them.

```json
{"clips": [{"clip": "c002", "in": 0.5, "until": 3.75, "sound": -12}],
 "sounds": [{"sound": "whoosh", "at": "4b", "volume": -6, "fade_in": 0, "fade_out": 0.2, "length": null}]}
```

- A shot's `sound` is the level in dB of the clip's own sound, mixed under the song for exactly the shot's time, from the same part of the clip and at the speed the picture plays. Left out, the shot is muted. A clip without sound stays silent, with a warning. A draft reads this sound from the original file, not the proxy, so the originals must be available for any draft of a shot that has `sound`. Changing the speed keeps the pitch (`atempo`), and the sound is put back to the time of its picture, to within 10 ms down to half speed and about 20 ms at the slowest speeds. A shot that is swapped keeps its `sound` level.
- A sound effect comes from `pmag sounds`. `at` is a time in the reel, `volume` is in dB (default 0), `fade_in` and `fade_out` are in seconds, and `length` plays only that much of it (default: all of it). `build` without `sounds` keeps the ones that there are, and `[]` removes them. Every other command keeps them at the same reel times. One that runs past the end of the reel is cut there, and one that starts after it is left out, with a warning. `pmag status` and the edit that `pmag build` prints show them.
- The song's fade-out is only for the song. In the final, the loudness of section 8.8 is set on the whole mix.

**Overlays.** The `overlay` effect puts a picture from your own library over the video, such as a logo or a sticker. Pictures are never in the repository: `pmag pictures add` copies one to `~/.pocketmagpie/pictures/`, and its name goes in the effect.

```json
{"effects": [{"effect": "overlay", "from": "8b", "to": 6.5, "settings": {"picture": "logo", "x": 0.85, "y": 0.1, "width": 0.2}}]}
```

- `x` and `y` are the centre of the picture, as parts of the video from the left and the top (default 0.5). `width` is a part of the video's width (0.01 to 1, default 0.25), and the height follows the picture, so it is never stretched. `opacity` (0 to 1, default 1), `fade_in` and `fade_out` (seconds, default 0) and `rotation` (degrees, clockwise, default 0) are the rest. A picture can be partly outside the video.
- It is drawn like every effect: in the shots under it, with its times in the reel, the same in drafts and finals. The picture's hash is part of what a render is made from, so replacing the file under its name makes the shots again. An unknown name is refused by `build`, with `pmag pictures list` as the fix.
- It is over exactly the reel frames that a `fade` with the same times would cover: the frame at or after half a frame before `from`, up to the frame before half a frame before `to`. A fade of the picture starts clear on the first of them and ends clear on the last. Measured (December 2026, ffmpeg 6.1) at 24, 25, 30, 29.97 and 60 frames per second, across shot borders and at half-frame ties.
- Only the still demuxers (`png_pipe`, `jpeg_pipe`, `webp_pipe`) may read a picture, so playlists and sequences are refused. An animated PNG is refused by looking for its animation chunk, so it is not left to ffmpeg, and an animated WebP counts as its first frame. A JPEG with an EXIF turn is stored the right way up (measured with ffmpeg 6.1; other versions are not verified).

**Masks (not built).** Putting text behind a person needs a mask of the people in each frame. This would use Apple Vision person segmentation on the Mac, and it is **not verified**: its edges, its speed and how it holds up between frames must be measured and recorded here before anything is built on it.

**Text** is the first new effect. Its settings are the words, font, size, colour, position and angle, a curve, a shadow or outline, when each piece appears and leaves, and how it moves, fades, scales or blurs. A piece is a line, a word or a letter. Its numbers, such as size, place, angle, opacity and blur, can be keyed once keys on a layer are measured (section 3.13). **Presets** are named sets of these settings, such as words that rise one by one. Claude can start from one and change any value in it.

**How text is drawn (changed).** HyperFrames draws text as a transparent layer (section 1.3). The layer covers only the effect's frames, renders at the draft or final size, and is composited into the shots under it, so drafts and finals still use the same code. This depends on the items still open in section 1.3.

**The fallback without HyperFrames (not built).** macOS gives the outline of every letter, our code works out every frame, and ffmpeg's subtitle drawing (libass) fills the shapes. We compared it with Chrome on the same 3-second title, which had three fonts, timed words, blur and a curved word. Both looked equally good. libass took about 0.4 s and Chrome about 4 s. libass can't draw emoji, or fill letters with a gradient or a picture, which Chrome can. It also fades letters one by one, so where joined letters overlap, the join looks brighter during a fade. If an effect needs something that libass can't do well, we add Skia for that effect.

Text uses the fonts installed on your Mac (`pmag fonts` lists them). Whether HyperFrames can use them is still open (section 1.3). Font files never go into the repo, because their licences may not allow it.

### 3.11 Pitches and comments (MVP)

**A pitch** has a title, the idea in a line or two, the shape and length, the part of the song, the colour direction and a storyboard. Each shot in it has a still, its time, why it is there, and its text and effects. A pitch also says what was left out, what Claude is unsure about, and which parts need a tool that doesn't exist yet. Pitches are kept, so you can go back to one. The choice is yours, and Claude builds only after it.

**A comment** belongs to a moment or a part of a draft, and to the revision you watched. It stays open until Claude marks it as done, with a line on what changed. You can open it again. Comments reach Claude when you ask for it in the chat.

### 3.12 How tools are made (the factory)

The toolbox grows one tool at a time, and several builder sessions add tools at once. So every tool has the same shape, and a new tool touches only its own files.

**Kinds.** Every tool is of one kind. The kind fixes what goes in and what comes out. Tools of the same kind differ only in what they do.

| Kind | Gets | Gives | In the edit | Listed by |
| --- | --- | --- | --- | --- |
| effect | a canvas (size, frame rate, its times, the shot's frames) and its settings | ffmpeg filter text for the frames under it, in RGB with `t` in seconds of the reel, keeping their size and count | `effects` (section 3.10) | `pmag effects` |
| transition | a canvas for its window and its settings | filter text that takes the two shots, `[a]` and `[b]`, and gives the frames of the window | `then` of each shot (section 3.14) | `pmag transitions` |
| matte | a canvas for its window and its settings | filter text that gives a grey picture per frame: white shows the next shot, black the one before | inside a transition's settings | `pmag transitions` |

- **Layers** are shared helpers, not a kind. A layer is drawn graphics, such as text, and never footage (section 1.3). It is a transparent video made once in the cache, named by a hash of everything in it. The text effect and the text matte use the same text layer, so text looks the same in both. Layers live in `pocketmagpie/layers/`.
- A new kind is rare and gets its own issue. It adds a row here, a list command and a part of the edit.

**One tool, one file.** A tool is one function in `pocketmagpie/<kind>s/<name>.py`, registered by its kind's decorator, which also takes its examples and version. Each kind's package finds its modules by itself. So a new tool changes no shared list, no CLI code, no renderer and no README table. What tools of a kind share is in that package's `base.py`: its canvas, frame maths, keys (section 3.13) and quoting. Only a change to the kind touches it.

**What a tool says about itself**

- **Name:** the function's name, `[a-z_]`, never reused for something else.
- **Description:** its docstring, one line. The list command and `pmag docs` show it.
- **Settings:** its keyword parameters, each with a type, a range, a default where one makes sense, and a pydantic description.
- **Keys:** which numbers can move over time (section 3.13).
- **Library files:** which settings name a picture, sound or font from your library. Their hashes go into the render's fingerprint, so changing the file under a name makes the video again.
- **Examples:** one or more complete sets of settings. The contract tests use them, and `pmag docs` prints them for the editor.
- **Overlap (transitions):** whether it needs both shots at once, as `needs_overlap`, which says if the renderer reads spare footage for it (section 3.14).
- **Version:** a whole number, 1 at first, in the fingerprint of every segment that uses the tool. It goes up when the same settings give a different picture, so cached segments are made again.

**Rules every tool keeps.** The contract tests check them all.

- Sizes and places are parts of the frame, and times are seconds of the reel, never pixels or frame numbers. So drafts and finals look the same and use the same code.
- It keeps the size and the number of frames, and changes nothing outside its time.
- A new setting's default gives the picture from before, so old revisions render the same. Saved settings include their defaults.
- Its settings, output and messages never name an outside engine (section 1.3).
- It reads only library files by name and its own cache. It uses no network and writes no location.
- It is the engine doing picture work. Claude only chooses settings.

**Contract tests.** `tests/contracts/test_<kind>s.py` runs for every registered tool of that kind, with its defaults and its examples:

- it is listed, and it and every setting have a description;
- its examples are valid and come back the same after saving;
- on a synthetic clip, it keeps the size and frame count, changes nothing outside its time, and renders the second time from the cache;
- a transition shows only the shot before on its first frame and only the next shot on its last. One that says it needs no overlap reads no spare footage. A matte is black on its first frame and white on its last;
- a key changes the picture on the frame at its time.

A tool's own behaviour is tested in `tests/<kind>s/test_<name>.py`.

**The editor kit.** The list commands and `pmag docs --for-editor` read the registries. So a new tool, with its settings and examples, reaches the editor kit's generated reference when it is made again. An editor skill changes only when its advice on when to use a tool changes.

**Building tools at the same time**

1. The factory itself is one issue (task 74). It moves `fade` and `overlay` into `pocketmagpie/effects/`, adds the transition and matte kinds and the contract tests, and makes the CI time limit sum every registry. Test files with the same name in different folders need pytest's `importlib` import mode, which it sets. Nothing else is built on these files while it is open.
2. After it, each tool is its own issue and branch, and touches only its own module, its test and, where it has measurements, its part of this README. Many can run at once. Tools after the first ones of section 3.14 are listed by `pmag effects` and `pmag transitions`, not in a README table.
3. A change to a kind's `base.py`, to the edit file or to the renderer is its own PR, and the tools wait for it.
4. The CI time limit is 30 s plus 3 s for each command and each registered tool of every kind.

### 3.13 Keys: settings that move

A number setting that a tool marks as keyed can be one number, or a list of keys:

```json
{"effect": "text", "from": "8b", "to": "12b",
 "settings": {"words": "TRAVEL", "size": [{"at": "8b", "value": 0.1},
                                          {"at": "10b", "value": 0.4, "ease": "cubic-out"}]}}
```

- `at` is a time in the reel, like `from`, in seconds or as a beat. Inside a transition or a matte, `at` is a part of the window from 0 to 1, so the move keeps its shape when the transition gets longer or shorter.
- Before the first key the value is the first value, and after the last key it is the last.
- `ease` shapes the move into its key. It is `linear` (the default), `hold` (jump at the key), `cubic-in`, `cubic-out`, `cubic-in-out`, or a curve `[x1, y1, x2, y2]` as in CSS `cubic-bezier`. More named eases come when an idea needs them.
- Every key's value is checked against the setting's range. A curve that overshoots is held inside the range between keys. Keys out of order, two at the same time and a key outside the effect's time are refused, and the message names the key.
- A key's value is exact on the frame at its time, with the same frame rules as an effect's `from`.
- Names, words, colours and choices are never keyed. To change one, split the effect in two.
- The engine turns keys into a value for each frame. For an ffmpeg filter, this is an expression in `t`. A tool keys only what its filter can change per frame, and its contract test proves it.
- **Keys on a layer, such as text, are not verified.** They would become the layer's own animation, and section 1.3 has measured a mark on one frame only. Alignment at other frames, and a layer for part of a reel, must be measured and recorded there first.
- Later, a shot's own zoom, position and rotation use the same keys.

### 3.14 Transitions

**The reel is a chain:** shot, transition, shot, transition, shot. Every border between two shots has exactly one transition, and the plain cut is one of them. So an edit always has the same shape, and a model writes a reel the same way every time. A dissolve, a dip to black, a wipe, a push and text that opens onto the next shot are all settings of a few general tools, never fixed styles.

Each shot says how it goes into the next one with `then`:

```json
{"clips": [
  {"clip": "c014", "in": 3.2, "until": "4b"},
  {"clip": "c002", "in": 0.5, "until": "8b", "then": {"transition": "mix", "length": 0.5}},
  {"clip": "c021", "in": 1.0, "until": "12b",
   "then": {"transition": "reveal", "length": "2 beats", "align": "before",
            "settings": {"matte": {"matte": "text",
                                   "settings": {"words": "TRAVEL",
                                                "size": [{"at": 0, "value": 0.3},
                                                         {"at": 1, "value": 20, "ease": "cubic-in"}]}}}}},
  {"clip": "c030", "in": 0.0, "until": "16b", "then": {"transition": "dip", "length": 1, "settings": {"colour": "black"}}}]}
```

- `then` left out is `{"transition": "cut"}`, which has no length. The edit that `pmag build` prints always shows `then`, cut included, so nothing is implied. It shows `length` in seconds, `align` for a transition that needs both shots, and the settings that are not their defaults. `build` checks `then` against `pmag transitions` and names what is wrong, such as a `length` on a `cut`, a missing `length`, an `align` on a `dip` or a matte that doesn't exist.
- The last shot's `then` goes to the end of the reel. Only `cut` and `dip` (out to a colour) are allowed there: `build` refuses anything else, and a render shows a cut with a warning if a move leaves another transition last. A `dip` there fades the shot out over its whole `length`, drawn as a `fade` effect on the last frames of the reel. A fade in at the start stays the `fade` effect.
- **Two shapes of transition.** Some play the two shots one after the other inside their own times, such as `cut` and `dip` (the shot before fades out to a colour, the next fades in from it). Others need both shots at once for a short window, such as `mix`, `reveal`, `push` and `zoom`. Each transition says which shape it has (`needs_overlap`, which the contract tests check: one that needs none reads no spare footage). A `dip` takes the first half of its `length` from the end of the shot before and the rest from the start of the next shot, so it has no `align`.
- `length` is in seconds or beats, such as `"1 beat"`, and is at least 2 frames for every transition but `cut`.
- Text size is a part of the frame's height and may be far above 1, so letters can grow until the next shot fills the frame.
- `align` is only for transitions that need both shots. It places the window: `centre` (the default) puts half before the cut and half after it, `before` ends it at the cut, and `after` starts it there. A transition never moves a cut, so the reel keeps its length and its cuts stay on the beat.
- **Spare footage.** Over a window, the shot before plays on past its end and the next shot starts before its beginning, both at their own speeds. If a clip has too little, `build` refuses and says how much is missing. The fix is another `align`, a shorter `length` or a trim. Two windows that overlap on one short shot are refused too. The length of a window is counted in frames of the output, at least 2, and a transition that needs both shots is measured at each format's frame rate when it is rendered.
- **The transition belongs to the shot before it,** so it moves with that shot and is never left without a border. `edit move` takes it along, `edit swap` keeps it, and `build` without `clips` keeps them all. A new cut from `assemble` keeps the `then` of each pinned shot, and gives the others a `cut`. If a change leaves too little footage (a trim, a speed or a swap), the transition stays in the edit and the video uses a cut there, with a warning from `pmag render`. Showing that warning in `pmag status` is not built yet.
- **Only pictures are in the chain.** Everything that can cross a border is on its own track in reel time: the song, sounds of clips and sound effects (section 3.10), effects such as text and overlays, and captions. So a title over a cut stays still while the shots change, and a whoosh is a sound effect at the cut, not part of the transition. Effects under a window are drawn after the transition, over what it shows.

**Render.** The window is its own segment. Both shots go through their usual chain (speed, crop, framing, colour and look), then the transition, then the effects under the window. The segment of each shot ends or starts at the window instead of the cut, and the window's segment reads the spare footage from the clips. Segments are still joined without encoding again, and the window's segment is made again only when one of its two shots, the transition or an effect under it changes.

**The first tools.** Built so far: `cut`, `dip`, `mix`, `reveal`, `wipe` and `shape`. The rest are listed here to be built one at a time.

| Kind | Name | Does |
| --- | --- | --- |
| transition | `cut` | The next shot starts on the next frame. The default |
| transition | `dip` | The shot before fades out to a colour and the next fades in from it, with no overlap |
| transition | `mix` | Blends one shot into the next |
| transition | `reveal` | Shows the next shot where a matte is white, with a soft edge (a coloured edge is not built) |
| transition | `push` | Both shots slide together in one direction, with motion blur |
| transition | `zoom` | The shot before zooms into a point and the next comes out of it, with motion blur |
| matte | `wipe` | A straight edge at any angle |
| matte | `shape` | A circle or a box that grows from a point |
| matte | `text` | The words of a text layer, so the next shot shows inside the letters |
| matte | `picture` | The brightness of a picture from `pmag pictures`, opened from dark to light |

- The `text` matte depends on the text effect (task 61), and on keys on a layer and a layer for part of a reel, which section 1.3 still lists as open. It is built after those are measured.
- A `person` matte waits for masks (section 3.10, not verified).

**Not built yet.** Keys inside a transition or a matte (section 3.13), `push`, `zoom`, `picture`, the coloured edge of `reveal`, and the `text` and `person` mattes.

**Measured (December 2026, ffmpeg 6.1, synthetic clips).** A window of 6 frames at 30 fps over a cut showed the shot before on its first frame and the next shot on its last, and every frame outside it matched the same reel with a cut, within 1.5 levels. `blend` counts its frames from 1, so `mix` uses the time of the frame.

**Seeing a transition.** `pmag frames --draft --start <s> --end <s> [--count 12] [--json]` takes no clip. It makes one image of stills of the newest draft of the current revision (a draft is made first if the current revision has none), each with its reel time, like `pmag frames` does for a clip. Claude checks a transition on stills close together, and the sheet is kept, so it looks once.

---

## 4. Part B — Claude as the director

### 4.1 How Claude works with the app

- The editor session runs in `~/.pocketmagpie/editor/` (started with `pmag chat`). It uses only the editor kit (section 4.4) and never sees this repo or your footage folder.
- The `pmag-driver` skill tells Claude:
  - start with `pmag active` and `pmag status --json`;
  - use commands for all work;
  - study the clips from notes and frame sheets, and look closely only at those it may use;
  - pitch before building, and build only what the user chose;
  - make changes through commands, and say what changed in one line per command.
- You talk to Claude in the chat. Buttons that start Claude from the app are a later feature (task 46).

### 4.2 What Claude decides

Claude works as a creative director. It brings ideas that really differ from each other, says which it prefers and why, and says so when the brief or the footage won't work. You make the choice.

| Decision | Claude reads | Claude writes |
| --- | --- | --- |
| What each clip offers | Frame sheets and measurements | Clip notes |
| Two or three pitches | Your brief, clip notes, the song, `pmag effects` | Pitches |
| The edit | The pitch you chose, closer frame sheets | Exact shots, text, effects |
| The colour | Stills before and after a grade | LUT, strength, grade of the reel and of single clips |
| Whether a draft works | The draft as frame sheets, with its shots, text and beats | Changes, before you see it |
| Your comments | The comment and the frames around it | Changes, and a line on each |
| A missing tool | The idea that needs it | A tool request |

### 4.3 Token budget (measured, not guessed)

**Images.** An image costs roughly (width × height) ÷ 750 tokens. A sheet of 12 stills (1080×1440) is about 2,000 tokens.

**Clip notes by a small model, tried on 2026-12-16** with Claude Haiku 5.5 on three real clips, 12 stills each, in one run: about 11,000 new tokens, 10,000 cached ones and $0.004 at list price, in 22 s.
- What was in the clips, the light and the good moments were mostly right, though it left out a large building that opened one clip.
- It misread how the camera moved: a view from a moving vehicle became "pans", and a turn on the spot became a walk.
- It couldn't tell whether shake was deliberate, and said so. Stills a second or more apart can't show it.
- The measured steadiness misleads too. The vehicle clip scored lowest (0.56) because things passed close by, not because it shook.

So the small model writes first notes on what is there. The director checks camera movement, shake and mood itself, on closer stills of the few clips it may use.

**Fixed overhead.** Every Claude Code session, and every `claude -p` run, also carries a fixed cost: the system prompt, tool definitions, CLAUDE.md and skill descriptions. This is likely well over 10,000 tokens, partly cached. Each turn re-sends the conversation so far, so the number of turns matters more than the size of each command's output.

**How to keep it low.**
- Keep the editor kit small.
- Use composite commands so a decision is one turn.
- Describe each clip once, with the small model, and only again if it changes.
- Cap `--json` output size.
- Never read data files directly.

**How to measure.** Task 44 runs a fixed brief with `claude -p --output-format json` and records the total input and output tokens reported, including cached tokens. Budgets are set from those measurements, not from estimates.

### 4.4 The editor kit (files only the editor session uses)

The repo holds two separate sets of Claude instructions. The builder's set lives in the repo root. The editor's set is kept in the repo under `editor/`, but it is never used there. `pmag chat` installs (or updates) it to `~/.pocketmagpie/editor/` and starts `claude` in that folder. This keeps the editor session outside the repo tree, so it cannot pick up the builder's `CLAUDE.md`, skills or settings from parent folders.

| | Builder session | Editor session |
| --- | --- | --- |
| Purpose | Build and test the tooling | Edit videos by driving the tooling |
| Runs in | Repo root (`claude`) | `~/.pocketmagpie/editor/` (`pmag chat`) |
| Instructions | Root `CLAUDE.md` + this README | Editor kit `CLAUDE.md` only |
| Skills | Repo `.claude/skills/` (dev loop) | Kit `.claude/skills/` (driving, taste, review) |
| Can read | Everything in the repo | The kit and the sheets that `pmag` puts in `~/.pocketmagpie/editor/sheets/` |
| Permissions | Normal development | Locked down (below) |

**How the session must start.** Checked on 2026-12-15 with Claude Code 2.1.345, by asking a session to break each rule:

```sh
cd ~/.pocketmagpie/editor && PMAG_ACTOR=claude claude --setting-sources project --strict-mcp-config --tools Bash,Read,Skill
```

- Claude Code loads `CLAUDE.md` from the start folder and every folder above it, and skills and settings from the start folder. It also loads the user's own settings, plugins and skills. `--setting-sources project` leaves those out, because a broad allow rule there would weaken the kit.
- `--strict-mcp-config` leaves out the user's connected services, and `--tools` leaves only the three tools the kit needs.
- **Not verified:** a helper on the small model, for clip notes, inside these rules. Check that it keeps to the kit's permissions before using one.
- The kit's allow rule works only after the user accepts Claude Code's question about trusting the folder, once. Until then every `pmag` command is refused. `pmag chat` should say so.
- A builder session that opens a file in `editor/` would also load `editor/CLAUDE.md`, so the repo's `.claude/settings.json` excludes it.

**Editor kit layout (source in `editor/`, installed to `~/.pocketmagpie/editor/`)**

```
CLAUDE.md                       role, start routine, rules (short)
.claude/
  settings.json                 permissions for editor sessions
  skills/
    pmag-driver/
      SKILL.md                  how to drive the app: start routine, rules, composite commands
      commands.md               command reference, generated from the CLI (never hand-written)
    study-clips/SKILL.md        what to note about a clip, and what stills can't show
    pitch/SKILL.md              ideas that differ, honest about the footage and the tools
    build-edit/SKILL.md         the chosen pitch → exact shots, text and effects
    grade/SKILL.md              matching clips, then the look; judging it on stills
    judge-draft/SKILL.md        what to check before the user sees a draft
    fix-comments/SKILL.md       comments → changes; say what changed
    taste/SKILL.md              what the user likes
examples/
  good-session-pitch.md         a short worked example of a cheap, correct session
  good-session-fix-comments.md
sheets/                         contact sheets copied here by pmag (cache)
```

**Kit `CLAUDE.md`** is `editor/CLAUDE.md`. It tells the session to work only through `pmag`, to leave approvals to the user, and not to work around a missing feature.

**Enforcement is in the engine, not only in prompts**

- `pmag chat` sets `PMAG_ACTOR=claude`.
- For that actor, the CLI refuses `render --final` and `clean` unless the request was approved by a person (UI or `pmag approve` run outside the editor session). It also refuses `approve` itself, and `pmag app`, whose server acts as the user.
- A refused `render --final` makes a request, which `pmag status` shows as long as it fits the current cut. An approval is shown until it is used or taken back. The approval holds for the same cut, song, clips and presets, so any change needs a new one. It is used up when the render starts, even if the render then fails, for example because a preset changed meanwhile. A declined request isn't made again for the same cut. While Claude renders an approved final, the project can't be edited.
- Nothing in PocketMagpie moves or deletes originals for any actor (section 1.2), so the riskiest actions do not exist.

**Kit `settings.json`** is `editor/.claude/settings.json`:

- Only `Bash(pmag *)` is allowed. The `dontAsk` mode refuses everything else without asking, apart from read-only commands such as `ls` and `head` inside the kit's folder, which Claude Code always allows. This is safer than a list of forbidden commands, which misses forms like `/bin/rm` or `sh -c "…"`.
- `pmag approve` is denied, also inside a longer command. So are redirects to a file, and setting a variable such as `PMAG_ACTOR` in front of a command.
- The file tools can't read or write outside the kit's folder.
- These rules match the text of a command, so the checks in the engine still matter.

**Keeping the kit in sync (builder responsibility)**

- `pmag docs --for-editor` regenerates `editor/.claude/skills/pmag-driver/commands.md` from the CLI itself, and `--json` gives the path. Without `--for-editor`, `--json` gives the text as `{"text": …}`. The path is set in one place, `REFERENCE` in `cli.py`. The file is committed and never edited by hand. It names no outside engine (section 1.3).
- A test fails, and says to run `pmag docs --for-editor`, when the committed file differs from what the CLI generates now. Another fails if a file in `editor/` (`.md` or `.json`) names a `pmag` command or subcommand that doesn't exist.
- `pmag chat` reinstalls the kit when the repo copy is newer.
- A token measurement script (task 44) is run by hand, not in CI.

### 4.5 You and Claude together

- You can work in the UI while an editor session is open. Both go through the same engine and files.
- Each command locks what it changes; the second caller waits 5 seconds, then reports "busy". The project has two locks (`stamps/edit.lock` and `stamps/video.lock`), so you can still change settings or the cut while proxies, analysis or a render run. A lock is free again when its program ends, even after a crash.
- The Activity screen shows who did what. Every edit can be undone through revisions.
- Pending approvals appear on the Home screen.
- Home, Review, Exports and Activity ask for news every second. The other screens refresh when you open them.

---

## 5. Files and commands (Part A decision)

**Decision: commands and the local HTTP API are the only way to ask the app to do something. Files are the shared state.**

| Option | Good | Bad |
| --- | --- | --- |
| Files only (drop a job file, the app picks it up) | Any tool can write a file; easy to inspect | Needs a watcher running; slow feedback; errors come back late in another file; easy to drop half-written or conflicting jobs |
| Commands + HTTP API, with files as state | Immediate results and exit codes; same engine for UI, terminal and Claude; files still record everything | Callers need the CLI or the local server |

Chaining across tools works because every step reads and writes known state files, so any tool (UI, terminal, Claude, a script) can pick up where another left off. Long chains are plain Python functions (`make-reel`) over idempotent steps, so re-running after one change redoes only what is needed. There are no recipe files, job records or resume commands; an optional job-file inbox for Apple Shortcuts is a later idea.

---

## 6. Tech stack and requirements

**Languages:** Python 3.12 for the engine, CLI and local server (ffmpeg and native libraries do the heavy work); plain HTML, CSS and JavaScript for the UI (no build step).

**Minimums (confirm in M0):** macOS 15 or later on Apple silicon (the oldest that Homebrew supports); ffmpeg 7 or later from Homebrew's `ffmpeg-full` formula (with VideoToolbox, `lut3d`, zimg/`zscale` and `tonemap`; task 5 checks each). The standard `ffmpeg` formula is built without zimg, so it has no `zscale`. `ffmpeg-full` may not be on the PATH, so the app looks in its Homebrew location first.

**System tools:** see [Setup](#setup).

**Python packages**

| Package | Why | When |
| --- | --- | --- |
| beat_this + torch | Beats and downbeats (default tracker) | M1 |
| opencv-python-headless + numpy | Window scores, thumbnails, contact sheets, colour matching, energy per bar, waveform | M1 |
| pydantic | Schemas for every state, settings and edit file | M1 |
| typer + rich | The `pmag` commands, `--json` output, progress bars | M1 |
| starlette + uvicorn | Local server with byte-range video | UI track |
| pyobjc-framework-Vision, pyobjc-framework-Quartz | Apple Vision face, person and object boxes (note: Vision's coordinates start bottom-left; flip to top-left) | Track A |
| scenedetect[opencv] | Only for already-edited imported footage with real cuts | Track A, optional |
| watchdog, opentimelineio | Folder watcher; timeline export | Later |

The beat model's weights are downloaded once by `pmag models fetch`; after that everything runs offline. Set `PYTORCH_ENABLE_MPS_FALLBACK=1` for torch on the Mac GPU.

**UI libraries (vendored, no build):** wavesurfer.js (waveform and beats).

---

## 7. Review screen spec (MVP)

- Plays the newest draft. Earlier ones stay in a list.
- A timeline shows the shots, the text, the song and its beats.
- **Comment** with C or a click on the timeline, at that moment; drag for a part. Comments are listed with their state, and a click on one goes to its moment.
- Notices a new draft by itself, and keeps your place.
- **Export** asks for confirmation, like any final (section 3.6).
- Space plays or pauses, and ← and → go to the beat before or after.
- It plays H.264 drafts only, in byte ranges, so seeking works.
- The page plays drafts but renders none: Claude does, or **Render draft** in Exports. The newest draft of the current cut plays, or without one the newest of all. Its timeline is that of its own revision, so it stays right for an earlier one.
- The page is `#review`. **Export…** shows on a draft of the current cut.

Editing by hand here (reorder, trim, swap, crop) is a later goal. The branches `xfa-43-review-editing` and `xfa-44-review-formats` hold a start on it.

### 7.1 Acceptance criteria

- After a change to one clip of a 30-second reel, the new draft is playable within about 10 seconds (task 28 confirms the target).
- Every cut is on the output frame nearest to the time or beat that the edit asks for (checked by a test, not by eye).
- A comment shows the same moment to you and to Claude.
- The same revision renders identically, whoever made it.
- Works in current Chrome, the only browser supported.

---

## 8. Pipeline details

### 8.1 Scan

For every video, photo and audio file in the active folder (skipping hidden files, links to folders, `.pocketmagpie/` and `Exports/`):

- **File id:** a quick hash (blake2b) of the size and of 1 MB at the start, middle and end, so multi-GB files scan fast. Files with the same id count as exact duplicates.
- **Metadata from exiftool and ffprobe:** camera, width and height as displayed, rotation, frame rate (nominal and average), stream start time, bit depth, colour tags (primaries, transfer, matrix), duration, capture time. Only these fields are asked for, so a location is never read. If a file has no local time, the Mac's time zone is used.
- **Slow motion** means an average above 60 fps.
- **Clip short ids** (`c014`) are assigned once per file id and never reused, so shot ids (`c014_w02`) survive rescans. A file that disappears stays in `library.json`, marked as missing.
- An exact duplicate is listed as a copy of the first file, so it is never used twice. Already-indexed files are skipped.
- A file that can't be read is reported and skipped, and tried again on the next scan. So is a clip with an impossible size or frame rate, or longer than a day.

### 8.2 One folder, one project

See section 2.3. `scan` never groups files: every video and photo that it finds is part of the project, and a file that goes away is marked missing. Files without a capture time are used like any other.

### 8.3 Proxies, timing and sizes

No sizes are hard-coded. Source dimensions come from `library.json`; outputs come from presets (section 8.9).

**One proxy per clip.**
- H.264, long edge 1280 px, source aspect and orientation kept, even dimensions.
- Converted to Rec.709 if the source is log or HDR (section 8.7).
- Constant frame rate, capped at 60 fps (240 fps sources become 60 fps proxies). Clips with missing frames use the nominal rate if it is higher than the average.
- Short keyframe interval (about half a second) for fast seeking.
- Timestamps start at zero.
- No sound, and never larger than the source.
- Named `<file id>-<hash of the conversion settings>.mp4`, so a change of preset or colour profile makes a new file.

**Time model.**
- All times in shots and edits are seconds from the first video frame of the source (presentation time minus the stream start time).
- Proxies are built so the same time shows the same moment.
- At render time, in and out points are snapped to the source's frames, and cut points to the output frame grid.
- Variable frame rate sources (iPhone, possibly GO Ultra) are rendered with explicit constant-frame-rate conversion.

**Measured (task 4, December 2026).** Nine clips from an iPhone 17 Pro Max (iOS 26), 5 to 63 s long, with ffprobe 9.1. All nine are 4K at 30 fps:

| Fact | iPhone 17 Pro Max |
| --- | --- |
| Stored picture | 3840×2160 with a rotation of −90°, so it displays as 2160×3840. Always apply the rotation before using width and height |
| Start time | 0 for video and sound in every clip, with the file's edit list applied (ffmpeg's default) |
| Frame spacing | Even (33.3 ms) in 6 clips. In the other 3, a few frames are 31.7 or 35.0 ms apart. The average frame rate then differs slightly from the nominal one, which marks the clip as variable |
| Nominal frame rate | Not reliable: one clip reports 29.97 but almost all its frames are 33.3 ms apart, which is 30 fps. Use the average rate or the frame times for speed limits and slow-mo |
| Sound | Two tracks: AAC stereo, marked as default, and Apple spatial audio (`apple_apac`), which ffmpeg can't decode. Always choose a track that ffmpeg can decode |
| Other tracks | Six data tracks, all marked as default. Choose by type first, then by default |
| Capture time | `creation_time` is in UTC. `com.apple.quicktime.creationdate` has the local time with its offset. Use the local one for the day of a clip |
| Location | Every clip contains GPS coordinates. See the rule in section 1.2 |

**Not verified:** no footage from the Pocket 4P or GO Ultra was available, so their start times and frame spacing are unknown. iPhone clips at 24, 60 or more fps, landscape clips and clips with a non-zero start time weren't available either. Synthetic fixtures stand in for 120 fps, landscape and a non-zero start time (section 12).

**Test (task 10).** For each camera in the test set, the frame at time *t* in the proxy matches the frame at *t* in the original (compared by a small image difference at several times, including after 60 s). **Measured (December 2026):** on the nine iPhone clips, 9 of 9 frames match around each of three times per clip, up to 62.4 s. Making all nine (169 s of 4K HDR) took 71 s.

| Output | Rule (defaults, configurable) |
| --- | --- |
| Proxy | As above |
| Thumbnails | Long edge 480 px |
| Originals | Never resized, never modified |

### 8.4 Take analysis and slow-mo

Gimbal clips are usually long continuous takes, so the app finds good **windows** inside each take instead of splitting at scene changes:

1. On the proxy, compute per-second features: steadiness (frame-to-frame motion consistency), sharpness, exposure and motion amount, each from 0 to 1. About 10 evenly spaced frames of each second are measured (every second frame at 24 or 25 fps, every third at 30). A last part-second isn't. The scales were set so that nine real iPhone clips spread over them. The features are kept in `cache/features/`, so each clip is measured once.
2. Slide a window of 4 s (or the whole clip, if it is shorter) one second at a time, and score each position: 40% steadiness, 35% sharpness and 25% exposure. The assembler can use less or more than the window, so the window doesn't depend on the pacing.
3. Keep the best windows that don't overlap as candidate shots (`c014_w01` is the best of its clip). They are for the assembler. Claude can use any part of a clip.
4. For framing, Apple Vision looks for people, faces and objects in one picture of each second, 640 px on its long edge. This runs only on a Mac; elsewhere crops are centred.

All analysis runs on proxies, never on the 4K 10-bit originals.

```json
{
  "id": "c014_w02",
  "file": "f_3a9c1e",
  "in": 3.20, "out": 8.75,
  "scores": { "steadiness": 0.88, "sharpness": 0.82, "exposure": 0.74, "motion": 0.31 },
  "total": 0.82
}
```

Next to `shots`, `shots.json` has the subjects of each second of each file, because a trim can show other seconds than the shot: `"subjects": { "f_3a9c1e": [ [ { "kind": "person", "box": [0.42, 0.30, 0.12, 0.40] } ], [] ] }`. A box is left, top, width and height, as parts of the picture. Stars are in the settings of the project (`ratings`), so that undo works for them and measuring again keeps them.

**Framing.**

- A clip's subject is everyone in it, or else its objects, if they are there in at least half of its seconds. Each edge is the median over those seconds, because single boxes jump.
- The crop is as large as the format allows, with the subject in the middle. If the subject is taller than the crop, the crop starts just above its top, so that heads stay in.
- **Measured (December 2026) on nine vertical iPhone clips:** about 10 ms per picture after a start of 1 s. The body boxes were right in the three clips with people near the camera or walking. Faces found people whom the body boxes missed. Small faces in a crowd would pull the crop away from what the clip is about, so boxes lower than 6% of the picture don't count. Objects below 0.5 confidence were patches of sky and water, so those don't count either. Attention saliency covered nearly the whole picture, so it isn't used.
- **Not verified:** landscape footage with people, and faces close to the camera.

**Slow-mo.**
- **Verify in M0 (task 4):** whether the 4P writes slow-mo as true high-frame-rate files or as files already slowed to 24/30 fps, and what metadata marks them. The scan rule is written from that finding. **Still open (December 2026):** there is no slow-mo footage from any camera yet. Until there is, the scan relies on the average frame rate only.
- Rule: the slowest allowed speed is output fps ÷ source fps. A 120 fps clip in a 30 fps output can go down to 0.25×; a 30 fps clip cannot be slowed. Normal speed (1.0×) is always allowed. Compare rates with a small tolerance (about 1%), because measured averages are slightly off, for example 29.99 for 30. `edit speed` and the assembler refuse anything slower. The output fps is the highest one among the formats of the project. If you add a faster format after the cut, the render warns about clips that are now too slow.
- Drafts come from proxies of at most 60 fps, so a clip slower than 0.5× can look less smooth in a draft than in the final video.

### 8.5 Song analysis

- The sound of the audio file or video is copied to `audio/song.flac` in the project's folder: 48 kHz stereo, lossless and without tags, which can hold a location. The source is left unchanged. The track is the default one among those that ffmpeg can decode.
- ffmpeg decodes the song to samples. beat_this gives beats and downbeats from those samples (`Audio2Beats`; it can't open audio files itself). numpy gives the energy per bar and the waveform peaks. The quietest third of the bars is `low` and the loudest third is `high`; equally loud bars get the same band. The first bar starts at 0 and the last ends with the song, so either can be shorter.
- `downbeat_offset` in `project.json` corrects a wrong bar start by whole beats: `pmag song --downbeat-offset 1`. It stays when the song changes.
- Tests use the generated song and the one real song (section 12). Accuracy on other styles and tempo changes is unverified until there are songs with hand-marked downbeats. On the generated song every beat and downbeat is within 0.03 s. CI has no model weights, so it skips that one test.

### 8.6 Revision file

```json
{
  "alternative": "a",
  "revision": 5,
  "parent": 4,
  "command": "edit swap 4 c021_w01",
  "actor": "claude",
  "settings": { "...": "full snapshot of project.json at this revision" },
  "formats": ["reels_vertical"],
  "clips": [
    {
      "slot": 1,
      "shot": "c014_w02",
      "file": "f_3a9c1e",
      "in": 3.20, "out": 5.30, "speed": 1.0,
      "pinned": false,
      "subject": [0.42, 0.30, 0.12, 0.40],
      "crops": { "square": { "x": 0.4, "y": null, "zoom": 1.2 } },
      "grade": { "exposure": 0.3 },
      "why": "best steady wide; first bar, low energy",
      "note": ""
    }
  ],
  "effects": [
    { "effect": "fade", "from": 12.0, "to": 13.5, "settings": { "way": "out", "colour": "black" } }
  ]
}
```

A revision doesn't name the project. So far `slot`, `shot`, `file`, `in`, `out`, `speed`, `why`, `pinned`, `subject`, `crops`, `gamma` (section 8.7), `sound` (a level in dB, or `null`) and `then` (section 3.14) are written for each clip, and the effects with their settings and times, and the sounds (section 3.10). A clip fills (`out` − `in`) ÷ `speed` seconds of the reel. `grade`, `note` and `formats` come with the tasks that use them.

Times follow section 8.3. Crops are fractions of the source frame. `crops` has only yours; the rest follows from `subject` when the reel is rendered. `null` means automatic.

### 8.7 Colour

Colour profiles are declared, not guessed.

- **Per-camera defaults** in `folder.json`, set once in the Settings screen, for example `"colour_profiles": {"apple-iphone-17-pro-max": "auto"}`. The profiles are `auto`, `normal`, `hdr`, `dlog` and `dlog2`, and cameras are named as in `library.json`.
- **Metadata:** used when the file's metadata states the profile. **Verify in M0** what DJI writes for D-Log, D-Log 2 and normal colour. **Still open (December 2026):** there is no DJI footage yet, so DJI clips use the per-camera setting.
- **iPhone, measured on nine iPhone 17 Pro Max clips:** HEVC Main 10, 10-bit, HLG (`arib-std-b67`) with BT.2020 colour, limited range, and Dolby Vision profile 8.4. The file states all of this, so `auto` can recognise this HDR format. Not verified: how iPhone SDR and Apple Log clips are tagged. Never treat missing or unknown tags as normal colour without a warning.
- **Pixel check:** a clip whose proxy never gets near black (its darkest 1% is 0.09 or more) and has little contrast (at most 0.55 between the darkest and the brightest 1%) raises a warning that it may be log. On nine iPhone clips the contrast was 0.59 or more, and on log made by formula it was 0.27 to 0.43. Not verified on real D-Log.
- **Warnings** also say when a file has no colour tags, or when the profile of its camera contradicts them. `proxies`, `analyse` and `make-reel` print them with the command that corrects it, and the Details screen shows them.

**Chain:**

1. Decode, choose the frames, crop and scale. Scaling first makes the next steps much faster.
2. Convert to RGB in 32-bit float **before** any LUT, so 10-bit log does not band.
3. Conversion:
   - D-Log or D-Log 2 → DJI's Rec.709 LUT (`lut3d`).
   - HLG or Dolby Vision (iPhone defaults) → tone-map to Rec.709 (`zscale` + `tonemap`).
   - Normal colour → nothing.
4. Automatic matching: light and white balance go `colour_match` of the way (0 to 1, half by default) to the median of the project, where each file counts once. The most is 0.08 for light and 0.03 for a tint, out of 1, so a night stays a night. White balance is measured in the nearly grey parts and corrected for how light those are, so a blue sea is no tint. It is one gamma curve for each channel, which leaves black and white alone. It is measured on the proxies and kept as `gamma` in the revision, so drafts and finals match.
5. *(MVP)* Grade: exposure, contrast, highlights, shadows, white balance, tint and saturation. A clip's own grade, kept with the clip, comes first. The whole reel's, kept in the settings of the project, comes second. The app puts both in one LUT that it makes itself, so drafts and finals match.
6. Look: the creative LUT mixed in at `strength`, because `lut3d` has no strength setting.
7. Convert to the output pixel format, tagged as BT.709 (primaries, transfer and matrix), so QuickTime and phones show the right gamma. `zscale` sets the tags and the encoder copies them.

**Reference commands.** `tests/test_reference_commands.py` runs these blocks as they are written here. On Linux it only swaps the Mac encoders for software ones.

Proxy of an HDR clip. For normal colour, replace the 3 lines from `zscale=t=linear` to `zscale=t=709` with `zscale=p=709:t=709:m=709:r=limited`. If the file has no colour tags, also state the input: `pin=709:tin=709:min=709`.

```sh
ffmpeg -hwaccel auto -i "$clip" -an -vf "
  setpts=PTS-STARTPTS, fps=30,
  zscale=w='if(gt(iw,ih),1280,-2)':h='if(gt(iw,ih),-2,1280)':filter=lanczos,
  zscale=t=linear:npl=203:p=709, format=gbrpf32le,
  tonemap=hable:desat=0,
  zscale=t=709:m=709:r=limited,
  setsar=1, format=yuv420p" \
  -c:v h264_videotoolbox -b:v 6M -g 15 "$out"
```

Final 9:16 clip in H.264, from D-Log, with a look at strength 0.6:

```sh
ffmpeg -hwaccel auto -ss "$start" -i "$clip" -frames:v 30 -an -vf "
  setpts=PTS-STARTPTS, fps=30,
  crop=ih*9/16:ih,
  zscale=w=1080:h=1920:filter=lanczos:
    pin=709:tin=709:min=709:rin=limited:p=709:t=709:m=gbr:r=full,
  format=gbrpf32le, lut3d=$conversion_lut,
  split[plain][l]; [l]lut3d=$look_lut[look];
  [look][plain]blend=all_mode=normal:all_opacity=0.6,
  zscale=m=709:r=limited,
  setsar=1, format=yuv420p" \
  -c:v h264_videotoolbox -b:v 16M "$out"
```

For HEVC 10-bit, replace the last two lines:

```sh
  setsar=1, format=p010le" \
  -c:v hevc_videotoolbox -profile:v main10 -tag:v hvc1 -b:v 40M "$out"
```

- **`$start`** is the in point plus the difference between the video's start time and the file's. ffmpeg counts `-ss` from the file's start, which can be earlier if the sound starts first. Give it 6 decimals: with 3, the cut can start one frame late.
- **`crop`** here is for sources wider than 9:16. Narrower ones need the height cropped instead.
- **`setsar=1`** keeps pixels square. Cropping rounds to even sizes, and without it segments from different cameras can't be joined.
- **Tone mapping:** `hable` with 203 nits as white was the closest to Apple's own HDR to SDR conversion (`avconvert`) on four iPhone clips. Average brightness was at most 4 of 255 levels darker. `mobius`, 100 nits, and setting `peak` were all clearly brighter than Apple's. The very brightest highlights are slightly dimmer than Apple's (0.91 of full white instead of 0.99).
- **LUT paths** go inside the filter text, so the app must escape characters such as `:`, `,` and `'` in them.
- **Speed:** `-hwaccel auto` made a 4K HDR proxy 40 to 50% faster with an identical result: 2.4 s for 5 s of video on the owner's Mac.
- **Not verified:** real D-Log footage. The commands treat it as limited-range BT.709 YUV whatever its tags say, which is what DJI's LUT is expected to need.

**DJI's conversion LUTs** are the Osmo Pocket 4P files from [DJI's LUT page](https://www.dji.com/lut): D-Log to Rec.709 V2.0 and D-Log2 to Rec.709 V1.0, both size 33. The page states no licence that allows sharing them, so they are not committed. `uv run python -m scripts.fetch_luts` downloads them to `~/.pocketmagpie/luts/dji/` and accepts only the exact files we tested. DJI's D-Log mid-grey (0.399) comes out at 0.414, where BT.709 puts it at 0.409.

**Your own LUTs.** `pmag luts add <file.cube> --kind look|conversion [--name NAME]` copies a 3D `.cube` file (at most 50 MB) into `~/.pocketmagpie/luts/looks/` or `conversions/`, and `pmag luts` lists every LUT with its kind and origin. A *look* goes on normal Rec.709 colour, and a *conversion* turns a camera's log into it. The two folders are separate, so using one for the other is refused, because it would give wrong colours with no error.

- Names are lowercase letters, digits and `_` (1 to 40, starting with a letter). A name is never reused, and not a built-in look or a profile word, so nothing is replaced and renders made with a name stay true. The original is only read. Adding checks the extension, the size, that it is 3D (a `LUT_3D_SIZE` line), and that ffmpeg can apply it (`lut3d` on a test frame, so our rule and ffmpeg's never disagree).
- A look is set like a built-in one (`look.preset`), checked when set. A conversion is the name of an own conversion in `colour_profiles`: it is treated like D-Log (limited-range BT.709 YUV, whatever the tags say) and `lut3d` applies it. A missing one gives the command that adds it.
- There is no command to remove or rename a LUT yet, and only `.cube` files are accepted. LUTs stay on your Mac and are never committed.

**Judging a grade (MVP).** The app makes stills of the same frame before and after, and of neighbouring shots side by side. You see them in the app, and Claude on a sheet. Drafts use the same chain as finals.

**Looks** are in `luts/looks/`, made by `make.py` there. They expect normal Rec.709 colour, so they come after the conversion.

- `muted_film`: muted colours, firm contrast and blue skies that lean towards cyan.
- `warm_film`: golden highlights, slightly cool shadows and soft, faded blacks.

### 8.8 Render

| | Draft | Final |
| --- | --- | --- |
| Source | Proxies | Originals |
| Size | Each format at long edge 1280 px | Each format's preset size |
| Video | H.264 hardware, preset bitrate | From the preset (bitrate or quality fields) |
| Audio | Song, sounds of clips and sound effects (section 3.10), AAC 256 kbps | The same, AAC 256 kbps, loudness normalised to −14 LUFS |
| Saved to | `.pocketmagpie/renders/` | `<active>/Exports/` |
| Needs approval for Claude | No | Yes |

- **Strategy:** render each clip as its own segment (cached by a hash of its inputs), then join the segments with the song in one final pass. A change to one clip re-renders only that segment.
- **Joining:** segments have no B-frames, so joining them keeps every frame and even times, without encoding again. A segment's length is counted from the start of the reel, so rounding never adds up.
- **Names:** `<project>-<format>-r<revision>-<hash>.mp4`, where the project is named after the folder, with `-draft` for drafts. The hash covers everything in the video, so rendering the same reel again does nothing and no file in `Exports/` is ever replaced.
- **Mix:** the song, then the sound of each shot that has some (cut from the original at the shot's in and out, at the shot's speed) and each sound effect, are summed with `amix` without changing their levels, in stereo. The mix is padded or cut to the length of the song's part, whatever the order of the sources. After the sum come a fade-out of 50 ms at its end and a limiter at −1.5 dB, so that voices that add up never clip, in drafts too. A reel with only a song has neither. Each is a stage in `pocketmagpie/sound/mix.py`, and each source of sound (song, shots, effects) is one function that is listed there. The limiter has `latency=1`, because otherwise it delays the whole mix by 5 ms. Drafts and finals read the clips' sound from the originals, because proxies have none. The fingerprint of a render includes the clips' levels and the hash of each sound that is used. For a cut without sound, the inputs of the step and its approvals are the same as before, and so are the names of drafts. The names of finals change once, because the limiter no longer delays the song by 5 ms.
- **Loudness** is one volume change for the whole mix, so its dynamics stay, with a limiter at −1.5 dB for the peaks. Drafts keep the mix's own loudness.
- Settings come from the revision, so every revision can be rendered again as it was. Changing any setting makes the cut stale.
- **Measured (December 2026):** 18.7 s of six 4K HDR iPhone shots took 5 s for the draft and 20 s for the final. Both had 561 of 561 frames, and the final measured −14.1 LUFS.
- **HEVC 10-bit output** uses `hevc_videotoolbox` with the main10 profile, 10-bit pixel format and the `hvc1` tag, so QuickTime and Apple devices play it.
- **Mixed sources:** rotation is applied first. Fill (crop) or fit (bars) is chosen per format with `mode`, or else for the project with `framing.default_mode`, and a clip with your own crop always fills. The picture is cropped and then scaled with its own ratio, or placed between bars: it is never stretched. Frame rates are converted to the preset. Upscaling is limited by `max_upscale`, and the app warns when a format is larger than the footage supports.
- **Size of a format** is one of three things. `size` (`"WIDTHxHEIGHT"`, even numbers from 16 to 8192, such as `"1350x1080"`) is exact, sets the aspect too, and is not lowered by `max_upscale` (the render warns instead). `aspect` with `long_edge` as a number scales that aspect to the long side. `aspect` with `long_edge: "source"` takes the largest even size where no shown part is enlarged (at most 8192), so 4K clips give a 4K video. Its short side is also never longer than the short side of the smallest shown part, so a 4K clip shown whole between bars in 9:16 gives 2160x3840, filled, 1214x2160 (the crop of a 3840x2160 clip), and a 1440x1080 clip in 16:9 gives 1920x1080. If `size` is set, `aspect` and `long_edge` are ignored. `pmag sizes --json` shows the width, height, mode and enlargement of each format before rendering. Names and fingerprints of formats that use only `aspect` and a number stay as they were.
- **Crops** are static per clip in v1. Subject-following crops are a later feature.

### 8.9 Output presets

Built-ins in `pocketmagpie/presets.json`, which has the fields that are in use so far: `label`, `codec` and `thumbnail` come with the tasks that need them, and so do `landscape_4k_hevc10` and the second default format. To change some of them, put only those under `presets` in `~/.pocketmagpie/config.json`, or in `folder.json` for one folder.

```json
{
  "formats": {
    "landscape_4k":   { "label": "Landscape 4K",       "aspect": "16:9", "long_edge": 3840, "fps": 30, "codec": "h264", "bitrate_mbps": 45, "max_upscale": 1.5 },
    "landscape_4k_hevc10": { "label": "Landscape 4K HEVC 10-bit", "aspect": "16:9", "long_edge": 3840, "fps": 30, "codec": "hevc_main10", "bitrate_mbps": 40, "max_upscale": 1.0 },
    "landscape_1080": { "label": "Landscape 1080p",    "aspect": "16:9", "long_edge": 1920, "fps": 30, "codec": "h264", "bitrate_mbps": 16, "max_upscale": 1.5 },
    "reels_vertical": { "label": "Reels / TikTok",     "aspect": "9:16", "long_edge": 1920, "fps": 30, "codec": "h264", "bitrate_mbps": 16, "max_upscale": 1.5 },
    "feed_portrait":  { "label": "Instagram feed 4:5", "aspect": "4:5",  "long_edge": 1350, "fps": 30, "codec": "h264", "bitrate_mbps": 12, "max_upscale": 1.5 },
    "square":         { "label": "Square",             "aspect": "1:1",  "long_edge": 1080, "fps": 30, "codec": "h264", "bitrate_mbps": 10, "max_upscale": 1.5 }
  },
  "proxy": { "long_edge": 1280, "max_fps": 60, "bitrate_mbps": 6 },
  "draft": { "long_edge": 1280, "bitrate_mbps": 6 },
  "thumbnail": { "long_edge": 480 },
  "audio": { "codec": "aac", "bitrate_kbps": 256, "loudness_lufs": -14 },
  "defaults": { "formats": ["landscape_4k", "reels_vertical"], "fps": 30 }
}
```

A format of your own needs `fps`, `bitrate_mbps` and `max_upscale`, and either `size` or `aspect` with `long_edge`. For example, a letterboxed 9:16 format that is as large as the clips allow, and an exact one:

```
pmag set-folder presets.formats.tiktok_bars.aspect=9:16 presets.formats.tiktok_bars.long_edge=source presets.formats.tiktok_bars.mode=fit presets.formats.tiktok_bars.fps=30 presets.formats.tiktok_bars.bitrate_mbps=16 presets.formats.tiktok_bars.max_upscale=1.5
pmag set-folder presets.formats.wide_feed.size=1350x1080 presets.formats.wide_feed.fps=30 presets.formats.wide_feed.bitrate_mbps=12 presets.formats.wide_feed.max_upscale=1.5
```

Cuts are placed on frames of `defaults.fps`.

Bitrates are starting values; task 28 tunes them on the test set.

### 8.10 Captions from speech

`pmag captions [--language xx] [--dry-run] [--json]` listens to every clip of the current cut and prints what was said, with the time in the reel. It hears all clips, also one whose own sound is off (`sound` of the clip is `null`), because captions describe speech that was filmed; the edit decides what is heard. Everything runs on this Mac.

- **Transcriber.** `captions.Transcriber.transcribe(audio_source, start, end, language, scratch)` returns `Segment(start, end, text)` with times counted from `start`, the file's own time. A transcriber has a `name` and the `model` file it uses, and `check_ready()` is called once per run, before the first clip is heard. `scratch` is a work folder that the caller makes in `.pocketmagpie/cache/captions/` and removes afterwards, so no speech text is written to the system temp folder. `captions.TRANSCRIBERS` is the one place that names them, and settings choose one. The only one is `ffmpeg_whisper`: ffmpeg's `whisper` filter (ffmpeg 8 or later, built with whisper.cpp) with the model `ggml-large-v3-turbo-q5_0.bin`, run through `run_tool` like every other ffmpeg call. The filter writes one JSON object per line (`start` and `end` in whole milliseconds, `text`, `language`) to a file in `scratch`, which is read back. A line that is not valid JSON (the filter may not escape quotes in a text) is read with a looser pattern, and skipped if that fails too. If a clip has a sound track and no file was written, the command stops with a `Fix:` line instead of keeping an empty transcript. Clips without a sound track have no words. Texts that are one whole mark such as `[Music]` or `(music)` are dropped. The filter option names are in `FfmpegWhisper.filter`.
- **Settings** (`~/.pocketmagpie/config.json`): `whisper_model` (default `~/.pocketmagpie/models/whisper/ggml-large-v3-turbo-q5_0.bin`), `captions_language` (`auto`, or a code such as `en`; `--language` overrides it, and both are checked against one pattern, also in `--dry-run`), `captions_transcriber` (`ffmpeg_whisper`) and `captions_queue` (seconds of audio that the filter collects before it listens; left out, the filter's own default is used). `whisper_model` is resolved to a full path. Settings that are at their default are not written to `config.json`, so that an older build can still read the file.
- **Missing parts.** Without the filter or the model file, the command stops with a `Fix:` line: `brew install ffmpeg-full` or `just setup`, and where the model goes, or `pmag models fetch whisper`. `just doctor` lists a missing `whisper` filter as optional.
- **Cache.** Each clip is heard once, whole, and kept in `.pocketmagpie/cache/captions/<file id>-<transcriber and model path, hashed>-<language>.json`. A transcript is speech, so it stays in that folder and in the project's `captions.json`; both are in `.gitignore` (`.pocketmagpie/`) and nothing prints them except the command's own output.
- **Reel time.** A segment is cut to the part of the clip that the cut uses (`in` to `out`), then moved to where the clip starts in the reel, and divided by the clip's speed. The result is a list of `{start, end, text, clip}` in reel seconds, sorted by time, in `.pocketmagpie/project/captions.json` with a `timing` fingerprint of the clips, their times and speeds. The command reuses the file while the fingerprint, language, transcriber and full model path match, and makes it again when a clip is swapped, trimmed or changed in speed. Effects and sounds don't change it.
- **Not in this task.** Putting captions on the picture. Captions become text effects through `pmag build` once the text effect exists (task 86), and Claude can place them with it, reading the times from `pmag captions --json`.

**Not verified** (measure on a Mac with ffmpeg-full 9.1, then record the numbers here, and build nothing on them before):

- That the filter's times count from the start of the seeked part (`-ss` before `-i`), so that they need no offset. The tests use a canned output.
- Speed, memory and accuracy of the q5 model on the M-series Macs, and the command's time limit (now `60 s + 10 s` per second of clip, as for renders).
- Whether `-af whisper` on a file whose video starts late gives the same times as the cut uses (`video.start`).
- Whether `use_gpu` (the default is on) should be chosen, and whether a VAD model improves silence handling.
- The `queue` option: its unit (seconds assumed), its default, whether a longer queue gives better text, and whether it changes the times. The VAD options are not used.
- Whether the filter's JSON escapes quotes in a text, and whether it writes the destination file for a clip without speech (the command stops if the file is missing).

**Follow-up for the Mac.** `pmag models fetch whisper`: download the model once from a pinned URL, check a pinned sha256 (measured, then written here), and put it at the path above. Until then the model is put there by hand. Model weights are never committed (section 15).

---

## 9. Repository layout

```
pocketmagpie/
  README.md                   build brief (this file), for builder sessions
  LICENSE                     MIT (section 15)
  THIRD_PARTY_NOTICES.md      licences of vendored libraries (added with the first one)
  .gitignore                  footage, songs, LUTs, weights, state, local settings
  CLAUDE.md                   builder rules (section 13)
  pyproject.toml              package `pocketmagpie`; console scripts `pmag` and `pocketmagpie`
  pocketmagpie/               engine, CLI, server, presets.json, vibes.json
    toolkit.py                the registry that every kind of tool uses (section 3.12)
    effects/ transitions/ mattes/   one file per tool, and base.py for the kind (section 3.12)
    layers/                   shared drawn graphics, such as text
  app/                        UI (index.html, app.js, style.css, vendored libs)
  scripts/fetch_luts.py       downloads DJI conversion LUTs into ~/.pocketmagpie/luts/ (never committed)
  luts/looks/                 creative looks made for this project only (MIT)
  tests/
    synthetic/                generated clips and a song (committed; used in CI)
    contracts/                the rules every tool of a kind keeps, run for each tool
  .claude/settings.json       keeps the editor's CLAUDE.md out of builder sessions
  .claude/skills/pmag-task/   development loop (section 12)
  editor/                     editor kit source; installed to ~/.pocketmagpie/editor/ by `pmag chat`
    CLAUDE.md
    .claude/settings.json
    .claude/skills/           pmag-driver, study-clips, pitch, build-edit, grade, judge-draft, fix-comments,
                              taste (a blank template; your filled-in copy stays in ~/.pocketmagpie/editor/)
    examples/
```

---

## 10. Day-to-day use

**A new reel:** run `pmag chat` and give the brief, for example: "Make something calm from the beach clips, about 20 seconds, vertical, to the song in Music." Claude studies the clips and pitches a few ideas. Look at them in the app, talk them over in the chat, and choose. Claude builds a draft.

**Changes:** watch the draft in the app, comment where something is off, then say "fix my comments". Export when you like it.

**A new idea:** if the tools can't do it yet, talk it over with Claude. It writes down what the tool must do, a builder session adds it, and you go on with the reel.

---

## 11. Risks and open questions

| Item | Impact | Plan |
| --- | --- | --- |
| Slow-mo encoding on the 4P unknown | Wrong speeds, duplicated frames | Task 4 checks on real clips before scan and speed rules are written |
| Proxy and original timing differ (start time, variable frame rate) | Cuts land on the wrong frames | Time model and per-camera frame-match test (section 8.3) |
| Wrong colour conversion (profile mis-set, HDR not tone-mapped) | Flat or blown-out finals with no error | Declared per-camera profiles, metadata, warning on mismatch; reference chain verified in task 5 |
| Downbeats wrong for some songs | Cuts on the wrong beat of the bar | beat_this by default; manual downbeat offset |
| Window scoring picks dull moments | Weaker automatic cuts | Stars, exclude and swap; tune weights per vibe |
| Claude's ideas look alike | Same-looking reels | Pitches that must differ; your choice; the taste skill |
| Stills miss fast action, shake and camera movement | Wrong shots chosen | Closer stills of the shots it may use; measurements; your comments |
| Studying a large folder costs too much | Costly sessions | Small model first; notes kept; measured with task 44 |
| Text looks different in drafts and finals | Surprises after export | The same code for both; a test |
| A LUT is used on the wrong kind of footage | Wrong colours with no error | Each LUT says what it expects |
| Plain footage | Even a good edit looks plain | Claude says so in its pitch |
| UI and Claude change the project at once | Conflicts | Short locks; revisions with undo |
| Editor session goes beyond its role | Unwanted renders or file access | Engine-side actor checks and approvals; session runs outside the repo and footage folder |
| Token overhead higher than expected | Costly sessions | Measure with task 44; composite commands; small kit |
| External drive unplugged | Folder not found | Clear message; setting kept; paths relinked on rescan |
| Music rights | Muted posts | Use the platform's sound for public reels |

---

## 12. Development workflow (how Claude builds PocketMagpie)

One loop per Linear issue. The steps are in `.claude/skills/pmag-task/SKILL.md`.

`/ship` can do the last steps instead, but only when a person types it: Claude can't start it. It needs the GitHub CLI 2.63 or later, signed in. It opens the PR, reviews it and watches it, and never merges it.

**Tests**

- **Synthetic fixtures (committed, run everywhere):** small ffmpeg test patterns in `tests/synthetic/`, remade by `make.sh` there: landscape with known motion, portrait HLG with a rotation, an odd shape, 120 fps, variable frame rate and a non-zero start time, and a generated song with 4 beats a bar.
- **Real test set (outside git, run locally):** 9 vertical iPhone 17 Pro Max HDR clips and the song from one H.264 video, in `test_videos/`. **Missing:** any DJI Pocket 4P or GO Ultra clip (D-Log, D-Log 2, normal colour, slow-mo, tele) and songs with hand-marked downbeats. What depends on them stays unverified.
- **Schemas** for every state, settings and revision file. State writes are atomic.
- **Step status:** for each step, changing each of its inputs makes it `stale` with the right reason, and failing a dependency makes later steps `blocked`. `status` always names a valid `next` command.
- **State machines:** table-driven tests for approvals, render jobs and revision head, covering every allowed move and the forbidden ones.
- **Originals:** after the full suite, every original's hash and modified time are unchanged.
- **Project:**
  - every file of the folder is a candidate, whatever its time;
  - a file moved in Finder is relinked on rescan;
  - a folder from before is carried over from its newest outing, and the older ones are left untouched.
- **Timing:** proxy frame at *t* matches the original at *t*, per camera (section 8.3).
- **Song:** beats and downbeats match the hand marks within a tolerance set in task 11. Audio extracted from a video matches its audio track, and the video is unchanged.
- **Assembler:**
  - deterministic for the same inputs;
  - respects hero, must-include, exclude and pinning;
  - every cut on the output frame nearest its beat.
- **Revisions:** each edit command, undo, redo, and pinned clips surviving re-assemble.
- **Speed:** requests slower than output fps ÷ source fps are refused.
- **Colour:** finals are tagged BT.709. A D-Log fixture's converted mid-grey lands within a tolerance. An HDR fixture is tone-mapped.
- **Render:** ffprobe checks per format (duration, size, frame rate, codec, tags, audio loudness).
- **Actor rules:** with `PMAG_ACTOR=claude`, final render, clean and approve are refused without approval.
- **Clean:** cannot delete outside `.pocketmagpie/{proxies,cache,renders}`.
- **CLI:** every command's `--json` output validates and stays under its size limit.
- **Server:** byte-range responses, and Host or Origin checks rejecting foreign requests.
- **UI:** a Playwright flow in Chrome, run locally on the Mac (choose folder, see pitches, play a draft, comment, export).

**CI:** GitHub Actions on Linux runs the pure-logic tests and the synthetic fixtures with ffmpeg. Tests that need macOS (VideoToolbox, Apple Vision, the Mac GPU), the real test set and the full Playwright flow are marked `mac` and run locally before shipping. A short Playwright test of the app also runs in CI. The editor token measurement is a manual script, never in CI.

---

## 13. Root CLAUDE.md (builder sessions)

The builder rules are in `CLAUDE.md`.

Creative defaults (pacing by song energy, open on a strong wide, end on a hero shot) live in `editor/.claude/skills/taste/` and in `vibes.json`, not in builder files.

---

## 14. Task tracking (Linear)

[Linear](https://linear.app/xfated/project/pocket-magpie-bd8ae4357a2f) project **Pocket Magpie** (private workspace). Milestones: M0, M1, Track A, Track UI, Track B, MVP, After MVP, Later. Labels: `engine`, `ui`, `cli`, `driver`, `colour`, `docs`, `research`. Estimates in points (1 ≈ an hour, optimistic; expect slippage on tasks of 3 or more).

### MVP — Claude directs (now)

**The goal:** from your own clips and a song, you choose between pitches, comment on a draft, get it fixed, grade it, and export one video that you'd be happy to post. The quality to aim for is a simple, careful edit: still shots, cuts on the beat, good type and good colour.

| # | Task | Label | Done when |
| --- | --- | --- | --- |
| 55 | Update the README and builder rules | docs | They describe this direction |
| 56 | Choose how text is drawn | research | The same title, with two fonts, timed words, blur and a curved word, is made with libass and with Chrome; looks, speed and limits are in section 3.10 |
| 57 | Frame sheets for any clip or part | engine | Claude can see any moment with its time; no file holds a location |
| 58 | Clip notes | driver | Each clip is described once, and again only if it changes |
| 59 | Build an exact edit | engine | A list of shots becomes a revision, with cuts in times or beats on the right frame; undo works |
| 60 | Effects as building blocks | engine | A new effect is one function; `pmag effects` lists it; drafts and finals match |
| 61 | Text effect | engine | Everything in section 3.10 is a setting, with no fixed styles |
| 62 | Pitches | engine | Several can be kept, compared and chosen; a pitch marks what can't be made yet |
| 63 | Pitches screen | ui | Pitches show with real stills, and update while you talk |
| 64 | Comments | ui | A comment made in the app is read by Claude, fixed and marked as done |
| 65 | Tool requests | cli | Claude records a missing tool, and a builder session can read the list |
| 66 | Your own LUTs | colour | A look and a conversion LUT can be added, checked and used at a strength; a broken file is refused |
| 67 | Colour grading | colour | Every control of section 8.7 works for the reel and for one clip; before and after stills; drafts and finals match |
| 68 | Trial with the owner | research | The owner goes from brief to export on real clips; what went wrong is listed |

Also in the MVP: 24 (colour v2), 33 (play the draft, without the editing screens under it), 38 to 45 (changed to fit the sections above) and the security reviews.

**Order.** 55. Then 24, 56, 57 and 59 side by side. 60, then 61, 66 and 67. 58, 62 and 64 after 57 and 59, with 33 and 63. Then 39 to 45, 38, the security reviews and 68.

### After MVP (one tool at a time)

The aim is elaborate edits: motion graphics, many transitions, masks and overlays. You and Claude choose the next tool together, from the ideas that needed one.

| # | Task |
| --- | --- |
| 74 | The tool factory: kinds, one file per tool, contract tests (section 3.12) |
| 75 | Keys: settings that move (section 3.13) |
| 69 | Transitions, mattes and stills of a draft (section 3.14) |
| 70 | Sound effects, and sound from clips |
| 71 | Captions from speech, made on this Mac |
| 72 | Overlays and masks, with text behind people |
| 73 | Motion graphics |

**Order.** 74 first, alone. Then 75, and 69 after it. Task 61 goes on as it is and moves into `effects/` when 74 lands; its keyed numbers come after 75 and the open items of section 1.3. Once 74 is in, every transition and matte of section 3.14 is its own issue and can be built at the same time as the others.

Also after the MVP: 27 (clean-up) and 28 (timings).

### M0 — Setup and verify (prove the footage facts)

| # | Task | Label | Est. |
| --- | --- | --- | --- |
| 1 | Install Homebrew, ffmpeg-full, exiftool, uv, Python, Claude Code; check minimum versions | docs | 1 |
| 2 | Public repo and layout; LICENSE, THIRD_PARTY_NOTICES, `.gitignore`, pre-commit check (section 15); builder CLAUDE.md and skills; `editor/` skeleton. Verify how Claude Code loads CLAUDE.md, skills and settings in `~/.pocketmagpie/editor/`, the exact permission-rule syntax, and `/ship` requirements; update section 4.4 and 12 | docs | 2 |
| 3 | Test set: synthetic fixtures and the local iPhone clips (section 12) | research | 1 |
| 4 | Footage facts on the test set: slow-mo encoding, start times and variable frame rate per camera, colour metadata for each DJI profile, iPhone HDR format; record in sections 8.3, 8.4, 8.7 | research | 2 |
| 5 | Reference ffmpeg commands: proxy, 10-bit LUT conversion, HDR tone-map, look strength blend, final H.264 and HEVC 10-bit with BT.709 tags; verify on the test set; write into section 8.7 | colour | 2 |
| 6 | DJI conversion LUTs (source and licence) and 2 creative looks | colour | 1 |

### M1 — One reel end to end (CLI only)

| # | Task | Label | Est. |
| --- | --- | --- | --- |
| 7 | Folder state: config, active folder, `.pocketmagpie/` layout, schemas, atomic writes; step stamps and computed status (section 3.9); `status` with `next` | engine | 3 |
| 8 | Scan: file ids, metadata, timing facts, clip short ids, exact duplicates, slow-mo flag | engine | 2 |
| 9 | One folder is one project (replaced the outings that grouped files by time gap); relink moved files | engine | 2 |
| 10 | Proxies: constant frame rate, capped fps, zero start, converted if log or HDR; frame-match test per camera | engine | 3 |
| 11 | Song, from an audio file or a video's audio track: beat_this beats and downbeats, energy bands per bar, waveform, downbeat offset | engine | 2 |
| 12 | Take analysis: sliding-window scores on proxies, candidate shots | engine | 3 |
| 13 | Simple assembler: fill the beat grid by energy band, greedy, deterministic, frame-snapped cuts | engine | 3 |
| 14 | Render: one look, centre crop, draft and one final format; per-clip segments and join; BT.709 tags; loudness | engine | 3 |
| 15 | Contact sheet (top shots, draft) | engine | 1 |
| 16 | `make-reel` function; end-to-end run on the test set; originals-unchanged test | research | 1 |

### Track A — Engine and CLI

| # | Task | Label | Est. |
| --- | --- | --- | --- |
| 17 | CLI conventions: `--json` size caps, `--dry-run`, exit codes, activity log with actor, locks; `why` command | cli | 3 |
| 18 | Actor checks; approval and render-job state machines with transition-table tests (`PMAG_ACTOR`, `approvals.jsonl`, `jobs.jsonl`, `approve`) | cli | 3 |
| 19 | Settings and vibe presets; `set`; settings snapshot per revision | engine | 2 |
| 20 | Revisions: edit commands, head, undo and redo, pin and unpin, alternatives and `pick` | engine | 3 |
| 21 | Assembler v2: variety, heroes, must-include and exclude, improvement pass, alternatives, reasons, weights per vibe | engine | 3 |
| 22 | Speed and slow-mo rules (slowest allowed speed) | engine | 1 |
| 23 | Subject boxes with Apple Vision; static crop per clip per format around the subject | engine | 3 |
| 24 | Colour v2: per-camera profiles UI, metadata, mismatch warning, automatic exposure and white-balance matching | colour | 3 |
| 25 | Render v2: all presets, HEVC 10-bit, upscale warnings, render cache | engine | 2 |
| 26 | Near-duplicate linking (4P original and Mimo copy); duplicates ignored only | engine | 1 |
| 27 | `clean` limited to `.pocketmagpie/` caches; storage summary | engine | 1 |
| 28 | Timings and bitrate tuning on the test set; set performance targets | research | 1 |

### Track UI — App screens

| # | Task | Label | Est. |
| --- | --- | --- | --- |
| 29 | Server: Starlette and uvicorn, byte ranges, `127.0.0.1`, Host and Origin checks, native folder dialog | ui | 2 |
| 30 | Home, Activity, job progress, pending approvals | ui | 2 |
| 31 | Outings screen (removed: one folder is one project) | ui | 2 |
| 32 | Project screen: shot grid, stars, hide, settings, vibe, formats, Assemble, alternatives | ui | 4 |
| 33 | Review v1: re-render and play the draft; timeline, waveform, beats, energy bands | ui | 3 |
| 34 | Review: reorder, trim, swap, speed, pin as edit commands; undo and redo | ui | 3 |
| 35 | Review: format switcher with crop overrides | ui | 2 |
| 36 | Exports screen; Render final with confirmation | ui | 1 |
| 37 | Folder details screen and settings forms | ui | 3 |
| 38 | Playwright flow (local, macOS): choose folder, see pitches, play a draft, comment, export | ui | 2 |

### Track B — Claude driver

| # | Task | Label | Est. |
| --- | --- | --- | --- |
| 39 | Editor kit: CLAUDE.md, settings.json, `pmag-driver` skill; `pmag chat` installs the kit to `~/.pocketmagpie/editor/` and starts the session | driver | 2 |
| 40 | `pmag docs --for-editor` (generated command reference) and drift tests | driver | 2 |
| 41 | Editor skills: study-clips, pitch, build-edit, grade, judge-draft, fix-comments, taste; worked examples | driver | 3 |
| 42 | `review-pack`: a draft as frame sheets with its shots, text and beats, so judging it is one turn | driver | 1 |
| 43 | Comments become valid edits only | driver | 2 |
| 44 | Token measurement script (`claude -p --output-format json` on a fixed brief, and on studying a folder); set budgets | driver | 1 |
| 45 | Concurrency test: comments and other changes in the app while an editor session edits | driver | 1 |

### Later

Also here, with a start on their branches: 25 (render v2), 32 (Project screen), 34 (editing by hand) and 35 (formats and crops in Review). 26 (near-duplicates) waits for DJI footage.

| # | Task | Label | Est. |
| --- | --- | --- | --- |
| 46 | Claude jobs from UI buttons (`claude -p` in the kit folder): label clips, pick heroes, apply notes | driver | 3 |
| 47 | Gapless two-player preview in Review | ui | 3 |
| 49 | Subject-following (animated) crops | engine | 2 |
| 50 | Folder watcher for new files | engine | 1 |
| 51 | Export timeline (OpenTimelineIO) | engine | 2 |
| 52 | Speed ramps | engine | 3 |
| 53 | Dock or menu bar launcher | ui | 1 |
| 54 | Revisit OpenCut once its headless or MCP version ships | research | 1 |

Each row becomes a parent issue in Linear, named after its task number and linked to the matching README section. Its sub-issues each hold one independent, verifiable change. The **Later** tasks are out of scope for the first build.

---

## 15. Public repo, licence and naming

The repo is public on GitHub under the MIT licence.

**Name.** PocketMagpie: a magpie collects the shiny moments from long takes. When the name was chosen (December 2026), no PyPI package or GitHub repository used it, and a web search found no app by that name. Apps called just "Magpie" exist (for example a photo-and-notes app), but in different categories.

- The project is independent. The README states this near the top: "Not affiliated with or endorsed by DJI." DJI, Osmo and Pocket product names appear only to describe compatible footage.
- No DJI logos, product images or brand assets anywhere in the repo or UI.

**Licence.** `LICENSE` holds the standard MIT text with "Copyright (c) 2026 Kai Yang Tay".

- **Dependencies** are installed by the user, not bundled. `DEPENDENCIES.md` lists their licences. FFmpeg is run as a separate program, so its GPL parts don't affect this repo's licence.
- **madmom** is not used: its model files are non-commercial (CC BY-NC-SA).
- **Vendored UI libraries** (such as wavesurfer.js): their licence texts go in `THIRD_PARTY_NOTICES.md`, added with the first one. Confirm each licence before vendoring.
- **Model weights** are downloaded by `pmag models fetch`, never committed. Their licence is in `DEPENDENCIES.md`, and their source and fingerprint in `pocketmagpie/models.py`.

**Never committed** (enforced by `.gitignore`, plus a pre-commit check that rejects ignored files even after `git add -f`, and anything over 5 MB):

- Real footage, photos and songs. Songs are the main copyright risk; tests use generated click tracks.
- DJI's conversion LUTs. `scripts/fetch_luts.py` fetches them from DJI's site into `~/.pocketmagpie/luts/`.
- `.pocketmagpie/` state folders, `Exports/`, model weights, `.venv/`.
- Personal details: real folder paths, your filled-in taste notes, `~/.pocketmagpie/config.json`. Examples use made-up paths like `~/Movies/Trip-2027`.
- Secrets: none are needed. The app has no accounts or keys, and Claude Code uses your own login.

**Contributions.** Not needed now. If others contribute later, add a short `CONTRIBUTING.md`; inbound contributions are under MIT by default.
