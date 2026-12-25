from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Annotated, Literal

import numpy as np
from pydantic import Field

from pocketmagpie import colour as colours
from pocketmagpie.effects.base import Colour, Fraction, colour_channels
from pocketmagpie.keys import (
    EASES_THAT_STAY_LISTED,
    EaseThatStays,
)
from pocketmagpie.layers import aperture, cached_layer, layer_path
from pocketmagpie.layers.planes import in_step
from pocketmagpie.pointed import PointedObject
from pocketmagpie.state import Seconds, State
from pocketmagpie.tools import run_tool
from pocketmagpie.transitions.base import (
    Side,
    Window,
    clamped_ease,
    find,
    frame_by_time,
    in_whole_frames,
    transition,
)

RADIUS_OF_THE_DISC_WITHOUT_A_CLIP = 0.2


class Light(State):
    colour: Colour = "#a0602c"
    amount: Fraction = 0.6


class Geometry(State):
    zooms: list[float]
    fixed: list[aperture.Point]
    boxes: list[aperture.Box]


def _window(
    on: Window, made_from: object, opened: Callable[[], aperture.Opening]
) -> tuple[Geometry, Path]:
    cache = on.cache / "mattes"
    video = layer_path(cache, "through", made_from)
    saved = video.with_suffix(".json")
    if video.exists() and saved.exists():
        return Geometry.load(saved), video
    opening = opened()
    cached_layer(
        "through",
        made_from,
        (alpha.tobytes() for alpha in opening.alphas),
        (on.width, on.height),
        on.fps,
        cache,
    )
    geometry = Geometry(zooms=opening.zooms, fixed=opening.fixed, boxes=opening.boxes)
    geometry.save(saved)
    return geometry, video


def _stand_in(on: Window, at: tuple[float, float]) -> list[aperture.Shape]:
    down, across = np.mgrid[0 : on.height, 0 : on.width] + 0.5
    far = np.hypot(across - at[0] * on.width, down - at[1] * on.height)
    return [
        far < RADIUS_OF_THE_DISC_WITHOUT_A_CLIP * min(on.width, on.height)
    ] * on.frames


def _masks_of(on: Window, video: Path) -> list[aperture.Shape]:
    raw = run_tool("ffmpeg", "-i", video, "-f", "rawvideo", "-pix_fmt", "gray")
    pictures = np.frombuffer(raw, np.uint8).reshape(-1, on.height, on.width)
    return [each > 127 for each in pictures]


def _stepped(values: Sequence[str], index: str) -> str:
    def between(first: int, stop: int) -> str:
        if len(set(values[first:stop])) == 1:
            return values[first]
        half = (first + stop) // 2
        return f"if(lt({index},{half}),{between(first, half)},{between(half, stop)})"

    return between(0, len(values))


def _enlarged(on: Window, opening: Geometry) -> str:
    # perspective has no `t`, only `on`, which counts its own frames from 1. It reads
    # pixel centres, hence the half pixels.
    corners = []
    for side, size in ((0, on.width), (1, on.height)):
        starts, stops = [], []
        for zoom, point in zip(opening.zooms, opening.fixed, strict=True):
            start = size * point[side] * (1 - 1 / zoom) + 0.5 / zoom - 0.5
            starts.append(f"{start:.4f}")
            stops.append(f"{start + size / zoom:.4f}")
        corners.append([f"'{_stepped(each, '(on-1)')}'" for each in (starts, stops)])
    (left, right), (top, bottom) = corners
    return (
        f"perspective=eval=frame:interpolation=cubic:x0={left}:y0={top}:x1={right}"
        f":y1={top}:x2={left}:y2={bottom}:x3={right}:y3={bottom}"
    )


def _each_frame(on: Window, values: Sequence[int]) -> str:
    return f"'{_stepped([str(each) for each in values], frame_by_time(on.fps))}'"


def _tinted(on: Window, label: str, light: Light, amounts: list[float]) -> str:
    levels = [round(amount * 255) for amount in amounts]
    weights = cached_layer(
        "through-light",
        [levels, on.fps],
        (bytes([level]) * 4 for level in levels),
        (2, 2),
        on.fps,
        on.cache / "mattes",
    )
    mixed = ":".join(
        f"{out}{source}={level / 255 * weight:.6f}"
        for out, level in zip("rgb", colour_channels(light.colour), strict=True)
        for source, weight in zip("rgb", colours.LUMA, strict=True)
    )
    return (
        f"split[{label}_plain][{label}_dim];"
        f"[{label}_dim]colorchannelmixer={mixed}[{label}_lit];"
        f"{colours.movie_filter(weights)},{in_step(on)},"
        f"scale={on.width}:{on.height}:flags=neighbor,format=gbrp[{label}_weight];"
        f"[{label}_plain][{label}_lit][{label}_weight]maskedmerge,"
    )


