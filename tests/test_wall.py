import json
from pathlib import Path

import numpy as np
import pytest
from contracts.checks import FPS, rgb_frames
from helpers import build_two_shots, cut, make_trip, pmag, prepare_two_shots
from looks import TO_RGB, flat

from pocketmagpie import transitions
from pocketmagpie.proxies import make_proxies
from pocketmagpie.state import FolderSettings, open_folder
from pocketmagpie.tools import run_tool
from pocketmagpie.transitions import Finished, Then, Window
from pocketmagpie.transitions.wall import _hung

FRAME = (90, 160)
FRAMES = 40
OWN, NEXT = "0xc02020", "0x2030c0"
EARLIER = ("0x20a020", "0xb0b020", "0x20a0a0")


@pytest.fixture(scope="module")
def shots(tmp_path_factory):
    folder = tmp_path_factory.mktemp("shots")

    def finished(colour):
        video = folder / f"{colour}.mp4"
        plain = f"{flat(colour)}:s=90x160:r={FPS}"
        run_tool(
            "ffmpeg",
            *("-filter_complex", f"{plain},trim=end_frame=5,format=yuv444p[v]"),
            *("-map", "[v]"),
            output=video,
            folder=folder,
        )
        return Finished(video, 5)

    return tuple(map(finished, (*EARLIER, OWN)))


def wall(cache, shots, on_own="null", **settings):
    on = Window(*FRAME, FPS, FRAMES, cache, shots_up_to_here=shots)
    graph = transitions.graph(Then(transition="wall", settings=settings), on)
    inputs = []
    for colour in (OWN, NEXT):
        inputs += ["-f", "lavfi", "-i", f"{flat(colour)}:s=90x160:r={FPS}"]
    first = ";".join(
        f"[{number}:v]{TO_RGB},trim=end_frame={FRAMES},{look}[{label}]"
        for number, (label, look) in enumerate((("a", on_own), ("b", "null")))
    )
    command = [*inputs, "-filter_complex", f"{first};{graph}[out]", "-map", "[out]"]
    return rgb_frames(command, *FRAME).astype(int)


def near(frame, colour, by=12):
    wanted = [int(colour[at : at + 2], 16) for at in (2, 4, 6)]
    return (np.abs(frame - wanted) <= by).all(axis=-1)


def test_the_shot_shrinks_into_a_wall_of_the_earlier_shots_and_becomes_the_next(
    tmp_path, shots
):
    frames = wall(tmp_path, shots)
    assert len(frames) == FRAMES
    assert near(frames[0], OWN).all()
    assert near(frames[-1], NEXT).all()
    hanging = frames[FRAMES // 3]
    shares = [near(hanging, colour).mean() for colour in (OWN, *EARLIER)]
    assert min(shares) > 0.05
    assert shares[0] < 0.5


def test_the_whole_shot_shrinks_with_its_place_on_the_wall(tmp_path, shots):
    bordered = "drawbox=c=white:t=6"
    shrinking = wall(tmp_path, shots, on_own=bordered)[FRAMES // 6]
    assert near(shrinking[20:-20, 12:-12], "0xffffff", by=40).any()


def test_no_picture_hangs_beside_itself_and_each_is_used_as_often():
    hung = _hung(8, 12, seed=0)
    assert (hung[1:] != hung[:-1]).all()
    assert (hung[:, 1:] != hung[:, :-1]).all()
    assert np.ptp(np.bincount(hung.ravel())) <= 2


def test_another_seed_hangs_the_pictures_differently(tmp_path, shots):
    one, other = (wall(tmp_path, shots, seed=seed)[FRAMES // 3] for seed in (0, 1))
    assert np.abs(one - other).max() > 60


def reel(folder, monkeypatch, shots_before, wall_length=0.2, **shot_before):
    build_two_shots(folder, monkeypatch)
    ends = [round(0.3 * (number + 1), 1) for number in range(shots_before)]
    plan = [{"clip": "c001", "in": 0.3 * n, "until": end} for n, end in enumerate(ends)]
    for each in plan[:-1]:
        each.update(shot_before)
    plan[-1]["then"] = {"transition": "wall", "length": wall_length}
    plan.append({"clip": "c002", "in": 0.5, "until": ends[-1] + 0.5})
    return pmag("build", json.dumps({"clips": plan}))


@pytest.fixture
def folder(tmp_path):
    made = make_trip(tmp_path, 192)
    folder = open_folder(made)
    FolderSettings(presets={"draft": {"long_edge": 320}}).save(
        folder.state / "folder.json"
    )
    make_proxies(folder)
    prepare_two_shots(made)
    cut(folder, {"look": {"preset": None}})
    return folder


def test_a_reel_hangs_its_own_earlier_shots(folder, monkeypatch):
    monkeypatch.setattr("pocketmagpie.presets.HARDWARE", False)
    reel(folder, monkeypatch, 4)
    [video] = pmag("render", "--draft")["files"]
    assert Path(video).exists()
    assert list((folder.state / "cache").rglob("wall-*.mkv"))


def test_a_wall_with_too_few_shots_is_refused(folder, monkeypatch):
    with pytest.raises(AssertionError, match="3 earlier ones"):
        reel(folder, monkeypatch, 3)


def test_shots_that_only_show_inside_a_transition_do_not_count(folder, monkeypatch):
    mixed = {"then": {"transition": "mix", "length": 0.3, "align": "before"}}
    with pytest.raises(AssertionError, match="3 earlier ones"):
        reel(folder, monkeypatch, 5, **mixed)


def test_the_shrinking_shot_must_show_before_the_wall(folder, monkeypatch):
    mixed = {"then": {"transition": "mix", "length": 0.2}}
    with pytest.raises(AssertionError, match="its own shot"):
        reel(folder, monkeypatch, 6, wall_length=0.4, **mixed)
