import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie import cutouts, sam, subjects
from pocketmagpie.cli import app
from pocketmagpie.cutouts import (
    Of,
    SavedCutouts,
    Target,
    along_the_picture,
    cache_path,
    cutouts_command,
    fill_gaps,
    follow,
    load_along_the_picture,
    load_saved,
    parse_point,
    pick,
    report_of,
    saved_cutouts,
    shape_between,
    smooth_edged,
    unpack,
)
from pocketmagpie.mattes.edge import _edge_since, crossing, shown_up_to
from pocketmagpie.pointed import PointedObject
from pocketmagpie.sam import Guess
from pocketmagpie.scan import read_video, scan
from pocketmagpie.state import (
    CutoutsSettings,
    UserError,
    active_folder,
    activities,
    open_folder,
)
from tests.helpers import disc_clip, ffmpeg

SHAPE = (23, 37)
cv2.setNumThreads(1)  # Its threads crash in the processes that mutmut forks.


def blob(left, width=8):
    matte = np.zeros(SHAPE, bool)
    matte[4:16, left : left + width] = True
    return matte


def kept_lefts(kept):
    return [
        None if each is None else int(np.flatnonzero(unpack(each, SHAPE).any(0))[0])
        for each in kept
    ]


def pmag(*args):
    return CliRunner().invoke(app, [*map(str, args)])


def test_the_chosen_instance_is_followed_when_the_numbers_swap_between_frames():
    frames = [
        [blob(2), blob(28)],
        [blob(30), blob(3)],
        [blob(4), blob(32)],
    ]
    assert kept_lefts(follow(frames, (0.8, 0.5), 0.3, 0)) == [28, 30, 32]


def test_a_frame_with_less_overlap_than_asked_is_empty_and_following_resumes_after_it():
    frames = [[], [blob(2)], [blob(20)], [], [blob(3)]]
    assert kept_lefts(follow(frames, None, 0.3, 9)) == [None, 2, None, None, 3]
    assert kept_lefts(follow([[blob(2)], [blob(6)]], None, 1 / 3, 9)) == [2, 6]


def test_a_subject_lost_for_more_than_the_longest_gap_is_picked_again():
    frames = [[blob(2)], *[[]] * 3, *[[blob(25)]] * 3]
    assert kept_lefts(follow(frames, None, 0.3, 2)) == [2, None, None, None, 25, 25, 25]
    assert kept_lefts(follow(frames, None, 0.3, 3)) == [2] + [None] * 4 + [25] * 2
    assert kept_lefts(follow(frames, (0.15, 0.5), 0.3, 2)) == [2] + [None] * 6


def test_a_gap_up_to_the_longest_is_filled_from_the_nearer_side_and_a_longer_one_stays():
    near, far = np.packbits(blob(2)), np.packbits(blob(10))
    gaps = [None, near, None, None, None, far, None, None, None]
    kept, count = fill_gaps(gaps, 3)
    assert kept_lefts(kept) == [2, 2, 2, 2, 10, 10, 10, 10, 10]
    assert count == 7
    kept, count = fill_gaps(gaps, 2)
    assert kept_lefts(kept) == [2, 2, None, None, None, 10, None, None, None]
    assert count == 1
    kept, count = fill_gaps([None, near, far], 3)
    assert kept_lefts(kept) == [2, 2, 10]
    assert fill_gaps([None, None], 6) == ([None, None], 0)


def test_the_subject_is_the_one_at_the_point_else_the_largest_and_background_is_refused():
    wide, narrow = blob(2, 12), blob(30, 4)
    assert pick([narrow, wide], None) is wide
    assert pick([wide, narrow], (0.85, 0.5)) is narrow
    corner = np.zeros(SHAPE, bool)
    corner[-1, -1] = True
    assert pick([wide, corner], (1, 1)) is corner
    edge = blob(36, 1)
    assert pick([wide, edge], (1, 0.5)) is edge
    with pytest.raises(
        UserError, match=r"Nothing is at 0.5,0.1.*1: \(0.054, 0.174, 0.324"
    ):
        pick([wide, narrow], (0.5, 0.1))


def test_a_point_between_two_joined_people_is_refused_with_one_on_them():
    joined = np.zeros((90, 160), bool)
    joined[20:80, 40:70] = joined[20:80, 90:110] = True
    joined[50:53, 70:90] = True

    with pytest.raises(UserError) as refused:
        pick([joined], (0.5, 0.4))

    named = re.search(r"\) at ([0-9.]+),([0-9.]+[0-9])", str(refused.value))
    assert named
    assert pick([joined], (float(named[1]), float(named[2]))) is joined


@pytest.mark.parametrize(
    "text", ["0.5", "1.5,0.5", "a,b", "0.1,0.2,0.3", "0.5,-0.1", "0.5,1.5"]
)
def test_a_point_is_two_parts_of_the_frame(text):
    assert parse_point("0,1") == (0, 1)
    assert parse_point("1,0") == (1, 0)
    assert parse_point("0.25,0.5") == (0.25, 0.5)
    with pytest.raises(UserError, match=f"--at {text} is not a point in the frame"):
        parse_point(text)


def report(found, filled=None, count=0, *, start=0.0):
    return report_of(
        found,
        filled or found,
        SHAPE,
        count,
        10.0,
        clip="c001",
        start=start,
        end=3.0,
        of=Of.things,
        path="p",
    )


