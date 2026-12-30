import json
import math
import shutil
from contextvars import ContextVar
from pathlib import Path
from threading import Event

import cv2
import numpy as np
import pytest
from helpers import disc_clip, ffmpeg, pmag, song_and_lengths
from test_inset_tones import BRIGHT
from test_insets import CUT_OUT_SHAPE, cached_cutout
from typer.testing import CliRunner

from pocketmagpie import compose, render, timing, tools
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.machine_budget import MachineBudget, budget_in_use
from pocketmagpie.presets import change_folder
from pocketmagpie.render import reel_frames
from pocketmagpie.scan import scan
from pocketmagpie.state import FolderSettings, open_folder
from pocketmagpie.tools import run_tool

CLIP_FPS, REEL_FPS, DISC_PIXELS_A_PICTURE = 10, 30, 20
SMALL_DISC_CLIP = "c002"
FROM_THE_LEFT = {"reels_vertical": {"x": 0.3, "y": 0.5, "zoom": 1}}


def small_disc_clip(folder):
    centre = "hypot(X-(75+10*N)\\,Y-90)"
    paint = ":".join(
        f"{c}='if(lt({centre}\\,35)\\,{inside}\\,60)'"
        for c, inside in zip("rgb", (255, 40, 20), strict=True)
    )
    source = f"color=c=0x3c3c3c:s=320x180:r={CLIP_FPS}:d=2,format=gbrp,geq={paint}"
    ffmpeg("-f", "lavfi", "-i", source, "-pix_fmt", "yuv420p", folder / "e_small.mp4")
    scan(open_folder(folder))
    pmag("proxies")


@pytest.fixture(scope="module")
def template(shared_template):
    def build(made):
        FolderSettings(presets={"draft": {"long_edge": 640}}).save(
            open_folder(made).state / "folder.json"
        )
        disc_clip(made)
        small_disc_clip(made)
        song_and_lengths(open_folder(made))
        pmag("set", "look.preset=null")

    return shared_template("slow_motion", build)


@pytest.fixture
def folder(tmp_path, template, monkeypatch):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    return open_folder(shutil.copytree(template, tmp_path / "Trip"))


def shot(until=1, start=0.3, **more):
    return {"clip": "c001", "in": start, "until": until, **more}


