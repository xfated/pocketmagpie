import random
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import Canvas, effect, shown_frames

SPLIT_SHARE = 0.25


def _glitch_frames(on: Canvas, rate: float, seed: int) -> set[int]:
    return {
        frame
        for frame in shown_frames(on)
        if random.Random(f"{seed}:{frame}").random() < rate / on.fps
    }


def _strip_height(on: Canvas, strips: int, amount: float) -> int:
    return max(1, int(amount * on.height / strips))


def _swaps(on: Canvas, frame: int, seed: int, strips: int, height: int) -> list[str]:
    rng = random.Random(f"{seed}:{frame}:strips")
    slots = on.height // height
    commands = []
    for strip in range(strips):
        source, target = rng.sample(range(slots), 2)
        name = f"swaprect@{on.instance}s{strip}"
        commands += [
            f"{name} y1 {source * height}",
            f"{name} y2 {target * height}",
            f"{name} enable 1",
        ]
    return commands


def _split(on: Canvas, frame: int, seed: int, amount: float) -> list[str]:
    way = random.Random(f"{seed}:{frame}:split").choice([-1, 1])
    pixels = way * max(1, round(amount * on.width * SPLIT_SHARE))
    name = f"rgbashift@{on.instance}"
    return [f"{name} rh {pixels}", f"{name} bh {-pixels}", f"{name} enable 1"]


def _end(on: Canvas, strips: int) -> list[str]:
    names = [f"swaprect@{on.instance}s{strip}" for strip in range(strips)]
    return [f"{name} enable 0" for name in [*names, f"rgbashift@{on.instance}"]]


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
    height = _strip_height(on, strips, amount)
    lines = []
    for frame in range(shown.start, shown.stop + 1):
        if frame in glitched:
            commands = [
                *_swaps(on, frame, seed, strips, height),
                *_split(on, frame, seed, amount),
            ]
        elif frame - 1 in glitched:
            commands = _end(on, strips)
        else:
            continue
        lines.append(f"{(frame - 0.5) / on.fps:.6f} {', '.join(commands)}")
    swaps = ",".join(
        f"swaprect@{on.instance}s{strip}=w={on.width}:h={height}"
        f":x1=0:y1=0:x2=0:y2=0:enable=0"
        for strip in range(strips)
    )
    split = f"rgbashift@{on.instance}=enable=0"
    return f"sendcmd=c='{';'.join(lines)}',{swaps},{split}"
