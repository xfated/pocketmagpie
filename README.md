# PocketMagpie — shoot, let Claude direct the edit

A personal Mac app that turns a folder of clips and a song into one finished video that looks like a high-effort edit. Claude is the creative director and editor: it studies the footage, pitches ideas, and builds the one you choose. PocketMagpie does all the video work, through small tools that Claude combines. You watch drafts in the app, leave comments and export.

Status: in development. Owner: Kai Yang Tay. Licence: MIT. Not affiliated with or endorsed by DJI. Spec and tracking: [Linear](https://linear.app/xfated/project/pocket-magpie-bd8ae4357a2f), in the [PocketMagpie spec](https://linear.app/xfated/document/pocketmagpie-spec-4eeb8aaa265c). This repo holds the code.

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
| Speech model (optional) | Turns speech into captions. ffmpeg-full already has the `whisper` filter; `just doctor` says if it is missing. The model file goes in `~/.pocketmagpie/models/whisper/`. `pmag models fetch whisper` is a follow-up and does not exist yet |

[Claude Code](https://claude.com/claude-code) directs the edit. Without it, you can still make a rough cut and edit it with commands.

Run `just doctor` to check this Mac and its tools. It prints a fix for each problem. Start the app's commands with `uv run`, for example `uv run pmag --help`.

## Edit with Claude

Run `uv run pmag chat` in the repo. It installs the editor kit in `~/.pocketmagpie/editor/` and starts Claude Code there. Claude Code asks once whether to trust that folder, and every `pmag` command is refused until you say yes.