def test_the_report_counts_empty_frames_and_how_much_the_matte_moves():
    kept = [np.packbits(blob(n)) for n in (2, 5, 7)] + [None] * 4
    made = report(kept, count=1)
    assert made.empty_share == 0.571
    assert (made.jump.median, made.jump.p10) == (0.527, 0.469)
    assert made.cover == 0.113
    assert made.box == (0.054, 0.174, 0.351, 0.522)
    assert report(kept[:1]).jump is None
    with pytest.raises(UserError, match=r"No clear subject in c001 0-3 s.*Fix:"):
        report([None])


def test_the_jump_is_measured_between_frames_that_were_found_not_filled():
    seen = np.packbits(blob(2))
    assert report([seen, None, seen], [seen] * 3, 1).jump is None


def cache_in(tmp_path):
    folder = open_folder(tmp_path)
    proxy = tmp_path / "p.mp4"
    proxy.write_bytes(b"x")

    def where(start=0, end=2, of=Of.things, at=None, by=None, **target):
        settings = by or CutoutsSettings()
        wanted = Target(of, at, **target)
        return cache_path(folder, proxy, start, end, wanted, settings)

    return where, proxy


VISION_CHANGES = [{"quality": "fast"}, {"follow": 0.5}, {"fill": 2}]


def test_the_steadying_reach_makes_another_cache_file_for_both_engines(tmp_path):
    where, _ = cache_in(tmp_path)
    for at in (None, (0.5, 0.5)):
        assert where(at=at) != where(at=at, by=CutoutsSettings(steady=0))


def test_steadying_reaches_at_most_a_quarter_second_each_way():
    assert CutoutsSettings(steady=0.25).steady == 0.25
    with pytest.raises(ValueError, match="less than or equal to 0.25"):
        CutoutsSettings(steady=0.26)


@pytest.fixture
def on_a_mac(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")


@pytest.mark.parametrize("change", VISION_CHANGES)
@pytest.mark.usefixtures("on_a_mac")
def test_every_setting_the_range_and_the_choice_make_another_vision_cache_file(
    tmp_path, change
):
    where, proxy = cache_in(tmp_path)
    assert where() != where(by=CutoutsSettings(**change))
    assert where() != where(start=1)
    assert where() != where(end=3)
    assert where() != where(of=Of.people)
    assert where() != where(at=(0.5, 0.5), by=CutoutsSettings(engine="vision"))
    before = where()
    proxy.write_bytes(b"xy")
    assert where() != before


@pytest.mark.parametrize("change", VISION_CHANGES)
def test_the_vision_settings_do_not_throw_sam_cut_outs_away(tmp_path, change):
    where, _ = cache_in(tmp_path)
    assert where(at=(0.5, 0.5)) == where(at=(0.5, 0.5), by=CutoutsSettings(**change))


@pytest.mark.usefixtures("on_a_mac")
def test_the_model_detail_and_guess_make_another_cache_file_only_where_they_are_used(
    tmp_path,
):
    where, _ = cache_in(tmp_path)
    point = (0.5, 0.5)
    assert where(at=point) != where(at=point, by=CutoutsSettings(detail="careful"))
    assert where(at=point) != where(at=point, by=CutoutsSettings(model="large"))
    assert where(at=point) != where(at=point, guess=Guess.largest)
    assert where(at=point) != where(at=point, also=((0.1, 0.1),))
    assert where(at=point) != where(at=point, without=((0.1, 0.1),))
    assert where(at=point, also=((0.1, 0.1),)) != where(at=point, without=((0.1, 0.1),))
    assert where(at=point) != where(at=point, by=CutoutsSettings(engine="vision"))
    assert where() == where(by=CutoutsSettings(detail="careful"), guess=Guess.largest)


def command_for(**target):
    return cutouts_command("c001", 1, 2, Target(Of.things, (0.3, 0.5), **target))


def test_a_guess_is_in_the_command_that_makes_the_cut_out_only_when_it_is_not_best():
    best = command_for()
    assert best == "pmag cutouts c001 --start 1 --end 2 --of things --at 0.3,0.5"
    assert command_for(guess=Guess.largest) == f"{best} --guess largest"


def test_more_points_are_in_the_command_that_makes_the_cut_out():
    made = command_for(also=((0.1, 0.2), (0.3, 0.4)), without=((0.9, 0.8),))
    assert made == (f"{command_for()} --also 0.1,0.2 --also 0.3,0.4 --without 0.9,0.8")


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--of", "things"],
        ["--of", "people", "--at", "0.4,0.5"],
    ],
)
def test_off_a_mac_without_the_subject_finder_the_cut_out_says_how_to_get_it(
    pmag_in_folder, monkeypatch, arguments
):
    disc_clip(pmag_in_folder)
    monkeypatch.setattr(sys, "platform", "linux")
    result = pmag("cutouts", "c001", *arguments)
    assert result.exit_code != 0
    assert "pmag models fetch subjects" in result.stderr


def test_off_a_mac_a_thing_at_a_point_is_cut_out(pmag_in_folder, monkeypatch):
    sam_cuts(monkeypatch)
    monkeypatch.setattr(sys, "platform", "linux")
    disc_clip(pmag_in_folder)
    where = ["cutouts", "c001", "--of", "things", "--at", "0.4,0.5", "--end", 0.5]
    result = pmag(*where, "--json")
    assert result.exit_code == 0, result.stderr
    assert json.loads(result.stdout)["frames"] == 5


@pytest.mark.parametrize(
    ("platform", "of", "start"),
    [
        ("darwin", Of.things, "on a Mac, run pmag"),
        ("linux", Of.things, "Fix: run pmag"),
        ("linux", Of.people, "Fix: run pmag models fetch subjects, run pmag"),
    ],
)
def test_a_missing_cut_out_says_what_has_to_be_run_to_make_it(
    pmag_in_folder, monkeypatch, platform, of, start
):
    disc_clip(pmag_in_folder)
    monkeypatch.setattr(sys, "platform", platform)
    target = Target(of, (0.4, 0.5))
    with pytest.raises(UserError, match=start):
        saved_cutouts(open_folder(pmag_in_folder), "c001", 0, 0.5, target)


