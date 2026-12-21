import json
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from pocketmagpie import localmodel
from pocketmagpie.localmodel import ModelList
from pocketmagpie.state import HealthSettings, UserError, tilde
from pocketmagpie.tools import run_program

MODEL_FOLDER = Path("~/.pocketmagpie/models/cutouts/sam2.1-hiera-small")
FETCH_COMMAND = "pmag models fetch cutouts"
USE_VISION = "pmag set-folder cutouts.engine=vision"
ENGINE = Path(__file__).parent / "engines/sam_torch.py"
MODEL_LIST = Path(__file__).parent / "engines/sam_models.json"
MODEL_NAME = "cut-out model"
EDGES = {"fast": 512, "careful": 1024}
LOAD_SECONDS = 300
# Careful took about 1.3 s a frame on an M1.
SECONDS_PER_FRAME = 4
MODEL_BUSY = (
    "The cut-out model is busy with another clip. Fix: run the same pmag cutouts "
    "again in a minute."
)


class Guess(StrEnum):
    best = "best"
    largest = "largest"


def model_list() -> ModelList:
    return ModelList.load(MODEL_LIST)


def model_path() -> Path:
    return MODEL_FOLDER.expanduser().resolve()


def revision() -> str | None:
    return model_list().revision


def check_ready() -> None:
    if not localmodel.runs_here():
        raise UserError(
            "Cutting out things at a point needs a Mac with Apple silicon. "
            f"Fix: use Apple Vision instead: {USE_VISION}"
        )
    localmodel.uv()
    if not (model_path() / "config.json").is_file():
        raise UserError(
            f"The cut-out model is missing: {tilde(model_path())}. Fix: run: "
            f"{FETCH_COMMAND}, or use Apple Vision instead: {USE_VISION}"
        )


def fetch_model(run: Callable[..., None] = run_program) -> None:
    if not localmodel.runs_here():
        raise UserError(
            "The cut-out model runs only on a Mac with Apple silicon, so it isn't fetched here."
        )
    localmodel.fetch_pinned(
        model_list(), model_path(), ENGINE, MODEL_NAME, FETCH_COMMAND, run
    )


def cut_out(
    frames: Path,
    count: int,
    at: tuple[float, float],
    guess: Guess,
    detail: str,
    scratch: Path,
    limits: HealthSettings,
    run: Callable[..., None] = run_program,
) -> list[NDArray[np.uint8] | None]:
    request, reply = scratch / "request.json", scratch / "reply.npz"
    asked = {
        "model": str(model_path()),
        "frames": str(frames),
        "count": count,
        "at": list(at),
        "guess": guess.value,
        "edge": EDGES[detail],
    }
    request.write_text(json.dumps(asked))
    localmodel.run_engine(
        run,
        ENGINE,
        ["cut", request, reply],
        name="the cut-out model",
        what=MODEL_NAME,
        failure="could not cut out",
        busy=MODEL_BUSY,
        timeout=LOAD_SECONDS + SECONDS_PER_FRAME * count,
        scratch=scratch,
        settings=limits,
    )
    with np.load(reply) as made:
        bits, present = made["bits"], made["present"]
    if len(present) != count:
        raise UserError(
            "The cut-out model gave a reply that is not one matte per frame."
        )
    return [bits[number] if present[number] else None for number in range(count)]
