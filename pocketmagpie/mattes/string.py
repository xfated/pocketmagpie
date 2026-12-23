from collections.abc import Callable, Iterator
from typing import Annotated, Any, Literal, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.effects.base import POSITION, Fraction
from pocketmagpie.insets import Inset
from pocketmagpie.keys import FLOAT_NOISE, Key, check_within, on_frames
from pocketmagpie.layers import cached_layer, drawn_once_while_held
from pocketmagpie.mattes.base import find, matte, refuse_pacing
from pocketmagpie.state import Seconds, frame_at
from pocketmagpie.transitions.base import Source, Window

LEFT_AT_SETTLE = 0.01
DECAYS_TO_LEAVE_THAT = 6.638352
SETTLING_ROUND_PART = 0.16
ROUNDED_BY_SETTLE_PART = 0.75
SIGMAS_PADDED = 4
SAME_DRAWING_DIGITS = 2

Line = Literal["upright", "level"]
Pull = Annotated[float | list[Key], POSITION]


class Pose(NamedTuple):
    held_at: float
    pulled: float
    sigma: float


class Axes(NamedTuple):
    pull: str
    along: str


AXES: dict[str, Axes] = {"upright": Axes("x", "y"), "level": Axes("y", "x")}


def _fixed_line(settings: dict[str, Any]) -> None:
    refuse_pacing(settings, "The string matte moves only as its keys pull it")


def _on_frames(
    value: float | list[dict[str, Any]], fps: float
) -> Callable[[int], float]:
    if not isinstance(value, list):
        return lambda _: value
    return on_frames([Key.model_validate(key) for key in value], fps, POSITION)


def _reaching_frame(
    pull: Callable[[int], float], rest: float, frames: range
) -> int | None:
    first_side = pull(frames.start) - rest
    for frame in frames:
        away = pull(frame) - rest
        if abs(away) <= FLOAT_NOISE or away * first_side < 0:
            return frame
    return None


def _inset_problem(settings: dict[str, Any], inset: Inset, fps: float) -> str | None:
    try:
        check_within(settings, inset.from_, inset.to, fps, "inset's time")
    except ValueError as error:
        return f"string: {error}. Fix: give keys inside the inset's time"
    name = AXES[settings["line"]].pull
    value, rest = settings[name], settings["rest"]
    if not isinstance(value, list):
        return None
    frames = range(frame_at(inset.from_, fps), frame_at(inset.to, fps))
    if _reaching_frame(_on_frames(value, fps), rest, frames) is None:
        return (
            f"string: the line would never move, because the {name} keys never reach "
            f"rest ({rest:g}). Fix: set rest to a place that the keys pass, or give "
            "keys that cross it"
        )
    return None


def _calm(seconds: Seconds, settle: Seconds) -> float:
    if not settle:
        return float(seconds <= 0)
    decayed = DECAYS_TO_LEAVE_THAT / settle * seconds
    return float((1 + decayed) * np.exp(-decayed))


def _settling_round(seconds: Seconds, settle: Seconds) -> float:
    if not settle:
        return 0
    return SETTLING_ROUND_PART * min(1, seconds / (ROUNDED_BY_SETTLE_PART * settle))


def _poses(
    on: Window,
    source: Source,
    line: Line,
    rest: float,
    values: dict[str, float | list[dict[str, Any]]],
    round_: float,
    settle: Seconds,
) -> Iterator[Pose]:
    across, along = (
        (on.width, on.height) if line == "upright" else (on.height, on.width)
    )
    axes = AXES[line]
    pull, held = values[axes.pull], values[axes.along]
    pull_on, held_on = _on_frames(pull, on.fps), _on_frames(held, on.fps)
    begins = frame_at(source.starts, on.fps)
    shown = range(begins + source.skipped, begins + source.skipped + on.frames)
    reaches, lets_go = begins, shown.stop
    if isinstance(pull, list):
        lets_go = frame_at(pull[-1]["at"], on.fps)
        found = _reaching_frame(pull_on, rest, range(begins, shown.stop))
        reaches = shown.stop if found is None else found
    for frame in shown:
        since = max(0, frame - lets_go) / on.fps
        followed = min(frame, lets_go)
        pulled = 0.0
        if frame >= reaches:
            pulled = (pull_on(followed) - rest) * across * _calm(since, settle)
        rounded = round_ * on.height + _settling_round(since, settle) * on.height
        yield Pose(
            round(float(np.clip(held_on(followed) * along, 1, along - 1)), 3),
            round(pulled, SAME_DRAWING_DIGITS),
            round(rounded, SAME_DRAWING_DIGITS) if pulled else 0,
        )


