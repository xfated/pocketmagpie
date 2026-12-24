import math
from pathlib import Path
from typing import Annotated

from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.effects.base import (
    Fraction,
    RimColour,
    RimWidth,
    TornDepth,
    TornDetail,
    blue_green_red,
    enabled_on,
    looped_still,
)
from pocketmagpie.effects.halftone import Print, print_filters
from pocketmagpie.keys import (
    EASES_THAT_STAY_LISTED,
    FIRST_FREE_REGISTER,
    Ease,
    EaseThatStays,
)
from pocketmagpie.layers import paper as drawing
from pocketmagpie.layers import strips as cutting
from pocketmagpie.order import Seed
from pocketmagpie.transitions.base import (
    Window,
    eased_to_the_end,
    frame_by_time,
    in_whole_frames,
    transition,
)

ARRIVED_BY, ARRIVING_TAKES = 0.7, 0.25
SETTLES_FROM = 0.8
RIM_UNTIL = (SETTLES_FROM, 0.875, 0.95)
SHADOW_UNTIL = 0.9
CLOSED_BY = 0.95
ARRIVED, CLOSED = FIRST_FREE_REGISTER, FIRST_FREE_REGISTER + 1


def _frame_at(on: Window, share: float) -> int:
    return math.ceil(share * max(on.frames - 1, 1))


def _between(on: Window, first: float, stop: float) -> str:
    return enabled_on(range(_frame_at(on, first), _frame_at(on, stop)), on.fps)


def _still(on: Window, path: Path, pixels: str) -> str:
    return (
        f"{colour.movie_filter(path)},format={pixels},{looped_still(on.fps)},"
        f"trim=end_frame={on.frames}"
    )


def _part(on: Window, start: float, lasting: float) -> str:
    share = f"{frame_by_time(on.fps)}/{max(on.frames - 1, 1)}"
    return f"min(1,max(0,({share}-{start:.6f})/{lasting:.6f}))"


def _position(
    on: Window,
    strip: cutting.Strip,
    strips: cutting.Strips,
    start: float,
    ease: Ease,
) -> tuple[str, str]:
    travel = strips.travel if strip.from_below else -strips.travel
    arrived = eased_to_the_end(ease, _part(on, start, ARRIVING_TAKES))
    closed = eased_to_the_end(
        "cubic-in-out", _part(on, SETTLES_FROM, CLOSED_BY - SETTLES_FROM)
    )
    y = (
        f"st({ARRIVED},{arrived});st({CLOSED},{closed});"
        f"{-strips.extended}+({travel:.6f})*(1-ld({ARRIVED}))"
        f"+({strip.rest:.6f})*(1-ld({CLOSED}))"
    )
    return str(strip.left), f"'{y}'"


def _piece(on: Window, strip: cutting.Strip, height: int, number: int) -> list[str]:
    name = f"strips_{number}"
    chains = [f"[{name}_face]crop={strip.width}:{height}:{strip.left}:0[{name}_rim0]"]
    since = 0.0
    for stage, (rim, until) in enumerate(zip(strip.rims, RIM_UNTIL, strict=False)):
        chains.append(f"{_still(on, rim, 'gbrap')}[{name}_core{stage}]")
        chains.append(
            f"[{name}_rim{stage}][{name}_core{stage}]overlay=format=gbrp:"
            f"{_between(on, since, until)}[{name}_rim{stage + 1}]"
        )
        since = until
    chains.append(f"{_still(on, strip.alpha, 'gray')}[{name}_mask]")
    chains.append(f"[{name}_rim{len(strip.rims)}][{name}_mask]alphamerge[{name}_piece]")
    return chains