@pytest.fixture
def pmag_in_folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    open_folder(tmp_path / "Trip")
    return tmp_path / "Trip"


def cut_out_the_disc(folder, monkeypatch):
    disc_clip(folder)
    monkeypatch.setattr("pocketmagpie.cutouts.CHUNK_SECONDS", 1)
    pmag("set-folder", "cutouts.fill=0")
    where = ["--of", "things", "--start", 0.55, "--end", 1.7]
    result = pmag("cutouts", "c001", *where, "--json")
    assert result.exit_code == 0, result.stderr
    found = json.loads(result.stdout)
    assert (found["frames"], found["start"], found["end"]) == (11, 0.6, 1.7)
    saved = load_saved(folder / found["path"])
    mattes, fps, start = unpacked(saved), saved.fps, saved.start
    assert (fps, start, mattes.shape[0], mattes.dtype) == (10, 0.6, 11, np.uint8)
    middles = [np.flatnonzero(each.any(0)).mean() / each.shape[1] for each in mattes]
    assert middles == pytest.approx([(270 + 20 * n) / 640 for n in range(11)], abs=0.05)
    monkeypatch.setattr("pocketmagpie.cutouts.mattes_in", lambda *_: pytest.fail("ran"))
    assert json.loads(pmag("cutouts", "c001", *where, "--json").stdout) == found


def unpacked(saved):
    return np.stack([saved.matte(number) for number in range(len(saved.present))])


def bright(pictures, of, quality):
    return ([p[..., 0] > 200] for p in pictures)


def test_a_clip_is_cut_out_on_every_frame_and_the_second_run_reads_the_saved_file(
    pmag_in_folder, monkeypatch
):
    monkeypatch.setattr(sys, "platform", "darwin")

    monkeypatch.setattr("pocketmagpie.cutouts.mattes_in", bright)
    cut_out_the_disc(pmag_in_folder, monkeypatch)
    assert "isn't a clip" in pmag("cutouts", "c099").stderr
    assert (
        "no cut-out from 9 to 2 s. c001 is"
        in pmag("cutouts", "c001", "--start", 9).stderr
    )
    one_frame = pmag("cutouts", "c001", "--start", 1.02, "--end", 1.08).stderr
    assert "shorter than one frame" in one_frame
    asked = []

    def noting(pictures, of, quality):
        asked.append((of, quality))
        return bright(pictures, of, quality)

    monkeypatch.setattr("pocketmagpie.cutouts.mattes_in", noting)
    shorter = ["cutouts", "c001", "--of", "things", "--start", 0.55, "--end", 1.5]
    assert json.loads(pmag(*shorter, "--json").stdout)["frames"] == 9
    assert asked == [(Of.things, "balanced")]
    pmag("set-folder", "cutouts.engine=vision")
    refused = pmag(*shorter, "--at", "0.95,0.05")
    assert "Nothing is at 0.95,0.05" in refused.stderr
    assert json.loads(pmag(*shorter, "--at", "0.4,0.5", "--json").stdout)["frames"] == 9


def test_a_frame_with_no_cut_out_is_left_empty_when_nothing_may_be_filled(
    pmag_in_folder, monkeypatch
):
    monkeypatch.setattr(sys, "platform", "darwin")

    def bright(pictures, of, quality):
        return ([] if n == 3 else [p[..., 0] > 200] for n, p in enumerate(pictures))

    monkeypatch.setattr("pocketmagpie.cutouts.mattes_in", bright)
    disc_clip(pmag_in_folder)
    pmag("set-folder", "cutouts.fill=0")
    found = json.loads(pmag("cutouts", "c001", "--of", "things", "--json").stdout)
    assert (found["empty_share"], found["filled"]) == (0.05, 0)
    mattes = unpacked(load_saved(pmag_in_folder / found["path"]))
    assert [bool(each.any()) for each in mattes[2:5]] == [True, False, True]


def test_a_range_with_no_clear_subject_is_refused_again_without_asking_vision(
    pmag_in_folder, monkeypatch
):
    monkeypatch.setattr(sys, "platform", "darwin")
    asked = []

    def nothing(pictures, of, quality):
        asked.append(of)
        return ([] for _ in pictures)

    monkeypatch.setattr("pocketmagpie.cutouts.mattes_in", nothing)
    disc_clip(pmag_in_folder)
    first = pmag("cutouts", "c001", "--of", "things", "--end", 0.3)
    again = pmag("cutouts", "c001", "--of", "things", "--end", 0.3)
    assert "No clear subject in c001 0-0.3 s. Fix:" in first.stderr
    assert again.stderr == first.stderr
    assert asked == [Of.things]


def sam_cuts(monkeypatch, empty=()):
    asked = []

    def cut_out(frames, count, points, labels, guess, detail, scratch, limits, model):
        pictures = np.load(frames, mmap_mode="r")
        asked.append(
            (pictures.shape, count, points, labels, guess, detail, frames.parent)
        )
        return [
            None if n in empty else np.packbits(pictures[n][..., 0] > 200)
            for n in range(count)
        ]

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sam, "check_ready", lambda model: None)
    monkeypatch.setattr(sam, "cut_out", cut_out)
    monkeypatch.setattr(
        "pocketmagpie.cutouts.mattes_in", lambda *_: pytest.fail("asked Vision")
    )
    return asked


