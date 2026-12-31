# Dependencies

Everything we chose to install, last reviewed on 2026-12-15. Packages that these bring in
are covered by the automatic checks below.

| What | Used for | Maintainer | Licence | Why we don't write it ourselves |
| --- | --- | --- | --- | --- |
| **App** | | | | |
| beat-this | Beats and downbeats | CPJKU, a university research group | MIT, code and weights | Machine learning |
| torch, torchaudio | Running beat_this | PyTorch (torchaudio is only maintained, not developed) | BSD and other permissive licences | Machine learning |
| numpy | Maths on frames and sound | NumPy | BSD and other permissive licences | Large and widely tested |
| opencv-python-headless | Reading and comparing frames | OpenCV | Apache 2.0; includes FFmpeg (LGPL) | Media formats |
| pydantic | Checking saved state | Pydantic | MIT | Many edge cases |
| regex | Counting letters the way the browser does | Matthew Barnett | Apache 2.0 | Unicode rules for what counts as one character |
| typer, rich | Commands and progress bars | FastAPI, Textualize | MIT | Many edge cases |
| Textual | The pmag shell: a live status view in the terminal | Textualize | MIT | Many edge cases (terminal input, drawing) |
| starlette, uvicorn | Local web server | Kludex | BSD | Security |
| pyobjc (Vision, Quartz, AppKit, SoundAnalysis, CoreMedia) | Apple's face, person and sound detection, and the installed fonts | Ronald Oussoren | MIT | System interface |
| HyperFrames 0.10.46 | Draws text as a transparent layer, behind `pmag`; run as a separate program with Node 22.19 or newer and its usage reports off. Installed by `pmag models fetch text`, without running any package's own code, with the Chrome headless shell that it downloads. Not installed by `uv` | HeyGen | Apache 2.0 | Drawing text in a browser engine |
| mlx-vlm 0.8.4 | Runs the local video model that watches clips, in `pocketmagpie/engines/watch_mlx.py`. A separate program with its own lock file, installed by `pmag models fetch watch`, not by the project's `uv sync`; it runs only on a Mac with Apple silicon, and with no network | Prince Canuma | MIT | Machine learning |
| SAM 2.1 (Hiera small weights, and base-plus if chosen), torch 2.15.0, torchvision 0.29.2, transformers 5.27.1 | Cut out and follow things such as trees and cars with `pmag cutouts --at`, in `pocketmagpie/engines/sam_torch.py`. A separate program with its own lock file, installed by `pmag models fetch cutouts`, not by the project's `uv sync`; it runs with no network, on the graphics chip of a Mac with Apple silicon or on the processor elsewhere. The weights are `.safetensors` files, never the repo's pickled `.pt` files | Meta (SAM 2.1), PyTorch Foundation (torch, torchvision), Hugging Face (transformers) | Apache 2.0 (SAM 2.1, transformers), BSD 3-Clause (torch, torchvision) | Machine learning |
| Kokoro-82M (ONNX weights and seven voices), kokoro-onnx 0.6.1, onnxruntime, phonemizer, espeak-ng (in espeakng-loader) | Speech from text with `pmag sounds say`, in `pocketmagpie/engines/say_onnx.py`. A separate program with its own lock file, installed only by `pmag models fetch voice`, not by the project's `uv sync`; it runs with no network. phonemizer and espeak-ng are GPL: only that program loads them, and `pmag` never does | hexgrad (Kokoro), onnx-community (ONNX weights), thewh1teagle (kokoro-onnx, espeakng-loader), Microsoft (onnxruntime), bootphon (phonemizer), espeak-ng | Apache 2.0 (Kokoro), MIT (kokoro-onnx, onnxruntime, espeakng-loader), GPL 3.0 (phonemizer, espeak-ng) | Machine learning |
| RapidOCR 3.10.1, with the PP-OCR models inside its package | Reads text on screen where there is no Apple Vision. Not installed on a Mac | RapidAI; models by PaddlePaddle | Apache 2.0 | Machine learning |
| onnxruntime (in the app) | Runs the RapidOCR models, BiRefNet and Silero VAD. Not installed on a Mac | Microsoft | MIT | Machine learning |
| ai-edge-litert 2.4.1 and YAMNet (`yamnet.tflite`) | Names sounds where there is no Apple Sound Analysis. The model is Google's own file, downloaded only by `pmag models fetch` from `storage.googleapis.com` and checked against a pinned SHA-256. Not on a Mac | Google | Apache 2.0 | Machine learning |
| Silero VAD 5 (ONNX weights, `onnx-community/silero-vad`) | Tells whether a clip has a voice, together with YAMNet, so that `pmag captions` skips the clips without one. Runs in the app with its onnxruntime, with no new package. Downloaded only by `pmag models fetch` and checked against a pinned SHA-256. Not on a Mac | Silero team (model), onnx-community (ONNX weights) | MIT | Machine learning |
| D-FINE small (COCO weights, `ustc-community/dfine-small-coco`) | Finds people and things where there is no Apple Vision; SAM 2.1 cuts them out. It runs in the SAM 2.1 program, with no new package. Not fetched on a Mac | D-FINE's authors at USTC | Apache 2.0 | Machine learning |
| BiRefNet (ONNX weights, `onnx-community/BiRefNet-ONNX`) | Finds what stands out where there is no Apple Vision, on a computer with the memory for it (about 8 GB at its peak); SAM 2.1 follows it. Runs in `pocketmagpie/engines/standout_onnx.py`, a separate program in the app's own environment, with the app's onnxruntime, numpy and OpenCV and no new package, and with no network. Not fetched on a Mac | Peng Zheng and co-authors (BiRefNet), onnx-community (ONNX weights) | MIT | Machine learning |
| Mel-Band RoFormer "Kim" (weights) | Splits the voice off a song, and off a clip's own sound, in `pocketmagpie/engines/stems_torch.py`, a separate program in the app's own environment, with the app's torch and numpy and no new package, and with no network. Fetched only by `pmag models fetch stems` | Kimberley Jensen; the network was written after `melband-roformer-infer` (OpenMIRLab, MIT) | MIT | Machine learning |
| DeepFilterNet3 (weights) | Keeps only a close voice in a clip's own sound, and takes away hiss, hum and wind, in the same program. Fetched by `pmag models fetch` or `pmag models fetch sounds` | Hendrik Schröter (DeepFilterNet); the safetensors copy is by fal | Apache 2.0 | Machine learning |
| Spleeter 4 stems (weights) | Splits the drums and bass off a song, in the same program. Fetched only by `pmag models fetch stems` | Deezer | MIT | Machine learning |
| Qwen3-VL-4B-Instruct (GGUF weights) | Watches clips on Linux, run by llama.cpp | Qwen (Alibaba) | Apache 2.0 | Machine learning |
| Natural Earth v5.1.2 (countries, states and provinces, towns, lakes) | The data of the maps. Downloaded only by `pmag maps fetch` and checked against pinned SHA-256 hashes; never in the repo | Natural Earth | Public domain: no permission or credit is needed | Survey data |
| Google Fonts set (the files listed in `pocketmagpie/fonts.json`) | Fonts for text. Downloaded only by `pmag fetch-fonts` from `fonts.gstatic.com` and checked against pinned sizes and SHA-256 hashes; never in the repo, never installed on the Mac | Google Fonts and each font's designers | SIL OFL 1.1 or Apache 2.0: free in posted videos, no credit | Type design |
| PocketMagpie's effect examples (the files listed in `pocketmagpie/effect_examples.json`) | The short videos and stills of the Effects page. Fetched from `https://pocketmagpie.com/effects/`, each the first time it is needed or with `pmag effect-examples fetch`, and checked against pinned sizes and SHA-256 hashes; never in the repo. After one is added or redrawn, run `scripts/pin_effect_examples.py`; a new effect or way goes into the JSON first | PocketMagpie's owner | His own footage, not under this repo's MIT licence | It is footage of real places |
| **Website** | | | | |
| three.js 0.170.0 (`build/three.module.min.js` from npm, unmodified, served from `docs/`) | 3D drawing | mrdoob and contributors | MIT | 3D graphics |
| Caprasimo and Figtree (from Fontsource 5.3.1, served from `docs/` and `app/`) | The fonts of the website and the app | Google Fonts and each font's designers | SIL OFL 1.1 | Type design |
| **Development** | | | | |
| pytest, pytest-timeout, pytest-xdist | Tests, on every core | pytest-dev | MIT | Standard tool |
| mutmut | Finding rules that no test protects | Anders Hovmöller | BSD | Large |
| playwright | Testing the UI in the installed Chrome | Microsoft | Apache 2.0; includes Node.js | Browser control |
| mypy, ruff | Type checks, lint and format | Python, Astral | MIT | Standard tools |
| pre-commit | Checks before each commit | pre-commit | MIT | Standard tool |
| actions/checkout, actions/cache, actions/upload-artifact, actions/download-artifact, astral-sh/setup-uv | CI setup | GitHub, Astral | MIT | Standard tools |
| **Homebrew** | | | | |
| ffmpeg-full | Reading and writing video | FFmpeg | GPL; run as a separate program | Media formats |
| node@24 | Runs the program that draws text, and npm installs it. Keg-only, so it never replaces a Node you have | OpenJS Foundation | MIT; run as a separate program | JavaScript runtime |
| whisper.cpp | Speech to text with the time of each word. `pmag models fetch whisper` gets two of its models, large-v3-turbo for the words and base for finding the language, each checked against a pinned SHA-256 | ggml-org (github.com/ggml-org/whisper.cpp) | MIT; run as a separate program | Captions and lyrics |
| llama.cpp (Linux only) | Runs the video model that watches clips, with no network | ggml-org (github.com/ggml-org/llama.cpp) | MIT; run as a separate program | Machine learning |
| exiftool | Camera details | Phil Harvey | Artistic or GPL; run as a separate program | Media formats |
| lsof | Sees whether a program `pmag` started connects to the internet. A Mac has it; installed only on Linux, when missing | Victor Abell and the lsof-org maintainers | The lsof licence, permissive | Operating system interface |
| tmux | Splits the terminal for the shell's AI mode | Nicholas Marriott and contributors | ISC; run as a separate program | Terminal handling |
| Google Chrome | Shows the app | Google | Proprietary; installed only if missing | Browser |
| uv, just | Python packages, project commands | Astral, Casey Rodarmor | Apache 2.0 or MIT, CC0 | Standard tools |
| gh (optional) | Posts a tool request as a GitHub issue with `pmag send-request`, with its usage reports off. Not installed by `just setup`; without it the browser is used | GitHub | MIT; run as a separate program | Signing in to GitHub without pmag holding a token |

