import math
from collections.abc import Callable
from typing import Annotated, Literal, NamedTuple

from pydantic import Field

from pocketmagpie import tilt
from pocketmagpie.effects.base import GRAY_TO_RGB, Colour, Fraction, colour_channels
from pocketmagpie.keys import (
    EASES_THAT_STAY_LISTED,
    EaseThatStays,
    sendcmd_script,
)
from pocketmagpie.layers.planes import in_step, progress
from pocketmagpie.transitions.base import (
    Window,
    clamped_ease,
    in_whole_frames,
    transition,
)

Form = Literal["card", "cube", "doors"]
Way = Literal["left", "right", "up", "down"]
NEXT_COMES_NEARER_FROM = 0.85
# How far towards the viewer each form can reach, in parts of the side that turns. The
# doors count the clear half of their canvas too, which `perspective` must not get behind
# the viewer either.
REACH = {"card": 0.5, "cube": (math.sqrt(2) - 1) / 2, "doors": 1.0}

type Point = tuple[float, float, float]
type Plane = Callable[[float, float], Point]


class Pose(NamedTuple):
    plane: Plane | None
    light: float = 1


class Turning(NamedTuple):
    on: Window
    distance: float
    sideways: bool
    sign: int
    shade: float

    @property
    def half(self) -> float:
        return (self.on.width if self.sideways else self.on.height) / 2

    def point(self, along: float, across: float, towards: float) -> Point:
        if self.sideways:
            return along, across, towards
        return across, along, towards

    def along_and_across(self, u: float, v: float) -> tuple[float, float]:
        return (u, v) if self.sideways else (v, u)

    def lit(self, angle: float) -> float:
        return 1 - self.shade * abs(math.sin(angle))

    def side(self, angle: float, depth: float) -> Pose:
        turned = self.sign * angle
        cos, sin = math.cos(turned), math.sin(turned)
        if (self.distance + depth) * cos - depth <= tilt.EDGE_ON * self.distance:
            return Pose(None)

        def plane(u: float, v: float) -> Point:
            along, across = self.along_and_across(u, v)
            return self.point(
                along * cos - depth * sin, across, along * sin + depth * (cos - 1)
            )

        return Pose(plane, self.lit(angle))

    def door(self, hinge: float, angle: float) -> Pose:
        cos, sin = math.cos(angle), math.sin(angle)

        def plane(u: float, v: float) -> Point:
            along, across = self.along_and_across(u, v)
            from_hinge = along - hinge
            towards = -math.copysign(1, hinge) * from_hinge * sin
            return self.point(hinge + from_hinge * cos, across, towards)

        return Pose(plane, self.lit(angle))


def _flat(scale: float) -> Pose:
    return Pose(lambda u, v: (u * scale, v * scale, 0))


def _corners(pose: Pose, turning: Turning) -> list[float]:
    on, border = turning.on, tilt.CLEAR_BORDER
    wide, high = on.width + 2 * border, on.height + 2 * border
    corners: list[float] = []
    for right_side, low_side in ((0, 0), (1, 0), (0, 1), (1, 1)):
        if pose.plane is None:
            corners += [(right_side - 4) * wide, (low_side - 4) * high]
            continue
        x, y, towards = pose.plane(
            right_side * wide + 0.5 - wide / 2, low_side * high + 0.5 - high / 2
        )
        nearer = turning.distance / (turning.distance - towards)
        corners += [x * nearer + wide / 2 - 0.5, y * nearer + high / 2 - 0.5]
    return corners


def _shaded(turning: Turning, poses: list[Pose], name: str) -> str:
    if not turning.shade or all(pose.light == 1 for pose in poses):
        return ""
    target = f"colorchannelmixer@{turning.on.label}_{name}"
    script = sendcmd_script(
        range(len(poses)),
        turning.on.fps,
        target,
        lambda frame: dict.fromkeys(("rr", "gg", "bb"), poses[frame].light),
    )
    return f",sendcmd=c='{script}',{target}"


def _face(
    turning: Turning,
    source: str,
    name: str,
    poses: list[Pose],
    part: tuple[int, int, int, int] | None = None,
) -> str:
    on, border = turning.on, tilt.CLEAR_BORDER
    cropped, x, y = "", 0, 0
    if part:
        x, y, width, height = part
        cropped = f"crop={width}:{height}:{x}:{y},"
    padded = (
        f"pad={on.width + 2 * border}:{on.height + 2 * border}"
        f":{x + border}:{y + border}:color=black@0"
    )
    corners = tilt.corner_tables(
        [_corners(pose, turning) for pose in poses], decimals=4
    )
    return (
        f"[{source}]{cropped}format=gbrap,{padded},perspective={corners}"
        f":sense=destination:interpolation=linear:eval=frame"
        f"{_shaded(turning, poses, name)}[{name}]"
    )


def _cropped_to_the_frame(on: Window) -> str:
    return f"crop={on.width}:{on.height}:{tilt.CLEAR_BORDER}:{tilt.CLEAR_BORDER}"


def _background(on: Window, colour: str) -> str:
    return (
        f"color=c={colour.replace('#', '0x')}:s={on.width}x{on.height}:r={on.fps:.6f},"
        f"format=gbrp,trim=end_frame={on.frames},{in_step(on)}"
    )


