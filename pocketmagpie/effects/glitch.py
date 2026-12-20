import random
from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie import keys
from pocketmagpie.effects.base import Canvas, effect, shown_frames
from pocketmagpie.keys import Key, Keyed

Way = Literal["rows", "columns"]
RATE = Keyed(0.1, 30)
AMOUNT = Keyed(0, 0.5)

# 0.5 * 0.13 * 3840 stays inside the -255..255 that rgbashift accepts
SPLIT_PER_AMOUNT = 0.13
RGBASHIFT_RANGE = 255


def _glitch_frames(
    on: Canvas, rate: float | list[Key], amount: float | list[Key], seed: int
) -> set[int]:
    rate_on = keys.on_frames(rate, on.fps, RATE)
    amount_on = keys.on_frames(amount, on.fps, AMOUNT)
    return {
        frame
        for frame in shown_frames(on)
        if amount_on(frame) > 0
        and random.Random(f"{seed}:{frame}").random() < rate_on(frame) / on.fps
    }


def _slots(strips: int, amount: float) -> int:
    return int(strips / amount)


def _across(on: Canvas, way: Way) -> int:
    return on.height if way == "rows" else on.width


def _slot_start(on: Canvas, way: Way, slot: int, slots: int) -> int:
    return slot * _across(on, way) // slots


def _strip_size(on: Canvas, way: Way, amount: float, strips: int) -> int:
    return max(1, _across(on, way) // _slots(strips, amount))


def _start_axis(way: Way) -> str:
    return "y" if way == "rows" else "x"


def _size_option(way: Way) -> str:
    return "h" if way == "rows" else "w"


def _swap_name(on: Canvas, strip: int) -> str:
    return f"swaprect@{on.instance}s{strip}"


def _swaps(
    on: Canvas, frame: int, seed: int, strips: int, amount: float, way: Way
) -> list[str]:
    slots = _slots(strips, amount)
    axis = _start_axis(way)
    drawn = random.Random(f"{seed}:{frame}:strips").sample(range(slots), 2 * strips)
    commands = []
    for strip in range(strips):
        source, target = drawn[2 * strip : 2 * strip + 2]
        name = _swap_name(on, strip)
        commands += [
            f"{name} {_size_option(way)} {_strip_size(on, way, amount, strips)}",
            f"{name} {axis}1 {_slot_start(on, way, source, slots)}",
            f"{name} {axis}2 {_slot_start(on, way, target, slots)}",
            f"{name} enable 1",
        ]
    return commands


def _split_name(on: Canvas) -> str:
    return f"rgbashift@{on.instance}"


def _split(on: Canvas, frame: int, seed: int, amount: float) -> list[str]:
    way = random.Random(f"{seed}:{frame}:split").choice([-1, 1])
    size = max(1, round(amount * on.width * SPLIT_PER_AMOUNT))
    pixels = way * min(RGBASHIFT_RANGE, size)
    name = _split_name(on)
    return [f"{name} rh {pixels}", f"{name} bh {-pixels}", f"{name} enable 1"]


def _end(on: Canvas, strips: int) -> list[str]:
    names = [_swap_name(on, strip) for strip in range(strips)]
    return [f"{name} enable 0" for name in [*names, _split_name(on)]]


@effect(
    examples=[
        {"rate": 30, "strips": 3, "amount": 0.2},
        {"rate": 8, "strips": 1, "amount": 0.4, "seed": 5},
    ]
)
def glitch(
    on: Canvas,
    rate: Annotated[
        float | list[Key],
        RATE,
        Field(description="Glitches per second, on average."),
    ] = 4,
    strips: Annotated[
        int, Field(ge=1, le=16, description="Strips swapped in one glitch.")
    ] = 4,
    amount: Annotated[
        float | list[Key],
        AMOUNT,
        Field(description="The part of the frame that the strips cover."),
    ] = 0.2,
    seed: Annotated[
        int, Field(ge=0, description="The same seed, the same glitches.")
    ] = 0,
    way: Annotated[
        Way,
        Field(
            description="Strips swapped down the frame (rows) or across it (columns)."
        ),
    ] = "rows",
) -> str:
    """Swap strips of the frame and split its colour, on some frames."""
    shown = shown_frames(on)
    glitched = _glitch_frames(on, rate, amount, seed)
    if not glitched:
        return "null"
    amount_on = keys.on_frames(amount, on.fps, AMOUNT)
    lines = []
    for frame in range(shown.start, shown.stop + 1):
        if frame in glitched:
            size = amount_on(frame)
            commands = [
                *_swaps(on, frame, seed, strips, size, way),
                *_split(on, frame, seed, size),
            ]
        elif frame - 1 in glitched:
            commands = _end(on, strips)
        else:
            continue
        lines.append(f"{(frame - 0.5) / on.fps:.6f} {', '.join(commands)}")
    rect = f"w=1:h={on.height}" if way == "columns" else f"w={on.width}:h=1"
    swaps = ",".join(
        f"{_swap_name(on, strip)}={rect}:x1=0:y1=0:x2=0:y2=0:enable=0"
        for strip in range(strips)
    )
    split = f"{_split_name(on)}=enable=0"
    return f"sendcmd=c='{';'.join(lines)}',{swaps},{split}"
