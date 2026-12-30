import json
import tempfile
from functools import cache
from pathlib import Path

import cv2
import numpy as np
import pytest
from contracts.checks import ffmpeg, make_picture
from typer.testing import CliRunner

from pocketmagpie import effects, samples, transitions
from pocketmagpie.cli import app
from pocketmagpie.state import UserError
from pocketmagpie.tools import run_tool

SMALL_HEIGHT = 128
SHOWN = 1.0
HIDDEN_MORE = 0.5
SAME_AFTER_MOTION = 5
MIXED = 20
PLAIN_FRAMES, EFFECT_FRAMES_AFTER = 10, 20
# The contract tests draw every effect and transition. These are for what samples.py does.
# A grey layer can make ffmpeg 8 write a full-range sample: tear draws grey layers.
SAMPLED_EFFECTS = ["blur", "flat", "overlay", "vignette"]
SAMPLED_TRANSITIONS = ["cut", "mix", "reveal", "tear", "wall"]


@pytest.fixture(autouse=True)
def small_samples(monkeypatch):
    monkeypatch.setattr(samples, "HEIGHT", SMALL_HEIGHT)
    monkeypatch.setattr(samples, "WIDTH", SMALL_HEIGHT * 9 // 16)


def frames_of(path):
    video = cv2.VideoCapture(str(path))
    found = []
    while True:
        ok, frame = video.read()
        if not ok:
            return np.array(found, dtype=int)
        found.append(frame)


@cache
def plain(picture, frames, height):
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work).resolve()
        run_tool(
            "ffmpeg",
            *("-filter_complex", f"{picture(frames)},format=yuv420p[v]"),
            *("-map", "[v]", *samples.ENCODE, "-frames:v", str(frames)),
            output=folder / "plain.mp4",
            folder=folder,
        )
        return frames_of(folder / "plain.mp4")


def gaps(played, reference):
    return np.abs(played - reference).mean(axis=(1, 2, 3))


def drawn_plain(picture, frames):
    return plain(picture, frames, samples.HEIGHT)


@pytest.mark.parametrize("name", SAMPLED_EFFECTS)
def test_an_effect_sample_plays_and_changes_the_picture_only_after_it_starts(
    name, library
):
    played = frames_of(samples.sample(name))
    assert played.shape[:3] == (samples.EFFECT_FRAMES, samples.HEIGHT, samples.WIDTH)
    gap = gaps(played, drawn_plain(samples._sunset, samples.EFFECT_FRAMES))
    before, during = gap[:PLAIN_FRAMES].max(), gap[EFFECT_FRAMES_AFTER:].max()
    assert during > SHOWN and during > before + HIDDEN_MORE


@pytest.mark.parametrize("name", SAMPLED_TRANSITIONS)
def test_a_transition_sample_plays_from_the_first_shot_to_the_next(name, library):
    played = frames_of(samples.sample(name))
    shot, window = samples.SHOT_FRAMES, samples.WINDOW_FRAMES
    assert played.shape[:3] == (2 * shot + window, samples.HEIGHT, samples.WIDTH)
    shot_a = drawn_plain(samples._sunset, shot + window)
    shot_b = drawn_plain(samples._ripples, window + shot)

    def gap(frame, reference, at):
        return gaps(played[frame][None], reference[at][None]).max()

    middle, end = window // 2, window - 1
    assert gap(0, shot_a, 0) < SHOWN
    assert gap(-1, shot_b, -1) < SAME_AFTER_MOTION
    assert gap(shot + end, shot_b, end) < SAME_AFTER_MOTION
    if name != "cut":
        assert gap(shot + middle, shot_a, shot + middle) > MIXED
        assert gap(shot + middle, shot_b, middle) > MIXED
    assert gaps(played[:1], played[-1:]).max() > 20


