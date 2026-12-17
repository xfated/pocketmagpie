import random
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import Canvas, effect, shown_frames

# 0.5 * 0.13 * 3840 stays inside the -255..255 that rgbashift accepts
SPLIT_PER_AMOUNT = 0.13
RGBASHIFT_RANGE = 255


def _glitch_frames(on: Canvas, rate: float, seed: int) -> set[int]:
    return {
        frame
        for frame in shown_frames(on)
        if random.Random(f"{seed}:{frame}").random() < rate / on.fps
    }


def _slots(strips: int, amount: float) -> int:
    return int(strips / amount)


def _slot_rows(on: Canvas, slot: int, slots: int) -> int:
    return slot * on.height // slots


def _swap_name(on: Canvas, strip: int) -> str:
    return f"swaprect@{on.instance}s{strip}"


def _swaps(on: Canvas, frame: int, seed: int, strips: int, amount: float) -> list[str]:
    slots = _slots(strips, amount)
    drawn = random.Random(f"{seed}:{frame}:strips").sample(range(slots), 2 * strips)
    commands = []
    for strip in range(strips):
        source, target = drawn[2 * strip : 2 * strip + 2]
        name = _swap_name(on, strip)
        commands += [
            f"{name} y1 {_slot_rows(on, source, slots)}",
            f"{name} y2 {_slot_rows(on, target, slots)}",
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
        float, Field(ge=0.1, le=30, description="Glitches per second, on average.")
    ] = 4,
    strips: Annotated[
        int, Field(ge=1, le=16, description="Strips swapped in one glitch.")
    ] = 4,
    amount: Annotated[
        float,
        Field(ge=0, le=0.5, description="The part of the frame that the strips cover."),
    ] = 0.2,
    seed: Annotated[
        int, Field(ge=0, description="The same seed, the same glitches.")
    ] = 0,
) -> str:
    """Swap strips of the frame and split its colour, on some frames."""
    shown = shown_frames(on)
    glitched = _glitch_frames(on, rate, seed)
    if not glitched or not amount:
        return "null"
    height = max(1, on.height // _slots(strips, amount))
    lines = []
    for frame in range(shown.start, shown.stop + 1):
        if frame in glitched:
            commands = [
                *_swaps(on, frame, seed, strips, amount),
                *_split(on, frame, seed, amount),
            ]
        elif frame - 1 in glitched:
            commands = _end(on, strips)
        else:
            continue
        lines.append(f"{(frame - 0.5) / on.fps:.6f} {', '.join(commands)}")
    swaps = ",".join(
        f"{_swap_name(on, strip)}=w={on.width}:h={height}:x1=0:y1=0:x2=0:y2=0:enable=0"
        for strip in range(strips)
    )
    split = f"{_split_name(on)}=enable=0"
    return f"sendcmd=c='{';'.join(lines)}',{swaps},{split}"
