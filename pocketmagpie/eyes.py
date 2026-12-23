import json
import sys
import tempfile
from collections.abc import Callable
from http.client import HTTPException
from pathlib import Path
from typing import Any, NamedTuple, Protocol

import cv2
import numpy as np

from pocketmagpie import localmodel
from pocketmagpie.download import download
from pocketmagpie.localmodel import ModelList
from pocketmagpie.scan import read_video
from pocketmagpie.state import (
    DEFAULT_WATCHER,
    Config,
    HealthSettings,
    UserError,
    config,
    file_sha256,
    fingerprint,
    refuse_own_link,
    tilde,
)
from pocketmagpie.tools import find_tool, run_program, run_tool

DEFAULT_MODEL = Path("~/.pocketmagpie/models/watch/qwen3-vl-4b-instruct-4bit")
FETCH_COMMAND = "pmag models fetch watch"
ENGINE = Path(__file__).parent / "engines/watch_mlx.py"
MODEL_LIST = Path(__file__).parent / "engines/watch_models.json"
ENGINE_VERSION = "3"
LOAD_SECONDS = 300
SECONDS_PER_JOB = 180
MODEL_NAME = "video model"
LLAMA_NAME = "llama"
LLAMA_PROGRAM = "llama-mtmd-cli"
LLAMA_DEFAULT_MODEL = Path("~/.pocketmagpie/models/watch/qwen3-vl-4b-instruct-gguf")
LLAMA_MODEL_LIST = Path(__file__).parent / "engines/watch_gguf_models.json"
LLAMA_MODEL_URL = "https://huggingface.co/{repo}/resolve/{revision}/{name}"
LLAMA_ENGINE_VERSION = "1"
# A 3.5 s clip took about 100 s on 4 busy cores of a PC without a graphics chip.
LLAMA_SECONDS_PER_JOB = 900
LLAMA_CONTEXT_TOKENS = 8192
# Qwen3-VL reads one token for each square of this many pixels a side.
PIXELS_A_TOKEN_SIDE = 32


class Job(NamedTuple):
    video: Path
    fps: float
    prompt: str
    max_tokens: int
    temperature: float = 0
    schema: dict[str, Any] | None = None


class Watcher(Protocol):
    name: str
    model: Path

    @property
    def version(self) -> str: ...

    def check_ready(self) -> None: ...

    def watch(self, jobs: list[Job], scratch: Path) -> list[str]: ...


def require_apple_silicon() -> None:
    if not localmodel.on_apple_silicon():
        raise UserError(
            f"The {MODEL_NAME} runs only on a Mac with Apple silicon, "
            "so it isn't fetched here."
        )


def model_list() -> ModelList:
    return ModelList.load(MODEL_LIST)


def model_path(settings: Config) -> Path:
    return (settings.watch_model or DEFAULT_MODEL).expanduser().resolve()


class LocalWatcher:
    name = DEFAULT_WATCHER

    def __init__(
        self,
        model: Path,
        run: Callable[..., None] = run_program,
        settings: HealthSettings | None = None,
    ) -> None:
        self.model = model
        self.run = run
        self.health = settings or HealthSettings()

    @property
    def version(self) -> str:
        return ENGINE_VERSION

    def check_ready(self) -> None:
        require_apple_silicon()
        if not (self.model / "config.json").is_file():
            raise UserError(
                f"The video model is missing: {tilde(self.model)}. Fix: run: "
                f"{FETCH_COMMAND}"
            )
        localmodel.ensure_packages(ENGINE, MODEL_NAME, FETCH_COMMAND, self.run)

    def watch(self, jobs: list[Job], scratch: Path) -> list[str]:
        request, reply = scratch / "request.json", scratch / "reply.json"
        asked_jobs = [
            {
                "video": str(job.video),
                "fps": job.fps,
                "prompt": job.prompt,
                "max_tokens": job.max_tokens,
                "temperature": job.temperature,
                "schema": job.schema,
            }
            for job in jobs
        ]
        asked = {
            "model": str(self.model),
            "at_once": self.health.parts_at_once,
            "jobs": asked_jobs,
        }
        request.write_text(json.dumps(asked))
        localmodel.run_engine(
            self.run,
            ENGINE,
            ["watch", request, reply],
            what=MODEL_NAME,
            failure="could not watch",
            timeout=LOAD_SECONDS + SECONDS_PER_JOB * len(jobs),
            scratch=scratch,
            settings=self.health,
        )
        texts = json.loads(reply.read_text())["texts"]
        if len(texts) != len(jobs) or not all(isinstance(each, str) for each in texts):
            raise UserError(
                "The video model gave a reply that is not one text per part."
            )
        return [str(each) for each in texts]


def llama_model_list() -> ModelList:
    return ModelList.load(LLAMA_MODEL_LIST)


def llama_model_path(settings: Config) -> Path:
    return (settings.watch_model or LLAMA_DEFAULT_MODEL).expanduser().resolve()


def _llama_files() -> tuple[str, str]:
    names = llama_model_list().files
    [projector] = [name for name in names if name.startswith("mmproj-")]
    [model] = [name for name in names if name != projector]
    return model, projector


