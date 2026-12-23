from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Annotated, NamedTuple

import cv2
import numpy as np
from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.keys import Ease, eased_value
from pocketmagpie.layers import cached_layer, smooth
from pocketmagpie.layers.planes import Grid, Wanted, in_step, planes, progress
from pocketmagpie.layers.threshold import DEEPEST
from pocketmagpie.layers.warp import Look, directions, pointing, remapped, unbent
from pocketmagpie.order import Seed
from pocketmagpie.tools import run_tool
from pocketmagpie.transitions.base import (
    Finished,
    Window,
    eased_weights,
    find,
    in_whole_frames,
    transition,
)

FEWEST_SHOTS = 4
MID_GREY = 128

# Picked by eye on 720x1280 travel footage, with 15 shots on the wall.
ZOOMED_OUT_BY = 0.78
FAST_START = 0.9
RUNS_UNTIL, STILL_FROM = 0.25, 0.6
COLOURED_FROM, COLOURED_BY = 0.25, 0.72
MELTS_FROM = 0.72
DETAIL_LEFT = 0.42
FADE: Ease = "cubic-in-out"

Picture = np.ndarray
type Size = tuple[int, int]


class Wall(NamedTuple):
    across: int
    frames: int

    @property
    def own_place(self) -> int:
        return self.across // 2

    @property
    def still_point(self) -> float:
        return self.own_place / (self.across - 1)

    def zoom(self, at: float) -> float:
        done = float(smooth(0, ZOOMED_OUT_BY, at)) ** FAST_START
        return float(self.across ** (1 - done))


def _frame_of(shot: Finished, share: float) -> Picture:
    number = round((shot.frames - 1) * share)
    seen = ("-vf", f"trim=start_frame={number}", "-frames:v", "1")
    as_png = ("-f", "image2pipe", "-c:v", "png")
    png = run_tool("ffmpeg", "-i", shot.video, *seen, *as_png)
    picture = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    return np.asarray(picture, np.uint8)


