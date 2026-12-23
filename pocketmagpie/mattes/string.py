from collections.abc import Callable, Iterator
from typing import Annotated, Any, Literal, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import AfterValidator, Field

from pocketmagpie import colour
from pocketmagpie.effects.base import POSITION
from pocketmagpie.insets import Inset
from pocketmagpie.keys import FLOAT_NOISE, Key, Keyed, check_within, on_frames
from pocketmagpie.layers import cached_layer, drawn_once_while_held
from pocketmagpie.mattes.base import find, matte, refuse_pacing
from pocketmagpie.state import Seconds, State, frame_at
from pocketmagpie.transitions.base import Source, Window

DECAYS_TO_ONE_PERCENT = 6.638352
SETTLING_ROUND_PART = 0.16
ROUNDED_BY_SETTLE_PART = 0.75
SIGMAS_PADDED = 4
SAME_DRAWING_DIGITS = 2
HELD_IN_THE_MIDDLE = 0.5
DEFAULT_ROUND = 0.01
SECOND_WAVE_LENGTH_PART = 0.45
SECOND_WAVE_HEIGHT_PART = 0.5


def _plain_rest_in_the_box(rest: float | list[Key]) -> float | list[Key]:
    if not isinstance(rest, list) and not 0 <= rest <= 1:
        raise ValueError(
            "a plain rest must be from 0 to 1, because only keys go outside the box. "
            "Fix: give a number from 0 to 1, or keys"
        )
    return rest


Line = Literal["upright", "level"]
Pull = Annotated[float | list[Key] | None, POSITION]
Rest = Annotated[
    float | list[Key],
    Keyed(POSITION.low, POSITION.high, plain_too=False),
    AfterValidator(_plain_rest_in_the_box),
]
PlaceOnFrame = Callable[[int], float]


class Waves(State):
    height: float = Field(
        default=0.004,
        gt=0,
        le=0.05,
        description="How far the ripple goes to each side, a part of the box's height.",
    )
    length: float = Field(
        default=0.15,
        ge=0.02,
        le=1,
        description="The distance between crests, a part of the box's height.",
    )
    seconds: Seconds = Field(
        default=2,
        ge=0.2,
        le=20,
        description="The time a crest takes to move by one length.",
    )


class Pose(NamedTuple):
    rest: float
    held_at: float
    pulled: float
    sigma: float
    waved_for: Seconds


class Shape(NamedTuple):
    swell: float | None
    waves: Waves | None


def _pulled_axis(line: str) -> str:
    return "x" if line == "upright" else "y"


def _refuse_what_changes_nothing(settings: dict[str, Any], pulled: str) -> None:
    rest, pull = settings["rest"], settings.get(pulled)
    for name in ("slips", "swell"):
        if settings.get(name) is not None and pull in (None, rest):
            raise ValueError(
                f"{name} would change nothing, because nothing pulls the line. "
                f"Fix: give {pulled} a place away from rest, or leave {name} out"
            )
    moves = isinstance(rest, list) or isinstance(pull, list)
    if settings.get("slips") is not None and not moves:
        raise ValueError(
            "slips needs a line that is pulled further and further. "
            f"Fix: give {pulled} keys that move away from rest, or leave slips out"
        )


def _as_saved(settings: dict[str, Any]) -> None:
    refuse_pacing(settings, "The string matte moves only as its keys pull it")
    if settings.get("swell") is not None and settings["round"] != DEFAULT_ROUND:
        raise ValueError(
            "swell draws a soft hump with no corner, so round would change nothing. "
            "Fix: leave round out"
        )
    pulled = _pulled_axis(settings["line"])
    for name in ("x", "y"):
        if settings[name] is not None:
            continue
        if name == pulled and isinstance(settings["rest"], list):
            del settings[name]
        else:
            settings[name] = HELD_IN_THE_MIDDLE
    _refuse_what_changes_nothing(settings, pulled)


def _catching_frame(
    pull: PlaceOnFrame, rest: PlaceOnFrame, frames: range
) -> int | None:
    first_side = pull(frames.start) - rest(frames.start)
    for frame in frames:
        away = pull(frame) - rest(frame)
        if abs(away) <= FLOAT_NOISE or away * first_side < 0:
            return frame
    return None


def _on_reel(value: float | list[dict[str, Any]], fps: float) -> PlaceOnFrame:
    if isinstance(value, list):
        return on_frames([Key.model_validate(key) for key in value], fps, POSITION)
    return on_frames(value, fps, POSITION)


