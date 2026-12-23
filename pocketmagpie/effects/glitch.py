import random
from collections.abc import Callable
from typing import Annotated, Literal, NamedTuple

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


class Direction(NamedTuple):
    start_axis: str
    size_option: str
    across: Callable[[Canvas], int]
    rect: Callable[[Canvas], str]


DIRECTIONS: dict[Way, Direction] = {
    "rows": Direction("y", "h", lambda on: on.height, lambda on: f"w={on.width}:h=1"),
    "columns": Direction(
        "x", "w", lambda on: on.width, lambda on: f"w=1:h={on.height}"
    ),
}


def _glitch_frames(
    on: Canvas, rate: float | list[Key], amount_on: Callable[[int], float], seed: int
) -> set[int]:
    rate_on = keys.on_frames(rate, on.fps, RATE)
    return {
        frame
        for frame in shown_frames(on)
        if amount_on(frame) > 0
        and random.Random(f"{seed}:{frame}").random() < rate_on(frame) / on.fps
    }


def _swap_name(on: Canvas, strip: int) -> str:
    return f"swaprect@{on.instance}s{strip}"


def _swaps(
    on: Canvas, frame: int, seed: int, strips: int, amount: float, way: Way
) -> list[str]:
    direction = DIRECTIONS[way]
    across = direction.across(on)
    slots = int(strips / amount)
    size = max(1, across // slots)
    drawn = random.Random(f"{seed}:{frame}:strips").sample(range(slots), 2 * strips)
    commands = []
    for strip in range(strips):
        source, target = drawn[2 * strip : 2 * strip + 2]
        name = _swap_name(on, strip)
        commands += [
            f"{name} {direction.size_option} {size}",
            f"{name} {direction.start_axis}1 {source * across // slots}",
            f"{name} {direction.start_axis}2 {target * across // slots}",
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
    ],
    version=2,
    by_reel_frame=True,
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
    amount_on = keys.on_frames(amount, on.fps, AMOUNT)
    glitched = _glitch_frames(on, rate, amount_on, seed)
    if not glitched:
        return "null"
    lines = []
    for frame in range(shown.start, shown.stop + 1):
        if frame in glitched:
            covered = amount_on(frame)
            commands = [
                *_swaps(on, frame, seed, strips, covered, way),
                *_split(on, frame, seed, covered),
            ]
        elif frame - 1 in glitched:
            commands = _end(on, strips)
        else:
            continue
        at = keys.command_time(frame, on.fps)
        lines.append(f"{at:.6f} {', '.join(commands)}")
    rect = DIRECTIONS[way].rect(on)
    swaps = ",".join(
        f"{_swap_name(on, strip)}={rect}:x1=0:y1=0:x2=0:y2=0:enable=0"
        for strip in range(strips)
    )
    split = f"{_split_name(on)}=enable=0"
    return f"sendcmd=c='{';'.join(lines)}',{swaps},{split}"