The letters of the "made with PocketMagpie" end card in `pocketmagpie/signoff.json` are drawn
from the Figtree font (SIL Open Font License 1.1) and saved as outlines, so no font file is
in the repo or needed.

beat-this downloads its model by itself and loads it unsafely, so always use `beat_model()`
in `pocketmagpie/models.py`.

mlx-vlm and what it brings in are locked in `pocketmagpie/engines/watch_mlx.py.lock`.
`pmag models fetch watch` installs them with `uv sync --script --locked` into
`~/.pocketmagpie/engines/watch_mlx`, on Python 3.12, and `pmag` runs that
folder's Python without uv. So emptying uv's cache doesn't break the model. When the lock
file changes or the folder's Python is gone, `pmag` rebuilds it from uv's cache with
`--offline`.
The model weights are downloaded only by `pmag models fetch watch`, at the revision and file
hashes in `watch_models.json`.

The SAM 2.1 program is the same: its packages are locked in
`pocketmagpie/engines/sam_torch.py.lock` and installed into
`~/.pocketmagpie/engines/sam_torch`, and its weights are downloaded only by
`pmag models fetch cutouts` and `pmag models fetch cutouts-large`, at the revision and file hashes in
`sam_models.json` and `sam_large_models.json`. On Linux
its torch and torchvision come from PyTorch's CPU index, as the project's torch does, because
PyPI's bring several GB of CUDA libraries.