def _inset_problem(settings: dict[str, Any], inset: Inset, fps: float) -> str | None:
    try:
        check_within(settings, inset.from_, inset.to, fps, "inset's time")
    except ValueError as error:
        return f"string: {error}. Fix: give keys inside the inset's time"
    name = _pulled_axis(settings["line"])
    pull, rest = settings.get(name), settings["rest"]
    moving_rest = isinstance(rest, list)
    if pull is None or not (isinstance(pull, list) or moving_rest):
        return None
    end = frame_at(inset.to, fps)
    if isinstance(pull, list):
        end = min(end, frame_at(pull[-1]["at"], fps) + 1)
    frames = range(frame_at(inset.from_, fps), end)
    if _catching_frame(_on_reel(pull, fps), _on_reel(rest, fps), frames) is not None:
        return None
    if moving_rest:
        return (
            f"string: {name} never meets the line, because the keys of rest never "
            f"bring it there. Fix: give rest keys or {name} values that cross, or "
            f"leave {name} out"
        )
    return (
        f"string: the line would never move, because the {name} keys never reach "
        f"rest ({rest:g}). Fix: set rest to a place that the keys pass, or give "
        "keys that cross it"
    )


def _calm(seconds: Seconds, settle: Seconds) -> float:
    if not settle:
        return float(seconds <= 0)
    decayed = DECAYS_TO_ONE_PERCENT / settle * seconds
    return float((1 + decayed) * np.exp(-decayed))


def _settling_round(seconds: Seconds, settle: Seconds) -> float:
    if not settle:
        return 0
    return SETTLING_ROUND_PART * min(1, seconds / (ROUNDED_BY_SETTLE_PART * settle))


def _across_and_along(on: Window, line: Line) -> tuple[int, int]:
    return (on.width, on.height) if line == "upright" else (on.height, on.width)


