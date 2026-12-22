import subprocess

import numpy as np

from pocketmagpie import transitions
from pocketmagpie.tools import find_tool
from pocketmagpie.transitions.base import Then, Window

FPS = 30


def joined(cache, name, before, after, *, frame=(90, 160), frames=12, **settings):
    width, height = frame
    on = Window(width, height, FPS, frames, cache)
    graph = transitions.graph(Then(transition=name, settings=settings), on)
    command = [find_tool("ffmpeg"), "-v", "error"]
    for source in (before, after):
        first, comma, rest = source.partition(",")
        sized = f"{first}:s={width}x{height}:r={FPS}{comma}{rest}"
        command += ["-f", "lavfi", "-i", sized]
    inputs = ";".join(
        f"[{number}:v]format=gbrp,trim=end_frame={frames}[{label}]"
        for number, label in enumerate("ab")
    )
    command += ["-filter_complex", f"{inputs};{graph}[out]", "-map", "[out]"]
    command += ["-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    raw = subprocess.run(command, check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3).astype(float)


def flat(colour):
    return f"color=c={colour}"
