import math
from collections.abc import Callable, Sequence
from typing import Any, NamedTuple

from pocketmagpie.keys import check_within
from pocketmagpie.song import Beats
from pocketmagpie.state import Seconds, State, frame_at
from pocketmagpie.toolkit import Registry

EDGE_TOLERANCE = 1e-3
# `perspective` repeats the border pixels outside the picture. A black fringe wider than
# its interpolation makes what lies outside black.
FRINGE_PIXELS = 4
EVEN = 2
CORNERS = [(-1, -1), (1, -1), (-1, 1), (1, 1)]


class Canvas(NamedTuple):
    width: int
    height: int
    fps: float
    first_frame: int
    frames: int


class Pose(NamedTuple):
    zoom: float
    x: float
    y: float
    angle: float


class View(NamedTuple):
    zoom: str
    x: str
    y: str
    angle: str
    largest_zoom: float
    pose_on_frame: Callable[[int], Pose]


class Extent(NamedTuple):
    left: float
    top: float
    right: float
    bottom: float


class Use(State):
    move: str
    settings: dict[str, Any]


MOVES = Registry("move")
move = MOVES.register
find = MOVES.find


def frame_time(on: Canvas) -> str:
    # `in` of `perspective` counts from 1 (ffmpeg 6.1).
    return f"((in-1+{on.first_frame})/{on.fps:.6f})"


def check(
    name: str,
    settings: dict[str, Any],
    *,
    beats: Beats | None = None,
    within: tuple[Seconds, Seconds, float] | None = None,
) -> dict[str, Any]:
    found = find(name).settings.model_validate(settings, context=beats)
    saved = found.model_dump(mode="json")
    if within:
        check_within(saved, *within, what="shot")
    return saved


def keyed(uses: Sequence[Use]) -> bool:
    return any(
        isinstance(value, list) for use in uses for value in use.settings.values()
    )


def shifted(settings: dict[str, Any], by: Seconds, fps: float) -> dict[str, Any]:
    frames = round(by * fps)

    def shift(value: Any) -> Any:
        if not isinstance(value, list):
            return value
        return [
            key | {"at": max(0.0, round((frame_at(key["at"], fps) + frames) / fps, 6))}
            for key in map(dict, value)
        ]

    return {name: shift(value) for name, value in settings.items()}


def used_versions(uses: list[Use]) -> dict[str, str]:
    return {f"moves/{use.move}": str(find(use.move).version) for use in uses}


def _views(uses: Sequence[Use], on: Canvas) -> list[View]:
    views = []
    for use in uses:
        found = find(use.move)
        views.append(
            found.make(on, **dict(found.settings.model_validate(use.settings)))
        )
    return views


def moving(
    uses: Sequence[Use], size: tuple[int, int], fps: float, frames: range
) -> list[str]:
    views = _views(uses, Canvas(*size, fps, 0, 0))
    return [
        use.move
        for use, view in zip(uses, views, strict=True)
        if len({tuple(round(v, 6) for v in view.pose_on_frame(f)) for f in frames}) > 1
    ]


def _even(edge: float) -> int:
    return max(EVEN, round(edge / EVEN) * EVEN)


def largest_zoom(uses: Sequence[Use], shape: tuple[float, float], fps: float) -> float:
    views = _views(uses, Canvas(round(shape[0]), round(shape[1]), fps, 0, 0))
    return _combined_zoom(views)


def _combined_zoom(views: list[View]) -> float:
    return max(1.0, math.prod(view.largest_zoom for view in views))


def stage(
    uses: Sequence[Use],
    crop: tuple[float, float],
    inner: list[int],
    fps: float,
    first: int,
) -> tuple[tuple[int, int], str]:
    views = _views(uses, Canvas(round(crop[0]), round(crop[1]), fps, first, 0))
    wide = min(crop[0], inner[0] * _combined_zoom(views))
    size = (_even(wide), _even(wide * inner[1] / inner[0]))
    return size, _perspective(views, size)


