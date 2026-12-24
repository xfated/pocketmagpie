from typing import Annotated, Any

from pydantic import Field

from pocketmagpie.insets import Inset
from pocketmagpie.mattes.base import matte, refuse_pacing
from pocketmagpie.tones import Degrees, Level, Tones, picked_filter
from pocketmagpie.transitions.base import Window


def _picks_something(settings: dict[str, Any]) -> None:
    refuse_pacing(settings, "The tones matte follows the picture")
    Tones.model_validate({name: settings[name] for name in Tones.model_fields})


def _cells_problem(settings: dict[str, Any], inset: Inset, fps: float) -> str | None:
    if inset.matte and inset.matte.cells:
        return "the tones matte can't be rounded to cells. Fix: leave out cells"
    return None


@matte(
    settled=_picks_something,
    for_inset=_cells_problem,
    inset_only="it is made from the inset's own picture",
    made_from_the_picture=True,
    examples=[
        {"light": [0.6, 1]},
        {"hue": [190, 240], "saturation": [0.2, 1], "soft": 0.15},
    ],
)
def tones(
    on: Window,
    light: Annotated[
        tuple[Level, Level] | None,
        Field(description="[low, high] of the light, 0 black to 1 white."),
    ] = None,
    hue: Annotated[
        tuple[Degrees, Degrees] | None,
        Field(
            description="[from, to] in degrees: 0 red, 120 green, 240 blue. It may wrap, such as [330, 30]."
        ),
    ] = None,
    saturation: Annotated[
        tuple[Level, Level] | None,
        Field(description="[low, high], 0 grey to 1 pure colour."),
    ] = None,
    soft: Annotated[
        float,
        Field(ge=0.02, le=1, description="How gradual the edges of a range are."),
    ] = 0.1,
) -> str:
    """The parts of the inset's own picture that are in every range given, by light, hue or saturation, before any grade. With invert, everything else: the land without its sky, to lay over another sky or over a title."""
    key = Tones(light=light, hue=hue, saturation=saturation, soft=soft)
    return picked_filter(on.cache, key)
