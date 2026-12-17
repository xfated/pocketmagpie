from typing import Annotated, Any

from pydantic import Field, field_validator

from pocketmagpie import mattes
from pocketmagpie.effects.base import Fraction
from pocketmagpie.state import State, UserError
from pocketmagpie.transitions.base import Window, transition


class MatteUse(State):
    matte: str
    settings: dict[str, Any] = Field(default_factory=dict, validate_default=True)

    @field_validator("matte")
    @classmethod
    def _known(cls, name: str) -> str:
        try:
            mattes.find(name)
        except UserError as error:
            raise ValueError(str(error)) from None
        return name

    @field_validator("settings")
    @classmethod
    def _checked(cls, settings: dict[str, Any], info: Any) -> dict[str, Any]:
        name = info.data.get("matte")
        return mattes.check(name, settings) if name else settings


@transition(
    examples=[
        {"matte": {"matte": "wipe"}},
        {
            "matte": {"matte": "shape", "settings": {"shape": "box"}},
            "soft": 0.1,
        },
    ]
)
def reveal(
    on: Window,
    matte: Annotated[
        MatteUse,
        Field(description="{matte, settings} of a matte from `pmag transitions`."),
    ],
    soft: Annotated[
        Fraction,
        Field(description="How soft the edge is, as a part of the frame's height."),
    ] = 0,
) -> str:
    """Shows the next shot where a matte is white, over spare footage of both. Place it with align."""
    drawn = mattes.find(matte.matte).make(on, **dict(_settings(matte)))
    blur = f",gblur=sigma={soft * on.height / 2:.6f}" if soft else ""
    return f"{drawn}{blur},format=gbrp[m];[a][b][m]maskedmerge"


def _settings(matte: MatteUse) -> dict[str, Any]:
    found = mattes.find(matte.matte)
    return dict(found.settings.model_validate(matte.settings))
