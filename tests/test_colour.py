import subprocess

import numpy as np
import pytest

from pocketmagpie import colour
from pocketmagpie.colour import Tone, curves, match, measure_tone, middle
from pocketmagpie.scan import File, Video
from pocketmagpie.state import FolderSettings, open_folder
from pocketmagpie.tools import find_tool


def ramp(red=0, blue=0):
    """Greys from dark to bright, with a tint."""
    grey = np.linspace(40, 200, 10_000)
    return np.stack([grey + red, grey, grey + blue], axis=1)[None].astype(np.uint8)


def test_a_tone_is_the_light_and_the_tint_of_the_grey_parts():
    tone = measure_tone(ramp(red=10, blue=-15))
    assert tone.light == pytest.approx(120 / 255, abs=0.01)
    assert tone.black == pytest.approx(42 / 255, abs=0.01)
    assert tone.white == pytest.approx(199 / 255, abs=0.01)
    assert (tone.red, tone.blue) == pytest.approx((10 / 255, -15 / 255), abs=0.003)
    # A blue sea next to it is no tint, and without grey parts nothing is known.
    sea = np.full((1, 20_000, 3), (20, 90, 160), np.uint8)
    assert measure_tone(np.hstack([ramp(red=10), sea])).blue == 0
    assert measure_tone(sea).blue is None
    assert middle([tone, measure_tone(sea)]).blue == tone.blue
    assert middle([]) is None


def test_matching_goes_part_of_the_way_and_never_far():
    def after(goal, strength=1.0):
        """The middle grey of each channel after matching a clip with no tint."""
        mine = Tone(light=0.4, black=0, white=1, red=0, blue=0)
        gamma = match(mine, Tone(black=0, white=1, **goal), strength)
        grey = "color=c=0x666666:s=64x64,format=gbrpf32le"
        source = ["-f", "lavfi", "-i", f"{grey},{curves(gamma)}format=rgb24"]
        command = [find_tool("ffmpeg"), "-v", "error", *source, "-frames:v", "1"]
        raw = subprocess.run(
            [*command, "-f", "rawvideo", "-"], check=True, capture_output=True
        ).stdout
        return np.frombuffer(raw, np.uint8).reshape(-1, 3).mean(axis=0) / 255

    near = pytest.approx
    assert after({"light": 0.46}) == near([0.46] * 3, abs=0.01)
    assert after({"light": 0.46}, 0.5) == near([0.43] * 3, abs=0.01)
    assert after({"light": 0.9}) == near([0.48] * 3, abs=0.01)
    assert after({"light": 0.1}) == near([0.32] * 3, abs=0.01)
    tinted = after({"light": 0.4, "red": 0.02, "blue": -0.3})
    assert tinted == near([0.42, 0.4, 0.37], abs=0.01)

    grey = Tone(light=0.4, black=0, white=1)
    assert match(grey, Tone(light=0.4, black=0, white=1, red=0.1), 1) is None
    assert match(grey, Tone(light=0.5, black=0, white=1), 0) is None
    dark, bright = Tone(light=0, black=0, white=0), Tone(light=1, black=1, white=1)
    assert match(dark, bright, 1)[0] < 1 < match(bright, dark, 1)[0]
    # A tint never passes its limit, at any level, also with dark or bright greys.
    levels = np.linspace(0, 1, 1001)
    for light, goal in ((0.1, 0.02), (0.1, 0.3), (0.9, 0.99)):
        for grey in (0.129, 0.85, 1):
            mine = Tone(light=light, black=0, white=1, grey=grey, red=0.11, blue=0)
            wanted = Tone(light=goal, black=0, white=1, grey=0.5, red=0, blue=0)
            red, green, _ = match(mine, wanted, 1)
            apart = levels**green - levels**red
            # The curves are stored to three places, which adds a hair.
            assert apart.min() >= 0 and 0.005 < apart.max() <= 0.0302


def test_warnings_say_how_to_correct_a_clip(tmp_path):
    folder = open_folder(tmp_path)
    facts = {"width": 64, "height": 64, "rotation": 0, "fps": 30, "nominal_fps": 30}
    facts |= {"start": 0, "duration": 1, "bit_depth": 10, "primaries": "x"}
    about = {"copies": [], "kind": "video", "camera": "dji"}

    def found(profile, transfer, black=0.0, ids=("c1",)):
        settings = FolderSettings(colour_profiles={"dji": profile})
        settings.save(folder.state / "folder.json")
        video = Video(**facts, matrix="x", transfer=transfer)
        files = [File(id=id, path=id, clip=id, **about, video=video) for id in ids]
        tone = Tone(light=0.4, black=black, white=0.6)
        return " ".join(colour.warnings(folder, files, {id: [tone] for id in ids}))

    unknown = found("auto", "log", black=0.1, ids=("c1", "c2"))
    assert unknown.startswith(
        "c1, c2: the file doesn't say how its colour was recorded"
    )
    assert "c1, c2: there is so little contrast" in unknown
    assert "pmag set-folder colour_profiles.dji=<profile>" in unknown
    for profile, transfer, problem in (
        ("auto", "bt709", ""),
        ("auto", "smpte2084", ""),
        ("normal", "arib-std-b67", "set to normal"),
        ("dlog", "arib-std-b67", "set to dlog"),
        ("normal", "log", ""),
        ("hdr", "bt709", "set to hdr"),
        ("hdr", "smpte2084", ""),
        ("hdr", "log", ""),
    ):
        warning = found(profile, transfer)
        assert problem in warning
        assert bool(warning) == bool(problem)
    assert "may be log" in found("normal", "bt709", black=0.1)
    assert found("dlog2", "bt709", black=0.1) == ""
    assert found("normal", "bt709", black=0.04) == ""  # Little light, but with black.
