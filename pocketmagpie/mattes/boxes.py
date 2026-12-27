import math
from typing import Annotated, Any, Self

from pydantic import Field, model_validator

from pocketmagpie.effects.base import Fraction
from pocketmagpie.insets import Inset
from pocketmagpie.mattes.base import matte, refuse_pacing
from pocketmagpie.song import Time
from pocketmagpie.state import Seconds, State, frame_at
from pocketmagpie.transitions.base import Source, Window

MOST_BOXES = 256
HALF_A_PIXEL_DRIFT = 0.501


class Box(State):
    x: Fraction = Field(description="Centre, from the left edge of the inset's box.")
    y: Fraction = Field(description="Centre, from the top edge of the inset's box.")
    width: float = Field(gt=0, le=1, description="Of the inset's box's width.")
    height: float = Field(gt=0, le=1, description="Of the inset's box's height.")
    lands: Time = Field(
        description="When the box appears, in seconds of the reel or a beat such as "
        "4b. A time before the inset starts counts as its start."
    )
    until: Time | None = Field(
        default=None,
        exclude_if=lambda until: until is None,
        description="When it goes again, in seconds of the reel or a beat. Left out: "
        "it stays to the inset's end.",
    )

    @model_validator(mode="after")
    def _goes_after_it_lands(self) -> Self:
        if self.until is not None and self.until <= self.lands:
            raise ValueError(
                f"until {self.until:g} must be after lands {self.lands:g}. "
                "Fix: a later until, or leave it out"
            )
        return self


def _refuse_paced(settings: dict[str, Any]) -> None:
    refuse_pacing(settings, "The boxes matte lands its boxes at their own times")


def _inset_problem(settings: dict[str, Any], inset: Inset, fps: float) -> str | None:
    if inset.matte_over == "frame":
        return (
            "the boxes are parts of the inset's own box, so matte_over frame would "
            "move them. Fix: leave out matte_over"
        )
    begins = frame_at(inset.from_, fps)
    for number, each in enumerate(settings["boxes"], 1):
        lands = max(frame_at(each["lands"], fps), begins)
        if lands >= frame_at(inset.to, fps):
            return (
                f"box {number} lands at {each['lands']:g} s, which is not before "
                f"the inset's end ({inset.to:g} s). Fix: land it earlier, or end "
                "the inset later"
            )
        if "until" in each and frame_at(each["until"], fps) <= lands:
            return (
                f"box {number} goes at {each['until']:g} s, which is not after it "
                "lands. Fix: a later until, or leave it out"
            )
    return None


def landings(settings: dict[str, Any], starts: Seconds, fps: float) -> list[int]:
    begins = frame_at(starts, fps)
    found = {
        max(frame_at(each["lands"], fps) - begins, 0) for each in settings["boxes"]
    }
    return sorted(found)


def _edges(centre: float, edge: float, size: int) -> tuple[int, int]:
    low, high = (
        math.floor((centre + half) * size + HALF_A_PIXEL_DRIFT)
        for half in (-edge / 2, edge / 2)
    )
    return max(low, 0), min(high, size)


def _shown_frames(box: Box, source: Source, fps: float) -> range:
    begins = frame_at(source.starts, fps)
    first = max(frame_at(box.lands, fps) - begins, 0)
    stop = source.frames
    if box.until is not None:
        stop = min(stop, frame_at(box.until, fps) - begins)
    if source.flash is not None:
        stop = min(stop, first + source.flash)
    return range(first, stop)


def _drawn(on: Window, box: Box, shown: range) -> str | None:
    left, right = _edges(box.x, box.width, on.width)
    top, bottom = _edges(box.y, box.height, on.height)
    if right <= left or bottom <= top or not shown:
        return None
    return (
        f"drawbox=x={left}:y={top}:w={right - left}:h={bottom - top}:color=white:t=fill"
        f":enable='between(n,{shown.start},{shown.stop - 1})'"
    )


@matte(
    settled=_refuse_paced,
    for_inset=_inset_problem,
    inset_only="its boxes land at times of the reel, counted from the inset's start",
    lands_pieces=landings,
    examples=[
        {"boxes": [{"x": 0.5, "y": 0.5, "width": 0.5, "height": 0.5, "lands": 1}]},
        {
            "boxes": [
                {"x": 0.25, "y": 0.5, "width": 0.5, "height": 1, "lands": 1},
                {"x": 0.75, "y": 0.5, "width": 0.5, "height": 1, "lands": 1.5},
            ]
        },
    ],
)
def boxes(
    on: Window,
    boxes: Annotated[
        list[Box],
        Field(
            min_length=1,
            max_length=MOST_BOXES,
            description="The boxes that appear one by one: {x, y, width, height, "
            "lands, until}. x and y are the box's centre.",
        ),
    ],
) -> str:
    """Level boxes that appear at their own times: each is white from the frame it lands to the inset's end, or to the frame before until. Works only as an inset's matte, and the pace settings (ease, way, from, to) change nothing and are refused. The inset's flash paints only the box that just landed. pmag edit join and pmag edit pop write these for you."""
    assert on.source
    drawn = [
        found
        for each in boxes
        if (found := _drawn(on, each, _shown_frames(each, on.source, on.fps)))
    ]
    black = f"color=c=black:s={on.width}x{on.height}:r={on.fps:.6f},format=gray"
    return ",".join(
        [
            black,
            f"trim=end_frame={on.frames}",
            "lut=c0=0",
            *drawn,
            "lut=c0='gt(val,128)*255'",
        ]
    )
