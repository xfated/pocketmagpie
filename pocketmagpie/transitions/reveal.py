from typing import Annotated, Any

from pydantic import Field, ValidationInfo, field_validator

from pocketmagpie import mattes
from pocketmagpie.effects.base import Fraction, soft_edge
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
    def _checked(cls, settings: dict[str, Any], info: ValidationInfo) -> dict[str, Any]:
        name = info.data.get("matte")
        if not name:
            return settings
        mattes.refuse_outside_an_inset(name)
        checked = mattes.check(name, settings)
        if checked.get("way") == "close" or {"from", "to"} & checked.keys():
            raise ValueError(
                "a reveal must end on the next shot: remove way close, from and to. "
                "Fix: use ease to shape the reveal"
            )
        return checked


@transition(
    examples=[
        {"matte": {"matte": "wipe"}},
        {
            "matte": {"matte": "shape", "settings": {"shape": "box"}},
            "soft": 0.1,
        },
    ],
    length=0.4,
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
    found = mattes.find(matte.matte)
    drawn = found.make(on, **dict(found.settings.model_validate(matte.settings)))
    return f"{drawn}{soft_edge(soft, on.height)},format=gbrp[m];[a][b][m]maskedmerge"
