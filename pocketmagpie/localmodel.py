import json
import os
import platform
import shutil
import sys
import tempfile
from collections.abc import Callable
from contextlib import AbstractContextManager
from http.client import HTTPException
from pathlib import Path

from pocketmagpie import health
from pocketmagpie.download import keep_pinned
from pocketmagpie.machine_budget import refuse_if_the_render_ends, shared_turn_at_models
from pocketmagpie.state import (
    Busy,
    HealthSettings,
    State,
    UserError,
    file_sha256,
    locked,
    tilde,
)
from pocketmagpie.tools import run_program

SETUP_SECONDS = 1800
# uv's cache holds only the packages that fit the Python they were downloaded for, so a
# rebuild with no network must use the same one.
PYTHON_VERSION = "3.12"
INSTALLED_LOCK = "installed-lock.txt"
HUGGING_FACE = "https://huggingface.co"
# Each run loads a whole model into memory, and runs side by side made a Mac too slow to
# use (20 Dec 2026, with 8 clip-readers), so runs wait their turn.
WAIT_SECONDS = 600
MODEL_BUSY = (
    "Another local model is running. Fix: run the same pmag command again in a minute."
)
OFFLINE = {
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
}

# Behind a company's proxy, a download fails without them. Such a network can also refuse
# Hugging Face's own transfer service, which HF_HUB_DISABLE_XET turns off.
NETWORK_SETTINGS = (
    *("HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy"),
    *("SSL_CERT_FILE", "HF_HUB_DISABLE_XET"),
)


class ModelList(State):
    repo: str
    revision: str | None
    files: dict[str, str]

    @property
    def pinned(self) -> bool:
        return self.revision is not None and bool(self.files)


def on_apple_silicon() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def uv() -> str:
    found = shutil.which("uv")
    if not found:
        raise UserError("uv is missing. Fix: brew install uv, or run: just setup")
    return found


# The threads of PyTorch on Linux wait for each other in a busy loop. Beside one ffmpeg on
# 4 processors a cut-out took 80 s, with this shorter loop 57 s, and alone 31 and 33 s.
SHORT_WAITING_LOOP = {"GOMP_SPINCOUNT": "10000"}


def environment(*, offline: bool) -> dict[str, str]:
    env = {
        "HOME": str(Path.home()),
        "HF_HUB_DISABLE_TELEMETRY": "1",
        **SHORT_WAITING_LOOP,
    }
    if offline:
        env |= OFFLINE
    else:
        env |= {
            name: os.environ[name] for name in NETWORK_SETTINGS if name in os.environ
        }
    if cache := os.environ.get("UV_CACHE_DIR"):
        env["UV_CACHE_DIR"] = cache
    return env


def model_lock() -> Path:
    return Path.home() / ".pocketmagpie/models.lock"


# `uv run --script` keeps a program's packages only in uv's cache, so `uv cache clean`, or a
# new Python, left them missing with no network to get them.
def packages_folder(engine: Path) -> Path:
    return Path.home() / ".pocketmagpie/engines" / engine.stem


def packages_python(engine: Path) -> Path:
    return packages_folder(engine) / "bin/python"


def lock_sha256(engine: Path) -> str:
    return file_sha256(engine.with_name(f"{engine.name}.lock"))


def packages_ready(engine: Path) -> bool:
    marker = packages_folder(engine) / INSTALLED_LOCK
    return (
        packages_python(engine).is_file()
        and marker.is_file()
        and marker.read_text() == lock_sha256(engine)
    )


def install_packages(
    engine: Path, what: str, run: Callable[..., None], *, online: bool
) -> None:
    program, folder = uv(), packages_folder(engine)
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".partial-", dir=folder.parent) as made:
        partial = Path(made, folder.name)
        offline = [] if online else ["--offline"]
        for command in (
            ["venv", "--python", PYTHON_VERSION, partial],
            ["sync", "--locked", "--active", "--script", engine],
        ):
            run(
                [program, *command, *offline],
                env=environment(offline=not online) | {"VIRTUAL_ENV": str(partial)},
                cwd=Path(made),
                timeout=SETUP_SECONDS,
                what=f"{what} setup",
                failure="could not be installed",
                online=online,
            )
        (partial / INSTALLED_LOCK).write_text(lock_sha256(engine))
        with locked(model_lock(), WAIT_SECONDS, MODEL_BUSY):
            if folder.exists():
                folder.replace(Path(made, "replaced"))
            partial.replace(folder)


