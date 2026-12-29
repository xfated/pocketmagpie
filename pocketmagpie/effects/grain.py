import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    OPACITIES,
    Canvas,
    KeyedFraction,
    covered_frames,
    effect,
    enabled_while_covered,
    just_before_each_frame,
    on_reel_time,
    over_the_shot,
    shown_frames,
)
from pocketmagpie.keys import UNIT, first_value, sendcmd_prefix

MOST_NOISE = 100
GAIN_AT_FILM_SIZE = 0.47
FILM_GRAIN_SIZE = 0.0014
SEED_STEP = 7919
MAX_SEED = 2**31
GrainSize = Annotated[float, Field(ge=0.0005, le=0.01)]
MATRIX_SCALE = 1000  # ffmpeg's convolution reads matrix values as whole numbers
MOST_SOFTENED_PIXELS = 1.2


def _plane_and_softening(on: Canvas, size: float) -> tuple[int, int, str, float]:
    sigma = size * min(on.width, on.height) / 2
    drawn_larger_by = max(1, math.ceil(sigma / MOST_SOFTENED_PIXELS))
    sigma /= drawn_larger_by
    taps = [math.exp(-(x**2) / (2 * sigma**2)) for x in (-1, 0, 1)]
    matrix = " ".join(str(round(a * b * MATRIX_SCALE)) for a in taps for b in taps)
    kept = sum(tap**2 for tap in taps) / sum(taps) ** 2
    width, height = (
        math.ceil(side / drawn_larger_by) for side in (on.width, on.height)
    )
    return width, height, matrix, GAIN_AT_FILM_SIZE / kept


def _noise_seed(seed: int, first_frame: int) -> int:
    return (seed + first_frame * SEED_STEP) % MAX_SEED


@effect(
    examples=[
        {"amount": 0.5},
        {"amount": 0.8, "size": 0.003, "colour": True, "seed": 7},
    ],
    version=2,
    needs_reel_time=True,
)
def grain(
    on: Canvas,
    amount: Annotated[
        KeyedFraction, Field(description="0 is none, 1 is strongest.")
    ] = 0.4,
    size: Annotated[
        GrainSize,
        Field(
            description="One grain, as a part of the frame's shorter side. The default is as fine as scanned film; a larger size looks like a coarse, fast stock."
        ),
    ] = FILM_GRAIN_SIZE,
    colour: Annotated[bool, Field(description="Coloured grain, not grey.")] = False,
    seed: Annotated[int, Field(ge=0, description="The same seed, the same grain.")] = 0,
) -> str:
    """Film grain that changes every frame, the same size in a draft and a final."""
    shown = shown_frames(on)
    if not shown:
        return "null"
    width, height, matrix, gain = _plane_and_softening(on, size)
    # ffmpeg 6.1 `noise` ignores c0_seed and only takes all_seed; luma alone gives grey grain
    name = f"blend@{on.instance}" if isinstance(amount, list) else "blend"
    sent = sendcmd_prefix(amount, on.fps, shown, name, OPACITIES, UNIT)
    planes = "yuv" if colour else "y"
    strength = f"alls={MOST_NOISE}:allf=t+u" if colour else f"c0s={MOST_NOISE}:c0f=t+u"
    steepen = "lut=" + ":".join(
        f"{p}='clip((val-128)*{gain:.4f}+128,0,255)'" for p in planes
    )
    soften = "convolution=" + ":".join(f"{n}m='{matrix}'" for n in range(len(planes)))
    enlarge = (
        f",scale={on.width}:{on.height}:flags=bilinear" if width < on.width else ""
    )
    noise_from = shown.start
    if on.whole_shot_from is not None:
        noise_from = max(on.whole_shot_from, covered_frames(on).start)
    skipped = shown.start - noise_from
    skip = f",trim=start_frame={skipped}" if skipped else ""
    noise = (
        f"color=c=gray:s={width}x{height}:r={on.fps},format=yuvj444p"
        f",noise={strength}:all_seed={_noise_seed(seed, noise_from)}{skip}"
        f",{soften},{steepen},format=gbrp{enlarge}"
        f",{on_reel_time(on, shown)},{sent}{just_before_each_frame(on)}"
    )
    mix = (
        f"{name}=all_mode=overlay:all_opacity={first_value(amount):.6f}:shortest=1:eof_action=pass"
        f":{enabled_while_covered(on)}"
    )
    return over_the_shot(noise, "grain", mix)