@transition(
    examples=[
        {"object": {"at": [0.5, 0.4]}},
        {"object": {"at": [0.5, 0.4]}, "way": "out"},
        {
            "object": {"at": [0.5, 0.4]},
            "light": {"colour": "#a0602c", "amount": 0.6},
            "rim": 0.05,
            "neck": 0,
            "x": 0.3,
        },
    ],
    length=0.5,
)
def through(
    on: Window,
    object: Annotated[
        PointedObject,
        Field(
            description="The thing the next shot opens inside, such as a balloon, a "
            "window, a screen or an arch: {at, of} as in `pmag cutouts`. It is cut "
            "out of the join's own footage, of this shot or with way out of the next "
            "one, and `at` is a point on it at the --start of that cut-out command: "
            "the join's first frame, or its last where the shot plays in reverse."
        ),
    ],
    way: Annotated[
        Literal["in", "out"],
        Field(
            description="in: the next shot opens inside an object of this shot and "
            "the camera flies into it. out: the shot before shrinks into an object "
            "of the next shot and the window goes out."
        ),
    ] = "in",
    x: Annotated[
        Fraction,
        Field(
            description="The point of the picture inside that is kept in the middle "
            "of the window while it is small, from the left."
        ),
    ] = 0.5,
    y: Annotated[Fraction, Field(description="The same, from the top.")] = 0.5,
    rim: Annotated[
        float,
        Field(
            ge=0,
            le=0.2,
            description="How much of the object is left standing round the window, "
            "as a share of the object's thickness.",
        ),
    ] = 0.02,
    neck: Annotated[
        float,
        Field(
            ge=0,
            le=0.5,
            description="Parts that hang on by less than this share of the object's "
            "inner radius, such as a basket or a string, stay as they are. 0 opens "
            "the whole object.",
        ),
    ] = 0.12,
    appears: Annotated[
        Seconds,
        Field(
            ge=0,
            le=1,
            description="Seconds in which the window lights up at the small end.",
        ),
    ] = 0.12,
    light: Annotated[
        Light | None,
        Field(
            exclude_if=lambda light: light is None,
            description="{colour, amount}: the picture inside is tinted towards this "
            "colour, less colourful and darker while it is small, and becomes itself "
            "as the window nears the full frame.",
        ),
    ] = None,
    ease: Annotated[
        EaseThatStays,
        Field(
            description="How the flight into the object runs, mirrored with way "
            f"out: {EASES_THAT_STAY_LISTED}"
        ),
    ] = [0.5, 0.0, 0.8, 0.55],  # noqa: B006
) -> str:
    """The next shot opens inside an object of this shot and the camera flies into it until the object's edge has left the screen, or with way out the shot before shrinks into an object of the next one. Place it with align."""
    last = max(1, on.frames - 1)
    from_small = [
        number if way == "in" else last - number for number in range(on.frames)
    ]
    along = [clamped_ease(ease, step / last) for step in from_small]
    appear = [
        min(1.0, step / on.fps / appears) if appears else 1.0 for step in from_small
    ]
    side: Side = "a" if way == "in" else "b"
    inside: Side = "b" if way == "in" else "a"
    video = on.objects(side, object) if on.objects else None

    def opened() -> aperture.Opening:
        masks = _masks_of(on, video) if video else _stand_in(on, object.at)
        return aperture.opening(
            masks, along, on.fps, rim=rim, neck=neck, appear=appear, x=x, y=y
        )

    made_from = [
        find("through").version,
        video.name if video else str(object.at),
        [on.width, on.height, on.fps, on.frames],
        [along, appear, rim, neck, x, y],
    ]
    opening, window = _window(on, made_from, opened)
    lefts, tops, widths, heights = (
        _each_frame(on, [box[part] for box in opening.boxes]) for part in range(4)
    )
    tint = ""
    if light and light.amount:
        amounts = [light.amount * (1 - each) for each in along]
        tint = _tinted(on, "through", light, amounts)
    chains = [
        (
            f"[{side}]{in_step(on)},{_enlarged(on, opening)},"
            "split[through_under][through_flown]"
        ),
        (
            f"[{inside}]{in_step(on)},{tint}scale=w={widths}:h={heights}:eval=frame"
            ":flags=area,setsar=1[through_inside]"
        ),
        (
            f"[through_flown][through_inside]overlay=x={lefts}:y={tops}:eval=frame"
            ":format=gbrp[through_placed]"
        ),
        f"{colours.movie_filter(window)},{in_step(on)},format=gbrp[through_window]",
        (
            "[through_under][through_placed][through_window]maskedmerge,"
            f"format=gbrp,{in_whole_frames(on.fps)}"
        ),
    ]
    return ";".join(chains)
