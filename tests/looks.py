import subprocess
from pathlib import Path

import numpy as np
from contracts.checks import FPS

from pocketmagpie import effects
from pocketmagpie.tools import find_tool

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
        f"format=gbrp,setpts=PTS+{first}/{FPS}/TB,{made}",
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


def through_effect(
    name: str,
    clip: np.ndarray,
    start: int = 0,
    first: int = 0,
    end: int | None = None,
    **settings,
) -> np.ndarray:
    frames, tall, wide, _ = clip.shape
    tool = effects.EFFECTS[name]
    on = effects.Canvas(
        wide,
        tall,
        FPS,
        start / FPS,
        (end or first + frames) / FPS,
        None,
        first,
        frames,
        name,
    )
    made = tool.make(on, **dict(tool.settings.model_validate(settings)))
    command = [find_tool("ffmpeg"), "-v", "error", "-f", "rawvideo"]
    command += ["-pix_fmt", "rgb24", "-s", f"{wide}x{tall}", "-r", str(FPS)]
    command += [
        "-i",
        "pipe:0",
        "-vf",
        f"format=gbrp,setpts=PTS+{first}/{FPS}/TB,{made}",
    ]
    command += ["-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    raw = subprocess.run(
        command, check=True, capture_output=True, input=clip.tobytes()
    ).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, tall, wide, 3)