On Linux the detector's weights are downloaded only by `pmag models fetch subjects`, at the
revision and file hashes in `find_models.json`, and the video model's only by
`pmag models fetch watch`, at those in `watch_gguf_models.json`. Both lists are in
`pocketmagpie/engines/`. BiRefNet's weights are downloaded only by
`pmag models fetch subjects`, at the revision and file hash in `standout_models.json`.

The voice program is the same: its packages are locked in
`pocketmagpie/engines/say_onnx.py.lock` and installed into
`~/.pocketmagpie/engines/say_onnx`, and its weights are downloaded only by
`pmag models fetch voice`, at the revision and file hashes in `say_models.json`.

DeepFilterNet3's weights are downloaded only by `pmag models fetch`, which `just setup` runs,
or `pmag models fetch sounds`, into `~/.pocketmagpie/models/sounds/deepfilternet3`. They come from `fal/DeepFilterNet3`
on Hugging Face, at the revision and file hash in `deepfilter_models.json`, and are read as
plain numbers, so loading them runs no code.

The weights that split songs are downloaded only by `pmag models fetch stems`, into
`~/.pocketmagpie/models/stems`. Kim's come from `KimberleyJSN/melbandroformer` on Hugging
Face, at the revision and file hash in `stems_models.json`, and are loaded as weights only.
Spleeter's come from Deezer's release `v1.4.0` on GitHub: the archive and the one file kept
from it are each checked against a SHA-256 pinned in `pocketmagpie/song_stems.py`.

