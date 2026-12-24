from typing import Annotated, ClassVar, Self

from pydantic import Field, model_validator

from pocketmagpie.cutouts import cutout_inputs
from pocketmagpie.effects.base import (
    Canvas,
    EffectObject,
    Fraction,
    KeyedFraction,
    Stretch,
    blend_sends_and_filter,
    effect,
    on_reel_time,
    shown_frames,
)


class ErasedObject(EffectObject):
    reaches_blurred_bars: ClassVar[bool] = True
    soft: Fraction = Field(
        default=0.008, description="The width of the edge, a part of the height."
    )
    grow: Fraction = Field(
        default=0.01,
        le=0.2,
        description="Grows the cut-out's edge outwards, a part of the height, so that "
        "no rim of the object is left.",
    )

    @model_validator(mode="after")
    def _refuse_invert(self) -> Self:
        if self.invert:
            raise ValueError(
                "invert would take away everything but the object. Fix: leave it out"
            )
        return self


def _plate(on: Canvas, thing: EffectObject, empty: Stretch | None) -> str:
    assert on.plate_of
    shown = shown_frames(on)
    slots = range(shown.start - on.shot_first_frame, shown.stop - on.shot_first_frame)
    whole_shot = range(on.shot_first_frame, on.shot_first_frame + on.shot_frames)
    return f"{on.plate_of(thing, empty, slots)},{on_reel_time(on, whole_shot)}"


@effect(
    inputs=cutout_inputs,
    examples=[
        {"object": {"at": [0.5, 0.5], "of": "people"}},
        {
            "object": {"at": [0.5, 0.5]},
            "empty": [0, 1.5],
            "amount": [
                {"at": 0.2, "value": 0},
                {"at": 0.6, "value": 1, "ease": "cubic-out"},
            ],
        },
    ],
)
def erase(
    on: Canvas,
    object: Annotated[
        ErasedObject,
        Field(
            description="{at, of, guess, also, without, soft, grow}: what to take out. It "
            "reads the cut-out that pmag cutouts saved and pmag check-cutout called "
            "good; a render without one prints the command. A shadow or a reflection "
            "stays unless the cut-out holds it (also)."
        ),
    ],
    empty: Annotated[
        Stretch | None,
        Field(
            description="[from, to] in seconds of the clip when the place is free, for "
            "an object that stays in front of the same place all through the shot."
        ),
    ] = None,
    amount: Annotated[
        KeyedFraction, Field(description="1 is gone, 0 is there. Keys fade it.")
    ] = 1,
) -> str:
    """Take a person or a thing out of the shot: the background behind it, seen in other frames of the clip, is put in its place. The camera must stand still or be held (steady with hold, for a handheld shot, where near and far things are lined up apart), the background must be free at some time, and one good cut-out must cover the shot. List it before the shot's other effects: it also covers what was drawn there earlier."""
    if not shown_frames(on):
        return "null"
    name = on.instance
    sent, mix = blend_sends_and_filter(on, "normal", amount, ":shortest=1")
    if on.plate_of is None:
        height = on.height
        return (
            f"split=2[{name}_there][{name}_away];"
            f"[{name}_away]gblur=sigma={height * 0.1:.3f}[{name}_gone];"
            f"[{name}_there]{sent}null[{name}_under];[{name}_gone][{name}_under]{mix}"
        )
    return (
        f"{sent}null[{name}_under];{_plate(on, object, empty)}[{name}_gone];"
        f"[{name}_gone][{name}_under]{mix}"
    )