def _perspective(views: list[View], size: tuple[int, int]) -> str:
    width, height = size
    fringe = FRINGE_PIXELS
    padded = (width + 2 * fringe, height + 2 * fringe)
    scale, angle = f"(1/{views[0].zoom})", views[0].angle
    left = f"({views[0].x}*{width}+{fringe})"
    top = f"({views[0].y}*{height}+{fringe})"
    for view in views[1:]:
        across = f"({view.x}*{width}-{width / 2})"
        down = f"({view.y}*{height}-{height / 2})"
        cos, sin = _trig(angle)
        left = f"({left}+{scale}*({cos}*{across}+{sin}*{down}))"
        top = f"({top}+{scale}*(-{sin}*{across}+{cos}*{down}))"
        scale, angle = f"({scale}/{view.zoom})", f"({angle}+{view.angle})"
    cos, sin = _trig(angle)
    corners = []
    for number, (sign_x, sign_y) in enumerate(CORNERS):
        dx, dy = sign_x * padded[0] / 2, sign_y * padded[1] / 2
        corners.append(
            f"x{number}='{left}+{scale}*({cos}*{dx}+{sin}*{dy})':"
            f"y{number}='{top}+{scale}*(-{sin}*{dx}+{cos}*{dy})'"
        )
    return (
        f"pad={padded[0]}:{padded[1]}:{fringe}:{fringe}:black,"
        f"perspective={':'.join(corners)}:interpolation=cubic:eval=frame,"
        f"crop={width}:{height}:{fringe}:{fringe}"
    )


def _trig(angle: str) -> tuple[str, str]:
    radians = f"({angle})*PI/180"
    return f"cos({radians})", f"sin({radians})"


def _composed(poses: list[Pose], size: tuple[float, float]) -> tuple[float, ...]:
    width, height = size
    first, *rest = poses
    scale, angle = 1 / first.zoom, first.angle
    left, top = first.x * width, first.y * height
    for pose in rest:
        across, down = pose.x * width - width / 2, pose.y * height - height / 2
        cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        left += scale * (cos * across + sin * down)
        top += scale * (-sin * across + cos * down)
        scale, angle = scale / pose.zoom, angle + pose.angle
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return left, top, scale, cos, sin


def seen(
    uses: Sequence[Use],
    crop: tuple[float, float],
    working: tuple[float, float],
    fps: float,
    frames: range,
) -> list[Extent]:
    views = _views(uses, Canvas(round(crop[0]), round(crop[1]), fps, 0, 0))
    width, height = working
    found = []
    for frame in frames:
        view = _composed([v.pose_on_frame(frame) for v in views], working)
        across, down = zip(*_corners(view, working), strict=True)
        found.append(
            Extent(
                min(across) / width,
                min(down) / height,
                max(across) / width,
                max(down) / height,
            )
        )
    return found


def edges(
    uses: Sequence[Use], shape: tuple[float, float], fps: float, frames: int
) -> list[tuple[Seconds, Seconds]]:
    width, height = shape
    views = _views(uses, Canvas(round(width), round(height), fps, 0, frames))
    outside = [
        frame
        for frame in range(frames)
        if _shows_edge(_composed([v.pose_on_frame(frame) for v in views], shape), shape)
    ]
    runs: list[list[int]] = []
    for frame in outside:
        if runs and frame == runs[-1][-1] + 1:
            runs[-1].append(frame)
        else:
            runs.append([frame])
    return [(run[0] / fps, (run[-1] + 1) / fps) for run in runs]


def _corners(
    view: tuple[float, ...], shape: tuple[float, float]
) -> list[tuple[float, float]]:
    width, height = shape
    left, top, scale, cos, sin = view
    found = []
    for sign_x, sign_y in CORNERS:
        dx, dy = sign_x * width / 2, sign_y * height / 2
        x = left + scale * (cos * dx + sin * dy)
        y = top + scale * (-sin * dx + cos * dy)
        found.append((x, y))
    return found


def _shows_edge(view: tuple[float, ...], shape: tuple[float, float]) -> bool:
    width, height = shape
    slack = EDGE_TOLERANCE * max(width, height)
    return any(
        not -slack <= x <= width + slack or not -slack <= y <= height + slack
        for x, y in _corners(view, shape)
    )
