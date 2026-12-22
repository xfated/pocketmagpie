import subprocess
from pathlib import Path

import numpy as np
from contracts.checks import FPS

from pocketmagpie import effects
from pocketmagpie.tools import find_tool, run_tool

SECONDS = 1


def rgb_frames(
    arguments: list[str], width: int, height: int, frames: int
) -> np.ndarray:
    command = [find_tool("ffmpeg"), "-v", "error", *arguments]
    command += ["-frames:v", str(frames), "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    raw = subprocess.run(command, check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(frames, height, width, 3)


def look_frames(
    name: str,
    edge: int,
    backdrop: str = "gray",
    frames: int = 3,
    first: int = 0,
    source: str | None = None,
    frame_height: int | None = None,
    cache: Path | None = None,
    **settings,
) -> np.ndarray:
    tall = frame_height or edge
    tool = effects.EFFECTS[name]
    on = effects.Canvas(edge, tall, FPS, 0, SECONDS, cache, first, FPS, name)
    made = tool.make(on, **dict(tool.settings.model_validate(settings)))
    size = f"s={edge}x{tall}:r={FPS}:d={SECONDS}"
    picture = f"{source}={size}" if source else f"color={backdrop}:{size}"
    graph = f"format=gbrp,setpts=PTS+{first}/{FPS}/TB,{made}"
    arguments = ["-f", "lavfi", "-i", picture, "-vf", graph]
    return rgb_frames(arguments, edge, tall, frames).astype(float)


def made_filter(name: str, width: int, height: int, **settings) -> str:
    tool = effects.EFFECTS[name]
    on = effects.Canvas(width, height, FPS, 0, SECONDS, None, 0, FPS, name)
    return tool.make(on, **dict(tool.settings.model_validate(settings)))


def layer_frames(path: Path, size: tuple[int, int]) -> np.ndarray:
    raw = run_tool("ffmpeg", "-i", path, "-f", "rawvideo", "-pix_fmt", "gray")
    return np.frombuffer(raw, np.uint8).reshape(-1, size[1], size[0])