def _poses(
    on: Window,
    source: Source,
    line: Line,
    rest: float | list[Key],
    pull: float | list[Key] | None,
    held: float | list[Key],
    round_: float,
    settle: Seconds,
    slips: float | None,
    waves: Waves | None,
) -> Iterator[Pose]:
    across, along = _across_and_along(on, line)
    rest_on = on_frames(rest, on.fps, POSITION)
    pull_on = rest_on if pull is None else on_frames(pull, on.fps, POSITION)
    held_on = on_frames(held, on.fps, POSITION)

    def away(frame: int) -> float:
        return (pull_on(frame) - rest_on(frame)) * across

    begins = frame_at(source.starts, on.fps)
    shown = range(begins + source.skipped, begins + source.skipped + on.frames)
    reaches, lets_go = begins, shown.stop
    if isinstance(pull, list):
        lets_go = frame_at(pull[-1].at, on.fps)
    if pull is not None and (isinstance(pull, list) or isinstance(rest, list)):
        until = range(begins, min(lets_go + 1, shown.stop))
        found = _catching_frame(pull_on, rest_on, until)
        reaches = shown.stop if found is None else found
    if slips is not None:
        slips_at = slips * on.height - FLOAT_NOISE
        caught = range(reaches, min(lets_go + 1, shown.stop))
        lets_go = next((f for f in caught if abs(away(f)) >= slips_at), lets_go)
    for frame in shown:
        since = max(0, frame - lets_go) / on.fps
        followed = min(frame, lets_go)
        pulled = 0.0
        if frame >= reaches:
            pulled = away(followed) * _calm(since, settle)
        rounded = round_ * on.height + _settling_round(since, settle) * on.height
        yield Pose(
            rest_on(frame),
            round(float(np.clip(held_on(followed) * along, 1, along - 1)), 3),
            round(pulled, SAME_DRAWING_DIGITS),
            round(rounded, SAME_DRAWING_DIGITS) if pulled else 0,
            (frame - begins) / on.fps if waves else 0,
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


def _corner(pose: Pose, along: NDArray[np.float32]) -> NDArray[np.float32]:
    length = len(along) - 1
    tent = np.where(
        along < pose.held_at,
        along / pose.held_at,
        (length - along) / (length - pose.held_at),
    )
    return _smoothed_with_ends_kept(
        np.asarray(pose.pulled * tent, np.float32), pose.sigma
    )


def _hump(pose: Pose, swell: float, along: NDArray[np.float32]) -> NDArray[np.float32]:
    widths_away = (along - pose.held_at) / (swell * (len(along) - 1))
    return np.asarray(pose.pulled * np.exp(-(widths_away**2)), np.float32)


def _ripple(
    waves: Waves, waved_for: Seconds, along: NDArray[np.float32], box_height: int
) -> NDArray[np.float32]:
    length = waves.length * box_height
    second_length = SECOND_WAVE_LENGTH_PART * length
    moved = length * waved_for / waves.seconds
    first = np.sin(2 * np.pi * (along - moved) / length)
    second = np.sin(2 * np.pi * (along + moved) / second_length)
    height = waves.height * box_height / (1 + SECOND_WAVE_HEIGHT_PART)
    return np.asarray(height * (first + SECOND_WAVE_HEIGHT_PART * second), np.float32)


def _offsets(
    pose: Pose, shape: Shape, length: int, box_height: int
) -> NDArray[np.float32]:
    along = np.arange(length + 1, dtype=np.float32)
    if shape.swell is None:
        offsets = _corner(pose, along)
    else:
        offsets = _hump(pose, shape.swell, along)
    if shape.waves:
        offsets = offsets + _ripple(shape.waves, pose.waved_for, along, box_height)
    return offsets


def _white_past_the_line(
    pose: Pose, offsets: NDArray[np.float32], across: int
) -> NDArray[np.uint8]:
    edges = pose.rest * across + (offsets[:-1] + offsets[1:]) / 2
    slopes = np.diff(offsets)
    centres = np.arange(across, dtype=np.float32) + 0.5
    away = (centres[None, :] - edges[:, None]) / np.sqrt(1 + slopes**2)[:, None]
    return np.asarray(np.rint(np.clip(away + 0.5, 0, 1) * 255), np.uint8)


def _frames(on: Window, poses: list[Pose], line: Line, shape: Shape) -> Iterator[bytes]:
    across, along = _across_and_along(on, line)

    def drawn(pose: Pose) -> NDArray[np.uint8]:
        offsets = _offsets(pose, shape, along, on.height)
        white = _white_past_the_line(pose, offsets, across)
        return white if line == "upright" else white.T

    return drawn_once_while_held(poses, drawn)


@matte(
    version=1,
    settled=_as_saved,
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
        {
            "line": "level",
            "rest": [{"at": 1, "value": -0.1}, {"at": 3, "value": 0.6}],
            "waves": {},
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
        Rest,
        Field(
            description="Where the line stands: a part of the box's width (upright) or "
            "height (level), 0 to 1, or keys in reel time from -0.5 to 1.5, which "
            "move the whole line, also out of the box."
        ),
    ] = 0.5,
    x: Annotated[
        Pull,
        Field(
            description="The point that pulls an upright line, across the box from "
            "its left, 0 to 1, or keys in reel time, as pmag object-keys gives them. "
            "When x or rest has keys, the line stays at rest until the two meet, then "
            "follows x up to its last key, where it is let go; with one number for x "
            "it is never let go. Left out: 0.5, or with keys of rest nothing pulls. "
            "On a level line it is where the line is held, 0.5 if left out."
        ),
    ] = None,
    y: Annotated[
        Pull,
        Field(
            description="The same point down the box from its top. It pulls a level "
            "line as x pulls an upright one, and holds an upright one."
        ),
    ] = None,
    round: Annotated[
        float,
        Field(
            ge=0,
            le=0.5,
            description="How round the corner at the held point is, a part of the "
            "box's height. Not with swell.",
        ),
    ] = DEFAULT_ROUND,
    settle: Annotated[
        Seconds,
        Field(
            ge=0,
            le=5,
            description="Seconds the line takes to come to rest after it is let go, "
            "without swinging past. 0 is at once.",
        ),
    ] = 0.8,
    slips: Annotated[
        float | None,
        Field(
            gt=0,
            le=1,
            exclude_if=lambda slips: slips is None,
            description="The line slips off the point once it is pulled this far, a "
            "part of the box's height, and settles from there, like a plucked string.",
        ),
    ] = None,
    swell: Annotated[
        float | None,
        Field(
            ge=0.02,
            le=1,
            exclude_if=lambda swell: swell is None,
            description="Pull a soft hump instead of a corner: its width to each "
            "side of the held point, a part of the line's length. A wide one, over "
            "0.3, moves the ends of the line too.",
        ),
    ] = None,
    waves: Annotated[
        Waves | None,
        Field(
            exclude_if=lambda waves: waves is None,
            description="{height, length, seconds}: a slow ripple along the whole "
            "line, pulled or not. height: how far to each side, a part of the box's "
            "height, up to 0.05 (0.004). length: between crests, a part of the box's "
            "height, 0.02 to 1 (0.15). seconds: a crest moves one length in this "
            "time, 0.2 to 20 (2). {} takes the values in brackets.",
        ),
    ] = None,
) -> str:
    """A dividing line across the inset that a point pulls like a string, such as a walker who drags the edge of a split screen. It runs from both ends of the box to the pulled point, straight or as a soft hump (swell), and once let go relaxes back to rest. Keys of rest move the whole line, and waves ripple it. White on one side of the line. Works only as an inset's matte, and the pace settings (ease, way, from, to) change nothing and are refused."""
    assert on.source
    pull, held = (x, y) if line == "upright" else (y, x)
    assert held is not None
    poses = list(
        _poses(on, on.source, line, rest, pull, held, round, settle, slips, waves)
    )
    shape = Shape(swell, waves)
    drawing = [
        find("string").version,
        (on.width, on.height),
        on.fps,
        line,
        swell,
        waves and waves.model_dump(),
        poses,
    ]
    written = cached_layer(
        "string",
        drawing,
        _frames(on, poses, line, shape),
        (on.width, on.height),
        on.fps,
        on.cache / "mattes",
    )
    return f"{colour.movie_filter(written)},format=gray,setpts=N/({on.fps}*TB)"
