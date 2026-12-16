"""Run the ffmpeg commands in README section 8.7 exactly as they are written there."""

import itertools
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from pocketmagpie.tools import find_tool

ROOT = Path(__file__).parents[1]
FFMPEG = find_tool("ffmpeg")
SECTION = (ROOT / "README.md").read_text().split("### 8.7")[1].split("### 8.8")[0]
PROXY, H264, HEVC_ENDING = re.findall(r"```sh\n(.*?)```", SECTION, re.DOTALL)
HEVC = H264[: H264.index("  setsar=1")] + HEVC_ENDING
BT709 = dict.fromkeys(("color_primaries", "color_transfer", "color_space"), "bt709")
SQUARE = {"sample_aspect_ratio": "1:1"}


def ffmpeg(*args):
    command = [FFMPEG, "-v", "error", *map(str, args)]
    return subprocess.run(command, check=True, capture_output=True).stdout


def cube(path, scale):
    """A LUT that multiplies red, green and blue by `scale`."""
    rows = [f"{r} {g} {b}\n" for b, g, r in itertools.product((0, scale), repeat=3)]
    path.write_text("LUT_3D_SIZE 2\n" + "".join(rows))


@pytest.fixture
def run(tmp_path):
    """Returns a function that runs a command and gives its video's facts and the
    middle row of its frames.

    Rows hold brightness from 0 (black) to 1 (white).
    """
    cube(tmp_path / "conversion.cube", 4)
    cube(tmp_path / "look.cube", 0.5)

    def run(command, clip, start=0):
        if sys.platform != "darwin":
            # The fastest preset: the pictures are checked, not how well they are packed.
            command = command.replace("h264_videotoolbox", "libx264 -preset ultrafast")
            command = command.replace("hevc_videotoolbox", "libx265 -preset ultrafast")
        out = tmp_path / "out.mp4"
        variables = {
            "PATH": f"{Path(FFMPEG).parent}:{os.environ['PATH']}",
            "clip": str(clip),
            "start": str(start),
            "out": str(out),
            "conversion_lut": str(tmp_path / "conversion.cube"),
            "look_lut": str(tmp_path / "look.cube"),
        }
        subprocess.run(["sh", "-c", command], check=True, env=variables)
        ffprobe = [find_tool("ffprobe"), "-v", "error", "-of", "json"]
        show = ["-show_streams", "-show_entries", "packet=pts_time,flags"]
        facts = json.loads(subprocess.check_output([*ffprobe, *show, out]))
        stream = facts["streams"][0]
        # All rows of all frames would take hundreds of MB.
        rows = ["-vf", "crop=iw:2:0:ih/2", "-pix_fmt", "yuv420p10le"]
        raw = ffmpeg("-i", out, *rows, "-f", "rawvideo", "-")
        # Two rows of brightness, then one of colour.
        frames = np.frombuffer(raw, "<u2").reshape(-1, 3, stream["width"])
        return stream, facts["packets"], (frames[:, 0] - np.float32(64)) / 876

    return run


def plain_clip(path, luma, tags, cr=512):
    """A lossless 10-bit clip, 2 s at 30 fps, with the given brightness formula."""
    source = (
        f"color=s=640x360:r=30:d=2,format=yuv420p10le,geq=lum='{luma}':cb=512:cr={cr}"
    )
    ffmpeg("-f", "lavfi", "-i", f"{source},setparams={tags}", "-c:v", "ffv1", path)
    return path


@pytest.mark.parametrize(
    ("clip", "width", "height"),
    [
        ("portrait_hlg.mov", 720, 1280),
        ("late_start.mp4", 1280, 720),
        ("wide.mp4", 1280, 540),
    ],
)
def test_proxy_is_upright_rec709_and_quick_to_seek(run, clip, width, height):
    stream, packets, _ = run(PROXY, ROOT / "tests/synthetic" / clip)
    expected = {"width": width, "height": height, "pix_fmt": "yuv420p"} | BT709 | SQUARE
    assert expected.items() <= stream.items()
    assert float(stream["start_time"]) == 0
    keyframes = [float(p["pts_time"]) for p in packets if "K" in p["flags"]]
    assert max(np.diff(keyframes)) <= 0.5


def test_hdr_is_tone_mapped(run, tmp_path):
    hlg = "color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc:range=tv"
    # Left to right: mid-grey, paper white and the brightest highlight.
    thirds = "64+876*if(lt(X,W/3),0.38,if(lt(X,W*2/3),0.75,1))"
    _, _, frames = run(PROXY, plain_clip(tmp_path / "hlg.mkv", thirds, hlg))
    # Apple's avconvert gives 0.31, 0.60 and 0.99 for the same patches.
    middles = frames[10, [200, 640, 1080]]
    np.testing.assert_allclose(middles, [0.28, 0.61, 0.91], atol=0.02)


@pytest.mark.parametrize(
    ("command", "expected", "tolerance"),
    [
        (H264, {"codec_name": "h264", "pix_fmt": "yuv420p"}, 0.008),
        (HEVC, {"codec_tag_string": "hvc1", "pix_fmt": "yuv420p10le"}, 0.003),
    ],
)
def test_final_applies_the_luts_to_the_chosen_frames(
    run, tmp_path, command, expected, tolerance
):
    # Reddish, and brighter in each frame. The sides, which get cropped off, are white.
    # The file has no colour tags, like unknown log.
    luma = "if(lt(abs(X-W/2),H*9/32),64+876*(0.05+N/400),940)"
    clip = plain_clip(tmp_path / "log.mkv", luma, "range=tv", cr=536)
    # Just after frame 15 starts, so the first whole frame is 16.
    stream, _, frames = run(command, clip, start=0.51)
    expected |= {"width": 1080, "height": 1920, "nb_frames": "30"} | BT709 | SQUARE
    assert expected.items() <= stream.items()
    assert float(stream["start_time"]) == 0
    # Four times brighter, then 60% of the look halves that: 4 * (0.4 + 0.6 / 2).
    wanted = (0.05 + np.arange(16, 46) / 400) * 2.8
    for x in (40, 540, 1040):
        np.testing.assert_allclose(frames[:, x], wanted, atol=tolerance)
