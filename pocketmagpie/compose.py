import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple

from pocketmagpie import colour, moves, steady, timing
from pocketmagpie.effects.base import FINE_TIME_BASE, enabled_on
from pocketmagpie.framing import Box, view
from pocketmagpie.insets import OPACITY, POSITION, SCALE, Inset
from pocketmagpie.keys import UNIT, Key, expression, frame_at
from pocketmagpie.project import Look
from pocketmagpie.scan import File
from pocketmagpie.state import Folder, Seconds
from pocketmagpie.steady import Stabilising
from pocketmagpie.timing import FollowPath, Playback, Speed

OUT = "zscale=m=709:r=limited,setsar=1,format=yuv420p"
# Effects work on RGB, with `t` as the time in the reel. Without `zscale`, the change to
# 8 bits makes the picture a level darker.
RGB = "zscale=min=gbr:m=gbr:rin=full:r=full:d=none,format=gbrp"
# In RGB, so the middle is rounded down to even, as in the chroma of `yuv420p`.
EVEN_MIDDLE = "'trunc((ow-iw)/4)*2':'trunc((oh-ih)/4)*2'"
# A clip can end a frame early, and then its last frame stays.
HOLD_LAST = "tpad=stop=-1:stop_mode=clone"
# `reverse` holds every frame it is given in memory, so a reversed shot is given in
# pieces of a few frames.
BACKWARDS = "reverse,setpts=PTS-STARTPTS"
ROUNDING_NOISE = 1e-6


class Layer(NamedTuple):
    inset: Inset
    file: File
    first: int
    stop: int
    stabilising: Stabilising | None = None
    follow: FollowPath = ()


class Placed(NamedTuple):
    layer: Layer
    first: int
    stop: int


@dataclass(frozen=True)
class Scene:
    folder: Folder
    format: str
    frame: tuple[int, int]
    fps: float
    look: Look
    final: bool
    grading: str
    over: Sequence[Placed] = ()


def placed(layers: Sequence[Layer], first: int, frames: int) -> list[Placed]:
    found = []
    for layer in layers:
        low, high = max(layer.first, first), min(layer.stop, first + frames)
        if low < high:
            found.append(Placed(layer, low, high))
    return found


def played(playback: Playback, span: tuple[int, int], fps: float) -> str:
    if playback.freeze:
        return frozen(fps)
    retime = (
        f"setpts={timing.retime(playback.speed, *span, fps, playback.reverse)},"
        f"fps={fps}:start_time=0,"
    )
    if not playback.reverse:
        return retime
    return f"{retime}{HOLD_LAST},trim=end_frame={span[1]},"


def seek(
    playback: Playback,
    span: tuple[int, int],
    fps: float,
    footage: Seconds,
    stabilising: Stabilising | None = None,
) -> Seconds:
    if playback.freeze:
        return 0.0
    if stabilising:
        span = stabilising.span
    first, frames = span
    return timing.seek(playback.speed, first, frames, fps, playback.reverse, footage)


def frozen(fps: float) -> str:
    return (
        f"setpts=PTS,fps={fps}:start_time=0,trim=end_frame=1,"
        f"loop=loop=-1:size=1,setpts=N/({fps}*TB),"
    )


def converted(
    folder: Folder, file: File, final: bool, stabilising: Stabilising | None
) -> tuple[str, str]:
    if not final:
        # Proxies are in normal colour already.
        return "", colour.FROM_709
    if stabilising:
        return (
            f"{colour.to_rgb(folder, file)},{steady.EIGHT_BIT_709},",
            colour.FROM_709,
        )
    return "", colour.to_rgb(folder, file)


def stabilised(stabilising: Stabilising, offset: int, before: str) -> str:
    skipped = offset - stabilising.reading.first
    return (
        f"{before}{stabilising.transform()},"
        f"trim=start_frame={skipped},setpts=PTS-STARTPTS,"
    )


