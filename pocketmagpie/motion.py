from collections.abc import Sequence
from itertools import groupby, pairwise
from math import ceil, floor
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie.framing import Box, Kind, Subject, subject_kind
from pocketmagpie.state import MotionSettings, Seconds, State

STEP_SECONDS = 0.5
SAME_BOX_OVERLAP = 0.2
SAME_PERSON_HEIGHTS = 2
PART_OF_BOX = 0.8

Move = Literal[
    "static",
    "pan_left",
    "pan_right",
    "tilt_up",
    "tilt_down",
    "push_in",
    "pull_out",
    "jolt",
]
SubjectMove = Literal["left", "right", "up", "down", "closer", "away", "still"]
Rates = NDArray[np.float64]
Middle = tuple[float, float]


class MotionStep(State):
    start: Seconds
    dx: float
    dy: float
    zoom: float
    jitter: float


class StepMove(MotionStep):
    move: Move


class Segment(State):
    start: Seconds
    end: Seconds
    move: Move


class Boundary(State):
    at: Seconds
    from_: Move = Field(alias="from")
    to: Move


class SubjectPath(State):
    subject: SubjectMove
    from_: Middle = Field(alias="from")
    to: Middle


class Movement(State):
    subject: SubjectMove | None = None
    from_: Middle | None = Field(None, alias="from")
    to: Middle | None = None
    camera: tuple[Move, Move] | None = None


class MotionReport(State):
    clip: str
    start: Seconds
    end: Seconds
    segments: list[Segment]
    boundaries: list[Boundary]
    subject: SubjectMove | None
    from_: Middle | None = Field(alias="from")
    to: Middle | None
    steps: list[StepMove] | None = None


