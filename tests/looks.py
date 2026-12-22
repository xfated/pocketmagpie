import subprocess
from pathlib import Path

import numpy as np
from contracts.checks import FPS, ROUNDING

from pocketmagpie import effects
from pocketmagpie.tools import find_tool, run_tool

SECONDS = 1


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
    command = [find_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", picture]
    command += [
        "-vf",
        f"format=gbrp,{painted},setpts=PTS+{first}/{FPS}/TB,{made}",
        "-frames:v",
        str(frames),
    ]
    command += ["-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    raw = subprocess.run(command, check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(frames, tall, edge, 3).astype(float)


def made_filter(name: str, width: int, height: int, **settings) -> str:
    tool = effects.EFFECTS[name]
    on = effects.Canvas(width, height, FPS, 0, SECONDS, None, 0, FPS, name)
    return tool.make(on, **dict(tool.settings.model_validate(settings)))


def layer_frames(path: Path, size: tuple[int, int]) -> np.ndarray:
    raw = run_tool("ffmpeg", "-i", path, "-f", "rawvideo", "-pix_fmt", "gray")
    return np.frombuffer(raw, np.uint8).reshape(-1, size[1], size[0])


def box(edge: int, left: float, top: float, side: float, colour: str = "white") -> str:
    x, y, size = (round(edge * part) for part in (left, top, side))
    return f"drawbox=x={x}:y={y}:w={size}:h={size}:color={colour}:t=fill"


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