def test_a_thing_at_a_point_is_cut_out_by_the_model_and_empty_frames_stay_empty(
    pmag_in_folder, monkeypatch
):
    asked = sam_cuts(monkeypatch, empty={3})
    disc_clip(pmag_in_folder)
    pmag("set-folder", "cutouts.detail=careful")
    where = ["cutouts", "c001", "--of", "things", "--at", "0.4,0.5", "--end", 1]
    found = json.loads(pmag(*where, "--guess", "largest", "--json").stdout)
    assert (found["frames"], found["empty_share"], found["filled"]) == (10, 0.1, 0)
    [(shape, count, points, _, guess, detail, scratch)] = asked
    assert (shape[0], count, points) == (10, 10, ((0.4, 0.5),))
    assert (guess, detail) == (Guess.largest, "careful")
    assert not scratch.exists()
    mattes = unpacked(load_saved(pmag_in_folder / found["path"]))
    assert [bool(each.any()) for each in mattes[2:5]] == [True, False, True]
    again = json.loads(pmag(*where, "--guess", "largest", "--json").stdout)
    assert (again, len(asked)) == (found, 1)
    pmag(*where, "--json")
    assert len(asked) == 2


def test_a_range_the_model_finds_nothing_in_is_refused_like_one_vision_finds_nothing_in(
    pmag_in_folder, monkeypatch
):
    asked = sam_cuts(monkeypatch, empty={0, 1, 2, 3, 4})
    disc_clip(pmag_in_folder)
    where = ["cutouts", "c001", "--of", "things", "--at", "0.4,0.5", "--end", 0.5]
    first = pmag(*where)
    assert (
        "No clear subject in c001 0-0.5 s. Fix: try another --at, --guess largest"
        in first.stderr
    )
    assert pmag(*where).stderr == first.stderr
    assert len(asked) == 1


def test_more_points_reach_the_model_as_what_belongs_and_what_does_not(
    pmag_in_folder, monkeypatch
):
    asked = sam_cuts(monkeypatch)
    disc_clip(pmag_in_folder)
    where = ["cutouts", "c001", "--of", "things", "--at", "0.4,0.5", "--end", 0.5]
    more = ["--without", "0.9,0.1", "--also", "0.4,0.6", "--also", "0.4,0.4"]
    result = pmag(*where, *more, "--json")
    assert result.exit_code == 0, result.stderr
    assert asked[0][2] == ((0.4, 0.5), (0.4, 0.6), (0.4, 0.4), (0.9, 0.1))
    assert asked[0][3] == (1, 1, 1, 0)
    pmag(*where)
    assert len(asked) == 2


@pytest.mark.parametrize("flag", ["--also", "--without"])
@pytest.mark.parametrize(
    "arguments",
    [["--of", "people", "--at", "0.4,0.5"], ["--of", "things"]],
)
def test_more_points_the_model_would_not_read_are_refused(
    pmag_in_folder, monkeypatch, arguments, flag
):
    sam_cuts(monkeypatch)
    disc_clip(pmag_in_folder)
    refused = pmag("cutouts", "c001", *arguments, flag, "0.2,0.2")
    assert refused.exit_code != 0
    assert flag in refused.stderr
    assert "cutouts.engine sam" in refused.stderr


def test_a_point_that_is_not_one_is_refused_under_its_own_name(pmag_in_folder):
    refused = pmag("cutouts", "c001", "--also", "2,0")
    assert "--also 2,0 is not a point" in refused.stderr


