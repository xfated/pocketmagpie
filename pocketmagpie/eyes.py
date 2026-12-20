import json
import os
import platform
import shutil
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple, Protocol

from pocketmagpie import health
from pocketmagpie.state import (
    DEFAULT_WATCHER,
    Config,
    HealthSettings,
    State,
    UserError,
    config,
    file_sha256,
    fingerprint,
    locked,
    tilde,
)
from pocketmagpie.tools import run_program

DEFAULT_MODEL = Path("~/.pocketmagpie/models/watch/qwen3-vl-4b-instruct-4bit")
FETCH_COMMAND = "pmag models fetch watch"
ENGINE = Path(__file__).parent / "engines/watch_mlx.py"
MODEL_LIST = Path(__file__).parent / "engines/watch_models.json"
ENGINE_VERSION = "2"
SETUP_SECONDS = 1800
LOAD_SECONDS = 300
SECONDS_PER_JOB = 180
# Each run loads the whole model into memory, and runs side by side made a Mac too slow to
# use (Kai, 20 Dec 2026, with 8 clip-readers), so runs wait their turn.
WATCH_WAIT_SECONDS = 600
MODEL_BUSY = (
    "The video model is busy with another clip. Fix: run the same pmag watch again in a "
    "minute."
)
OFFLINE = {
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
}


class Job(NamedTuple):
    video: Path
    fps: float
    prompt: str
    max_tokens: int
    temperature: float = 0


class ModelList(State):
    repo: str
    revision: str | None
    files: dict[str, str]


class Watcher(Protocol):
    name: str
    model: Path

    @property
    def version(self) -> str: ...

    def check_ready(self) -> None: ...

    def watch(self, jobs: list[Job], scratch: Path) -> list[str]: ...


def model_list() -> ModelList:
    return ModelList.load(MODEL_LIST)


def model_path(settings: Config) -> Path:
    return (settings.watch_model or DEFAULT_MODEL).expanduser().resolve()


def _uv() -> str:
    found = shutil.which("uv")
    if not found:
        raise UserError("uv is missing. Fix: brew install uv, or run: just setup")
    return found


def runs_here() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def _environment(*, offline: bool) -> dict[str, str]:
    env = {"HOME": str(Path.home()), "HF_HUB_DISABLE_TELEMETRY": "1"}
    if offline:
        env |= OFFLINE
    if cache := os.environ.get("UV_CACHE_DIR"):
        env["UV_CACHE_DIR"] = cache
    return env


def watch_lock() -> Path:
    return Path.home() / ".pocketmagpie/watch.lock"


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
        _uv()
        if not (self.model / "config.json").is_file():
            raise UserError(
                f"The video model is missing: {tilde(self.model)}. Fix: run: "
                f"{FETCH_COMMAND}"
            )

    def watch(self, jobs: list[Job], scratch: Path) -> list[str]:
        request, reply = scratch / "request.json", scratch / "reply.json"
        asked = [
            {
                "video": str(job.video),
                "fps": job.fps,
                "prompt": job.prompt,
                "max_tokens": job.max_tokens,
                "temperature": job.temperature,
            }
            for job in jobs
        ]
        request.write_text(json.dumps({"model": str(self.model), "jobs": asked}))
        command: list[str | Path] = [_uv(), "run", "--script", "--locked", "--offline"]
        health.wait_for_room("the video model", self.health)
        with locked(watch_lock(), WATCH_WAIT_SECONDS, MODEL_BUSY):
            health.require_room(self.health)
            self.run(
                [*command, ENGINE, "watch", request, reply],
                env=_environment(offline=True),
                cwd=scratch,
                timeout=LOAD_SECONDS + SECONDS_PER_JOB * len(jobs),
                what="video model",
                failure="could not watch",
                guard=health.critical_guard(self.health),
            )
        texts = json.loads(reply.read_text())["texts"]
        if len(texts) != len(jobs) or not all(isinstance(each, str) for each in texts):
            raise UserError(
                "The video model gave a reply that is not one text per part."
            )
        return [str(each) for each in texts]


WATCHERS: dict[str, Callable[[Config, HealthSettings], Watcher]] = {
    DEFAULT_WATCHER: lambda settings, limits: LocalWatcher(
        model_path(settings), settings=limits
    )
}


def chosen_watcher(limits: HealthSettings | None = None) -> Watcher:
    settings = config()
    name = settings.watcher
    if name not in WATCHERS:
        raise UserError(
            f"There is no watcher {name}. Choose from: {', '.join(WATCHERS)}"
        )
    return WATCHERS[name](settings, limits or HealthSettings())


def model_fingerprint() -> str:
    return fingerprint(sorted(model_list().files.items()))


def pinned() -> bool:
    listed = model_list()
    return listed.revision is not None and bool(listed.files)


def fetch_model(settings: Config, run: Callable[..., None] = run_program) -> None:
    if not runs_here():
        raise UserError(
            "The video model runs only on a Mac with Apple silicon, so it isn't fetched here."
        )
    listed = model_list()
    if not pinned():
        raise UserError(
            "The video model isn't pinned yet, so it can't be fetched. "
            "Fix: ask the builder to pin it in watch_models.json"
        )
    folder = model_path(settings)
    uv = _uv()
    with tempfile.TemporaryDirectory(prefix="pmag-fetch-") as made:
        scratch = Path(made)
        request = scratch / "request.json"
        asked = {
            "repo": listed.repo,
            "revision": listed.revision,
            "folder": str(folder),
        }
        request.write_text(json.dumps(asked))
        env = _environment(offline=False)
        common = {"env": env, "cwd": scratch, "online": True}
        run(
            [uv, "sync", "--locked", "--script", ENGINE],
            timeout=SETUP_SECONDS,
            what="video model setup",
            failure="could not be installed",
            **common,
        )
        run(
            [uv, "run", "--script", "--locked", ENGINE, "fetch", request],
            timeout=SETUP_SECONDS,
            what="video model download",
            failure="could not be downloaded",
            **common,
        )
    check_files(folder, listed.files)


def check_files(folder: Path, files: dict[str, str]) -> None:
    present = {
        found.relative_to(folder).as_posix()
        for found in folder.rglob("*")
        if found.is_file() and ".cache" not in found.relative_to(folder).parts
    }
    for name in sorted(present - files.keys()):
        raise UserError(
            f"The video model folder has a file that was not pinned: {name}. "
            f"Fix: delete {tilde(folder)} and run: {FETCH_COMMAND}"
        )
    for name, expected in files.items():
        path = folder / name
        if not path.is_file() or file_sha256(path) != expected:
            raise UserError(
                f"The video model file {name} is missing or is not the one that was "
                f"pinned. Fix: delete {tilde(folder)} and run: {FETCH_COMMAND}"
            )
