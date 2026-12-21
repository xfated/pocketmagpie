import json
import os
import platform
import shutil
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from pocketmagpie import health
from pocketmagpie.state import (
    HealthSettings,
    State,
    UserError,
    file_sha256,
    locked,
    tilde,
)
from pocketmagpie.tools import run_program

SETUP_SECONDS = 1800
# Each run loads a whole model into memory, and runs side by side made a Mac too slow to
# use (Kai, 20 Dec 2026, with 8 clip-readers), so runs wait their turn.
WAIT_SECONDS = 600
OFFLINE = {
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
}


class ModelList(State):
    repo: str
    revision: str | None
    files: dict[str, str]


def runs_here() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def uv() -> str:
    found = shutil.which("uv")
    if not found:
        raise UserError("uv is missing. Fix: brew install uv, or run: just setup")
    return found


def environment(*, offline: bool) -> dict[str, str]:
    env = {"HOME": str(Path.home()), "HF_HUB_DISABLE_TELEMETRY": "1"}
    if offline:
        env |= OFFLINE
    if cache := os.environ.get("UV_CACHE_DIR"):
        env["UV_CACHE_DIR"] = cache
    return env


def model_lock() -> Path:
    return Path.home() / ".pocketmagpie/watch.lock"


def run_engine(
    run: Callable[..., None],
    engine: Path,
    arguments: list[str | Path],
    *,
    name: str,
    what: str,
    failure: str,
    busy: str,
    timeout: float,
    scratch: Path,
    settings: HealthSettings,
) -> None:
    command: list[str | Path] = [uv(), "run", "--script", "--locked", "--offline"]
    health.wait_for_room(name, settings)
    with locked(model_lock(), WAIT_SECONDS, busy):
        health.require_room(settings)
        run(
            [*command, engine, *arguments],
            env=environment(offline=True),
            cwd=scratch,
            timeout=timeout,
            what=what,
            failure=failure,
            guard=health.critical_guard(settings),
        )


def fetch_pinned(
    listed: ModelList,
    folder: Path,
    engine: Path,
    what: str,
    fetch_command: str,
    run: Callable[..., None] = run_program,
) -> None:
    program = uv()
    with tempfile.TemporaryDirectory(prefix="pmag-fetch-") as made:
        scratch = Path(made)
        request = scratch / "request.json"
        asked = {
            "repo": listed.repo,
            "revision": listed.revision,
            "folder": str(folder),
        }
        request.write_text(json.dumps(asked))
        common = {
            "env": environment(offline=False),
            "cwd": scratch,
            "online": True,
        }
        run(
            [program, "sync", "--locked", "--script", engine],
            timeout=SETUP_SECONDS,
            what=f"{what} setup",
            failure="could not be installed",
            **common,
        )
        run(
            [program, "run", "--script", "--locked", engine, "fetch", request],
            timeout=SETUP_SECONDS,
            what=f"{what} download",
            failure="could not be downloaded",
            **common,
        )
    check_files(folder, listed.files, what, fetch_command)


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