def holed(pictures, of, quality):
    for number, picture in enumerate(pictures):
        matte = picture[..., 0] > 200
        if number < 2:
            matte[:, : matte.shape[1] // 2] = False
        yield [matte]


@pytest.mark.parametrize(("steady", "restored"), [(0.25, True), (0, False)])
def test_what_is_missing_on_the_first_frames_comes_back_by_steadying(
    pmag_in_folder, monkeypatch, steady, restored
):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr("pocketmagpie.cutouts.mattes_in", holed)
    ball = "if(lt(hypot(X-320\\,Y-180)\\,90)\\,255\\,60)"
    source = f"color=s=640x360:r=10:d=1,format=gray,geq=lum='{ball}'"
    pixels = ["-pix_fmt", "yuv420p", pmag_in_folder / "d.mp4"]
    ffmpeg("-f", "lavfi", "-i", source, *pixels)
    scan(open_folder(pmag_in_folder))
    pmag("proxies")
    pmag("set-folder", f"cutouts.steady={steady}")
    found = json.loads(pmag("cutouts", "c001", "--of", "things", "--json").stdout)
    mattes = unpacked(load_saved(pmag_in_folder / found["path"]))
    middle = mattes.shape[2] // 2
    assert bool(mattes[0][:, : middle - 5].any()) is restored


@pytest.mark.parametrize(
    "arguments",
    [
        ["--of", "people", "--at", "0.4,0.5"],
        ["--of", "things"],
    ],
)
def test_a_guess_the_model_would_not_use_is_refused(
    pmag_in_folder, monkeypatch, arguments
):
    sam_cuts(monkeypatch)
    disc_clip(pmag_in_folder)
    refused = pmag("cutouts", "c001", *arguments, "--guess", "largest")
    assert refused.exit_code != 0
    assert "--guess largest" in refused.stderr
    assert "cutouts.engine sam" in refused.stderr
    pmag("set-folder", "cutouts.engine=vision")
    both = ["--of", "things", "--at", "0.4,0.5"]
    assert (
        "--guess largest" in pmag("cutouts", "c001", *both, "--guess", "largest").stderr
    )


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple Vision")
@pytest.mark.skipif(
    "MUTANT_UNDER_TEST" in os.environ, reason="Apple Vision crashes in a forked process"
)
def test_apple_vision_cuts_out_a_disc(pmag_in_folder, monkeypatch):
    cut_out_the_disc(pmag_in_folder, monkeypatch)


def slanted_cut_out(width, height):
    down, across = np.mgrid[:height, :width]
    left_of_the_edge = across - width / 2 < 0.3 * (down - height / 2)
    return np.where(left_of_the_edge, 255, 0).astype(np.uint8)


def test_an_enlarged_cut_out_has_a_crisp_edge_without_steps():
    times = 6
    small = smooth_edged(slanted_cut_out(90, 160))
    large = cv2.resize(small, None, fx=times, fy=times) / 255
    away_from_the_border = slice(16 * times, -16 * times)
    edge = large.sum(axis=1)[away_from_the_border]
    rows = np.arange(len(edge))
    straight = np.polyval(np.polyfit(rows, edge, 1), rows)
    assert np.ptp(edge - straight) < 0.3 * times
    blended = (large > 0.1) & (large < 0.9)
    assert blended.sum(axis=1).max() <= 2 * times


def finder_finds(monkeypatch, found):
    asked = []

    def mattes(frames, count, limits):
        pictures = np.load(frames, mmap_mode="r")
        asked.append(count)
        return [found(pictures[n][..., 0] > 200) for n in range(count)]

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(subjects, "installed", lambda: True)
    monkeypatch.setattr(subjects, "check_ready", lambda: None)
    monkeypatch.setattr(subjects, "mattes", mattes)
    monkeypatch.setattr(
        "pocketmagpie.cutouts.mattes_in", lambda *_: pytest.fail("asked Vision")
    )
    return asked


def disc_and_corner(disc):
    corner = np.zeros_like(disc)
    corner[:40, :40] = True
    return [(np.packbits(disc), True), (np.packbits(corner), False)]


@pytest.mark.parametrize(
    ("of", "corner_is_cut_out"), [("people", False), ("things", True)]
)
def test_off_a_mac_the_finder_cuts_out_people_together_or_one_thing(
    pmag_in_folder, monkeypatch, of, corner_is_cut_out
):
    disc_clip(pmag_in_folder)
    asked = finder_finds(monkeypatch, disc_and_corner)
    at = ["--at", "0.02,0.02"] if corner_is_cut_out else []
    pmag("set-folder", "cutouts.engine=vision")
    where = ["cutouts", "c001", "--of", of, "--end", 0.5, *at, "--json"]

    result = pmag(*where)

    assert result.exit_code == 0, result.stderr
    saved = load_saved(pmag_in_folder / json.loads(result.stdout)["path"])
    assert bool(saved.matte(0)[:30, :30].any()) is corner_is_cut_out
    assert asked == [5]


def test_off_a_mac_a_cut_out_saved_on_a_mac_is_still_the_one_used(
    tmp_path, monkeypatch
):
    where, _ = cache_in(tmp_path)
    monkeypatch.setattr(sys, "platform", "darwin")
    mac_path = where()
    monkeypatch.setattr(sys, "platform", "linux")
    own = where()
    assert own != mac_path
    mac_path.parent.mkdir(parents=True)
    mac_path.touch()
    assert where() == mac_path


def test_the_chosen_model_is_the_one_checked_and_asked(pmag_in_folder, monkeypatch):
    used = []
    sam_cuts(monkeypatch)
    monkeypatch.setattr(sam, "check_ready", lambda model: used.append(model))
    cut_out = sam.cut_out

    def seen(*given, model):
        used.append(model)
        return cut_out(*given, model=model)

    monkeypatch.setattr(sam, "cut_out", seen)
    disc_clip(pmag_in_folder)
    pmag("set-folder", "cutouts.model=large")
    pmag("cutouts", "c001", "--of", "things", "--at", "0.4,0.5", "--end", 0.5)
    assert used == ["large", "large"]


def cut_out_people(*where):
    result = pmag("cutouts", "c001", "--of", "people", *where, "--json")
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


@pytest.fixture
def judged_disc(pmag_in_folder, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr("pocketmagpie.cutouts.mattes_in", bright)
    disc_clip(pmag_in_folder)
    whole = cut_out_people("--start", 0.55, "--end", 1.7)
    return whole["id"], pmag_in_folder


def judge(cutout, verdict):
    pmag("check-cutout", cutout, verdict, "--subject", "the disc", "--seen", "x")


def test_a_range_inside_a_good_cut_out_is_a_part_of_it_and_shares_its_verdict(
    judged_disc, monkeypatch
):
    whole, folder = judged_disc
    judge(whole, "good")
    monkeypatch.setattr("pocketmagpie.cutouts.mattes_in", lambda *_: pytest.fail("ran"))

    part = cut_out_people("--start", 0.85, "--end", 1.4)

    assert part["id"] != whole
    assert part["check"]["good"]
    assert (part["frames"], part["start"], part["end"]) == (5, 0.9, 1.4)
    saved = load_saved(folder / part["path"])
    longer = load_saved(folder / f".pocketmagpie/cache/masks/{whole}.npz")
    assert np.array_equal(unpacked(saved), unpacked(longer)[3:8])
    people = Target(Of.people, None)
    drawn = saved_cutouts(open_folder(folder), "c001", 1, 1.4, people)
    assert len(load_saved(drawn).present) == 4

    judge(whole, "bad")
    again = cut_out_people("--start", 0.85, "--end", 1.4)
    assert not again["check"]["good"]
    judge(part["id"], "good")
    assert cut_out_people("--start", 0.85, "--end", 1.4)["check"]["good"]


@pytest.mark.parametrize(
    ("verdict", "where"),
    [
        (None, ["--start", 0.85, "--end", 1.4]),
        ("bad", ["--start", 0.85, "--end", 1.4]),
        ("good", ["--start", 0.45, "--end", 1.4]),
        ("good", ["--start", 0.85, "--end", 1.8]),
        ("good", ["--start", 0.85, "--end", 1.4, "--at", "0.45,0.5"]),
    ],
)
def test_a_range_is_cut_out_anew_unless_a_good_cut_out_of_the_same_covers_it(
    judged_disc, verdict, where
):
    whole, _ = judged_disc
    if verdict:
        judge(whole, verdict)
    assert cut_out_people(*where)["check"] is None


def test_a_point_off_the_subject_at_the_new_start_is_cut_out_anew(
    pmag_in_folder, monkeypatch
):
    asked = sam_cuts(monkeypatch)
    disc_clip(pmag_in_folder)
    thing = ["cutouts", "c001", "--of", "things", "--at", "0.4,0.5", "--json"]
    whole = json.loads(pmag(*thing, "--start", 0, "--end", 1.7).stdout)
    judge(whole["id"], "good")
    pmag(*thing, "--start", 0.2, "--end", 0.6)
    assert len(asked) == 1
    pmag(*thing, "--start", 1.5, "--end", 1.7)
    assert len(asked) == 2


def test_the_biggest_thing_is_picked_anew_for_every_range(judged_disc):
    things = ["cutouts", "c001", "--of", "things", "--json"]
    whole = json.loads(pmag(*things, "--start", 0.55, "--end", 1.7).stdout)
    judge(whole["id"], "good")
    part = json.loads(pmag(*things, "--start", 0.85, "--end", 1.4).stdout)
    assert part["check"] is None


def test_a_part_cut_anew_after_the_cache_is_cleaned_has_no_verdict(judged_disc):
    whole, folder = judged_disc
    judge(whole, "good")
    inside = ["--start", 0.85, "--end", 1.4]
    assert cut_out_people(*inside)["check"]
    for each in (folder / ".pocketmagpie/cache/masks").iterdir():
        each.unlink()
    assert cut_out_people(*inside)["check"] is None


def test_a_part_counts_only_its_own_filled_frames(pmag_in_folder, monkeypatch):
    def lost_on_the_third(pictures, of, quality):
        for n, found in enumerate(bright(pictures, of, quality)):
            yield [] if n == 2 else found

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr("pocketmagpie.cutouts.mattes_in", lost_on_the_third)
    disc_clip(pmag_in_folder)
    whole = cut_out_people("--start", 0, "--end", 1.5)
    judge(whole["id"], "good")
    assert whole["filled"] == 1
    assert cut_out_people("--start", 0.1, "--end", 1)["filled"] == 1
    assert cut_out_people("--start", 0.5, "--end", 1)["filled"] == 0


def between(before, after, share=0.5):
    before, after = (each.astype(np.uint8) * 255 for each in (before, after))
    return shape_between(before, after, share) > 127


def boxed(left, wide, top=100, tall=150):
    found = np.zeros((360, 640), bool)
    found[top : top + tall, left : left + wide] = True
    return found


def test_a_still_thing_stays_when_another_part_comes_in_beside_it():
    body = boxed(100, 60)
    for blob_width in (15, 60):
        assert (
            between(body, body | boxed(500, blob_width)) & body
        ).sum() > body.sum() * 0.95


def test_a_thin_limb_that_moves_far_stays_on_its_body():
    body = boxed(100, 60)
    arm = boxed(40, 60, 120, 8)
    lower_arm = boxed(40, 60, 160, 8)
    drawn = between(body | arm, body | lower_arm) & ~body
    assert drawn[:, 45:90].any(axis=0).all()


def test_an_outline_that_moves_far_does_not_jump_at_half_way():
    tall = 150
    before, after = boxed(100, 200, tall=tall), boxed(100, 230, tall=tall)
    just_before, just_after = (between(before, after, at) for at in (0.49, 0.51))
    assert (just_before ^ just_after).sum() < 3 * tall


def test_a_gap_at_the_side_of_a_thing_that_fills_the_picture_stays():
    before, after = boxed(20, 620, 0, 360), boxed(60, 580, 0, 360)
    for share in (0.25, 0.5, 0.75):
        gap = 20 + 40 * share
        assert (~between(before, after, share)).sum() == pytest.approx(
            gap * 360, rel=0.2
        )


def a_sail_and_its_coarse_cut_out():
    sail = np.zeros((1280, 1280), np.uint8)
    cv2.fillPoly(sail, [np.array([[400, 240], [400, 1000], [1120, 1000]])], 1)
    disc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (31, 31))
    coarse = cv2.resize(cv2.morphologyEx(sail, cv2.MORPH_OPEN, disc), (640, 640))
    return sail > 0, coarse * np.uint8(255)


def wrong_pixels(found, sail):
    return np.count_nonzero(cv2.resize(found.astype(np.uint8), sail.shape) != sail)


def test_parts_follow_the_picture_once_and_alike_on_any_number_of_threads(
    tmp_path, monkeypatch
):
    proxy = tmp_path / "moving.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=64x48:r=10:d=2", proxy)
    video = read_video(proxy)
    mattes = [np.packbits(blob(left)) for left in range(20)]
    report = cutouts.CutoutsReport(
        clip="c001", start=0, end=2, of=Of.things, frames=20, fps=10, empty_share=0,
        filled=0, jump=None, cover=0.1, box=(0, 0, 1, 1), path="x",
    )  # fmt: skip
    written = []
    write = cutouts._write_mattes
    monkeypatch.setattr(
        cutouts,
        "_write_mattes",
        lambda *given, **more: written.append(write(*given, **more)),
    )
    followed = []

    for threads in (1, 4):
        monkeypatch.setattr(cutouts, "processors_of_this_machine", lambda n=threads: n)
        path = tmp_path / f"{threads}/cut.npz"
        path.parent.mkdir()
        cutouts.save(path, mattes, SHAPE, report)
        written.clear()
        with ThreadPoolExecutor(4) as parts:
            found = list(
                parts.map(
                    lambda cut_out: load_along_the_picture(cut_out, proxy, video),
                    [path] * 4,
                )
            )
        assert len(written) == 1
        for number in range(20):
            matte = found[0].matte(number) > 127
            wanted = cv2.resize(
                blob(number).astype(np.uint8),
                matte.shape[::-1],
                interpolation=cv2.INTER_NEAREST,
            )
            assert cutouts.overlap(matte, wanted > 0) > 0.8, number
        followed.append([found[0].matte(number).tobytes() for number in range(20)])

    assert followed[0] == followed[1]


