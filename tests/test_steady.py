import json
import shutil
from contextlib import nullcontext
from pathlib import Path

import numpy as np
import pytest
from helpers import CLICKS, ffmpeg, pmag

from pocketmagpie import render, steady
from pocketmagpie.assemble import Clip
from pocketmagpie.keys import Key
from pocketmagpie.project import Look
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import library, scan
from pocketmagpie.state import FolderSettings, UserError, open_folder
from pocketmagpie.steady import (
    Reading,
    Stabilising,
    Steady,
    smoothing_frames,
    transform_filter,
)
from pocketmagpie.timing import Playback
from pocketmagpie.tools import run_tool
from pocketmagpie.transitions import Then
from pocketmagpie.windows import Joined

WIDTH, HEIGHT = 180, 320
STEADY = {"smoothing": 1, "edges": "zoom"}


def _has_vidstab():
    try:
        steady.check_ready()
    except (UserError, OSError):
        return False
    return True


needs_vidstab = pytest.mark.skipif(
    not _has_vidstab(), reason="this ffmpeg has no vidstabdetect or vidstabtransform"
)


def shaking_clip(path):
    shake = "crop=320:240:'80+7*sin(n/2.3)':'60+7*cos(n/3.1)'"
    scene = "128+60*sin(X/9)+60*sin(Y/7+X/23)"
    source = f"color=s=480x360:r=30,format=gray,geq=lum='{scene}',{shake}"
    ffmpeg("-f", "lavfi", "-i", source, "-t", 3, "-pix_fmt", "yuv420p", path)


