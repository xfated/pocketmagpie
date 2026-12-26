import json
import sys
from collections.abc import Callable, Sequence
from enum import StrEnum
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from pocketmagpie import localmodel
from pocketmagpie.localmodel import ModelList
from pocketmagpie.machine_budget import room_for
from pocketmagpie.state import CutoutModel, HealthSettings, UserError, tilde
from pocketmagpie.tools import run_program

MODELS_FOLDER = Path("~/.pocketmagpie/models/cutouts")
MODEL_FOLDERS: dict[CutoutModel, str] = {
    "small": "sam2.1-hiera-small",
    "large": "sam2.1-hiera-base-plus",
}
FETCH_COMMANDS: dict[CutoutModel, str] = {
    "small": "pmag models fetch cutouts",
    "large": "pmag models fetch cutouts-large",
}
USE_VISION = "pmag set-folder cutouts.engine=vision"
ENGINE = Path(__file__).parent / "engines/sam_torch.py"
# The small model took 1.14 GB with the subject finder and 0.85 without. The large one's
# file is 0.7 GB larger, its memory isn't measured.
BYTES_NEEDED: dict[CutoutModel, int] = {
    "small": 1200 * 1024**2,
    "large": 2000 * 1024**2,
}
# On 4 processors two cut-outs side by side with 2 threads each took 61 s, one after the
# other with 4 threads 66 s, and side by side with 4 threads each 80 s.
FEWEST_PROCESSORS = 2
MOST_PROCESSORS = 4
MODEL_LISTS: dict[CutoutModel, Path] = {
    "small": ENGINE.with_name("sam_models.json"),
    "large": ENGINE.with_name("sam_large_models.json"),
}
MODEL_NAME = "cut-out model"
EDGES = {"fast": 512, "careful": 1024}
LOAD_SECONDS = 300
# Careful took about 1.3 s a frame on an M1 with the small model. The large one took up to
# 1.6 times as long as the small one on four cloud cores.
SECONDS_PER_FRAME: dict[CutoutModel, int] = {"small": 4, "large": 8}


class Guess(StrEnum):
    best = "best"
    largest = "largest"


def model_list(model: CutoutModel = "small") -> ModelList:
    return ModelList.load(MODEL_LISTS[model])


def model_path(model: CutoutModel = "small") -> Path:
    return (MODELS_FOLDER / MODEL_FOLDERS[model]).expanduser().resolve()


def _vision_instead() -> str:
    if sys.platform != "darwin":
        return ""
    return f", or use Apple Vision instead: {USE_VISION}"


def check_ready(
    run: Callable[..., None] = run_program, model: CutoutModel = "small"
) -> None:
    folder, command = model_path(model), FETCH_COMMANDS[model]
    if not (folder / "config.json").is_file():
        raise UserError(
            f"The cut-out model is missing: {tilde(folder)}. Fix: run: "
            f"{command}{_vision_instead()}"
        )
    localmodel.ensure_packages(ENGINE, MODEL_NAME, command, run)


def fetch_model(
    run: Callable[..., None] = run_program, model: CutoutModel = "small"
) -> None:
    localmodel.fetch_pinned(
        model_list(model),
        model_path(model),
        ENGINE,
        MODEL_NAME,
        FETCH_COMMANDS[model],
        run,
    )


def cut_out(
    frames: Path,
    count: int,
    points: Sequence[tuple[float, float]],
    labels: Sequence[int],
    guess: Guess,
    detail: str,
    scratch: Path,
    limits: HealthSettings,
    run: Callable[..., None] = run_program,
    model: CutoutModel = "small",
) -> list[NDArray[np.uint8] | None]:
    asked = {
        "points": [list(each) for each in points],
        "labels": list(labels),
        "guess": guess.value,
        "edge": EDGES[detail],
    }
    return _mattes("cut", asked, frames, count, scratch, limits, run, model)


def follow_seed(
    frames: Path,
    count: int,
    seed: Path,
    detail: str,
    scratch: Path,
    limits: HealthSettings,
) -> list[NDArray[np.uint8] | None]:
    asked: dict[str, object] = {"seed": str(seed), "edge": EDGES[detail]}
    return _mattes(
        "follow", asked, frames, count, scratch, limits, run_program, "small"
    )


def run_when_there_is_room(
    run: Callable[..., None],
    arguments: list[str | Path],
    *,
    what: str,
    failure: str,
    timeout: float,
    scratch: Path,
    limits: HealthSettings,
    model: CutoutModel = "small",
) -> None:
    with room_for(BYTES_NEEDED[model], FEWEST_PROCESSORS, MOST_PROCESSORS) as threads:
        localmodel.run_engine(
            run,
            ENGINE,
            arguments,
            what=what,
            failure=failure,
            timeout=timeout,
            scratch=scratch,
            settings=limits,
            threads=threads,
        )


def _mattes(
    mode: str,
    more: dict[str, object],
    frames: Path,
    count: int,
    scratch: Path,
    limits: HealthSettings,
    run: Callable[..., None],
    model: CutoutModel,
) -> list[NDArray[np.uint8] | None]:
    request, reply = scratch / "request.json", scratch / "reply.npz"
    asked = {"model": str(model_path(model)), "frames": str(frames), "count": count}
    request.write_text(json.dumps(asked | more))
    run_when_there_is_room(
        run,
        [mode, request, reply],
        what=MODEL_NAME,
        failure="could not cut out",
        timeout=LOAD_SECONDS + SECONDS_PER_FRAME[model] * count,
        scratch=scratch,
        limits=limits,
        model=model,
    )
    with np.load(reply) as made:
        bits, present = made["bits"], made["present"]
    if len(present) != count:
        raise UserError(
            "The cut-out model gave a reply that is not one matte per frame."
        )
    return [bits[number] if present[number] else None for number in range(count)]