def test_a_rounded_corner_is_brought_back_to_the_edge_in_the_picture():
    sail, coarse = a_sail_and_its_coarse_cut_out()
    sky = 150 + np.linspace(0, 40, 1280)
    picture = np.where(sail, 90, sky).astype(np.uint8)
    found = along_the_picture(coarse, in_three_channels(picture))
    assert 2 * wrong_pixels(found, sail) < wrong_pixels(coarse > 127, sail)


def test_a_cut_out_stays_where_the_picture_shows_no_edge():
    sail, coarse = a_sail_and_its_coarse_cut_out()
    blocks = np.random.default_rng(1).integers(60, 200, (64, 64), np.uint8)
    picture = blocks.repeat(20, 0).repeat(20, 1)
    found = along_the_picture(coarse, in_three_channels(picture))
    assert wrong_pixels(found, sail) < 1.5 * wrong_pixels(coarse > 127, sail)


def in_three_channels(grey):
    return np.dstack([grey] * 3)


def test_an_edge_between_two_colours_of_equal_brightness_is_found():
    sail, coarse = a_sail_and_its_coarse_cut_out()
    red, green = np.uint8([255, 0, 0]), np.uint8([0, 130, 0])
    picture = np.where(sail[..., None], red, green)
    found = along_the_picture(coarse, picture)
    assert 2 * wrong_pixels(found, sail) < wrong_pixels(coarse > 127, sail)


