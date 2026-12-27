from collections.abc import Iterable, Sequence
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


def _overlap(one: range, other: range) -> bool:
    return max(one.start, other.start) < min(one.stop, other.stop)


def _without(frames: range, covered: Iterable[range]) -> list[range]:
    left = [frames]
    for cover in covered:
        left = [
            part
            for each in left
            for part in (
                range(each.start, min(each.stop, cover.start)),
                range(max(each.start, cover.stop), each.stop),
            )
            if part
        ]
    return left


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
    cut_short: dict[int, range]
    added: list[Stretch]

    def of_the_laid(
        self, laid: list[dict[str, Any]], fps: float
    ) -> list[dict[str, Any]]:
        return [
            each | {"to": round(self.cut_short[number].stop / fps, 6)}
            if number in self.cut_short
            else each
            for number, each in enumerate(laid)
            if number not in self.taken_out
        ]


def unbroken(
    kept: dict[int, Stretch], wanted: Sequence[Stretch], taken_out: set[int]
) -> tuple[set[int], list[Stretch]]:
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
    return gone, added


def drawn_once(
    shown: Sequence[Use],
    maker: MadeBy,
    wanted: Sequence[Stretch],
    taken_out: set[int],
    fps: float,
) -> Relined:
    others: tuple[MadeBy, ...] = ("join", "pop")
    laid = {
        number: (made_by, stretch)
        for made_by in others
        for number, stretch in made_lines(shown, made_by, fps).items()
        if number not in taken_out
    }
    uncovered = [
        Stretch(part, new.settings)
        for new in wanted
        for part in _without(
            new.frames,
            [
                old.frames
                for made_by, old in laid.values()
                if made_by != maker and old.settings == new.settings
            ],
        )
    ]
    existing = {number: stretch for number, (_, stretch) in laid.items()}
    return _one_grid_at_a_time(existing, uncovered, taken_out)


def _one_grid_at_a_time(
    existing: dict[int, Stretch], new: Sequence[Stretch], taken_out: set[int]
) -> Relined:
    gone = set(taken_out)
    cut_short: dict[int, range] = {}
    added: list[Stretch] = []
    for stretch in sorted(new, key=lambda each: each.frames.start):
        frames, settings = stretch
        if added and added[-1].settings != settings:
            added[-1] = _ended_at(added[-1], frames.start)
        for number, old in existing.items():
            left = cut_short.get(number, old.frames)
            if old.settings == settings or not _overlap(left, frames):
                continue
            if left.start <= frames.start:
                cut_short[number] = range(left.start, frames.start)
            else:
                frames = range(frames.start, left.start)
        added.append(Stretch(frames, settings))
    gone.update(number for number, left in cut_short.items() if not left)
    return Relined(
        gone,
        {number: left for number, left in cut_short.items() if left},
        [each for each in added if each.frames],
    )


def _ended_at(stretch: Stretch, frame: int) -> Stretch:
    return Stretch(
        range(stretch.frames.start, min(stretch.frames.stop, frame)), stretch.settings
    )
