import subprocess

import numpy as np

from pocketmagpie import colour, compose
from pocketmagpie.tools import find_tool

PLAIN = "format=gbrp"
CASES = {
    "plain": ("color=gray", PLAIN),
    "plain_white": ("color=white", PLAIN),
    "plain_from_yuv420p": ("color=gray", f"format=yuv420p,{PLAIN}"),
    "plain_from_yuv422p": ("color=gray", f"format=yuv422p,{PLAIN}"),
    "plain_from_yuv444p": ("color=gray", f"format=yuv444p,{PLAIN}"),
    "plain_from_yuv420p10": ("color=gray", f"format=yuv420p10le,{PLAIN}"),
    "app": ("color=gray", f"format=yuv420p,{colour.FROM_709},{compose.RGB}"),
    "app_10_bit": (
        "color=gray",
        f"format=yuv420p10le,{colour.FROM_709},{compose.RGB}",
    ),
    "app_from_709": ("color=gray", f"format=yuv420p,{colour.FROM_709},{PLAIN}"),
    "app_and_out": (
        "color=gray",
        f"format=yuv420p,{colour.FROM_709},{compose.RGB},{compose.OUT}",
    ),
    "native_rgb": ("color=gray", "format=rgb24,format=gbrp"),
    "accurate": ("color=gray", f"scale=flags=accurate_rnd,{PLAIN}"),
    "full_chroma": ("color=gray", f"scale=flags=full_chroma_int,{PLAIN}"),
}
BLEND = (
    "format=yuv444p10le,format=gbrp,split[a][b]"
    ";[a][b]blend=all_mode=overlay:all_opacity=0.9"
)


def measured(source, chain, width, height, *flags):
    made = subprocess.run(
        [find_tool("ffmpeg"), "-v", "error", *flags, "-f", "lavfi", "-i"]
        + [f"{source}:s={width}x{height}:r=30:d=1", "-vf", chain, "-frames:v", "1"]
        + ["-f", "rawvideo", "-pix_fmt", "gbrp", "-"],
        check=False,
        capture_output=True,
    )
    if made.returncode or made.stderr:
        return made.stderr.decode()[-200:]
    picture = np.frombuffer(made.stdout, np.uint8).reshape(3, height, width)
    dark = np.flatnonzero(picture.max(axis=(0, 1)) < 25)
    return f"usual={np.median(picture):.0f} dark columns={len(dark)} {dark[:1]}"


def test_probe():
    lines = [
        f"{name} {size} {measured(*case, *size)}"
        for name, case in [*CASES.items(), ("blend_alone", ("color=gray", BLEND))]
        for size in [(1080, 1920), (100, 400), (720, 1280), (400, 100)]
    ]
    lines.append(
        f"plain no_simd {measured('color=gray', PLAIN, 1080, 1920, '-cpuflags', '0')}"
    )
    raise AssertionError("\n".join(["PROBE", *lines]))