def test_a_thin_dark_part_of_a_light_thing_stays():
    body, ear = (slice(600, 900), slice(500, 800)), (slice(520, 600), slice(640, 646))
    picture = np.full((1280, 1280, 3), (90, 140, 80), np.uint8)
    picture[body] = 220
    picture[ear] = 30
    cut_out = np.zeros((1280, 1280), np.uint8)
    cut_out[body] = cut_out[ear] = 255
    found = along_the_picture(cv2.resize(cut_out, (640, 640)), picture)
    assert found[ear].mean() > 0.9


def test_a_made_picture_beside_the_saved_ones_goes_on_with_their_movement():
    bits = np.stack([np.packbits(boxed(left, 60)) for left in (100, 120, 140)])
    saved = SavedCutouts(bits, np.ones(3, bool), (360, 640), 10, 0.5)
    for place, left in (
        (4.5, 90),
        (5.5, 110),
        (7, 140),
        (7.5, 150),
        (8, 140),
        (4, 100),
    ):
        columns = np.flatnonzero((saved.matte_at(place) > 127).any(axis=0))
        assert columns[0] == pytest.approx(left, abs=1), place


def test_a_speck_on_the_last_saved_picture_does_not_grow_past_it():
    body = boxed(100, 100)
    speck = boxed(400, 8, 300, 8)
    assert (between(body, body | speck, 1.9) & ~body).sum() <= speck.sum()


def test_an_edge_that_crosses_goes_on_before_and_after_its_saved_pictures():
    body = [boxed(0, wide, 0, 360) for wide in (300, 320, 340, 360)]
    bits = np.stack([np.packbits(each) for each in body])
    saved = SavedCutouts(bits, np.ones(4, bool), (360, 640), 10, 0)
    crossed = crossing(saved, 0, 0)
    shares = [
        (shown_up_to([crossed], [number], (360, 640), 0) > 127).mean()
        for number in (-0.7, 0, 1, 3, 3.7)
    ]
    steps = np.diff(shares)
    assert 0 < min(shares) and max(shares) < 1
    assert (np.sign(steps) == np.sign(steps[1])).all()


def test_a_thing_that_leaves_the_picture_does_not_jump_back_past_the_saved_ones():
    before, after = boxed(460, 60), boxed(560, 60)
    lefts = [
        columns[0] if len(columns := np.flatnonzero(shown.any(axis=0))) else 640
        for shown in (between(before, after, share) for share in (1, 1.3, 1.6, 1.9))
    ]
    assert lefts == pytest.approx([560, 590, 620, 640], abs=1)


def test_past_the_saved_ones_an_edge_goes_on_only_where_it_moved_steadily():
    arm_folds_in, body_gone, leg = [0.9, 0.9, 0.6], [0.3, 0, 0], [0.7, 0.65, 0.6]
    edges = np.array([arm_folds_in, body_gone, leg], np.float32).T
    assert _edge_since(edges, 2.8) == pytest.approx([0.6, 0, 0.56], abs=0.001)


def follower_keeps_the_first_outline(monkeypatch):
    def follow_seed(frames, count, seed, detail, scratch, limits):
        return [np.packbits(np.load(seed))] * count

    monkeypatch.setattr(sam, "follow_seed", follow_seed)


