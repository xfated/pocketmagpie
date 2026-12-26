from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import GRAY_TO_RGB, Fraction
from pocketmagpie.transitions.base import Window, in_whole_frames, transition


@transition(
    examples=[{}, {"drift": 0.4, "soft": 1}, {"drift": 0, "soft": 0}],
    length=0.6,
)
def lift(
    on: Window,
    drift: Annotated[
        float,
        Field(
            ge=0,
            le=0.5,
            description="How far both pictures drift down, as a part of the frame's "
            "height.",
        ),
    ] = 0.12,
    soft: Annotated[
        Fraction,
        Field(
            description="The height of the mixed band at the edge, as a part of the "
            "frame's height. The band is narrower near the start and the end."
        ),
    ] = 0.2,
) -> str:
    """Soft lift: the shot before sinks away while the next comes down over it from the top, behind a soft edge. Place it with align."""
    steps = max(1, on.frames - 1)

    def moved(frame: str) -> str:
        return f"st(0,min(1,{frame}/{steps}));st(0,ld(0)*ld(0)*(3-2*ld(0)));"

    # perspective has no `n`, only `on`, which counts its own frames from 1.
    sinking = _shifted_down(f"({moved('(on-1)')}H*{drift:.6f}*ld(0))")
    arriving = _shifted_down(f"({moved('(on-1)')}-H*{drift:.6f}*(1-ld(0)))")
    return (
        f"[a]{sinking}[sinking];[b]{arriving}[arriving];"
        f"{_edge(on, moved('N'), drift, soft)}[edge];"
        f"[sinking][arriving][edge]maskedmerge,{in_whole_frames(on.fps)}"
    )


def _shifted_down(offset: str) -> str:
    top, bottom = f"-{offset}", f"H-{offset}"
    return (
        f"perspective=eval=frame:interpolation=cubic:x0=0:y0='{top}':x1=W:y1='{top}'"
        f":x2=0:y2='{bottom}':x3=W:y3='{bottom}'"
    )


def _edge(on: Window, moved: str, drift: float, soft: float) -> str:
    # The band may not reach past the lower end of the arriving picture, which is
    # (1 - drift) * (1 - moved) of the height below the band's top.
    band = f"H*min(min({soft:.6f},ld(0)),{1 - drift:.6f}*(1-ld(0)))"
    share = (
        f"{moved}st(1,{band});"
        "st(2,clip((H*ld(0)+ld(1)-Y-0.5)/max(ld(1),0.000001),0,1));"
        "255*ld(2)*ld(2)*(3-2*ld(2))+0.5"
    )
    return (
        f"color=c=black:s=1x{on.height}:r={on.fps:.6f},format=gray,"
        f"trim=end_frame={on.frames},geq=lum='{share}',"
        f"scale={on.width}:{on.height}:flags=neighbor,{GRAY_TO_RGB}"
    )