def _smaller_and_smaller(picture: Picture) -> list[Picture]:
    sizes = [picture]
    while min(sizes[-1].shape[:2]) > 32:
        sizes.append(
            cv2.resize(sizes[-1], None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        )
    return sizes


def _hung(pictures: int, across: int, seed: int) -> np.ndarray:
    random = np.random.default_rng(seed)
    hung = np.full((across + 1, across + 2), -1)
    used = np.zeros(pictures)
    for row in range(1, across + 1):
        for column in range(1, across + 1):
            beside = hung[row - 1, column - 1 : column + 2].tolist()
            beside.append(hung[row, column - 1])
            free = [each for each in range(pictures) if each not in beside]
            picked = min(
                free or range(pictures), key=lambda each: used[each] + random.random()
            )
            used[picked] += 1
            hung[row, column] = picked
    return hung[1:, 1:-1]


def _hang(
    canvas: Picture, sizes: list[Picture], left: float, top: float, zoom: float
) -> None:
    height, width = canvas.shape[:2]
    first = max(0, round(left)), max(0, round(top))
    last = (
        min(width, round(left + zoom * width)),
        min(height, round(top + zoom * height)),
    )
    if first[0] >= last[0] or first[1] >= last[1]:
        return
    wide = zoom * width
    picture = next(
        (each for each in reversed(sizes) if each.shape[1] >= wide), sizes[0]
    )
    across, down = wide / picture.shape[1], zoom * height / picture.shape[0]
    placed = np.array(
        [
            [across, 0, left - first[0] + (across - 1) / 2],
            [0, down, top - first[1] + (down - 1) / 2],
        ]
    )
    size = last[0] - first[0], last[1] - first[1]
    canvas[first[1] : last[1], first[0] : last[0]] = cv2.warpAffine(
        picture, placed, size, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
    )


def _span(first: float, last: float, frames: int) -> tuple[int, int]:
    return round(first * (frames - 1)), round(last * (frames - 1))


def _share(first: float, last: float, frame: int, frames: int) -> float:
    begins, ends = _span(first, last, frames)
    along = (frame - begins) / max(1, ends - begins)
    return eased_value(FADE, min(1.0, max(0.0, along)))


def _weights(on: Window, first: float, last: float) -> str:
    span = _span(first, last, on.frames)
    return f"{eased_weights(on, FADE, *span, on.frames)},{in_step(on)}"


def _wall_frames(
    wall: Wall, shots: Sequence[Finished], size: Size, seed: int
) -> Iterator[bytes]:
    width, height = size
    *others, own = shots
    pictures = [_smaller_and_smaller(_frame_of(shot, 0.5)) for shot in others]
    pictures.append(_smaller_and_smaller(_frame_of(own, 1)))
    means = [np.uint8(sizes[-1].mean(axis=(0, 1))) for sizes in pictures]
    hung = _hung(len(others), wall.across, seed)
    hung[wall.own_place, wall.own_place] = len(others)
    for frame in range(wall.frames):
        at = frame / max(1, wall.frames - 1)
        zoom, still = wall.zoom(at), wall.still_point
        drawn = np.zeros((height, width, 3), np.uint8)
        flat = np.zeros_like(drawn)
        for (row, column), which in np.ndenumerate(hung):
            left, top = (
                (still + (place / wall.across - still) * zoom) * side
                for place, side in ((column, width), (row, height))
            )
            if left >= width or top >= height:
                continue
            _hang(drawn, pictures[which], left, top, zoom / wall.across)
            _hang(flat, [means[which][None, None]], left, top, zoom / wall.across)
        coloured = _share(COLOURED_FROM, COLOURED_BY, frame, wall.frames)
        kept = 1 - (1 - DETAIL_LEFT) * coloured
        lift = MID_GREY * coloured
        tinted = cv2.addWeighted(drawn, kept, flat, -DETAIL_LEFT * coloured, lift)
        yield tinted.tobytes()


def _saved_wall(wall: Wall, on: Window, seed: int) -> Path:
    size = (on.width, on.height)
    frames = _wall_frames(wall, on.shots_up_to_here, size, seed)
    made_from = [
        find("wall").version,
        [shot.video.name for shot in on.shots_up_to_here],
        [*size, on.fps, *wall, seed],
    ]
    return cached_layer(
        "wall", made_from, frames, size, on.fps, on.cache / "walls", "bgr24"
    )


@transition(
    examples=[{}, {"across": 8, "seed": 3}],
    length=2.8,
    shots_needed=FEWEST_SHOTS,
    reads_earlier_shots=True,
)
def wall(
    on: Window,
    across: Annotated[
        int,
        Field(
            ge=6,
            le=20,
            description="How many pictures wide and high the wall is. More makes "
            "smaller pictures.",
        ),
    ] = 12,
    seed: Seed = 0,
) -> str:
    """The shot shrinks into its place on a wall of pictures, one from each earlier shot of the reel, and the wall takes the colours of the next shot and becomes it. Place it with align."""
    layout = Wall(across, on.frames)

    def draw(grid: Grid, frame: int) -> Sequence[np.ndarray]:
        at = progress(on, frame)
        zoom, still = layout.zoom(at), layout.still_point
        x, y = (
            (place / side - still) / zoom + still
            for place, side in ((grid.x, on.width), (grid.y, on.height))
        )
        own_x, own_y = (each * across - layout.own_place for each in (x, y))
        inside = (abs(own_x - 0.5) <= 0.5) & (abs(own_y - 0.5) <= 0.5)
        runs = 1 - float(smooth(RUNS_UNTIL, STILL_FROM, at))
        own = Look("before", own_x * on.width, own_y * on.height)
        return [
            *pointing(own, on),
            *pointing(Look("next", x * on.width, y * on.height), on),
            inside * runs * DEEPEST,
            unbent(own, grid) * DEEPEST,
        ]

    wanted = [*directions(on, "own", "whole"), Wanted("running"), Wanted("kept")]
    at_size = f"scale={on.width}:{on.height}:flags=area,format=gbrp"
    colours = _weights(on, COLOURED_FROM, COLOURED_BY)
    return ";".join(
        [
            f"[a]{in_step(on)},split[a_to_warp][a_plain]",
            f"[b]{in_step(on)},split[b_to_warp][b_plain]",
            *planes(on, "wall", [across], wanted, draw),
            *remapped(on, "own", "whole"),
            f"[own]{at_size}[own_small]",
            "[own_small][a_plain][kept]maskedmerge[own_sharp]",
            f"[whole]{at_size}[whole_small]",
            (
                f"{colour.movie_filter(_saved_wall(layout, on, seed))},format=gbrp,"
                f"{in_step(on)}[hung]"
            ),
            "[whole_small]split[whole_shown][whole_grey]",
            f"[whole_grey]lutrgb=r={MID_GREY}:g={MID_GREY}:b={MID_GREY}[grey]",
            f"{colours}[colours]",
            "[grey][whole_shown][colours]maskedmerge[tint]",
            "[hung][tint]blend=all_mode=grainmerge[coloured]",
            "[coloured][own_sharp][running]maskedmerge[wall]",
            f"{_weights(on, MELTS_FROM, 1)}[melted]",
            f"[wall][b_plain][melted]maskedmerge,{in_whole_frames(on.fps)}",
        ]
    )
