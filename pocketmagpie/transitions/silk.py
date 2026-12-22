import math
from typing import Annotated

import numpy as np
from pydantic import Field

from pocketmagpie.effects.base import Fraction
from pocketmagpie.layers.planes import Grid, Plane, progress, smooth
from pocketmagpie.layers.warp import Look, Picture, warped
from pocketmagpie.transitions.base import Window, transition

# Picked by eye on 720x1280 travel footage, until it read as hanging cloth. Lengths are parts
# of the height.
THINNEST = 0.0005
BLUR_BELOW_SLACK = (0.08, 0.03, 0.01)
PULL = 2.2
TURNS_FROM, TURNS_UNTIL = 0.36, 0.64
UNEVEN = 0.1
SWAY = 0.03
FOLD_WIDTH = 0.23
SWAYS_PER_SECOND = 0.8


def _slack(at: float) -> float:
    along = abs(2 * at - 1)
    pulled, left = math.pow(along, PULL), math.pow(1 - along, PULL)
    return max(THINNEST, pulled / (pulled + left))


def _blurred_while_stretched(on: Window) -> str:
    slack = [_slack(progress(on, frame)) for frame in range(on.frames)]
    blurs = []
    for limit in BLUR_BELOW_SLACK:
        frames = [frame for frame, left in enumerate(slack) if left < limit]
        if frames:
            when = f"enable='between(n,{frames[0]},{frames[-1]})'"
            blurs.append(f",gblur=sigma=0:sigmaV={0.5 / limit:.2f}:{when}")
    return "".join(blurs)


@transition(
    examples=[
        {},
        {"row": 0.3, "next_row": 0.7, "sway": 0},
        {"folds": 1, "sway": 1},
    ],
    length=1.1,
)
def silk(
    on: Window,
    row: Annotated[
        Fraction,
        Field(
            description="The line of the shot before that is drawn out into threads, "
            "from the top edge. Pick one with several clear colours along it."
        ),
    ] = 0.5,
    next_row: Annotated[
        Fraction,
        Field(description="The line of the next shot that its threads shrink back to."),
    ] = 0.5,
    sway: Annotated[
        Fraction, Field(description="How far the threads sway. 0 keeps them straight.")
    ] = 0.5,
    folds: Annotated[
        Fraction,
        Field(
            description="How strong the light and shadow of the folds are. 0 is flat."
        ),
    ] = 0.5,
) -> str:
    """One line of the shot is drawn out into long threads that hang and sway like silk, change colour, and shrink back into the next shot. Place it with align."""

    def draw(grid: Grid, frame: int) -> Picture:
        at = progress(on, frame)
        x, y = grid.x / on.height, grid.y / on.height
        slack = _slack(at)
        loose = (1 - slack) ** 2
        swing = 2 * math.pi * SWAYS_PER_SECOND * frame / on.fps
        fold = 2 * math.pi * x / FOLD_WIDTH + 1.3 * np.sin(3 * y + swing) + 0.6 * swing
        swaying = np.sin(4.2 * y + swing) + 0.5 * np.sin(9 * y - 1.4 * swing + 5 * x)
        across = loose * on.height * SWAY * sway * (swaying + 0.3 * np.cos(fold))
        lit = 0.6 * folds * loose * np.sin(fold)

        def drawn_out(line: float) -> tuple[Plane, Plane]:
            held = line * on.height
            return grid.x + across, held + (grid.y - held) * slack

        return Picture(
            under=Look("before", *drawn_out(row)),
            over=Look("next", *drawn_out(next_row)),
            over_share=smooth(
                TURNS_FROM, TURNS_UNTIL, at + UNEVEN * loose * np.sin(16 * x + 2)
            ),
            shade=np.maximum(-lit, 0),
            shine=np.maximum(lit, 0) * 0.35,
        )

    threads = warped(on, "silk", [row, next_row, sway, folds], draw)
    return f"{threads}{_blurred_while_stretched(on)}"
