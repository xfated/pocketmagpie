from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    Canvas,
    Fraction,
    covered_frames,
    effect,
    enabled_on,
    shown_frames,
)

NOISE_STRENGTH = 100
FINE_TIME_BASE = "settb=AVTB"
GrainSize = Annotated[float, Field(ge=0.0005, le=0.01)]


def _plane_size(on: Canvas, size: float) -> tuple[int, int]:
    rows = max(1, round(1 / size))
    return max(1, round(rows * on.width / on.height)), rows


@effect(
    examples=[
        {"amount": 0.5},
        {"amount": 0.8, "size": 0.005, "colour": True, "seed": 7},
    ]
)
def grain(
    on: Canvas,
    amount: Annotated[Fraction, Field(description="0 is none, 1 is strongest.")] = 0.4,
    size: Annotated[
        GrainSize, Field(description="One grain, as a part of the frame's height.")
    ] = 0.003,
    colour: Annotated[bool, Field(description="Coloured grain, not grey.")] = False,
    seed: Annotated[int, Field(ge=0, description="The same seed, the same grain.")] = 0,
) -> str:
    """Film grain that changes every frame, the same size in a draft and a final."""
    shown = shown_frames(on)
    if not shown:
        return "null"
    width, height = _plane_size(on, size)
    just_before_each_frame = 0.01 / on.fps
    # ffmpeg 6.1 `noise` ignores c0_seed and only takes all_seed; luma alone gives grey grain
    noise = (
        f"color=c=gray:s={width}x{height}:r={on.fps},format=yuv444p"
        f",noise=alls={NOISE_STRENGTH}:allf=t+u:all_seed={seed}"
        f"{'' if colour else ',extractplanes=y'},format=gbrp"
        f",scale={on.width}:{on.height}:flags=bilinear"
        f",{FINE_TIME_BASE},setpts=(N+{shown.start})/{on.fps}/TB"
        f"-{just_before_each_frame:.9f}/TB[grain]"
    )
    mix = (
        f"blend=all_mode=overlay:all_opacity={amount:.6f}:shortest=1:eof_action=pass"
        f":{enabled_on(covered_frames(on), on.fps)}"
    )
    return f"null[shot];{noise};[shot][grain]{mix}"