# The faces are premultiplied, and ffmpeg 6.1's overlay=alpha=premultiplied darkens planar
# RGB, so what is under is dimmed by the coverage and the face is added on top.
def _laid_over(face: str, under: str, result: str) -> list[str]:
    return [
        f"[{face}]split[{face}_light][{face}_cover]",
        f"[{face}_cover]alphaextract,{GRAY_TO_RGB},negate[{face}_clear]",
        f"[{under}][{face}_clear]blend=all_mode=multiply:shortest=1[{face}_dimmed]",
        f"[{face}_light]format=gbrp[{face}_lit]",
        f"[{face}_dimmed][{face}_lit]blend=all_mode=addition:shortest=1[{result}]",
    ]


def _on_background(on: Window, face: str, colour: str, result: str) -> list[str]:
    if not any(colour_channels(colour)):
        return [f"[{face}]format=gbrp[{result}]"]
    return [
        f"{_background(on, colour)}[behind_{result}]",
        *_laid_over(face, f"behind_{result}", result),
    ]


def _added_and_cropped(on: Window, first: str, second: str) -> str:
    return (
        f"[{first}][{second}]blend=all_mode=addition:shortest=1,"
        f"{_cropped_to_the_frame(on)}"
    )


def _doors(turning: Turning, turned_by: list[float], background: str) -> list[str]:
    on = turning.on
    cut_at = round(turning.half)
    if turning.sideways:
        halves = [(0, 0, cut_at, on.height), (cut_at, 0, on.width - cut_at, on.height)]
    else:
        halves = [(0, 0, on.width, cut_at), (0, cut_at, on.width, on.height - cut_at)]
    nearing = [
        _flat(NEXT_COMES_NEARER_FROM + (1 - NEXT_COMES_NEARER_FROM) * at)
        for at in turned_by
    ]
    chains = [
        "[a_in]split[a_first][a_second]",
        _face(turning, "b_in", "arriving", nearing),
    ]
    for name, half, hinge in zip(
        ("first", "second"), halves, (-turning.half, turning.half), strict=True
    ):
        poses = [turning.door(hinge, at * math.pi / 2) for at in turned_by]
        chains.append(_face(turning, f"a_{name}", name, poses, half))
    return [
        *chains,
        f"[arriving]{_cropped_to_the_frame(on)}[seen]",
        *_on_background(on, "seen", background, "room"),
        f"{_added_and_cropped(on, 'first', 'second')}[doors]",
        *_laid_over("doors", "room", "turned"),
    ]


def _card_or_cube(
    turning: Turning, form: Form, turned_by: list[float], background: str
) -> list[str]:
    whole, depth = (math.pi, 0) if form == "card" else (math.pi / 2, turning.half)
    before = [turning.side(at * whole, depth) for at in turned_by]
    after = [turning.side(at * whole - whole, depth) for at in turned_by]
    return [
        _face(turning, "a_in", "leaving", before),
        _face(turning, "b_in", "arriving", after),
        f"{_added_and_cropped(turning.on, 'leaving', 'arriving')}[both]",
        *_on_background(turning.on, "both", background, "turned"),
    ]


@transition(
    examples=[
        {},
        {"form": "cube", "way": "up", "background": "#202830"},
        {"form": "doors", "shade": 0.6},
    ],
    length=0.6,
)
def turn_over(
    on: Window,
    form: Annotated[
        Form,
        Field(
            description="card: one sheet turns over, with the next shot on its back. "
            "cube: the two shots are neighbouring faces of a cube that turns a quarter. "
            "doors: this shot splits in the middle and opens like two doors onto the "
            "next, which comes a little nearer."
        ),
    ] = "card",
    way: Annotated[
        Way,
        Field(
            description="The way the picture turns. doors open to the sides with left "
            "and right, and up and down with up and down."
        ),
    ] = "left",
    perspective: Annotated[
        tilt.ViewerDistance,
        Field(
            description="The viewer's distance from the picture in its heights. Smaller "
            "is stronger. A turn that would come too close is seen from as far as it "
            "needs."
        ),
    ] = 1.5,
    background: Annotated[
        Colour, Field(description="What shows round the turning picture.")
    ] = "black",
    shade: Annotated[
        Fraction,
        Field(description="How much a face darkens as it turns away. 0 is not at all."),
    ] = 0.4,
    ease: Annotated[
        EaseThatStays,
        Field(
            description="How the turn runs over the whole length: "
            f"{EASES_THAT_STAY_LISTED}"
        ),
    ] = "cubic-in-out",
) -> str:
    """The picture turns over in space, with the next shot on its back, on the next face of a cube or behind it as two doors open. Place it with align."""
    sideways = way in ("left", "right")
    side = on.width if sideways else on.height
    turning = Turning(
        on,
        max(perspective * on.height, REACH[form] * side / tilt.NEAREST),
        sideways,
        1 if way in ("left", "up") else -1,
        shade,
    )
    turned_by = [clamped_ease(ease, progress(on, frame)) for frame in range(on.frames)]
    drawn = (
        _doors(turning, turned_by, background)
        if form == "doors"
        else _card_or_cube(turning, form, turned_by, background)
    )
    return ";".join(
        [
            f"[a]{in_step(on)}[a_in]",
            f"[b]{in_step(on)}[b_in]",
            *drawn,
            f"[turned]{in_whole_frames(on.fps)}",
        ]
    )
