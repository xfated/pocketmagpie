from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    LARGEST_PIXELIZE_BLOCK,
    Canvas,
    Moving,
    effect,
    enabled_on,
    shown_frames,
)
from pocketmagpie.keys import Keyed, first_value, on_frames, sendcmd_script

# pixelize takes at most LARGEST_PIXELIZE_BLOCK: a 3840-row final has at most 0.26.
SIZE = Keyed(0.002, 0.26)


def _block(size: float, height: int) -> int:
    return min(LARGEST_PIXELIZE_BLOCK, max(1, round(size * height)))


@effect(
    examples=[
        {"size": 0.1},
        {"size": [{"at": 0, "value": 0.002}, {"at": 0.5, "value": 0.15}]},
    ]
)
def pixelate(
    on: Canvas,
    size: Annotated[
        Moving,
        SIZE,
        Field(description="One square block, as a part of the frame's height."),
    ] = 0.03,
) -> str:
    """Turn the picture into square blocks; with a mask, hide a part of it."""
    shown = shown_frames(on)
    if not shown:
        return "null"
    name = f"pixelize@{on.instance}"
    first = _block(first_value(size), on.height)
    blocks = f"{name}=w={first}:h={first}:{enabled_on(shown, on.fps)}"
    if not isinstance(size, list):
        return blocks
    size_on = on_frames(size, on.fps, SIZE)

    def block_on(frame: int) -> dict[str, float]:
        return dict.fromkeys(("w", "h"), _block(size_on(frame), on.height))

    return f"sendcmd=c='{sendcmd_script(shown, on.fps, name, block_on)}',{blocks}"
