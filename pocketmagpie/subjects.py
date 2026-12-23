import json
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray

from pocketmagpie import localmodel, sam
from pocketmagpie.localmodel import ModelList
from pocketmagpie.state import HealthSettings, UserError, tilde
from pocketmagpie.tools import run_program

MODEL_FOLDER = Path("~/.pocketmagpie/models/find/dfine-small-coco")
FETCH_COMMAND = "pmag models fetch subjects"
MODEL_LIST = Path(__file__).parent / "engines/find_models.json"
MODEL_NAME = "subject finder"
# On 4 busy cores of a PC without a graphics chip, detecting and cutting one frame at
# 1024 px took a few seconds.
SECONDS_PER_FRAME = 12

type Corners = tuple[float, float, float, float]
type Reply = list[list[tuple[NDArray[np.uint8], bool]]]


class Found(NamedTuple):
    person: bool
    corners: Corners


def model_list() -> ModelList:
    return ModelList.load(MODEL_LIST)


def model_path() -> Path:
    return MODEL_FOLDER.expanduser().resolve()


def installed() -> bool:
    models = (model_path(), sam.model_path())
    return all((model / "config.json").is_file() for model in models)


def check_ready(run: Callable[..., None] = run_program) -> None:
    if not installed():
        raise UserError(
            f"The {MODEL_NAME} is missing: {tilde(model_path())}. Fix: run: "
            f"{FETCH_COMMAND}"
        )
    localmodel.ensure_packages(sam.ENGINE, MODEL_NAME, FETCH_COMMAND, run)


def fetch_model(run: Callable[..., None] = run_program) -> None:
    localmodel.fetch_pinned(
        model_list(), model_path(), sam.ENGINE, MODEL_NAME, FETCH_COMMAND, run
    )
    if not (sam.model_path() / "config.json").is_file():
        sam.fetch_model(run)


def find(
    frames: Path,
    count: int,
    scratch: Path,
    limits: HealthSettings,
    run: Callable[..., None] = run_program,
) -> list[list[Found]]:
    reply = scratch / "found.json"
    _ask("find", {}, frames, count, reply, scratch, limits, run)
    seconds = json.loads(reply.read_text())["frames"]
    if len(seconds) != count:
        raise _wrong_reply()
    return [
        [Found(one["kind"] == "person", tuple(one["box"])) for one in each]
        for each in seconds
    ]


def mattes(
    frames: Path,
    count: int,
    edge: int,
    limits: HealthSettings,
    run: Callable[..., None] = run_program,
) -> Reply:
    scratch = frames.parent
    reply = scratch / "mattes.npz"
    asked = {"model": str(sam.model_path()), "edge": edge}
    _ask("boxes", asked, frames, count, reply, scratch, limits, run)
    with np.load(reply) as made:
        bits, per_frame, people = made["bits"], made["per_frame"], made["people"]
    if len(per_frame) != count or not per_frame.sum() == len(bits) == len(people):
        raise _wrong_reply()
    each = zip(bits, people.tolist(), strict=True)
    return [list(_take(each, number)) for number in per_frame.tolist()]


def _take[Item](items: Iterator[Item], number: int) -> Iterator[Item]:
    return (next(items) for _ in range(number))


def _wrong_reply() -> UserError:
    return UserError(f"The {MODEL_NAME} gave a reply that is not one per frame.")


def _ask(
    mode: str,
    more: dict[str, object],
    frames: Path,
    count: int,
    reply: Path,
    scratch: Path,
    limits: HealthSettings,
    run: Callable[..., None],
) -> None:
    request = scratch / "request.json"
    asked = {"detector": str(model_path()), "frames": str(frames), "count": count}
    request.write_text(json.dumps(asked | more))
    localmodel.run_engine(
        run,
        sam.ENGINE,
        [mode, request, reply],
        what=MODEL_NAME,
        failure="could not look",
        timeout=sam.LOAD_SECONDS + SECONDS_PER_FRAME * count,
        scratch=scratch,
        settings=limits,
    )


def find_in(
    pictures: list[NDArray[np.uint8]],
    limits: HealthSettings,
    run: Callable[..., None] = run_program,
) -> list[list[Found]]:
    if not pictures:
        return []
    check_ready(run)
    with tempfile.TemporaryDirectory(prefix="pmag-find-") as made:
        scratch = Path(made)
        frames = scratch / "frames.npy"
        np.save(frames, np.stack(pictures))
        return find(frames, len(pictures), scratch, limits, run)
