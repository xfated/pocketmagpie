"""The generated clips must keep the awkward properties that other tests rely on."""

import json
import subprocess
from pathlib import Path

import pytest

from pocketmagpie.tools import find_tool

FIXTURES = Path(__file__).parent / "synthetic"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("landscape.mp4", {"width": 320, "height": 180}),
        (
            "portrait_hlg.mov",
            {
                "width": 320,
                "rotation": -90,
                "pix_fmt": "yuv420p10le",
                "color_transfer": "arib-std-b67",
                "color_primaries": "bt2020",
            },
        ),
        ("variable_rate.mp4", {"r_frame_rate": "30/1", "avg_frame_rate": "27/1"}),
        ("late_start.mp4", {"start_time": "0.500000", "file_start": "0.000000"}),
        ("slow_motion.mp4", {"avg_frame_rate": "120/1"}),
        ("wide.mp4", {"width": 322, "height": 136}),
        ("two_scenes.mp4", {"width": 320, "height": 180, "duration": "6.000000"}),
    ],
)
def test_fixture_keeps_its_property(name, expected):
    command = [find_tool("ffprobe"), "-v", "error", "-show_streams", "-show_format"]
    out = subprocess.run(
        [*command, "-of", "json", FIXTURES / name], check=True, capture_output=True
    )
    probed = json.loads(out.stdout)
    stream = probed["streams"][0] | {"file_start": probed["format"]["start_time"]}
    for side_data in stream.get("side_data_list", []):
        stream |= side_data
    assert expected.items() <= stream.items()