class LlamaWatcher:
    name = LLAMA_NAME

    def __init__(
        self,
        model: Path,
        run: Callable[..., None] = run_program,
        settings: HealthSettings | None = None,
    ) -> None:
        self.model = model
        self.run = run
        self.health = settings or HealthSettings()

    @property
    def version(self) -> str:
        return LLAMA_ENGINE_VERSION

    def check_ready(self) -> None:
        if not find_tool(LLAMA_PROGRAM):
            raise UserError(
                "llama.cpp is missing. Fix: brew install llama.cpp, or run: just setup"
            )
        if not all((self.model / name).is_file() for name in _llama_files()):
            raise UserError(
                f"The video model is missing: {tilde(self.model)}. Fix: run: "
                f"{FETCH_COMMAND}"
            )

    def watch(self, jobs: list[Job], scratch: Path) -> list[str]:
        return [self._seen(job, number, scratch) for number, job in enumerate(jobs)]

    def _seen(self, job: Job, number: int, scratch: Path) -> str:
        frames, tokens = _frames_as_pictures(job.video, scratch, f"frames-{number}")
        # This is how Qwen3-VL marks the time of each frame of a video.
        marked = "".join(
            f"<{at / job.fps:.1f} seconds><__media__>" for at in range(len(frames))
        )
        model, projector = _llama_files()
        context = max(LLAMA_CONTEXT_TOKENS, tokens + 2 * job.max_tokens)
        command: list[str | Path] = [
            find_tool(LLAMA_PROGRAM) or LLAMA_PROGRAM,
            *("-m", self.model / model, "--mmproj", self.model / projector),
            # Bare names, since a comma in a folder's name would split the list.
            *("--image", ",".join(frames), "-p", f"{marked}\n{job.prompt}"),
        ]
        if job.schema:
            schema = scratch / f"schema-{number}.json"
            schema.write_text(json.dumps(job.schema))
            command += ["--json-schema-file", schema]
        command += ["-n", str(job.max_tokens), "--temp", str(job.temperature)]
        command += ["-c", str(context), "--no-warmup"]
        reply = scratch / f"reply-{number}.txt"
        localmodel.run_model(
            self.run,
            command,
            what=MODEL_NAME,
            failure="could not watch",
            timeout=LLAMA_SECONDS_PER_JOB,
            scratch=scratch,
            settings=self.health,
            printed_to=reply,
        )
        return reply.read_text(errors="replace").strip()


def _frames_as_pictures(video: Path, scratch: Path, stem: str) -> tuple[list[str], int]:
    found = read_video(video)
    if not found:
        raise UserError(f"{video.name} has no picture to watch.")
    raw = run_tool("ffmpeg", "-i", video, "-pix_fmt", "bgr24", "-f", "rawvideo")
    pictures = np.frombuffer(raw, np.uint8).reshape(-1, found.height, found.width, 3)
    names = [f"{stem}-{number:04}.png" for number in range(len(pictures))]
    for name, picture in zip(names, pictures, strict=True):
        cv2.imwrite(str(scratch / name), picture)
    per_picture = found.width * found.height // PIXELS_A_TOKEN_SIDE**2 + 1
    return names, len(names) * per_picture


WATCHERS: dict[str, Callable[[Config, HealthSettings], Watcher]] = {
    DEFAULT_WATCHER: lambda settings, limits: LocalWatcher(
        model_path(settings), settings=limits
    ),
    LLAMA_NAME: lambda settings, limits: LlamaWatcher(
        llama_model_path(settings), settings=limits
    ),
}


def chosen_watcher(limits: HealthSettings | None = None) -> Watcher:
    settings = config()
    name = settings.watcher
    if name == DEFAULT_WATCHER and sys.platform == "linux":
        name = LLAMA_NAME
    if name not in WATCHERS:
        raise UserError(
            f"There is no watcher {name}. Choose from: {', '.join(WATCHERS)}"
        )
    return WATCHERS[name](settings, limits or HealthSettings())


def model_fingerprint() -> str:
    return fingerprint(sorted(model_list().files.items()))


def llama_fingerprint() -> str:
    return fingerprint(sorted(llama_model_list().files.items()))


def _identity(watcher: Watcher) -> list[str]:
    found = llama_fingerprint() if watcher.name == LLAMA_NAME else model_fingerprint()
    return [watcher.name, watcher.version, watcher.model.name, found]


def counted_identities(watcher: Watcher) -> list[list[str]]:
    """What made the notes that count: the watcher itself, then a Mac's."""
    own = [_identity(watcher)]
    if watcher.name != LLAMA_NAME:
        return own
    return [*own, _identity(LocalWatcher(DEFAULT_MODEL))]


def pinned() -> bool:
    return model_list().pinned


def fetch_model(settings: Config, run: Callable[..., None] = run_program) -> None:
    require_apple_silicon()
    localmodel.fetch_pinned(
        model_list(), model_path(settings), ENGINE, MODEL_NAME, FETCH_COMMAND, run
    )


def fetch_llama_model(settings: Config) -> None:
    listed, folder = llama_model_list(), llama_model_path(settings)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for name, expected in listed.files.items():
            _fetch_llama_file(listed, name, expected, folder / name)
    except (OSError, HTTPException) as error:
        raise UserError(
            f"The video model could not be downloaded ({error}). Fix: check the "
            f"internet connection and disk space, then run: {FETCH_COMMAND}"
        ) from None


def _fetch_llama_file(
    listed: ModelList, name: str, expected: str, target: Path
) -> None:
    refuse_own_link(target)
    if target.is_file() and file_sha256(target) == expected:
        return
    target.unlink(missing_ok=True)
    url = LLAMA_MODEL_URL.format(repo=listed.repo, revision=listed.revision, name=name)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".fetch-") as made:
        part = Path(made) / name
        download(url, part)
        if file_sha256(part) != expected:
            raise UserError(
                f"The downloaded {name} is not the pinned file, so it was not kept. "
                f"Fix: run {FETCH_COMMAND} again, and if it keeps happening, ask the "
                "builder to check the pin"
            )
        part.replace(target)
