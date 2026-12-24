from pathlib import Path

import numpy as np
from contracts.checks import FPS, ROUNDING, rgb_frames

from pocketmagpie import effects, transitions
from pocketmagpie.tools import run_tool
from pocketmagpie.transitions.base import Then, Window

SECONDS = 1
# ffmpeg 8.0.1 on Intel leaves the last columns black when it changes yuv420p to gbrp at a width that is not a multiple of 16.
TO_RGB = "format=yuv444p,format=gbrp"


def look_frames(
    name: str,
    edge: int,
    backdrop: str = "gray",
    frames: int = 3,
    first: int = 0,
    source: str | None = None,
    frame_height: int | None = None,
    cache: Path | None = None,
    painted: str = "null",
    **settings,
) -> np.ndarray:
    tall = frame_height or edge
    tool = effects.EFFECTS[name]
    on = effects.Canvas(edge, tall, FPS, 0, SECONDS, cache, first, FPS, name)
    made = tool.make(on, **dict(tool.settings.model_validate(settings)))
    size = f"s={edge}x{tall}:r={FPS}:d={SECONDS}"
    picture = f"{source}={size}" if source else f"color={backdrop}:{size}"
    graph = f"{TO_RGB},{painted},setpts=PTS+{first}/{FPS}/TB,{made}"
    arguments = ["-f", "lavfi", "-i", picture, "-vf", graph]
    return rgb_frames(arguments, edge, tall, frames).astype(float)


def made_filter(name: str, width: int, height: int, **settings) -> str:
    tool = effects.EFFECTS[name]
    on = effects.Canvas(width, height, FPS, 0, SECONDS, None, 0, FPS, name)
    return tool.make(on, **dict(tool.settings.model_validate(settings)))


def layer_frames(path: Path, size: tuple[int, int]) -> np.ndarray:
    raw = run_tool("ffmpeg", "-i", path, "-f", "rawvideo", "-pix_fmt", "gray")
    return np.frombuffer(raw, np.uint8).reshape(-1, size[1], size[0])


def box(edge: int, left: float, top: float, side: float, colour: str = "white") -> str:
    x, y, size = (round(edge * part) for part in (left, top, side))
    return f"format=yuv444p,drawbox=x={x}:y={y}:w={size}:h={size}:color={colour}:t=fill,format=gbrp"


def frames_match_plain_on_both_sides_of_a_step(
    name: str, setting: str, before: object, after: object, **settings: object
) -> None:
    step = 3
    hold = [
        {"at": 0, "value": before},
        {"at": step / FPS, "value": after, "ease": "hold"},
    ]
    keyed = look_frames(name, 64, frames=6, **settings | {setting: hold})
    old = look_frames(name, 64, frames=6, **settings | {setting: before})
    new = look_frames(name, 64, frames=6, **settings | {setting: after})
    assert np.abs(old[step - 1] - new[step - 1]).max() > 3 * ROUNDING
    assert np.abs(keyed[:step] - old[:step]).max() <= ROUNDING
    assert np.abs(keyed[step:] - new[step:]).max() <= ROUNDING


def through_effect(
    name: str,
    clip: np.ndarray,
    start: int = 0,
    first: int = 0,
    end: int | None = None,
    cache: Path | None = None,
    then: tuple[tuple[str, dict], ...] = (),
    **settings,
) -> np.ndarray:
    frames, tall, wide, _ = clip.shape
    stop = first + frames if end is None else end
    made = []
    for number, (effect, given) in enumerate([(name, settings), *then]):
        tool = effects.EFFECTS[effect]
        on = effects.Canvas(
            wide,
            tall,
            FPS,
            start / FPS,
            stop / FPS,
            cache,
            first,
            frames,
            f"{effect}{number}",
        )
        made.append(tool.make(on, **dict(tool.settings.model_validate(given))))
    command = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{wide}x{tall}"]
    command += ["-r", str(FPS), "-i", "pipe:0"]
    command += ["-vf", f"format=gbrp,setpts=PTS+{first}/{FPS}/TB,{','.join(made)}"]
    return rgb_frames(command, wide, tall, fed=clip.tobytes())


def joined(cache, name, before, after, /, *, frame=(90, 160), frames=12, **settings):
    width, height = frame
    on = Window(width, height, FPS, frames, cache)
    graph = transitions.graph(Then(transition=name, settings=settings), on)
    command = []
    for source in (before, after):
        first, comma, rest = source.partition(",")
        sized = f"{first}:s={width}x{height}:r={FPS}{comma}{rest}"
        command += ["-f", "lavfi", "-i", sized]
    inputs = ";".join(
        f"[{number}:v]{TO_RGB},trim=end_frame={frames}[{label}]"
        for number, label in enumerate("ab")
    )
    command += ["-filter_complex", f"{inputs};{graph}[out]", "-map", "[out]"]
    return rgb_frames(command, width, height).astype(float)


def flat(colour):
    return f"color=c={colour}"


def shot(cache, source, frame=(90, 160), *, frames) -> np.ndarray:
    return joined(cache, "cut", source, source, frame=frame, frames=frames)
