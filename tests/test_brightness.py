import json
import subprocess

import pytest
import test_transitions
from helpers import pmag
from typer.testing import CliRunner

from pocketmagpie.analyse import _shots_path, load_shots
from pocketmagpie.assemble import load_revision
from pocketmagpie.brightness import brightness
from pocketmagpie.cli import app
from pocketmagpie.colour import Tone
from pocketmagpie.tools import find_tool

trip = test_transitions.trip
folder = test_transitions.folder
CUT = {"transition": "cut"}
DARK_GREY, LIGHT_GREY = (
    60,
    148,
)  # 0.2 and 0.6 of full light: video luma runs from 16 to 235.


def filmed_at(folder, lights_of_each_clip):
    files = [clip.file for clip in load_revision(folder).clips]
    tones = {
        file: [Tone(light=light, black=0, white=1) for light in lights]
        for file, lights in zip(files, lights_of_each_clip, strict=True)
    }
    load_shots(folder).model_copy(update={"tones": tones}).save(_shots_path(folder))


def grey_video(path, *luma_levels):
    parts = [
        f"color=c=white@1:s=64x64:r=8:d=1,geq=lum={level}:cb=128:cr=128"
        for level in luma_levels
    ]
    chains = ";".join(f"{part}[{n}]" for n, part in enumerate(parts))
    names = "".join(f"[{n}]" for n in range(len(parts)))
    joined = f"{chains};{names}concat=n={len(parts)}:v=1"
    subprocess.run(
        [find_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", joined, path],
        check=True,
    )
    return path


def test_the_light_of_the_shots_is_weighed_by_their_length(
    folder, monkeypatch, tmp_path
):
    test_transitions.two_shots(folder, monkeypatch, CUT)
    cut = load_revision(folder)
    draft = grey_video(tmp_path / "draft.mp4", DARK_GREY, LIGHT_GREY)
    filmed_at(folder, [[0.9, 0.2, 0.9], [0.4, 0.6]])
    first, second = (clip.length for clip in cut.clips)
    clips, video = brightness(folder, cut, draft)
    assert clips == pytest.approx((0.2 * first + 0.5 * second) / (first + second))
    assert video == pytest.approx(0.4, abs=0.01)

    filmed_at(folder, [[0.2, 0.2], []])
    assert brightness(folder, cut, draft) is None
    _shots_path(folder).unlink()
    assert brightness(folder, cut, draft) is None


def test_a_draft_that_an_effect_makes_darker_than_its_clips_is_named(
    folder, monkeypatch
):
    def names():
        return [entry["what"] for entry in pmag("review-pack")["to_fix"]]

    test_transitions.two_shots(folder, monkeypatch, CUT)
    [video] = pmag("render", "--draft")["files"]
    filmed_at(folder, [[1], [1]])
    light = brightness(folder, load_revision(folder), video).draft
    filmed_at(folder, [[light], [light]])
    assert "darker" not in names()
    dark = {"effect": "tone", "from": 0, "to": 1.1, "settings": {"exposure": -0.5}}
    pmag("build", json.dumps(json.loads(run_plain("build")) | {"effects": [dark]}))
    assert "darker" in names()


def run_plain(*args):
    return CliRunner().invoke(app, [*args]).stdout