def scan_with_proxies(made, home):
    folder = open_folder(made)
    scan(folder)
    FolderSettings(presets={"draft": {"long_edge": HEIGHT}}).save(
        folder.state / "folder.json"
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("HOME", str(home))
        patch.setattr("pocketmagpie.presets.HARDWARE", False)
        make_proxies(folder)


@pytest.fixture(scope="module")
def shaking(shared_template, tmp_path_factory):
    def build(made):
        shaking_clip(made / "shaking.mp4")
        scan_with_proxies(made, tmp_path_factory.mktemp("home"))

    return shared_template("steady", build)


@pytest.fixture
def folder(tmp_path, monkeypatch, shaking):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    folder = open_folder(shutil.copytree(shaking, tmp_path / "Shaking"))
    pmag("song", CLICKS)
    lengths = {file.id: file.video.duration for file in library(folder).files}
    (folder.analysis / "shots.json").write_text(
        json.dumps({"shots": [], "lengths": lengths})
    )
    pmag("set", "look.preset=null")
    return folder


def build(clips):
    return pmag("build", json.dumps({"clips": clips}))


def shot(until, start=0, **more):
    return {"clip": "c001", "in": start, "until": until, **more}


def frames_of(kind):
    [video] = pmag("render", f"--{kind}")["files"]
    shown = [
        "-select_streams",
        "v",
        "-show_entries",
        "stream=width,height",
        "-of",
        "json",
    ]
    [facts] = json.loads(run_tool("ffprobe", *shown, Path(video)))["streams"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "gray", "-f", "rawvideo")
    shape = (-1, facts["height"], facts["width"])
    return np.frombuffer(raw, np.uint8).reshape(shape).astype(float)


def draft_frames():
    return frames_of("draft")


def shaking_of(frames):
    return np.abs(np.diff(frames, axis=0)).mean()


def traces(folder):
    return sorted((folder.state / "cache/steady").glob("*.trf"))


def segments(folder):
    return set((folder.state / "cache/segments").iterdir())


@needs_vidstab
def test_a_steady_shot_moves_less_from_frame_to_frame(folder):
    build([shot(2)])
    plain = draft_frames()
    build([shot(2, steady=STEADY)])
    steadied = draft_frames()
    assert len(steadied) == len(plain) == 60
    assert shaking_of(steadied[3:-3]) < 0.5 * shaking_of(plain[3:-3])


@needs_vidstab
def test_another_smoothing_makes_the_shot_again_but_measures_nothing_again(folder):
    build([shot(1, steady=STEADY), shot(2, 1)])
    draft_frames()
    [trace], made = traces(folder), segments(folder)
    stamp = trace.stat().st_mtime_ns
    draft_frames()
    assert segments(folder) == made

    build([shot(1, steady={**STEADY, "smoothing": 2}), shot(2, 1)])
    draft_frames()
    assert traces(folder) == [trace]
    assert trace.stat().st_mtime_ns == stamp
    assert len(segments(folder) - made) == 1

    build([shot(1, steady={**STEADY, "edges": "black"}), shot(2, 1)])
    draft_frames()
    assert traces(folder) == [trace]


@needs_vidstab
@pytest.mark.parametrize("align", ["centre", "before", "after"])
def test_a_dissolve_from_and_into_a_steady_shot_has_every_frame(folder, align):
    then = {"transition": "mix", "length": 0.2, "align": align}
    clips = [shot(1, 1, then=then), shot(2, 0.5)]
    build(clips)
    plain = draft_frames()
    build([{**clips[0], "steady": STEADY}, {**clips[1], "steady": STEADY}])
    steadied = draft_frames()
    assert len(steadied) == len(plain) == 60
    assert len(traces(folder)) == 2


def test_a_shot_without_steady_has_no_stabilising_in_its_filters(folder):
    file = library(folder).files[0]
    made = render._filters(
        folder,
        file,
        (0, 0, 1, 1),
        (WIDTH, HEIGHT),
        30,
        Look(),
        False,
        Playback(1),
        (0, 30),
    )
    assert not any("vidstab" in each for each in made)


@pytest.mark.parametrize(
    ("smoothing", "fps", "frames"),
    [(1, 30, 15), (0.1, 24, 1), (0.1, 10, 1), (2, 25, 25)],
)
def test_smoothing_is_seconds_of_the_reel_and_vidstab_wants_frames_on_each_side(
    smoothing, fps, frames
):
    assert smoothing_frames(smoothing, fps) == frames


@pytest.mark.parametrize(
    ("long_edge", "detect"),
    [
        (1280, ""),
        (1920, ""),
        (3840, ":accuracy=9:stepsize=32"),
    ],
)
def test_only_pictures_over_full_hd_are_measured_with_the_fast_search(
    long_edge, detect
):
    assert steady.search_options(long_edge) == detect


def test_the_fast_search_goes_after_the_filter_name_and_before_the_result(tmp_path):
    waiting = Stabilising(
        Steady(smoothing=1, edges="zoom"),
        Reading(0, 30),
        tmp_path / "a.trf",
        1,
        30,
        steady.search_options(3840),
        (3840, 2160),
    )
    found = waiting.measuring_filters(tmp_path / "b.trf")
    assert ",vidstabdetect=result=" in found
    assert found.endswith(":accuracy=9:stepsize=32")


def test_a_trace_measured_with_other_settings_is_not_reused(tmp_path):
    named = (tmp_path, "file", "0", Reading(0, 30), 1, 30)
    plain, fast = (steady.search_options(edge) for edge in (1280, 3840))
    assert steady.trace_path(*named, plain) != steady.trace_path(*named, fast)


def test_a_trace_is_named_by_the_speed_and_by_pictures_made_between(tmp_path):
    def trace(speed, first=0, making=False):
        reading = steady.Reading(first, first + 30)
        return steady.trace_path(
            tmp_path, "f", "0", reading, speed, 30, "", making, picture_size=(64, 64)
        )

    ramp = [Key(at=0, value=1), Key(at=1, value=0.5)]
    names = {trace(1), trace(0.4), trace(0.4, making=True), trace(ramp), trace(ramp, 9)}
    assert len(names) == 5


@pytest.mark.parametrize(("edges", "zoom"), [("zoom", 1), ("follow", 2), ("black", 0)])
def test_the_edges_choose_how_vidstab_zooms(edges, zoom):
    steady = Steady(smoothing=1, edges=edges)
    found = transform_filter(steady, 30, Path("/cache/a.trf"))
    assert found == (
        "vidstabtransform=input=/cache/a.trf:smoothing=15"
        f":optzoom={zoom}:crop=black:interpol=bicubic"
    )


def clip(then="cut"):
    return Clip(
        slot=1,
        shot="s",
        file="f",
        **{"in": 0},
        out=1,
        why="",
        then=Then(transition=then),
    )


@pytest.mark.parametrize(
    ("number", "counts", "windows", "expected"),
    [
        (0, [30, 30, 30], {}, Reading(0, 30)),
        (0, [30, 30, 30], {0: Joined(10, 4)}, Reading(0, 36)),
        (1, [30, 30, 30], {0: Joined(10, 4)}, Reading(-4, 30)),
        (1, [30, 30, 30], {0: Joined(10, 4), 1: Joined(8, 2)}, Reading(-4, 36)),
        (2, [30, 30, 30], {1: Joined(8, 2)}, Reading(-2, 30)),
        (1, [30, 6, 30], {0: Joined(10, 4)}, Reading(-4, 6)),
    ],
)
def test_what_a_clip_reads_covers_its_shot_and_both_windows(
    number, counts, windows, expected
):
    clips = [clip("mix"), clip("mix"), clip()]
    assert render._reading(number, clips, counts, windows) == expected


def test_a_window_that_holds_instead_of_overlapping_reads_nothing_before_the_shot():
    clips = [clip("dip"), clip()]
    assert render._reading(1, clips, [30, 30], {0: Joined(10, 5)}) == Reading(0, 30)


@needs_vidstab
def test_a_final_steadies_the_original_and_keeps_its_colour(folder):
    build([shot(2)])
    plain = frames_of("final")
    build([shot(2, steady=STEADY)])
    steadied = frames_of("final")
    assert len(steadied) == len(plain) == 60
    assert shaking_of(steadied[3:-3]) < 0.5 * shaking_of(plain[3:-3])
    assert steadied.mean() == pytest.approx(plain.mean(), abs=3)
    assert len(traces(folder)) == 1


@needs_vidstab
def test_a_slow_steady_final_makes_its_pictures_once_for_the_shot_and_its_mix(folder):
    slow = {"speed": 0.4, "steady": STEADY}
    mix = {"then": {"transition": "mix", "length": 0.2}}
    build([shot(0.8, **slow, **mix), shot(1.6, start=1)])
    plain = frames_of("final")
    assert len(plain) == 48
    assert np.abs(plain[1:20] - plain[:19]).mean(axis=(1, 2)).min() > 0
    [made_once] = (folder.state / "cache/between").glob("*.mkv")
    entry = ["-show_entries", "stream=color_range", "-of", "csv=p=0"]
    assert run_tool("ffprobe", *entry, made_once).decode().strip() == "pc"
    assert len(traces(folder)) == 1


def test_a_slow_steady_final_can_start_in_a_last_picture_that_stays(folder):
    recording = folder.root / "recording.mp4"
    stays = "setts=duration=if(eq(N\\,59)\\,DURATION*60\\,DURATION)"
    moving = ["-i", folder.root / "shaking.mp4", "-frames:v", 60]
    ffmpeg(*moving, "-bf", 0, "-bsf:v", stays, recording)
    scan(folder)
    file = next(f for f in library(folder).files if f.path == recording.name)
    how = {"speed": 0.4, "steady": Steady(**STEADY), "why": ""}
    clip = Clip(slot=1, shot="s", file=file.id, **{"in": 3}, out=3.2, **how)
    made_once = render._stabilising(
        folder, True, file, clip, Reading(0, 6), 30
    ).made_once

    render._make_pictures_between(folder, made_once)

    def pictures(path):
        raw = run_tool("ffmpeg", "-i", path, "-pix_fmt", "gray", "-f", "rawvideo")
        return np.frombuffer(raw, np.uint8).reshape(-1, 240, 320).astype(float)

    last = pictures(recording)[59]
    assert np.abs(pictures(made_once.video) - last).mean() < 3


def filters_listing(*names):
    lines = "".join(f" T.. {name:<16} V->V  Filter\n" for name in names)
    return f"Filters:\n{lines}"


@pytest.mark.parametrize(
    ("present", "missing"),
    [
        (["vidstabdetect"], "vidstabtransform"),
        (["vidstabtransform"], "vidstabdetect"),
        ([], "vidstabdetect or vidstabtransform"),
    ],
)
def test_a_steady_needs_both_vidstab_filters_and_names_the_fix(
    monkeypatch, present, missing
):
    monkeypatch.setattr(
        steady, "ffmpeg_filters", lambda: filters_listing("zscale", *present)
    )
    with pytest.raises(UserError, match=f"no {missing} filter.*Fix: brew install"):
        steady.check_ready()


def test_both_vidstab_filters_in_the_list_are_ready(monkeypatch):
    both = filters_listing("vidstabdetect", "vidstabtransform")
    monkeypatch.setattr(steady, "ffmpeg_filters", lambda: both)
    steady.check_ready()


def test_measuring_stops_with_a_fix_before_running_when_vidstab_is_missing(
    tmp_path, monkeypatch
):
    ran = []
    monkeypatch.setattr(steady, "ffmpeg_filters", lambda: filters_listing("zscale"))
    monkeypatch.setattr(
        render, "run_tool", lambda *arguments, **_: ran.append(arguments)
    )
    waiting = Stabilising(
        Steady(smoothing=1, edges="zoom"),
        Reading(0, 30),
        tmp_path / "a.trf",
        1,
        30,
        "",
        (64, 64),
    )
    with pytest.raises(UserError, match="vidstab"):
        render._measure(open_folder(tmp_path), waiting, tmp_path / "in.mp4", "0")
    assert ran == []


def test_measuring_may_be_slow(tmp_path, monkeypatch):
    calls = []

    def fake(*args, **options):
        calls.append(options)
        return b""

    monkeypatch.setattr(steady, "check_ready", lambda: None)
    monkeypatch.setattr(steady, "writing", lambda trace: nullcontext(trace))
    monkeypatch.setattr(render, "run_tool", fake)
    waiting = Stabilising(
        Steady(smoothing=1, edges="zoom"),
        Reading(0, 30),
        tmp_path / "trace",
        1,
        30,
        "",
        (64, 64),
    )
    render._measure(open_folder(tmp_path), waiting, tmp_path / "in.mp4", "0")
    assert [options.get("while_working") for options in calls] == [True]


def test_long_measuring_filters_reach_ffmpeg_in_a_file(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(steady, "check_ready", lambda: None)
    monkeypatch.setattr(steady, "writing", lambda trace: nullcontext(trace))
    monkeypatch.setattr(render, "run_tool", lambda *args, **_: calls.append(args))
    monkeypatch.setattr(render, "ffmpeg_reads_options_from_files", lambda: True)
    keys = [Key(at=0, value=1), Key(at=100, value=2)]
    waiting = Stabilising(
        Steady(smoothing=1, edges="zoom"),
        Reading(0, 2500),
        tmp_path / "trace",
        keys,
        30,
        "",
        (64, 64),
    )
    render._measure(open_folder(tmp_path), waiting, tmp_path / "in.mp4", "0")
    [args] = calls
    assert "-vf" not in args
    script = Path(args[args.index("-/filter:v") + 1])
    assert script.read_text() == waiting.measuring_filters(tmp_path / "trace")


@pytest.mark.parametrize(
    ("speed", "frames", "expected"),
    [(1, 300, 60 + 600), (2, 90, 60 + 360)],
)
def test_the_measuring_timeout_follows_the_footage_read(
    speed, frames, expected, tmp_path
):
    reading = Stabilising(
        Steady(smoothing=1, edges="zoom"),
        Reading(0, frames),
        tmp_path,
        speed,
        30,
        "",
        (64, 64),
    )
    assert reading.measuring_timeout == expected
