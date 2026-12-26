import json
import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np

from pocketmagpie import localmodel, machine
from pocketmagpie.localmodel import ModelList
from pocketmagpie.machine_budget import processors_of_this_machine, room_for
from pocketmagpie.state import HealthSettings
from pocketmagpie.tools import run_program

MODEL_FOLDER = Path("~/.pocketmagpie/models/find/birefnet")
MODEL_FILE = "onnx/model.onnx"
MODEL_LIST = Path(__file__).parent / "engines/standout_models.json"
# Run as a separate program: stopping it is the only way the memory guard can end a run, and
# its 8 GB is given back before SAM loads.
ENGINE = Path(__file__).parent / "engines/standout_onnx.py"
MODEL_NAME = "stand-out model"
FETCH_COMMAND = "pmag models fetch subjects"
# A picture took 12 to 16 s on 4 cores, and the model is 973 MB to load.
TIMEOUT_SECONDS = 300
BYTES_NEEDED = 8 * 1024**3


def model_list() -> ModelList:
    return ModelList.load(MODEL_LIST)


def model_path() -> Path:
    return (MODEL_FOLDER / MODEL_FILE).expanduser()


def installed() -> bool:
    return model_path().is_file()


def usable() -> bool:
    return machine.strong_models() and installed()


def fetch_model() -> None:
    folder = MODEL_FOLDER.expanduser()
    localmodel.download_files(model_list(), folder, MODEL_NAME, FETCH_COMMAND)


def find_seed(
    frames: Path,
    seed: Path,
    scratch: Path,
    limits: HealthSettings,
    run: Callable[..., None] = run_program,
) -> bool:
    request = scratch / "standout.json"
    request.write_text(json.dumps({"model": str(model_path()), "frames": str(frames)}))
    with room_for(BYTES_NEEDED, processors_of_this_machine()):
        localmodel.run_model(
            run,
            [Path(sys.executable), ENGINE, request, seed],
            what=MODEL_NAME,
            failure="could not look",
            timeout=TIMEOUT_SECONDS,
            scratch=scratch,
            settings=limits,
        )
    return bool(np.load(seed).any())
