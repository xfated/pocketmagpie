from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import Fraction
from pocketmagpie.transitions.base import Window, in_whole_frames, transition

# ffmpeg gives the three colours different values when it goes from grey straight to float.
GREY = "format=gray,format=gbrp,format=gbrpf32le"

# Picked by eye on 720x1280 travel footage: a snowy noon to a dusk drive.
MEASURED_WIDTH, BANDS = 90, 12
LEAST_CONTRAST, MOST_CONTRAST = 0.55, 1.5
LIT_BY = 0.68
MELTS_FROM = 0.5
MELT_SPREAD = 0.7


# `blend` counts its frames from 1.
def _eased_over(first: float, last: float, on: Window) -> str:
    along = f"clip(((N-1)/{max(on.frames - 1, 1)}-{first})/{last - first:.6f},0,1)"
    return f"({along}*{along}*(3-2*{along}))"


# ffmpeg's `scale` cuts float colours off at 0 and 1; `zscale` keeps them.
def _drawn_large(on: Window) -> str:
    return f"zscale=w={on.width}:h={on.height}:f=bicubic"


def _measured(shot: str) -> list[str]:
    by_band = f"scale=1:{BANDS}:flags=area"
    return [
        f"[{shot}_small]format=gbrpf32le,split[{shot}_colour][{shot}_grey]",
        f"[{shot}_colour]{by_band}[{shot}_light]",
        (f"[{shot}_grey]{GREY},split=3[{shot}_one][{shot}_two][{shot}_flat]"),
        f"[{shot}_one][{shot}_two]blend=all_mode=multiply,{by_band}[{shot}_squared]",
        f"[{shot}_flat]{by_band}[{shot}_mean]",
        (
            f"[{shot}_squared][{shot}_mean]blend=all_expr='sqrt(max(A-B*B,0))+0.004'"
            f"[{shot}_contrast]"
        ),
    ]


@transition(examples=[{}, {"amount": 0.6}], length=2)
def pass_light(
    on: Window,
    amount: Annotated[
        Fraction,
        Field(
            description="How far the light of the shot moves to that of the next one "
            "before they melt together. 0 is a plain melt."
        ),
    ] = 0.9,
) -> str:
    """The light and colour of the shot slowly turn into those of the next one, height by height, then the next shot melts in, its bright parts first."""
    lit = f"{amount}*{_eased_over(0, LIT_BY, on)}"
    ratio = f"clip(B/A,{LEAST_CONTRAST},{MOST_CONTRAST})"
    melted = _eased_over(MELTS_FROM, 1, on)
    share = f"clip({melted}*{1 + MELT_SPREAD}-(1-A)*{MELT_SPREAD},0,1)"
    small = f"scale={MEASURED_WIDTH}:-2:flags=area"
    return ";".join(
        [
            f"[a]split[a_shot][a_whole];[a_whole]{small}[a_small]",
            f"[b]split[b_shot][b_whole];[b_whole]{small},split[b_small][b_bright]",
            *_measured("a"),
            *_measured("b"),
            "[a_light]split[a_from][a_centre]",
            (
                f"[a_contrast][b_contrast]blend=all_expr='1+({ratio}-1)*{lit}',"
                "split[stretch][stretch_small]"
            ),
            f"[a_from][b_light]blend=all_expr='A+(B-A)*{lit}'[centre]",
            "[a_centre][stretch_small]blend=all_mode=multiply[stretched_centre]",
            "[centre][stretched_centre]blend=all_expr='A-B'[shift]",
            f"[stretch]{_drawn_large(on)}[stretch_large]",
            f"[shift]{_drawn_large(on)}[shift_large]",
            "[a_shot]format=gbrpf32le[a_exact]",
            "[a_exact][stretch_large]blend=all_mode=multiply[stretched]",
            "[stretched][shift_large]blend=all_mode=addition,format=gbrp[lit]",
            f"[b_bright]{GREY},split[bright][bright_again]",
            f"[bright][bright_again]blend=all_expr='{share}',{_drawn_large(on)},format=gbrp[melt]",
            f"[lit][b_shot][melt]maskedmerge,{in_whole_frames(on.fps)}",
        ]
    )