def ensure_packages(
    engine: Path, what: str, fetch_command: str, run: Callable[..., None]
) -> None:
    if packages_ready(engine):
        return
    uv()
    try:
        install_packages(engine, what, run, online=False)
    except Busy:
        raise
    except UserError as error:
        raise UserError(
            f"The parts that run the {what} are missing or out of date, and "
            "could not be installed again without the internet. Fix: connect to "
            f"it and run: {fetch_command}"
        ) from error


def run_engine(
    run: Callable[..., None],
    engine: Path,
    arguments: list[str | Path],
    *,
    what: str,
    failure: str,
    timeout: float,
    scratch: Path,
    settings: HealthSettings,
) -> None:
    run_model(
        run,
        [packages_python(engine), engine, *arguments],
        what=what,
        failure=failure,
        timeout=timeout,
        scratch=scratch,
        settings=settings,
    )


def _turn_at_models(while_waiting: Callable[[], None]) -> AbstractContextManager[None]:
    return locked(model_lock(), WAIT_SECONDS, MODEL_BUSY, while_waiting=while_waiting)


def run_model(
    run: Callable[..., None],
    command: list[str | Path],
    *,
    what: str,
    failure: str,
    timeout: float,
    scratch: Path,
    settings: HealthSettings,
    **options: Path,
) -> None:
    health.wait_for_room(
        f"the {what}", settings, refuse_if_ending=refuse_if_the_render_ends
    )
    with shared_turn_at_models(_turn_at_models):
        health.require_room(settings)
        run(
            command,
            env=environment(offline=True),
            cwd=scratch,
            timeout=timeout,
            what=what,
            failure=failure,
            guard=health.critical_guard(settings),
            **options,
        )


def fetch_pinned(
    listed: ModelList,
    folder: Path,
    engine: Path,
    what: str,
    fetch_command: str,
    run: Callable[..., None] = run_program,
) -> None:
    if not listed.pinned:
        raise UserError(
            f"The {what} isn't pinned yet, so it can't be fetched. "
            "Fix: ask the builder to pin it in its models list"
        )
    with tempfile.TemporaryDirectory(prefix="pmag-fetch-") as made:
        scratch = Path(made)
        request = scratch / "request.json"
        asked = {
            "repo": listed.repo,
            "revision": listed.revision,
            "folder": str(folder),
        }
        request.write_text(json.dumps(asked))
        install_packages(engine, what, run, online=True)
        run(
            [packages_python(engine), engine, "fetch", request],
            env=environment(offline=False),
            cwd=scratch,
            timeout=SETUP_SECONDS,
            what=f"{what} download",
            failure="could not be downloaded",
            online=True,
        )
    check_files(folder, listed.files, what, fetch_command)


def download_files(
    listed: ModelList, folder: Path, what: str, fetch_command: str
) -> None:
    try:
        for name, expected in listed.files.items():
            url = f"{HUGGING_FACE}/{listed.repo}/resolve/{listed.revision}/{name}"
            keep_pinned(
                url,
                folder / name,
                expected,
                fetch_command,
                mismatch=f"The downloaded {name} is not the pinned file",
            )
    except (OSError, HTTPException) as error:
        raise UserError(
            f"The {what} could not be downloaded ({error}). Fix: check the "
            f"internet connection and disk space, then run: {fetch_command}"
        ) from None


def check_files(
    folder: Path, files: dict[str, str], what: str, fetch_command: str
) -> None:
    present = {
        found.relative_to(folder).as_posix()
        for found in folder.rglob("*")
        if found.is_file() and ".cache" not in found.relative_to(folder).parts
    }
    for name in sorted(present - files.keys()):
        raise UserError(
            f"The {what} folder has a file that was not pinned: {name}. "
            f"Fix: delete {tilde(folder)} and run: {fetch_command}"
        )
    for name, expected in files.items():
        path = folder / name
        if not path.is_file() or file_sha256(path) != expected:
            raise UserError(
                f"The {what} file {name} is missing or is not the one that was "
                f"pinned. Fix: delete {tilde(folder)} and run: {fetch_command}"
            )