def _printed(on: Window, made: Print) -> list[str]:
    screened = print_filters(
        made, (on.width, on.height), on.height, on.fps, on.cache, "strips_print"
    )
    return [
        "[strips_next]split[strips_coloured][strips_plain]",
        f"[strips_plain]{screened}[strips_printed]",
        (
            "[strips_coloured][strips_printed]overlay=format=gbrp:"
            f"{_between(on, 0, SETTLES_FROM)}[strips_shown]"
        ),
    ]


@transition(
    examples=[{}, {"count": 2, "print": None, "offset": 0, "rim": 0, "seed": 4}],
    length=1.6,
)
def strips(
    on: Window,
    count: Annotated[
        int, Field(ge=2, le=6, description="How many strips the next shot comes in.")
    ] = 4,
    seed: Annotated[
        Seed,
        Field(description="Another number, another order, other widths and tears."),
    ] = 0,
    print: Annotated[
        Print | None,
        Field(
            description="{size, angle, ink, paper, grey, contrast, detail}: the strips "
            "arrive printed as newsprint and turn to colour as they settle. null "
            "leaves them in colour."
        ),
    ] = Print(),  # noqa: B008
    offset: Annotated[
        float,
        Field(
            ge=0,
            le=0.1,
            description="How far the strips stay out of line until they settle, part "
            "of the height.",
        ),
    ] = 0.016,
    rough: TornDepth = 0.45,
    detail: TornDetail = 0.7,
    rim: RimWidth = 0.007,
    rim_colour: RimColour = "white",
    shadow: Annotated[
        Fraction, Field(description="How dark the soft shadow of each strip is.")
    ] = 0.6,
    ease: Annotated[
        EaseThatStays,
        Field(
            description=f"How each strip slows as it arrives: {EASES_THAT_STAY_LISTED}"
        ),
    ] = "cubic-out",
) -> str:
    """The next shot comes in as upright strips torn from a sheet, from the bottom and the top in turn, one by one, and they settle into the whole shot. Place it with align."""
    cut = cutting.cut_strips(
        drawing.Rip(on.height, rough, detail, rim, seed),
        blue_green_red(rim_colour),
        shadow,
        offset,
        count,
        (on.width, on.height),
        on.fps,
        on.cache,
    )
    chains = ["[b]split[strips_last][strips_next]"]
    if print:
        chains += _printed(on, print)
    else:
        chains.append("[strips_next]null[strips_shown]")
    mirrored = (cut.height - on.height) // 2
    faces = "".join(f"[strips_{number}_face]" for number in range(count))
    chains.append(
        f"[strips_shown]pad=w={on.width}:h={cut.height}:x=0:y={mirrored},"
        f"fillborders=top={mirrored}:bottom={mirrored}:mode=mirror,"
        f"split={count}{faces}"
    )
    under = "a"
    for number, strip in enumerate(cut.lowest_first):
        chains += _piece(on, strip, cut.height, number)
        start = number * (ARRIVED_BY - ARRIVING_TAKES) / (count - 1)
        x, y = _position(on, strip, cut, start, ease)
        if strip.shadow:
            left = strip.left - cut.margin + cut.fall[0]
            down = cut.fall[1] - cut.margin
            chains.append(f"{_still(on, strip.shadow, 'gbrap')}[strips_{number}_shade]")
            chains.append(
                f"[{under}][strips_{number}_shade]overlay=x={left}:y='{y[1:-1]}+({down})'"
                f":eval=frame:format=gbrp:{_between(on, 0, SHADOW_UNTIL)}"
                f"[strips_{number}_shaded]"
            )
            under = f"strips_{number}_shaded"
        chains.append(
            f"[{under}][strips_{number}_piece]overlay=x={x}:y={y}"
            f":eval=frame:format=gbrp[strips_{number}_over]"
        )
        under = f"strips_{number}_over"
    last = max(on.frames - 1, 0)
    chains.append(
        f"[{under}][strips_last]overlay=format=gbrp:"
        f"{enabled_on(range(last, on.frames), on.fps)},{in_whole_frames(on.fps)}"
    )
    return ";".join(chains)
