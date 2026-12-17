from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import Canvas, Colour, covered_frames, effect, enabled_on


@effect(
    examples=[{"way": "in"}, {"way": "out", "colour": "white"}],
)
def fade(
    on: Canvas,
    way: Annotated[Literal["in", "out"], Field(description="In or out.")],
    colour: Annotated[Colour, Field(description="black, white or #rrggbb.")] = "black",
) -> str:
    """Fade in from a colour, or out to it."""
    frame = 1 / on.fps
    colour_only_on_last_frame = frame if way == "out" else 0
    length = max(on.end - on.start - colour_only_on_last_frame, frame)
    return (
        f"fade=t={way}:st={on.start:.6f}:d={length:.6f}"
        f":color={colour.replace('#', '0x')}"
        f":{enabled_on(covered_frames(on), on.fps)}"
    )
