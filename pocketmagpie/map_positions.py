from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import Field

from pocketmagpie import effects
from pocketmagpie.assemble import load_revision
from pocketmagpie.effects.base import held_frames
from pocketmagpie.effects.map import view_stops
from pocketmagpie.effects.shape import POSITION
from pocketmagpie.layers.map_view import on_screen, view_on_frame
from pocketmagpie.object_keys import (
    POSITION_DIGITS,
    Span,
    outside_spans,
    thinned,
    time_in_span,
)
from pocketmagpie.places import GivenPlace, Spot, spot
from pocketmagpie.presets import presets
from pocketmagpie.render import PlannedSize, planned_sizes
from pocketmagpie.state import Folder, Seconds, State, UserError

TOLERANCE = 0.002
NOTE = (
    "Formats crop differently, and one effects list serves every format: set the "
    "project to one format (pmag set formats=...), then paste its own numbers and render."
)


class PositionKey(State):
    at: Seconds
    value: float
    ease: Literal["hold"] | None = Field(default=None, exclude_if=lambda ease: not ease)


class PlacedPlace(State):
    place: str
    x: float | list[PositionKey]
    y: float | list[PositionKey]
    outside: list[Span]


class MapPositions(State):
    effect: int
    from_: Seconds = Field(alias="from")
    to: Seconds
    formats: dict[str, list[PlacedPlace]]
    note: str = NOTE


def _places_of(settings: Any) -> list[Spot]:
    named: list[str | GivenPlace] = [*settings.show]
    for view in settings.views or []:
        named += view.show
    named += [each.region for each in settings.highlight]
    for route in settings.routes:
        named += route.through
    named += [pin.place for pin in settings.pins]
    found = dict.fromkeys(spot(each) for each in named)
    return list(found)


def _keys(
    values: np.ndarray, frames: list[int], fps: float, span: Span, stepped: bool
) -> list[list[PositionKey]]:
    if stepped:
        kept = [0, *(np.flatnonzero((np.diff(values, axis=0) != 0).any(axis=1)) + 1)]
    else:
        kept = thinned(values, TOLERANCE)
    return [
        [
            PositionKey(
                at=time_in_span(frames[n], fps, span),
                value=float(values[n, axis]),
                ease="hold" if stepped else None,
            )
            for n in kept
        ]
        for axis in (0, 1)
    ]


def _of_format(
    settings: Any, planned: PlannedSize, fps: float, span: Span
) -> list[PlacedPlace]:
    size = planned.width, planned.height
    stops = view_stops(
        settings.show,
        settings.views,
        settings.margin,
        settings.closest,
        planned.width / planned.height,
    )
    on = effects.Canvas(*size, fps, *span, Path(), 0, 0, "")
    held = held_frames(on, settings.motion_fps)
    if not held:
        raise UserError("The map is shorter than one frame. Fix: give it more time")
    frames = list(effects.frames_between(*span, fps))
    views = [view_on_frame(stops, fps, frame) for frame in held]
    stepped = held != frames
    found = []
    for each in _places_of(settings):
        shown = np.array([on_screen(view, each.point, size) for view in views])
        shown = (shown / size).round(POSITION_DIGITS)
        placed = np.clip(shown, POSITION.low, POSITION.high)
        x: float | list[PositionKey]
        y: float | list[PositionKey]
        if (placed == placed[0]).all():
            x, y = float(placed[0, 0]), float(placed[0, 1])
        else:
            x, y = _keys(placed, frames, fps, span, stepped)
        outside = outside_spans(shown, range(frames[0], frames[-1] + 1), fps, span)
        found.append(PlacedPlace(place=each.label, x=x, y=y, outside=outside))
    return found


def map_positions(folder: Folder, number: int) -> MapPositions:
    cut = load_revision(folder)
    maps_in_cut = [n for n, use in enumerate(cut.effects, 1) if use.effect == "map"]
    if number not in maps_in_cut:
        listed = ", ".join(map(str, maps_in_cut))
        raise UserError(
            f"Effect {number} is not a map. Fix: "
            + (
                f"give the number of a map effect: {listed}"
                if listed
                else "add a map effect with pmag build"
            )
        )
    use = cut.effects[number - 1]
    settings = effects.find("map").settings.model_validate(use.settings)
    found = presets(folder)
    formats = {
        planned.format: _of_format(
            settings, planned, found.formats[planned.format].fps, (use.from_, use.to)
        )
        for planned in planned_sizes(folder, final=True)
    }
    return MapPositions.model_validate(
        {"effect": number, "from": use.from_, "to": use.to, "formats": formats}
    )
