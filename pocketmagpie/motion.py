from collections.abc import Sequence
from itertools import groupby, pairwise
from math import ceil, floor
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie.framing import Box, Subject
from pocketmagpie.state import MotionSettings, Seconds, State

STEP_SECONDS = 0.5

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


class MotionReport(State):
    clip: str
    start: Seconds
    end: Seconds
    segments: list[Segment]
    boundaries: list[Boundary]
    subject: SubjectMove | None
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


def subject_move(
    seconds: Sequence[Sequence[Subject]], settings: MotionSettings
) -> SubjectMove | None:
    boxes = [main_box(second) for second in seconds]
    present = [box for box in boxes if box]
    if not present or len(present) * 2 < len(boxes):
        return None
    (left, top, width, height), (left2, top2, width2, height2) = present[0], present[-1]
    across = (left2 + width2 / 2) - (left + width / 2)
    down = (top2 + height2 / 2) - (top + height / 2)
    if max(abs(across), abs(down)) >= settings.subject_shift:
        if abs(across) >= abs(down):
            return "right" if across > 0 else "left"
        return "down" if down > 0 else "up"
    if height > 0 and height2 / height >= settings.subject_grow:
        return "closer"
    if height2 > 0 and height / height2 >= settings.subject_grow:
        return "away"
    return "still"


def main_subject(subjects: Sequence[Subject]) -> Subject | None:
    for kind in ("person", "object"):
        found = [s for s in subjects if s.kind == kind]
        if found:
            return max(found, key=lambda s: s.box[2] * s.box[3])
    return None


def main_box(subjects: Sequence[Subject]) -> Box | None:
    main = main_subject(subjects)
    return main.box if main else None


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
    seconds = subjects[floor(start) : ceil(end)]
    return MotionReport(
        clip=clip,
        start=start,
        end=end,
        segments=found,
        boundaries=boundaries_of(found),
        subject=subject_move(seconds, settings),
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
