import json
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple, Protocol

from pocketmagpie import localmodel
from pocketmagpie.localmodel import ModelList
from pocketmagpie.state import (
    DEFAULT_WATCHER,
    Config,
    HealthSettings,
    UserError,
    config,
    fingerprint,
    tilde,
)
from pocketmagpie.tools import run_program

DEFAULT_MODEL = Path("~/.pocketmagpie/models/watch/qwen3-vl-4b-instruct-4bit")
FETCH_COMMAND = "pmag models fetch watch"
ENGINE = Path(__file__).parent / "engines/watch_mlx.py"
MODEL_LIST = Path(__file__).parent / "engines/watch_models.json"
ENGINE_VERSION = "2"
LOAD_SECONDS = 300
SECONDS_PER_JOB = 180
MODEL_BUSY = (
    "The video model is busy with another clip. Fix: run the same pmag watch again in a "
    "minute."
)
MODEL_NAME = "video model"


class Job(NamedTuple):
    video: Path
    fps: float
    prompt: str
    max_tokens: int
    temperature: float = 0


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
        localmodel.uv()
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
        localmodel.run_engine(
            self.run,
            ENGINE,
            ["watch", request, reply],
            name="the video model",
            what=MODEL_NAME,
            failure="could not watch",
            busy=MODEL_BUSY,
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
    if not localmodel.runs_here():
        raise UserError(
            "The video model runs only on a Mac with Apple silicon, so it isn't fetched here."
        )
    if not pinned():
        raise UserError(
            "The video model isn't pinned yet, so it can't be fetched. "
            "Fix: ask the builder to pin it in watch_models.json"
        )
    localmodel.fetch_pinned(
        model_list(), model_path(settings), ENGINE, MODEL_NAME, FETCH_COMMAND, run
    )
