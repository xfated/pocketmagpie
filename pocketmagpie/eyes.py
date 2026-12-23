import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple, Protocol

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
ENGINE_VERSION = "3"
LOAD_SECONDS = 300
SECONDS_PER_JOB = 180
MODEL_NAME = "video model"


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
    return model_list().pinned


def fetch_model(settings: Config, run: Callable[..., None] = run_program) -> None:
    require_apple_silicon()
    localmodel.fetch_pinned(
        model_list(), model_path(settings), ENGINE, MODEL_NAME, FETCH_COMMAND, run
    )