def test_no_name_is_both_an_effect_and_a_transition_and_the_names_are_listed():
    names = samples.names()
    assert (
        len(names)
        == len(set(names))
        == len(effects.EFFECTS) + len(transitions.TRANSITIONS)
    )
    kinds = {each["name"]: each["kind"] for each in samples.listed()}
    assert (kinds["blur"], kinds["mix"]) == ("effect", "transition")
    assert all(each["description"] for each in samples.listed())


def test_a_second_call_reuses_the_file(library):
    made = samples.sample("blur")
    stamp = made.stat().st_mtime_ns
    assert samples.sample("blur") == made
    assert made.stat().st_mtime_ns == stamp


def test_a_new_recipe_makes_another_file_and_drops_the_old_one_of_that_tool(
    library, monkeypatch
):
    old, other = samples.sample("blur"), samples.sample("grain")
    monkeypatch.setattr(samples, "RECIPE_VERSION", samples.RECIPE_VERSION + 1)
    new = samples.sample("blur")
    assert new != old and new.is_file() and not old.exists() and other.is_file()


def test_an_overlay_sample_uses_a_kept_picture_else_the_first_or_says_the_fix():
    with pytest.raises(UserError, match="needs a picture.*pmag pictures add"):
        samples.sample("overlay")
    wanted = {"picture": "logo"}
    make_picture(Path.home() / ".pocketmagpie/pictures/badge.png")
    assert samples._with_a_picture("overlay", "effect", wanted) == {"picture": "badge"}
    assert samples.sample("overlay").is_file()
    make_picture(Path.home() / ".pocketmagpie/pictures/logo.png")
    assert samples._with_a_picture("overlay", "effect", wanted) == wanted


def test_a_linked_samples_folder_is_refused(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    samples.folder().parent.mkdir(parents=True)
    samples.folder().symlink_to(elsewhere)
    with pytest.raises(UserError, match="is or is inside a link"):
        samples.sample("cut")
    assert list(elsewhere.iterdir()) == []


def test_the_command_prints_the_path_and_refuses_an_unknown_name(library):
    made = json.loads(CliRunner().invoke(app, ["sample", "cut", "--json"]).stdout)
    assert Path(made["file"]).is_file() and made["sample"] == "cut"
    result = CliRunner().invoke(app, ["sample", "nothing"])
    assert result.exit_code == 1 and "choose from blur" in result.stderr


def new_transition_version(monkeypatch):
    tool = transitions.TRANSITIONS["mix"]
    monkeypatch.setitem(
        transitions.TRANSITIONS, "mix", tool._replace(version=tool.version + 1)
    )


def replaced_picture(monkeypatch):
    ffmpeg(
        *("-f", "lavfi", "-i", "color=blue:s=16x16", "-frames:v", "1", "-y"),
        Path.home() / ".pocketmagpie/pictures/logo.png",
    )


@pytest.mark.parametrize(
    ("name", "change"),
    [("mix", new_transition_version), ("overlay", replaced_picture)],
)
def test_a_new_tool_version_or_a_replaced_picture_makes_another_file(
    name, change, library, monkeypatch
):
    old = samples.sample(name)
    change(monkeypatch)
    new = samples.sample(name)
    assert new != old and new.is_file() and not old.exists()


def test_a_linked_sample_is_replaced_and_never_served(library, tmp_path):
    made = samples.sample("cut")
    outside = tmp_path / "private.mp4"
    outside.write_bytes(b"private")
    made.unlink()
    made.symlink_to(outside)
    served = samples.sample("cut")
    assert served == made and not served.is_symlink() and served.stat().st_size > 1000
    assert outside.read_bytes() == b"private"


def test_a_linked_pocketmagpie_folder_says_the_fix(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    Path.home().mkdir(parents=True, exist_ok=True)
    (Path.home() / ".pocketmagpie").symlink_to(real)
    with pytest.raises(UserError, match="inside a link. Fix: remove the link"):
        samples.sample("cut")