HyperFrames and what it brings in are locked in `pocketmagpie/engines/text/package-lock.json`,
with a hash for each package. To update it: change the version in `package.json` there and
`VERSION` in `pocketmagpie/text_engine.py`, then in that folder run
`npm install --package-lock-only --ignore-scripts --before=DATE`, with a date at least 7 days
ago, and commit both files. Dependabot doesn't update it. A headless shell already there
is kept, so when the new version pins another build, delete `~/.cache/hyperframes/chrome` and
run `pmag models fetch text`.

To change a pinned font in `pocketmagpie/fonts.json`, also raise the version of the `text`
effect and the `text` matte, so that finished videos are drawn again.

## Automatic checks

- `uv.lock` and the text engine's `package-lock.json` fix every version and file hash. Actions
  are fixed to a commit.
- When uv updates the lock file, it ignores releases less than 7 days old. It never runs a package's own build code.
- CI uses a fixed version of uv. Homebrew has no waiting period, so read what an upgrade
  changes before accepting it.
- CI fails on a package with a known vulnerability. It also runs daily.
- Tests fail on any deprecation warning.

To update the packages of the video, cut-out or voice model: set `exclude-newer` in the script's header to a date at least 7 days ago, run
`uv lock --script pocketmagpie/engines/watch_mlx.py` (or `sam_torch.py` or `say_onnx.py`), and commit the lock file. A security
fix less than 7 days old follows step 3 below, with `exclude-newer-package` in the same
header.

## Adding or updating

1. **Adding:** first ask whether we need it, or whether a few lines of our own would do.
   Check who maintains it, its licence, and what it downloads or runs. Use nothing
   deprecated or abandoned. Then add it to the table.
2. **Updating:** Dependabot opens PRs once a month. Read the release notes. Review a major
   version like a new package. It doesn't update uv in CI: pick a version at least 7 days
   old, and in every job of `ci.yml` that sets it up, put the version and the checksum for
   `uv-x86_64-unknown-linux-gnu.tar.gz` from its release.
3. **Security fix less than 7 days old:** CI fails and names the package. Add `exclude-newer-package = { NAME = false }`
   under `[tool.uv]`, then run `uv lock --upgrade-package NAME`. Remove the line
   and run `uv lock` again when the release is a week old.
