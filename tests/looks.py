import subprocess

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
    **settings,
) -> np.ndarray:
    tool = effects.EFFECTS[name]
    on = effects.Canvas(edge, edge, FPS, 0, SECONDS, None, first, FPS, name)
    made = tool.make(on, **dict(tool.settings.model_validate(settings)))
    size = f"s={edge}x{edge}:r={FPS}:d={SECONDS}"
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
    return np.frombuffer(raw, np.uint8).reshape(frames, edge, edge, 3).astype(float)