def disc_edges(video, colour_channel=2):
    reader, edges = cv2.VideoCapture(str(video)), []
    while (read := reader.read())[0]:
        colour = read[1][read[1].shape[0] // 2, :, colour_channel].astype(int)
        edges.append(int(np.flatnonzero(colour > 150)[-1]))
    return np.array(edges)


def full_frame_inset(**more):
    box = {"x": 0.5, "y": 0.5, "width": 1, "height": 1}
    return {"clip": "c001", "in": 0.3, "from": 0, "to": 1, "box": box, **more}


def drafted(*clips, insets=()):
    pmag("build", json.dumps({"clips": list(clips), "insets": list(insets)}))
    made = pmag("render", "--draft")
    return Path(made["files"][0]), made["warnings"]


def test_no_pictures_are_made_for_a_slow_inset_that_shows_one_flat_colour(
    folder, monkeypatch
):
    options_used = []
    make_segment = render._make_segment

    def spy(folder, made, sources, options, timeout):
        options_used.extend(options)
        return make_segment(folder, made, sources, options, timeout)

    monkeypatch.setattr(render, "_make_segment", spy)
    drafted(small_shot(), insets=[small_full_frame_inset(speed=0.5, fill="white")])
    assert options_used
    assert timing.MAKING_FILTER not in " ".join(options_used)
    assert not (folder.state / "cache/between").exists()


def test_a_slow_flat_inset_cut_by_its_tones_has_its_pictures_made_once(folder):
    drafted(
        small_shot(),
        insets=[small_full_frame_inset(speed=0.5, fill="white", matte=BRIGHT)],
    )
    assert len(list((folder.state / "cache/between").glob("*.mkv"))) == 1


def moves_evenly(edges, expected_step):
    steps = np.diff(edges)
    assert np.abs(steps - expected_step).max() <= 3
    assert edges[-1] - edges[0] == pytest.approx(expected_step * len(steps), abs=3)


@pytest.mark.parametrize("start", [0.3, 0.32], ids=["on a picture", "between two"])
def test_a_slow_shot_moves_in_every_frame_and_says_so(folder, start):
    video, warnings = drafted(shot(speed=0.5, start=start))
    edges = disc_edges(video)
    assert len(edges) == REEL_FPS
    scale = cv2.VideoCapture(str(video)).get(cv2.CAP_PROP_FRAME_HEIGHT) / 360
    step = DISC_PIXELS_A_PICTURE * CLIP_FPS / REEL_FPS * 0.5 * scale
    moves_evenly(edges, step)
    assert "pmag makes the pictures in between" in " ".join(warnings)
    stills = reel_frames(folder, load_revision(folder), "reels_vertical", [7, 20])
    for frame, still in stills.items():
        assert disc_edges(still.video)[still.frame] == pytest.approx(
            edges[frame], abs=2
        )


def test_a_slow_shot_from_inside_the_first_picture_moves_at_once(folder):
    video, _ = drafted(small_shot(start=0.02, speed=0.2, crops=FROM_THE_LEFT))
    assert disc_edges(video)[8] > disc_edges(video)[0]


def test_a_slow_shot_does_not_stop_where_a_mix_into_it_ends(folder):
    mix = {"transition": "mix", "length": 0.2}
    video, _ = drafted(shot(0.5, then=mix), shot(1.5, start=0.42, speed=0.3))
    after_the_mix = disc_edges(video)[19:]
    over_two_frames = after_the_mix[2:] - after_the_mix[:-2]
    assert over_two_frames.min() > 0


def test_a_steadied_slow_shot_moves_in_most_frames(folder):
    steady = {"smoothing": 0.1, "edges": "black"}
    video, _ = drafted(small_shot(0.5, speed=0.5, steady=steady), small_shot())
    [first, _] = np.split(disc_edges(video), [15])
    assert (np.diff(first) != 0).mean() > 0.8


@pytest.mark.parametrize(
    ("first", "frames"), [(-3, 0), (0, 2), (4, 6), (60, 9)], ids=str
)
def test_the_run_up_of_made_pictures_stays_inside_the_file(first, frames):
    slow = timing.Playback(0.5, making_run_up=9, frames_before_in=2)
    assert timing.run_up(slow, first) == frames
    assert timing.run_up(timing.Playback(0.5), first) == 0


def test_a_draft_makes_the_pictures_of_a_slow_shot_once(folder):
    drafted(small_shot(speed=0.5))
    [between] = (folder.state / "cache/between").iterdir()
    made_at = between.stat().st_mtime_ns
    drafted(small_shot(speed=0.5, grade={"exposure": 0.5}))
    reel_frames(folder, load_revision(folder), "reels_vertical", [7, 20])
    assert [each.name for each in between.parent.iterdir()] == [between.name]
    assert between.stat().st_mtime_ns == made_at


def results_of_several_makers(monkeypatch):
    results, make = [], render._made_by_several

    def spy(folder, between):
        results.append(make(folder, between))
        return results[-1]

    monkeypatch.setattr(render, "_made_by_several", spy)
    return results


@pytest.mark.parametrize("start", [0.0, 0.32], ids=["from the first picture", "inside"])
def test_several_makers_make_the_pictures_that_one_makes(folder, monkeypatch, start):
    monkeypatch.setattr("os.cpu_count", lambda: 3)
    by_several = results_of_several_makers(monkeypatch)
    built = {}
    for most in (1, 3):
        monkeypatch.setattr(render, "MOST_MAKERS", most)
        drafted(small_shot(0.4, speed=0.3, start=start), small_shot())
        [between] = (folder.state / "cache/between").iterdir()
        built[most] = run_tool("ffmpeg", "-i", between, "-f", "framemd5")
        shutil.rmtree(folder.state / "cache")
    assert built[1] == built[3]
    assert built[1].count(b"\n0,") == 12
    assert by_several == [False, True]


def test_one_maker_makes_a_shot_that_its_clip_ends_before(folder, monkeypatch):
    monkeypatch.setattr("os.cpu_count", lambda: 3)
    by_several = results_of_several_makers(monkeypatch)
    monkeypatch.setattr(render, "_count_pictures", lambda _: 1)
    drafted(small_shot(0.4, speed=0.3), small_shot())
    assert by_several == [False]
    assert len(list((folder.state / "cache/between").iterdir())) == 1


def test_stopping_reaches_the_makers_at_once(folder, monkeypatch):
    monkeypatch.setattr("os.cpu_count", lambda: 3)
    make, used = render._made_by_several, []
    with monkeypatch.context() as patched:
        patched.setattr(
            render,
            "_made_by_several",
            lambda *given: used.append(given) or make(*given),
        )
        drafted(small_shot(speed=0.3))

    def interrupted(_):
        raise KeyboardInterrupt

    monkeypatch.setattr(render, "_count_pictures", interrupted)
    stopping = Event()
    monkeypatch.setattr(tools, "stop", ContextVar("stop", default=stopping))
    outside = budget_in_use.set(MachineBudget(math.inf))
    try:
        with pytest.raises(KeyboardInterrupt):
            make(*used[0])
    finally:
        budget_in_use.reset(outside)
    assert stopping.is_set()


def test_pictures_are_made_by_one_when_several_fail(folder, monkeypatch):
    broken = timing.MadeInTurns(["no_such_filter"] * 2, "no_such_filter")
    monkeypatch.setattr(timing, "made_in_turns", lambda *_: broken)
    drafted(small_shot(0.4, speed=0.3), small_shot())
    assert len(list((folder.state / "cache/between").iterdir())) == 1


def test_a_slow_inset_moves_in_every_frame_and_says_so(folder):
    video, warnings = drafted(shot(), insets=[full_frame_inset(speed=0.5)])
    edges = disc_edges(video)
    scale = cv2.VideoCapture(str(video)).get(cv2.CAP_PROP_FRAME_HEIGHT) / 360
    moves_evenly(edges, DISC_PIXELS_A_PICTURE * CLIP_FPS / REEL_FPS * 0.5 * scale)
    assert "Inset 1 is too slow" in " ".join(warnings)
    stills = reel_frames(folder, load_revision(folder), "reels_vertical", [7, 20])
    for frame, still in stills.items():
        assert disc_edges(still.video)[still.frame] == pytest.approx(
            edges[frame], abs=2
        )


def test_a_steadied_slow_inset_moves_in_most_frames(folder):
    steady = {"smoothing": 0.1, "edges": "black"}
    inset = small_full_frame_inset(speed=0.5, steady=steady)
    inset["to"] = 0.5
    video, _ = drafted(small_shot(), insets=[inset])
    assert (np.diff(disc_edges(video)[:15]) != 0).mean() > 0.8


def test_a_slow_reversed_inset_is_refused(folder):
    inset = full_frame_inset(speed=0.5, reverse=True)
    edit = json.dumps({"clips": [shot()], "insets": [inset]})
    result = CliRunner().invoke(app, ["build", edit])
    assert result.exit_code != 0
    assert "the slowest speed of c001 is 1" in result.output + result.stderr


def test_a_slow_inset_does_not_stop_where_the_shot_under_it_is_cut(folder):
    under = [shot(0.5), shot(1, start=0.5)]
    video, _ = drafted(*under, insets=[full_frame_inset(speed=0.5)])
    scale = cv2.VideoCapture(str(video)).get(cv2.CAP_PROP_FRAME_HEIGHT) / 360
    step = DISC_PIXELS_A_PICTURE * CLIP_FPS / REEL_FPS * 0.5 * scale
    moves_evenly(disc_edges(video), step)


def test_the_cut_out_of_a_slow_inset_moves_as_evenly_as_its_picture(folder):
    columns = np.arange(CUT_OUT_SHAPE[1])

    def left_part(frame):
        return np.tile(columns < 130 + 4 * frame, (CUT_OUT_SHAPE[0], 1))

    cached_cutout(folder, (0.1, 0.5), left_part, start=0.3, end=0.9, clip="c001")
    person = {"at": [0.1, 0.5], "lands": 0}
    matte = {"matte": "subject", "settings": {"pieces": [person]}}
    inset = full_frame_inset(speed=0.5, matte=matte, window=True, fill="#0000ff")
    video, _ = drafted(shot(), insets=[inset])
    edges = disc_edges(video, colour_channel=0)
    even = np.linspace(edges[0], edges[-1], len(edges))
    assert edges[-1] - edges[0] > 50
    assert np.abs(edges - even).max() <= 6


def test_stills_and_drafts_make_the_pictures_of_a_slow_inset_once(folder):
    inset = small_full_frame_inset(speed=0.5)
    pmag("build", json.dumps({"clips": [small_shot()], "insets": [inset]}))
    cut = load_revision(folder)
    reel_frames(folder, cut, "reels_vertical", [20])
    [between] = (folder.state / "cache/between").iterdir()
    made_at = between.stat().st_mtime_ns
    reel_frames(folder, cut, "reels_vertical", [3, 7])
    under = [small_shot(0.5, grade={"exposure": 0.5}), small_shot(1, start=0.5)]
    drafted(*under, insets=[inset])
    assert [each.name for each in between.parent.iterdir()] == [between.name]
    assert between.stat().st_mtime_ns == made_at


def small_shot(*given, **more):
    return shot(*given, **more) | {"clip": SMALL_DISC_CLIP}


def small_full_frame_inset(**more):
    return full_frame_inset(**more) | {"clip": SMALL_DISC_CLIP}


def final_pictures(clip):
    pmag("build", json.dumps({"clips": [clip, small_shot()]}))
    [video] = pmag("render", "--final")["files"]
    reader, pictures = cv2.VideoCapture(video), []
    while (read := reader.read())[0]:
        pictures.append(read[1].astype(int))
    Path(video).unlink()
    return np.array(pictures)


def framed(**settings):
    return {"moves": [{"move": "frame", "settings": settings}]}


@pytest.mark.parametrize(
    "moved",
    [framed(zoom=2, x=0, rotation=20)],
    ids=["turned past the edge"],
)
def test_making_only_the_seen_part_shows_what_making_it_all_does(
    folder, monkeypatch, moved
):
    clip = shot(until=0.4, speed=0.5, **moved)
    change_folder(
        folder, {"presets": {"formats": {"reels_vertical": {"long_edge": 960}}}}
    )
    seen_part = final_pictures(clip)
    monkeypatch.setattr(compose, "_trim", lambda whole, *_: compose.Trim(whole))
    shutil.rmtree(folder.state / "cache/segments")
    all_of_it = final_pictures(clip)
    difference = np.abs(seen_part - all_of_it)
    assert difference.mean() < 0.5
    assert np.percentile(difference, 99.9) < 12
