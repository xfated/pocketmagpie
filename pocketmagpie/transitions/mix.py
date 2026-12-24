from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import LUMA_AS_GREY, Fraction
from pocketmagpie.keys import EASES_THAT_STAY_LISTED, Ease, EaseThatStays, eased
from pocketmagpie.layers.threshold import opened_through
from pocketmagpie.transitions.base import Window, eased_weights, transition

First = Literal["all", "light", "dark"]
SOFT = 0.3
MEDIAN_RADIUS = 16


@transition(
    examples=[
        {},
        {"ease": "cubic-in-out"},
        {"first": "light"},
        {"first": "light", "ignore_details": 0.05},
    ],
    length=0.5,
)
def mix(
    on: Window,
    ease: Annotated[
        EaseThatStays,
        Field(
            description=f"How the blend moves over its length: {EASES_THAT_STAY_LISTED}"
        ),
    ] = "linear",
    first: Annotated[
        First,
        Field(
            exclude_if=lambda first: first == "all",
            description="Which parts of the shot before turn into the next first. "
            "all: the whole picture at once. light: its bright parts, a luma fade. "
            "dark: its dark parts.",
        ),
    ] = "all",
    soft: Annotated[
        Fraction,
        Field(
            exclude_if=lambda soft: soft == SOFT,
            description="With first light or dark: how gradually each pixel turns. "
            "0 is at once.",
        ),
    ] = SOFT,
    ignore_details: Annotated[
        float,
        Field(
            ge=0,
            le=0.2,
            exclude_if=lambda size: size == 0,
            description="With first light or dark: details narrower than this part of "
            "the frame's width turn together with what is around them, such as dark "
            "leaves in a bright opening, which else stay behind as flecks. Large "
            "shapes keep their edges. 0 lets each pixel turn by its own light.",
        ),
    ] = 0,
) -> str:
    """Blends one shot into the next, over spare footage of both. Place it with align."""
    if first != "all":
        return _by_luma(on, ease, first, soft, ignore_details)
    if ease != "linear":
        weights = eased_weights(on, ease, 0, on.frames - 1, on.frames)
        return f"{weights}[m];[a][b][m]maskedmerge"
    # blend truncates to 8 bits, so +0.5 rounds instead.
    # blend counts its frames from 1, so the time is used.
    progress = f"T*{on.fps:.6f}/{on.frames - 1}"
    return f"[a][b]blend=all_expr='A*(1-{progress})+B*{progress}+0.5':shortest=1"


def _without_details(on: Window, size: float) -> str:
    if size == 0:
        return ""
    width = min(on.width, round(MEDIAN_RADIUS / size))
    height = max(1, round(on.height * width / on.width))
    radius = max(1, round(size * width))
    return (
        f",scale={width}:{height}:flags=area,median=radius={radius},"
        f"scale={on.width}:{on.height}:flags=bicubic"
    )


def _by_luma(
    on: Window, ease: Ease, first: First, soft: float, ignore_details: float
) -> str:
    opened = eased(ease, f"N/{max(on.frames - 1, 1)}")
    turns_at = ",negate" if first == "light" else ""
    judged = f"extractplanes=g{_without_details(on, ignore_details)}{turns_at}"
    plane = f"[{on.label}_seen]{LUMA_AS_GREY},{judged},format=gray16le"
    matte = opened_through(
        plane,
        f"clip({opened},0,1)",
        size=(on.width, on.height),
        fps=on.fps,
        frames=on.frames,
        edge=soft,
        label=on.label,
    )
    return (
        f"[a]split[{on.label}_under][{on.label}_seen];{matte},format=gbrp[m];"
        f"[{on.label}_under][b][m]maskedmerge"
    )
