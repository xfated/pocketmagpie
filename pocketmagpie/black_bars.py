import os
from pathlib import Path
from typing import Literal

from pocketmagpie import health
from pocketmagpie.machines import cancellable, job
from pocketmagpie.presets import Format, h264, presets
from pocketmagpie.recipes import VIDEO_NAME
from pocketmagpie.render import frame_size, render_step, rendered
from pocketmagpie.scan import File, Video, read_video
from pocketmagpie.scopes import WHOLE
from pocketmagpie.state import (
    Folder,
    State,
    UserError,
    folder_settings,
    refuse_links,
    short_fingerprint,
)
from pocketmagpie.tools import run_tool

WITH_BARS = "_with_bars"
SAME_SHAPE_SLACK = 0.01
CINEMA_RATIO = 7 / 3


class ShapeWithBars(State):
    format: str
    width: int
    height: int
    black: Literal["above and below", "at the sides"]
    file: str | None


def finished_video(folder: Folder, name: str) -> Path:
    finals = [path for path, made in rendered(folder, None).items() if made.final]
    given = Path(os.path.expanduser(name))
    for path in finals:
        if given.name == path.name and (
            name == path.name
            or any(
                place.is_file() and place.samefile(path)
                for place in (given, folder.root / given)
            )
        ):
            return path
    names = ", ".join(path.name for path in finals)
    fix = f"name one of: {names}" if names else "pmag render --final"
    raise UserError(f"{name} isn't a finished video of this folder. Fix: {fix}")


def _why_no_bars(video: Path, found: Video) -> str | None:
    parts = VIDEO_NAME.fullmatch(video.stem)
    if parts and parts["format"].endswith(WITH_BARS):
        return (
            f"{video.name} already has black bars. Fix: name the video it was made from"
        )
    if found.width <= found.height:
        return (
            f"{video.name} isn't wider than high, so it gets no black bars. "
            "Fix: name a horizontal video"
        )
    return None


def _read(video: Path) -> Video:
    found = read_video(video)
    if not found:
        raise UserError(f"{video.name} has no picture. Fix: pmag render --final")
    return found


def _read_wide(video: Path) -> Video:
    found = _read(video)
    if reason := _why_no_bars(video, found):
        raise UserError(reason)
    return found


def _same(ratio: float, other: float) -> bool:
    return abs(ratio / other - 1) <= SAME_SHAPE_SLACK


def _ratio(style: Format) -> float:
    across, down = style.shape()
    return across / down


def _is_offered(style: Format, source: float) -> bool:
    ratio = _ratio(style)
    cinema = ratio >= CINEMA_RATIO * (1 - SAME_SHAPE_SLACK)
    return not cinema and not _same(ratio, source)


def _widest_first(entry: tuple[str, Format]) -> float:
    ratio = _ratio(entry[1])
    return -ratio if ratio >= 1 else 0


def _filters(width: int, height: int) -> str:
    scale = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:"
        "force_divisible_by=2:flags=lanczos"
    )
    return f"{scale},pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1"


def _options(style: Format, found: Video, width: int, height: int) -> list[str]:
    encoder = h264(style.bitrate_mbps, keyframe_every=round(found.fps * 2))
    return [
        *("-map", "0:v:0", "-map", "0:a?", "-vf", _filters(width, height)),
        *encoder,
        *("-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart"),
    ]


def _copy_of(video: Path, format_: str, made_from: list[object]) -> Path:
    parts = VIDEO_NAME.fullmatch(video.stem)
    assert parts
    short = short_fingerprint(made_from, 8)
    revision = f"r{parts['revision']}{parts['letter']}"
    name = f"{parts['project']}-{format_}{WITH_BARS}-{revision}-{short}.mp4"
    return video.with_name(name)


class _Planned(State):
    shape: ShapeWithBars
    options: list[str]
    output: Path


def _planned(folder: Folder, video: Path, found: Video) -> list[_Planned]:
    source = found.width / found.height
    shown = File(id="video", path=video.name, copies=[], kind="video", video=found)
    formats = sorted(presets(folder).formats.items(), key=_widest_first)
    planned = []
    for name, style in formats:
        if not _is_offered(style, source):
            continue
        width, height, _ = frame_size(style, [(shown, WHOLE)])
        options = _options(style, found, width, height)
        output = _copy_of(video, name, [video.name, width, height, *options])
        wider = width / height > source
        shape = ShapeWithBars(
            format=name,
            width=width,
            height=height,
            black="at the sides" if wider else "above and below",
            file=output.name if output.exists() else None,
        )
        planned.append(_Planned(shape=shape, options=options, output=output))
    return planned


def shapes_with_bars(folder: Folder, video: Path) -> list[ShapeWithBars]:
    found = _read(video)
    if _why_no_bars(video, found):
        return []
    return [each.shape for each in _planned(folder, video, found)]


def shapes_to_save(folder: Folder, video: Path) -> list[ShapeWithBars]:
    return [each.shape for each in _planned(folder, video, _read_wide(video))]


def save_with_bars(folder: Folder, video: Path, formats: list[str]) -> list[Path]:
    found = _read_wide(video)
    offered = {each.shape.format: each for each in _planned(folder, video, found)}
    choose = f"Fix: choose from {', '.join(offered)}"
    if not formats:
        raise UserError(f"No format was named. {choose}")
    for name in formats:
        if name not in offered:
            raise UserError(f"{video.name} can't have black bars in {name!r}. {choose}")
    step = render_step(folder, final=True)
    settings = folder_settings(folder).health
    with cancellable(step.stamps):
        health.wait_for_room("rendering", settings)
        with job(folder, step):
            health.require_room(settings)
            for name in formats:
                _pad(video, offered[name], found.duration)
    return [offered[name].output for name in formats]


def _pad(video: Path, planned: _Planned, seconds: float) -> None:
    if planned.output.exists():
        return
    refuse_links(planned.output)
    run_tool(
        "ffmpeg",
        "-i",
        video,
        *planned.options,
        output=planned.output,
        folder=video.parent,
        timeout=60 + 10 * seconds,
        while_working=True,
    )
