from collections.abc import Sequence
from typing import Any, NamedTuple

from pocketmagpie import effects
from pocketmagpie.effects.base import MOST_CELLS_ON_A_SIDE, MadeBy, Use
from pocketmagpie.effects.grid import HALF_SEEN, THIN_LINE
from pocketmagpie.state import Seconds, UserError, frame_at

AROUND_SECONDS = 0.3


class Stretch(NamedTuple):
    frames: range
    settings: dict[str, Any]

    def touches(self, other: "Stretch") -> bool:
        return (
            self.settings == other.settings
            and self.frames.start <= other.frames.stop
            and other.frames.start <= self.frames.stop
        )

    def joined(self, other: "Stretch") -> "Stretch":
        first = min(self.frames.start, other.frames.start)
        stop = max(self.frames.stop, other.frames.stop)
        return Stretch(range(first, stop), self.settings)


class Lines(NamedTuple):
    settings: dict[str, Any] | None
    around: Seconds
    warnings: list[str]

    def over(
        self, first: int, last: int, shown_to: int, within: range, fps: float
    ) -> Stretch | None:
        if not self.settings:
            return None
        around = frame_at(self.around, fps)
        start = max(within.start, first - around)
        stop = min(within.stop, max(last + around, shown_to))
        return Stretch(range(start, stop), self.settings)


def lines_of(
    grid: tuple[int, int] | None, asked: bool | None, colour: str, around: Seconds
) -> Lines:
    if around < 0:
        raise UserError("--lines-around can't be below 0. Fix: give seconds, such as 0")
    if asked is False or (grid is None and asked is None):
        return Lines(None, around, [])
    if grid is None:
        raise UserError(
            "--lines draws the lines of a grid, and these pieces are none. Fix: use "
            "--pieces grid:8, or objects with --cells, or leave out --lines"
        )
    if max(grid) > MOST_CELLS_ON_A_SIDE:
        too_fine = f"at most {MOST_CELLS_ON_A_SIDE} cells a side can be lined"
        if asked:
            raise UserError(f"--lines: {too_fine}. Fix: a coarser grid")
        return Lines(None, around, [f"No grid lines: {too_fine}."])
    return Lines(_settings(grid, colour), around, [])


def _settings(grid: tuple[int, int], colour: str) -> dict[str, Any]:
    columns, rows = grid
    wanted = {
        "columns": columns,
        "rows": rows,
        "outer": False,
        "line": THIN_LINE,
        "colour": colour,
        "opacity": HALF_SEEN,
    }
    try:
        return effects.check("grid", wanted)
    except ValueError:
        raise UserError(
            f"--line-colour {colour!r} can't be used. Fix: white, black or #rrggbb"
        ) from None


def made_lines(shown: Sequence[Use], maker: MadeBy, fps: float) -> dict[int, Stretch]:
    return {
        number: Stretch(
            range(frame_at(use.from_, fps), frame_at(use.to, fps)), use.settings
        )
        for number, use in enumerate(shown)
        if use.made_by == maker and use.effect == "grid"
    }


def effect_of(stretch: Stretch, maker: MadeBy, fps: float) -> dict[str, Any]:
    return {
        "effect": "grid",
        "from": round(stretch.frames.start / fps, 6),
        "to": round(stretch.frames.stop / fps, 6),
        "settings": stretch.settings,
        "made_by": maker,
    }


class Relined(NamedTuple):
    taken_out: set[int]
    added: list[Stretch]


def unbroken(
    kept: dict[int, Stretch], wanted: Sequence[Stretch], taken_out: set[int]
) -> Relined:
    added: list[Stretch] = []
    gone = set(taken_out)
    for stretch in wanted:
        while True:
            beside = [
                n for n, each in kept.items() if n not in gone and each.touches(stretch)
            ]
            merged = [each for each in added if each.touches(stretch)]
            if not beside and not merged:
                break
            for each in [*(kept[n] for n in beside), *merged]:
                stretch = stretch.joined(each)
            gone.update(beside)
            added = [each for each in added if each not in merged]
        added.append(stretch)
    return Relined(gone, added)
