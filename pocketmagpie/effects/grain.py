import math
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

MOST_NOISE = 100
NOISE_SHARE_AT_FILM_SIZE = 0.47
FILM_GRAIN_SIZE = 0.0007
SEED_STEP = 7919
MAX_SEED = 2**31
OPACITIES = ["all_opacity", "c0_opacity", "c1_opacity", "c2_opacity"]
GrainSize = Annotated[float, Field(ge=0.0005, le=0.01)]
MATRIX_SCALE = 1000  # ffmpeg's convolution reads matrix values as whole numbers
MOST_SOFTENED_PIXELS = 1.2


def _plane_and_softening(on: Canvas, size: float) -> tuple[int, int, str, float]:
    sigma = size * min(on.width, on.height)
    drawn_larger_by = max(1, math.ceil(sigma / MOST_SOFTENED_PIXELS))
    sigma /= drawn_larger_by
    taps = [math.exp(-(x**2) / (2 * sigma**2)) for x in (-1, 0, 1)]
    matrix = " ".join(str(round(a * b * MATRIX_SCALE)) for a in taps for b in taps)
    kept = sum(tap**2 for tap in taps) / sum(taps) ** 2
    width, height = (
        math.ceil(side / drawn_larger_by) for side in (on.width, on.height)
    )
    return width, height, matrix, NOISE_SHARE_AT_FILM_SIZE / kept


def _noise_seed(seed: int, first_frame: int) -> int:
    return (seed + first_frame * SEED_STEP) % MAX_SEED


@effect(
    examples=[
        {"amount": 0.5},
        {"amount": 0.8, "size": 0.0015, "colour": True, "seed": 7},
    ],
    version=2,
)
def grain(
    on: Canvas,
    amount: Annotated[
        KeyedFraction, Field(description="0 is none, 1 is strongest.")
    ] = 0.4,
    size: Annotated[
        GrainSize,
        Field(
            description="One grain, as a part of the frame's shorter side, in portrait and landscape alike. The default is about one pixel on a 1080-line frame, as fine as scanned film; a larger size looks like a coarse, fast stock and a draft shows it a little finer."
        ),
    ] = FILM_GRAIN_SIZE,
    colour: Annotated[bool, Field(description="Coloured grain, not grey.")] = False,
    seed: Annotated[int, Field(ge=0, description="The same seed, the same grain.")] = 0,
) -> str:
    """Film grain that changes every frame, the same size in a draft and a final."""
    shown = shown_frames(on)
    if not shown:
        return "null"
    width, height, matrix, noise_share = _plane_and_softening(on, size)
    # blend copies all_opacity into the plane opacities only below 1, so a key to 1 needs them sent after it
    # ffmpeg 6.1 `noise` ignores c0_seed and only takes all_seed; luma alone gives grey grain
    name = f"blend@{on.instance}" if isinstance(amount, list) else "blend"
    sent = sendcmd_prefix(amount, on.fps, shown, name, OPACITIES, UNIT)
    stretch = (
        f",scale={on.width}:{on.height}:flags=bilinear" if width < on.width else ""
    )
    planes = "yuv" if colour else "y"
    strength_of_noise = round(MOST_NOISE * min(1.0, noise_share))
    steepen = (
        ",lut="
        + ":".join(f"{p}='clip((val-128)*{noise_share:.4f}+128,0,255)'" for p in planes)
        if noise_share > 1
        else ""
    )
    strength = (
        f"alls={strength_of_noise}:allf=t+u"
        if colour
        else f"c0s={strength_of_noise}:c0f=t+u"
    )
    soften = "convolution=" + ":".join(f"{n}m='{matrix}'" for n, _ in enumerate(planes))
    noise = (
        f"color=c=gray:s={width}x{height}:r={on.fps},format=yuvj444p"
        f",noise={strength}:all_seed={_noise_seed(seed, shown.start)}"
        f",{soften}{steepen},format=gbrp{stretch}"
        f",{on_reel_time(on, shown)},{sent}{just_before_each_frame(on)}"
    )
    mix = (
        f"{name}=all_mode=overlay:all_opacity={first_value(amount):.6f}:shortest=1:eof_action=pass"
        f":{enabled_on(covered_frames(on), on.fps)}"
    )
    return over_the_shot(noise, "grain", mix)
