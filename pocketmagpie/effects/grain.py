from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    Canvas,
    KeyedFraction,
    covered_frames,
    effect,
    enabled_on,
    just_before_each_frame,
    on_reel_time,
    over_the_shot,
    shown_frames,
)
from pocketmagpie.keys import UNIT, first_value, sendcmd_prefix

NOISE_STRENGTH = 100
SEED_STEP = 7919
MAX_SEED = 2**31
OPACITIES = ["all_opacity", "c0_opacity", "c1_opacity", "c2_opacity"]
GrainSize = Annotated[float, Field(ge=0.0005, le=0.01)]


def _plane_size(on: Canvas, size: float) -> tuple[int, int]:
    rows = max(1, round(1 / size))
    return max(1, round(rows * on.width / on.height)), rows


def _noise_seed(seed: int, first_frame: int) -> int:
    return (seed + first_frame * SEED_STEP) % MAX_SEED


@effect(
    examples=[
        {"amount": 0.5},
        {"amount": 0.8, "size": 0.005, "colour": True, "seed": 7},
    ]
)
def grain(
    on: Canvas,
    amount: Annotated[
        KeyedFraction, Field(description="0 is none, 1 is strongest.")
    ] = 0.4,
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
    # blend copies all_opacity into the plane opacities only below 1, so a key to 1 needs them sent after it
    # ffmpeg 6.1 `noise` ignores c0_seed and only takes all_seed; luma alone gives grey grain
    name = f"blend@{on.instance}" if isinstance(amount, list) else "blend"
    sent = sendcmd_prefix(amount, on.fps, shown, name, OPACITIES, UNIT)
    noise = (
        f"color=c=gray:s={width}x{height}:r={on.fps},format=yuvj444p"
        f",noise=alls={NOISE_STRENGTH}:allf=t+u:all_seed={_noise_seed(seed, shown.start)}"
        f"{'' if colour else ',extractplanes=y'},format=gbrp"
        f",scale={on.width}:{on.height}:flags=bilinear"
        f",{on_reel_time(on, shown)},{sent}{just_before_each_frame(on)}"
    )
    mix = (
        f"{name}=all_mode=overlay:all_opacity={first_value(amount):.6f}:shortest=1:eof_action=pass"
        f":{enabled_on(covered_frames(on), on.fps)}"
    )
    return over_the_shot(noise, "grain", mix)