def fitted(size: tuple[int, int]) -> str:
    return f"pad={size[0]}:{size[1]}:{EVEN_MIDDLE},{HOLD_LAST}"


def pixels(file: File, part: Box) -> tuple[float, float]:
    assert file.video
    return file.video.width * part[2], file.video.height * part[3]


def follow_first(span: tuple[int, int], reverse: bool) -> int:
    first, frames = span
    return -(first + frames) if reverse else first


def follow_corner(path: FollowPath, first: int, fps: float) -> tuple[str, str]:
    def moving(size: str, values: list[float]) -> str:
        keys = [
            Key.model_construct(at=point.at - first / fps, value=value)
            for point, value in zip(path, values, strict=True)
        ]
        return f"{size}*({expression(keys, fps, UNIT)})"

    return (
        moving("iw", [point.left for point in path]),
        moving("ih", [point.top for point in path]),
    )


def prepare(
    folder: Folder,
    file: File,
    part: Box,
    size: tuple[int, int],
    fps: float,
    look: Look,
    final: bool,
    playback: Playback,
    span: tuple[int, int],
    gamma: colour.Gamma | None,
    shot_moves: Sequence[moves.Use] = (),
    *,
    grading: str,
    stabilising: Stabilising | None = None,
) -> tuple[str, list[int]]:
    first = span[0]
    timed = played(playback, stabilising.span if stabilising else span, fps)
    prepared, convert = converted(folder, file, final, stabilising)
    if stabilising:
        timed += stabilised(stabilising, first, prepared)
    width, height = size
    left, top, across, down = part
    assert file.video
    wide, high = pixels(file, part)
    scale = min(width / wide, height / high)
    # A crop has the shape of the video. A whole picture may need bars.
    inner = [max(1, round(edge * scale / 2)) * 2 for edge in (wide, high)]
    corner = f"iw*{left:.6f}:ih*{top:.6f}"
    if playback.follow:
        x, y = follow_corner(playback.follow, follow_first(span, playback.reverse), fps)
        corner = f"'{x}':'{y}'"
    filters = f"{timed}crop=iw*{across:.6f}:ih*{down:.6f}:{corner},"
    moved = (
        moves.stage(shot_moves, (wide, high), inner, fps, first) if shot_moves else None
    )
    working = moved[0] if moved else inner
    filters += f"zscale=w={working[0]}:h={working[1]}:filter=lanczos,{convert},"
    if gamma:
        filters += colour.curves(gamma)
    filters += grading
    if look.preset and look.strength:
        lut = colour.lut_filter(colour.look_path(look.preset))
        filters += (
            f"split[plain][l];[l]{lut}[look];"
            f"[look][plain]blend=all_mode=normal:all_opacity={look.strength},"
        )
    if playback.reverse:
        filters += f"{BACKWARDS},"
    if moved:
        filters += f"{RGB},{moved[1]},zscale=w={inner[0]}:h={inner[1]}:filter=lanczos,"
    return filters, inner


def _even(edge: float) -> int:
    return max(2, math.ceil(edge / 2 - ROUNDING_NOISE) * 2)


def box_pixels(inset: Inset, frame: tuple[int, int], scale: float) -> tuple[int, int]:
    width, height = frame
    return (
        _even(width * inset.box.width * scale),
        _even(height * inset.box.height * scale),
    )


def _resized(on: Placed, scene: Scene, offset: float) -> str:
    box = on.layer.inset.box
    if not isinstance(box.scale, list):
        return ""
    base = box_pixels(on.layer.inset, scene.frame, 1)
    wide = expression(box.scale, scene.fps, SCALE, variable=f"(t+{offset:.6f})")
    return (
        f",scale=w='max(2,trunc({base[0]}*({wide})/2)*2)'"
        f":h='max(2,trunc({base[1]}*({wide})/2)*2)':eval=frame"
    )