def _smoothed_with_ends_kept(
    values: NDArray[np.float32], sigma: float
) -> NDArray[np.float32]:
    if not sigma:
        return values
    padding = int(SIGMAS_PADDED * sigma) + 1
    padded = np.pad(values, padding, mode="reflect", reflect_type="odd")
    blurred = cv2.GaussianBlur(padded[None], (0, 0), sigma)[0]
    return np.asarray(blurred[padding:-padding], np.float32)


def _offsets(pose: Pose, length: int) -> NDArray[np.float32]:
    along = np.arange(length + 1, dtype=np.float32)
    tent = np.where(
        along < pose.held_at,
        along / pose.held_at,
        (length - along) / (length - pose.held_at),
    )
    return _smoothed_with_ends_kept(
        np.asarray(pose.pulled * tent, np.float32), pose.sigma
    )


def _white_past_the_line(
    pose: Pose, rest: float, across: int, length: int
) -> NDArray[np.uint8]:
    offsets = _offsets(pose, length)
    edges = rest * across + (offsets[:-1] + offsets[1:]) / 2
    slopes = np.diff(offsets)
    centres = np.arange(across, dtype=np.float32) + 0.5
    away = (centres[None, :] - edges[:, None]) / np.sqrt(1 + slopes**2)[:, None]
    return np.asarray(np.rint(np.clip(away + 0.5, 0, 1) * 255), np.uint8)


def _frames(on: Window, poses: list[Pose], line: Line, rest: float) -> Iterator[bytes]:
    if line == "upright":
        return drawn_once_while_held(
            poses,
            lambda pose: _white_past_the_line(pose, rest, on.width, on.height),
        )
    return drawn_once_while_held(
        poses,
        lambda pose: np.ascontiguousarray(
            _white_past_the_line(pose, rest, on.height, on.width).T
        ),
    )


@matte(
    version=1,
    settled=_fixed_line,
    for_inset=_inset_problem,
    inset_only="its keys are times of the reel and its line lies across the inset's box",
    examples=[
        {
            "x": [{"at": 1, "value": 0.8}, {"at": 2, "value": 0.2}],
            "y": 0.55,
        },
        {
            "line": "level",
            "rest": 0.6,
            "y": [{"at": 1, "value": 0.8}, {"at": 1.5, "value": 0.3}],
        },
    ],
)
def string(
    on: Window,
    line: Annotated[
        Line,
        Field(
            description="upright: white on the right of the line, pulled by x and held "
            "at the height y. level: white below the line, pulled by y and held at x. "
            "The mask's invert gives the other side."
        ),
    ] = "upright",
    rest: Annotated[
        Fraction,
        Field(
            description="Where the line stands: a part of the box's width (upright) or "
            "height (level)."
        ),
    ] = 0.5,
    x: Annotated[
        Pull,
        Field(
            description="The point that pulls the line, across the box from its left, "
            "0 to 1, or keys in reel time, as pmag object-keys gives them. On an "
            "upright line, keys leave the line at rest until they reach it, then pull "
            "it up to the last key, where it is let go; one number holds it there."
        ),
    ] = 0.5,
    y: Annotated[
        Pull,
        Field(
            description="The same point down the box from its top. It pulls a level "
            "line as x pulls an upright one."
        ),
    ] = 0.5,
    round: Annotated[
        float,
        Field(
            ge=0,
            le=0.5,
            description="How round the corner at the held point is, a part of the "
            "box's height.",
        ),
    ] = 0.01,
    settle: Annotated[
        Seconds,
        Field(
            ge=0,
            le=5,
            description="Seconds the line takes to come to rest after it is let go, "
            "without swinging past. 0 is at once.",
        ),
    ] = 0.8,
) -> str:
    """A dividing line across the inset that a point pulls like a string, such as a walker who drags the edge of a split screen. It runs straight from both ends of the box to the pulled point, and once let go relaxes back to rest. White on one side of the line. Works only as an inset's matte, and the pace settings (ease, way, from, to) change nothing and are refused."""
    assert on.source
    values = {
        name: [key.model_dump(mode="json") for key in value]
        if isinstance(value, list)
        else value
        for name, value in (("x", x), ("y", y))
    }
    poses = list(_poses(on, on.source, line, rest, values, round, settle))
    written = cached_layer(
        "string",
        [find("string").version, (on.width, on.height), on.fps, line, rest, poses],
        _frames(on, poses, line, rest),
        (on.width, on.height),
        on.fps,
        on.cache / "mattes",
    )
    return f"{colour.movie_filter(written)},format=gray,setpts=N/({on.fps}*TB)"