def second_steps(rates: Rates, second: int) -> list[MotionStep]:
    if len(rates) == 0:
        return [MotionStep(start=second, dx=0, dy=0, zoom=0, jitter=0)]
    halves = (
        [rates]
        if len(rates) < 2
        else [rates[: len(rates) // 2], rates[len(rates) // 2 :]]
    )
    return [
        _step(second + number * STEP_SECONDS, half)
        for number, half in enumerate(halves)
    ]


def step_move(step: MotionStep, settings: MotionSettings) -> Move:
    if step.jitter >= settings.jolt:
        return "jolt"
    pan = abs(step.dx) / settings.pan
    tilt = abs(step.dy) / settings.pan
    grow = abs(step.zoom) / settings.zoom
    largest = max(pan, tilt, grow)
    if largest < 1:
        return "static"
    if largest == pan:
        return "pan_right" if step.dx < 0 else "pan_left"
    if largest == tilt:
        return "tilt_up" if step.dy > 0 else "tilt_down"
    return "push_in" if step.zoom > 0 else "pull_out"


def steps_between(
    steps: Sequence[MotionStep], start: Seconds, end: Seconds
) -> list[MotionStep]:
    return [s for s in steps if s.start < end and s.start + STEP_SECONDS > start]


def window_edges(
    steps: Sequence[MotionStep], start: Seconds, end: Seconds, settings: MotionSettings
) -> tuple[Move | None, Move | None]:
    inside = steps_between(steps, start, end)
    if not inside:
        return None, None
    return step_move(inside[0], settings), step_move(inside[-1], settings)


def segments_of(
    steps: Sequence[MotionStep],
    settings: MotionSettings,
    start: Seconds,
    end: Seconds,
) -> list[Segment]:
    moves = [(step, step_move(step, settings)) for step in steps]
    return [
        Segment(
            start=round(max(start, group[0][0].start), 3),
            end=round(min(end, group[-1][0].start + STEP_SECONDS), 3),
            move=move,
        )
        for move, each in groupby(moves, key=lambda pair: pair[1])
        for group in [list(each)]
    ]


def boundaries_of(segments: Sequence[Segment]) -> list[Boundary]:
    return [
        Boundary(at=after.start, **{"from": before.move}, to=after.move)
        for before, after in pairwise(segments)
    ]


def subject_path(
    seconds: Sequence[Sequence[Subject]], settings: MotionSettings
) -> SubjectPath | None:
    boxes = _followed_boxes(seconds)
    if boxes is None:
        return None
    first, last = boxes[0], boxes[-1]
    return SubjectPath(
        subject=_move_between(first, last, settings),
        **{"from": _middle(first)},
        to=_middle(last),
    )


def movement_of(
    steps: Sequence[MotionStep],
    subjects: Sequence[Sequence[Subject]],
    settings: MotionSettings,
    start: Seconds,
    end: Seconds,
) -> Movement | None:
    path = subject_path(_seconds_between(subjects, start, end), settings)
    first, last = window_edges(steps, start, end, settings)
    camera = (first, last) if first and last else None
    if path is None and camera is None:
        return None
    known = path.model_dump() if path else {}
    return Movement(**known, camera=camera)


def _seconds_between(
    seconds: Sequence[Sequence[Subject]], start: Seconds, end: Seconds
) -> Sequence[Sequence[Subject]]:
    return seconds[floor(start) : ceil(end)]


def _move_between(first: Box, last: Box, settings: MotionSettings) -> SubjectMove:
    (x, y), (x2, y2) = _exact_middle(first), _exact_middle(last)
    across, down = x2 - x, y2 - y
    if max(abs(across), abs(down)) >= settings.subject_shift:
        if abs(across) >= abs(down):
            return "right" if across > 0 else "left"
        return "down" if down > 0 else "up"
    height, height2 = first[3], last[3]
    if height > 0 and height2 / height >= settings.subject_grow:
        return "closer"
    if height2 > 0 and height / height2 >= settings.subject_grow:
        return "away"
    return "still"


def _exact_middle(box: Box) -> Middle:
    left, top, width, height = box
    return left + width / 2, top + height / 2


def _middle(box: Box) -> Middle:
    x, y = _exact_middle(box)
    return round(x, 1), round(y, 1)


def _followed_boxes(seconds: Sequence[Sequence[Subject]]) -> list[Box] | None:
    kind = subject_kind([list(second) for second in seconds])
    if kind is None:
        return None
    followed: list[Box] = []
    before: list[Box] = []
    for second in seconds:
        boxes = _boxes_of(second, kind)
        if not boxes:
            continue
        if not followed:
            followed.append(max(boxes, key=_area))
        else:
            last = followed[-1]
            nearest = max(boxes, key=lambda box: _overlap(box, last))
            if _overlap(nearest, last) < SAME_BOX_OVERLAP and not (
                kind == "person" and _only_one_each(before, boxes)
            ):
                return None
            followed.append(nearest)
        before = boxes
    return followed if len(followed) > 1 else None


def _boxes_of(subjects: Sequence[Subject], kind: Kind) -> list[Box]:
    boxes = [s.box for s in subjects if s.kind == kind]
    return [box for box in boxes if not any(_is_face_of(box, o) for o in boxes)]


def _is_face_of(box: Box, body: Box) -> bool:
    small = box[3] * SAME_PERSON_HEIGHTS < body[3]
    return small and _shared(box, body) >= PART_OF_BOX * _area(box)


def _only_one_each(before: list[Box], now: list[Box]) -> bool:
    if len(before) != 1 or len(now) != 1:
        return False
    shorter, taller = sorted((before[0][3], now[0][3]))
    return taller <= shorter * SAME_PERSON_HEIGHTS


def _area(box: Box) -> float:
    return box[2] * box[3]


def _shared(one: Box, other: Box) -> float:
    across = min(one[0] + one[2], other[0] + other[2]) - max(one[0], other[0])
    down = min(one[1] + one[3], other[1] + other[3]) - max(one[1], other[1])
    return max(across, 0) * max(down, 0)


def _overlap(one: Box, other: Box) -> float:
    shared = _shared(one, other)
    together = _area(one) + _area(other) - shared
    return shared / together if together else 0


def motion_report(
    clip: str,
    steps: Sequence[MotionStep],
    subjects: Sequence[Sequence[Subject]],
    settings: MotionSettings,
    start: Seconds,
    end: Seconds,
    with_steps: bool,
) -> MotionReport:
    inside = steps_between(steps, start, end)
    found = segments_of(inside, settings, start, end)
    path = subject_path(_seconds_between(subjects, start, end), settings)
    return MotionReport(
        clip=clip,
        start=start,
        end=end,
        segments=found,
        boundaries=boundaries_of(found),
        subject=path.subject if path else None,
        **{"from": path.from_ if path else None},
        to=path.to if path else None,
        steps=[
            StepMove(**step.model_dump(), move=step_move(step, settings))
            for step in inside
        ]
        if with_steps
        else None,
    )


def _step(start: Seconds, rates: Rates) -> MotionStep:
    dx, dy, zoom = rates.mean(axis=0)
    jitter = (
        np.abs(np.diff(rates[:, :2], axis=0)).sum(axis=1).mean()
        if len(rates) > 1
        else 0
    )
    return MotionStep(
        start=start,
        dx=round(float(dx), 4),
        dy=round(float(dy), 4),
        zoom=round(float(zoom), 4),
        jitter=round(float(jitter), 4),
    )