def _translucent(on: Placed, scene: Scene, offset: float) -> str:
    opacity = on.layer.inset.box.opacity
    if isinstance(opacity, list):
        alpha = expression(opacity, scene.fps, OPACITY, variable=f"(T+{offset:.6f})")
        return (
            f",format=gbrap,geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='alpha(X,Y)*{alpha}'"
        )
    if opacity < 1:
        return f",format=gbrap,colorchannelmixer=aa={opacity:.6f}"
    return ""


# setpts truncates to the stream time base (1/fps), which moves every inset frame one
# frame early, so the shift is made in the fine time base.
def _chain(on: Placed, scene: Scene, number: int, shot_first: int) -> str:
    layer = on.layer
    inset, file = layer.inset, layer.file
    assert file.video
    frames, skipped = on.stop - on.first, on.first - layer.first
    size = box_pixels(inset, scene.frame, inset.box.largest_scale())
    crop = inset.crops.get(scene.format)
    part = view(file.video, size[0] / size[1], inset.subject, crop, "fill")
    head, _ = prepare(
        scene.folder,
        file,
        part,
        size,
        scene.fps,
        scene.look,
        scene.final,
        inset.playback._replace(follow=layer.follow),
        (skipped, frames),
        inset.gamma,
        inset.moves,
        grading=scene.grading,
        stabilising=layer.stabilising,
    )
    offset = on.first / scene.fps
    return (
        f"[{number}:V:0]{head}{fitted(size)},{RGB}"
        f"{_resized(on, scene, offset)}{_translucent(on, scene, offset)}"
        f",{FINE_TIME_BASE},setpts=PTS+{(on.first - shot_first) / scene.fps}/TB"
    )


def _overlay(on: Placed, scene: Scene, shot_first: int) -> str:
    box = on.layer.inset.box
    time = f"(t+{shot_first / scene.fps:.6f})"
    where_x = expression(box.x, scene.fps, POSITION, variable=time)
    where_y = expression(box.y, scene.fps, POSITION, variable=time)
    shown = enabled_on(range(on.first - shot_first, on.stop - shot_first), scene.fps)
    return (
        f"overlay=x='main_w*({where_x})-overlay_w/2':y='main_h*({where_y})-overlay_h/2'"
        f":eval=frame:format=gbrp:eof_action=pass:{shown}"
    )


def stack(
    base: str, scene: Scene, first_input: int, shot_first: int
) -> tuple[list[str], str]:
    over = scene.over
    parts: list[str] = []
    label = base
    for number, on in enumerate(over):
        parts.append(
            f"{_chain(on, scene, first_input + number, shot_first)}[inset{number}]"
        )
    for number, on in enumerate(over):
        after = f"stacked{number}"
        parts.append(
            f"[{label}][inset{number}]{_overlay(on, scene, shot_first)}[{after}]"
        )
        label = after
    return parts, label


class Fed(NamedTuple):
    in_: float
    file: File
    offset: float
    speed: Speed
    stabilising: Stabilising | None = None


def fed(on: Placed, fps: float) -> Fed:
    inset = on.layer.inset
    span = (on.first - on.layer.first, on.stop - on.first)
    if inset.freeze:
        return Fed(inset.in_, on.layer.file, 0.0, 1)
    stabilising = on.layer.stabilising
    offset = seek(inset.playback, span, fps, inset.out - inset.in_, stabilising)
    return Fed(inset.in_, on.layer.file, offset, inset.speed, stabilising)


def layers_of(
    insets: Sequence[Inset],
    files: dict[str, File],
    fps: float,
    total_frames: int,
    warnings: list[str],
) -> list[Layer]:
    found = []
    for number, inset in enumerate(insets, 1):
        first, stop = (frame_at(edge, fps) for edge in (inset.from_, inset.to))
        if first >= total_frames:
            warnings.append(
                f"Inset {number} is left out: it starts after the reel ends."
            )
            continue
        if stop > total_frames:
            warnings.append(
                f"Inset {number} is cut short at {total_frames / fps:.2f} s."
            )
        found.append(Layer(inset, files[inset.file], first, min(stop, total_frames)))
    return found
