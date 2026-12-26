from collections.abc import Callable
from typing import Annotated

from pydantic import Field

from pocketmagpie.colour import DISPLAY_GAMMA
from pocketmagpie.effects.base import Colour, colour_channels
from pocketmagpie.keys import eased_value, sendcmd_script
from pocketmagpie.state import UserError
from pocketmagpie.transitions.base import Window, cut_frame, transition
from pocketmagpie.transitions.cut import JOIN

# WCAG 2.3.1 allows at most three flashes in a second.
MOST_FLASHES_IN_A_SECOND = 3


@transition(
    examples=[{}, {"dark": 6, "colour": "#101840"}, {"flicker": 2}],
    needs_overlap=False,
    length=0.6,
)
def lights(
    on: Window,
    dark: Annotated[
        float,
        Field(
            ge=0.5,
            le=6,
            description="How many stops of light both shots lose by the cut.",
        ),
    ] = 3.5,
    colour: Annotated[
        Colour,
        Field(description="The tint of the darkness. black is no tint."),
    ] = "black",
    flicker: Annotated[
        int,
        Field(
            ge=0,
            le=3,
            description="How many times the light blinks as it comes on over the next "
            "shot. More than 3 flashes in a second are refused.",
        ),
    ] = 0,
) -> str:
    """The light of the shot goes out and the next shot lights up out of the dark. It changes exposure, so bright parts stay longest and come first."""
    here = cut_frame(on.frames)
    rising = on.frames - here
    blinks = _blinks(flicker, rising)
    _refuse_flashing(blinks, rising, on.fps)

    def going_out(frame: int) -> float:
        return dark * frame / max(1, here - 1)

    def coming_on(frame: int) -> float:
        if any(frame in blink for blink in blinks):
            return dark
        risen = 1 - (rising - 1 - frame) / max(1, rising - 1)
        return dark * (1 - eased_value("cubic-out", risen))

    before = _exposed(on, "out", range(here), going_out, colour)
    after = _exposed(on, "in", range(rising), coming_on, colour)
    return (
        f"[a]trim=end_frame={here},setpts=PTS-STARTPTS,{before}[x];"
        f"[b]trim=start_frame={here},setpts=PTS-STARTPTS,{after}[y];"
        f"[x][y]{JOIN}"
    )


def _blinks(count: int, rising: int) -> list[range]:
    lit_from_frame, parts = 1, 2 * count + 1
    share = (rising - lit_from_frame) / parts
    if count and share < 1:
        raise UserError(
            f"lights has no room for flicker {count} in {rising} frames after the cut. "
            "Fix: a longer length or less flicker"
        )
    return [
        range(
            lit_from_frame + round(share * (2 * number - 1)),
            lit_from_frame + round(share * 2 * number),
        )
        for number in range(1, count + 1)
    ]


def _refuse_flashing(blinks: list[range], rising: int, fps: float) -> None:
    flashes = [0, *(blink.stop for blink in blinks)]
    too_close = any(
        later - earlier < fps
        for earlier, later in zip(
            flashes, flashes[MOST_FLASHES_IN_A_SECOND:], strict=False
        )
    )
    if too_close:
        raise UserError(
            f"lights with flicker {len(blinks)} flashes more than "
            f"{MOST_FLASHES_IN_A_SECOND} times in a second. "
            "Fix: less flicker or a longer length"
        )


def _exposed(
    on: Window,
    side: str,
    frames: range,
    stops_on: Callable[[int], float],
    colour: str,
) -> str:
    target = f"colorlevels@{on.label}_lights_{side}"
    tint = [level / 255 for level in colour_channels(colour)]

    def levels_on(frame: int) -> dict[str, float]:
        gain = 2 ** (-stops_on(frame) / DISPLAY_GAMMA)
        found = {}
        for plane, level in zip("rgb", tint, strict=True):
            found[f"{plane}omin"] = (1 - gain) * level
            found[f"{plane}omax"] = gain + (1 - gain) * level
        return found

    first = ":".join(
        f"{option}={value:.6f}" for option, value in levels_on(frames.start).items()
    )
    script = sendcmd_script(frames, on.fps, target, levels_on)
    return f"sendcmd=c='{script}',{target}={first}"