def follower(monkeypatch):
    seeds = []

    def follow_seed(frames, count, seed, detail, scratch, limits):
        seeds.append(np.load(seed))
        pictures = np.load(frames, mmap_mode="r")
        found = [np.packbits(pictures[n][..., 0] > 200) for n in range(count - 1)]
        return [*found, None]

    monkeypatch.setattr(sam, "follow_seed", follow_seed)
    return seeds


def people_and_a_follower(folder, monkeypatch, found=disc_and_corner):
    disc_clip(folder)
    return finder_finds(monkeypatch, found), follower(monkeypatch)


def made_cut_outs():
    lines = activities(active_folder())
    return [
        each.model_dump(exclude={"seconds"}) for line in lines for each in line.cutouts
    ]


ON_THE_DISC = ["--at", "0.23,0.5", "--end", 0.5]
FOLLOWED = {
    "of": "people",
    "found_by": "first_frame",
    "model": "small",
    "start": 0,
    "frames": 5,
}


def searched_every_frame(why, of="people"):
    return {
        "of": of,
        "found_by": "every_frame",
        "why": why,
        "model": None,
        "start": 0,
        "frames": 5,
    }


def test_off_a_mac_people_at_a_point_are_found_on_the_first_frame_and_followed(
    pmag_in_folder, monkeypatch
):
    looked_at, seeds = people_and_a_follower(pmag_in_folder, monkeypatch)

    report = cut_out_people(*ON_THE_DISC)

    assert looked_at == [1]
    [seed] = seeds
    assert seed[180, 150] and not seed[:30, :30].any()
    assert (report["frames"], report["filled"], report["empty_share"]) == (5, 0, 0.2)
    assert cut_out_people(*ON_THE_DISC) == report
    assert made_cut_outs() == [FOLLOWED]


def test_a_point_on_nobody_on_the_first_frame_is_refused_with_the_boxes(
    pmag_in_folder, monkeypatch
):
    _, seeds = people_and_a_follower(pmag_in_folder, monkeypatch)

    refused = pmag("cutouts", "c001", "--of", "people", "--at", "0.9,0.9", "--end", 0.5)

    assert "Nothing is at 0.9,0.9" in refused.stderr
    assert "Found (left, top, width, height" in refused.stderr
    assert seeds == []
    assert made_cut_outs() == [FOLLOWED]


def test_with_nobody_on_the_first_frame_every_frame_is_searched(
    pmag_in_folder, monkeypatch
):
    def nobody_at_first(disc):
        return [] if disc[180, 150] else disc_and_corner(disc)

    looked_at, seeds = people_and_a_follower(
        pmag_in_folder, monkeypatch, nobody_at_first
    )

    cut_out_people("--at", "0.3,0.5", "--end", 0.5)

    assert (looked_at, seeds) == ([1, 5], [])
    assert made_cut_outs() == [searched_every_frame("nobody_at_first")]


@pytest.mark.parametrize(
    ("arguments", "why"),
    [(["--end", 0.5], "no_point"), ([*ON_THE_DISC, "--every-frame"], "asked")],
)
def test_people_with_no_point_or_asked_every_frame_are_searched_on_all_of_them(
    pmag_in_folder, monkeypatch, arguments, why
):
    looked_at, seeds = people_and_a_follower(pmag_in_folder, monkeypatch)

    cut_out_people(*arguments)

    assert (looked_at, seeds) == ([5], [])
    assert made_cut_outs() == [searched_every_frame(why)]


def test_a_followed_cut_out_has_its_own_file_and_one_saved_by_the_search_is_still_used(
    tmp_path, monkeypatch
):
    where, _ = cache_in(tmp_path)
    person = {"of": Of.people, "at": (0.5, 0.5)}
    monkeypatch.setattr(sys, "platform", "darwin")
    assert where(**person) == where(**person, every_frame=True)
    monkeypatch.setattr(sys, "platform", "linux")
    followed, searched = where(**person), where(**person, every_frame=True)
    assert followed != searched
    searched.parent.mkdir(parents=True)
    searched.touch()
    assert where(**person) == searched
    followed.touch()
    assert where(**person) == followed
    assert where(**person, every_frame=True) == searched


def test_every_frame_is_refused_for_things(pmag_in_folder):
    disc_clip(pmag_in_folder)
    refused = pmag("cutouts", "c001", "--of", "things", "--every-frame")
    assert refused.exit_code != 0
    assert "Fix: leave --every-frame out, or give --of people" in refused.stderr


def test_every_frame_is_in_the_command_and_in_a_piece_only_when_asked():
    assert command_for(every_frame=True) == f"{command_for()} --every-frame"
    plain = PointedObject(at=(0.5, 0.5), of=Of.people)
    asked = PointedObject(at=(0.5, 0.5), of=Of.people, every_frame=True)
    assert "every_frame" not in plain.model_dump()
    assert asked.target.every_frame and not plain.target.every_frame


def test_a_thing_at_a_point_is_recorded_as_cut_out_from_the_points(
    pmag_in_folder, monkeypatch
):
    sam_cuts(monkeypatch, empty={0, 1, 2, 3, 4})
    disc_clip(pmag_in_folder)
    span = ["--start", 0.2, "--end", 0.7]
    pmag("cutouts", "c001", "--of", "things", "--at", "0.4,0.5", *span)
    assert made_cut_outs() == [
        {
            "of": "things",
            "found_by": "points",
            "model": "small",
            "start": 0.2,
            "frames": 5,
        }
    ]
    log = (pmag_in_folder / ".pocketmagpie/activity.jsonl").read_text().splitlines()
    assert ['"cutouts"' in line for line in log].count(True) == 1
