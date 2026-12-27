import math
from typing import Annotated, Any

from pydantic import AfterValidator, Field, ValidationInfo, field_validator

from pocketmagpie import mattes
from pocketmagpie.effects.base import (
    GRAY_TO_RGB,
    CellGrid,
    Cells,
    Colour,
    Fraction,
    flat_colour,
    rounded_to_cells,
    soft_edge,
)
from pocketmagpie.effects.grid import HALF_SEEN, MINIMUM_HALF_LINE, THIN_LINE
from pocketmagpie.insets import Flash
from pocketmagpie.state import Seconds, State, UserError
from pocketmagpie.transitions.base import Window, transition


class MatteUse(State):
    matte: str
    settings: dict[str, Any] = Field(default_factory=dict, validate_default=True)

    @field_validator("matte")
    @classmethod
    def _known(cls, name: str) -> str:
        try:
            mattes.find(name)
        except UserError as error:
            raise ValueError(str(error)) from None
        return name

    @field_validator("settings")
    @classmethod
    def _checked(cls, settings: dict[str, Any], info: ValidationInfo) -> dict[str, Any]:
        name = info.data.get("matte")
        if not name:
            return settings
        mattes.refuse_outside_an_inset(name)
        checked = mattes.check(name, settings)
        if checked.get("way") == "close" or {"from", "to"} & checked.keys():
            raise ValueError(
                "a reveal must end on the next shot: remove way close, from and to. "
                "Fix: use ease to shape the reveal"
            )
        return checked


class RevealCells(CellGrid):
    lines: bool = Field(
        default=True, description="Thin lines of the grid over the picture."
    )
    line_colour: Colour = Field(
        default="white",
        exclude_if=lambda colour: colour == "white",
        description="Of those lines: white, black or #rrggbb.",
    )


def _refuse_soft_cells(
    cells: RevealCells | None, info: ValidationInfo
) -> RevealCells | None:
    if cells and info.data.get("soft"):
        raise ValueError(
            "soft would be lost when the matte is rounded to cells. "
            "Fix: leave soft out, or leave cells out"
        )
    return cells


def _rounded(cells: RevealCells | None, on: Window) -> str:
    if not cells:
        return ""
    grid = Cells(columns=cells.columns, rows=cells.rows, share=cells.share, hold=0)
    return f",format=gray{rounded_to_cells(grid, (on.width, on.height), on.fps)}"


def _line_pixels(length: int, cells: int, half: float) -> list[tuple[int, int]]:
    def line(at: float) -> tuple[int, int]:
        first = math.floor(at - half) + 1
        return first, max(first + 1, math.ceil(at + half))

    return [line(number * length / cells) for number in range(1, cells)]


def _lines_mask(on: Window, cells: RevealCells) -> str:
    half = max(THIN_LINE * on.height / 2, MINIMUM_HALF_LINE)
    upright = [
        f"x={first}:y=0:w={stop - first}:h={on.height}"
        for first, stop in _line_pixels(on.width, cells.columns, half)
    ]
    level = [
        f"x=0:y={first}:w={on.width}:h={stop - first}"
        for first, stop in _line_pixels(on.height, cells.rows, half)
    ]
    black = f"color=c=black:s={on.width}x{on.height}:r={on.fps:.6f},format=gray"
    return ",".join(
        [
            black,
            "trim=end_frame=1",
            "lut=c0=0",
            *(f"drawbox={place}:color=white:t=fill" for place in upright + level),
            f"lut=c0='gt(val,128)*{round(255 * HALF_SEEN)}'",
            f"loop=loop={on.frames - 1}:size=1",
            f"setpts=N/({on.fps:.6f}*TB)",
            GRAY_TO_RGB,
        ]
    )


def _between_the_ends(on: Window) -> str:
    return f"between(n,1,{on.frames - 2})"


def _lined(on: Window, picture: str, cells: RevealCells | None) -> str:
    if not cells or not cells.lines:
        return picture
    named = f"{on.label}_lines"
    return (
        f"{picture}[{named}_shot];{_lines_mask(on, cells)}[{named}_mask];"
        f"[{named}_shot]split[{named}_under][{named}_painted];"
        f"[{named}_painted]{flat_colour(cells.line_colour)}[{named}_flat];"
        f"[{named}_under][{named}_flat][{named}_mask]maskedmerge="
        f"enable='{_between_the_ends(on)}'"
    )


def _flash_frames(seconds: Seconds, on: Window) -> int:
    return min(max(1, round(seconds * on.fps)), on.frames // 2)


def _flashing(on: Window, flash: Flash, matte: str, flash_frames: int) -> str:
    named = f"{on.label}_flash"
    return (
        f"{matte},split[{named}_early][{named}_late];"
        f"[{named}_early]tpad=stop={flash_frames}:stop_mode=clone[{named}_colour];"
        f"[{named}_late]tpad=start={flash_frames}:color=black[{named}_next];"
        f"[a]split[{named}_under][{named}_painted];"
        f"[{named}_painted]{flat_colour(flash.colour)}[{named}_flat];"
        f"[{named}_under][{named}_flat][{named}_colour]maskedmerge[{named}_shot];"
        f"[{named}_shot][b][{named}_next]maskedmerge"
    )


@transition(
    examples=[
        {"matte": {"matte": "wipe"}},
        {"matte": {"matte": "tiles"}, "flash": {}},
        {
            "matte": {"matte": "shape"},
            "cells": {"columns": 9, "rows": 16},
            "flash": {},
        },
        {
            "matte": {"matte": "shape", "settings": {"shape": "box"}},
            "soft": 0.1,
        },
    ],
    length=0.4,
)
def reveal(
    on: Window,
    matte: Annotated[
        MatteUse,
        Field(description="{matte, settings} of a matte from `pmag transitions`."),
    ],
    soft: Annotated[
        Fraction,
        Field(description="How soft the edge is, as a part of the frame's height."),
    ] = 0,
    flash: Annotated[
        Flash | None,
        Field(
            exclude_if=lambda flash: flash is None,
            description="{colour, seconds}: where the matte turns white it shows this "
            "colour for that long before the next shot, so tiles flash one by one and "
            "a wipe has a coloured edge. {} is white for 0.04 s. At least one frame "
            "and at most half the window.",
        ),
    ] = None,
    cells: Annotated[
        RevealCells | None,
        AfterValidator(_refuse_soft_cells),
        Field(
            exclude_if=lambda cells: cells is None,
            description="{columns, rows, share, lines, line_colour}: rounds the matte to a grid, so a cell "
            "is all next shot once the matte covers that share of it (0.15). The flash "
            "steps with the cells, so a shape matte makes a round stepped ring that "
            "leads the next shot. lines (true) draws thin lines of the grid, in line_colour (white), over the "
            "picture, without which the cells look like loose blocks. Refused with soft.",
        ),
    ] = None,
) -> str:
    """Shows the next shot where a matte is white, over spare footage of both. Place it with align."""
    found = mattes.find(matte.matte)
    flash_frames = _flash_frames(flash.seconds, on) if flash else 0
    matte_window = on._replace(frames=on.frames - flash_frames)
    drawn = found.make(
        matte_window, **dict(found.settings.model_validate(matte.settings))
    )
    finished = f"{drawn}{soft_edge(soft, on.height)}{_rounded(cells, on)},format=gbrp"
    if flash:
        return _lined(on, _flashing(on, flash, finished, flash_frames), cells)
    return _lined(on, f"{finished}[m];[a][b][m]maskedmerge", cells)
