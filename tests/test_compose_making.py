import re
from pathlib import Path

import numpy as np
import pytest
from helpers import a_video_file, ffmpeg

from pocketmagpie import compose, moves, timing, zones
from pocketmagpie.project import Look
from pocketmagpie.state import open_folder
from pocketmagpie.steady import Reading, Stabilising, Steady
from pocketmagpie.timing import MAKING_FILTER, FollowPoint, Playback
from pocketmagpie.tools import run_tool

UHD = a_video_file(width=3840, height=2160)
WHOLE = (0, 0, 1, 1)
SLOW = Playback(0.5, making_run_up=6, frames_before_in=30)


def frame_move(**settings):
    return moves.Use(move="frame", settings=moves.check("frame", settings))


@pytest.fixture
def prepared(tmp_path):
    folder = open_folder(tmp_path)

    def made(size=(3840, 2160), part=WHOLE, playback=SLOW, span=(0, 30), *uses, **more):
        filters, _ = compose.prepare(
            folder,
            more.pop("file", UHD),
            part,
            size,
            30,
            Look(preset=None),
            True,
            playback,
            span,
            None,
            uses,
            grading="",
            **more,
        )
        before, after = filters.split(MAKING_FILTER)
        return before, after

    return made


def cut_to(filters):
    found = re.search(r"crop=(\d+):(\d+):(\d+):(\d+),", filters)
    return found and tuple(map(int, found.groups()))


def test_pictures_are_made_no_larger_than_the_shot_needs(prepared):
    before, after = prepared(size=(1920, 1080))
    assert "scale=1920:1080:flags=lanczos," in before
    assert "pad=1920:1080:0:0," in after


def test_pictures_are_never_made_larger_than_the_clip(prepared):
    before, after = prepared(size=(7680, 4320))
    assert "flags=lanczos" not in before
    assert "pad=" not in after


def test_only_the_part_that_a_zoom_shows_is_made_and_put_back_in_place(prepared):
    before, after = prepared((3840, 2160), WHOLE, SLOW, (0, 30), frame_move(zoom=2))
    assert cut_to(before) == (2048, 1232, 896, 464)
    assert "pad=3840:2160:896:464," in after


def test_the_part_is_cut_before_the_colours_are_converted_and_made_smaller(prepared):
    before, _ = prepared((960, 540), WHOLE, SLOW, (0, 30), frame_move(zoom=2))
    order = [before.index(each) for each in ("crop=", "zscale=", "flags=lanczos")]
    assert order == sorted(order)


def test_the_part_covers_the_whole_followed_path(prepared):
    path = (FollowPoint(0, 0.1, 0), FollowPoint(1, 0.5, 0))
    before, _ = prepared(part=(0.1, 0, 0.25, 1), playback=SLOW._replace(follow=path))
    wide, _, left, _ = cut_to(before)
    assert left <= 0.1 * 3840 - 64
    assert left + wide >= (0.5 * 29 / 30 + 0.1 / 30 + 0.25) * 3840 + 64


def test_the_frames_of_a_piece_are_counted_from_its_first_one(prepared):
    push = frame_move(zoom=[{"at": 0, "value": 1}, {"at": 2, "value": 4}])
    later, _ = prepared((3840, 2160), WHOLE, SLOW, (60, 30), push)
    assert cut_to(later)[0] == 960 + 2 * 64


def test_a_view_past_the_edge_stops_at_the_picture(prepared):
    before, after = prepared(
        (3840, 2160), WHOLE, SLOW, (0, 30), frame_move(zoom=2, x=0)
    )
    wide, _, left, _ = cut_to(before)
    assert (left, wide) == (0, 1024)
    assert "pad=3840:2160:0:" in after


def test_zones_may_blur_so_the_whole_shot_box_is_made(prepared):
    before, _ = prepared(
        (3840, 2160),
        (0.25, 0, 0.5, 1),
        SLOW,
        (0, 30),
        frame_move(zoom=2),
        zoned=zones.Zoned(()),
    )
    assert cut_to(before) == (2048, 2160, 896, 0)


def test_a_painted_picture_is_made_whole(prepared):
    before, after = prepared(size=(1920, 1080), whole_picture=True)
    assert "flags=lanczos" not in before
    assert "pad=" not in after


def test_a_steadied_shot_is_made_whole(prepared, tmp_path):
    stabilising = Stabilising(
        Steady(smoothing=0.1, edges="black"),
        Reading(0, 30),
        Path(tmp_path / "trace.trf"),
        0.5,
        30,
        "",
        (3840, 2160),
        making=True,
    )
    before, after = prepared(size=(1920, 1080), stabilising=stabilising)
    assert "flags=lanczos" not in before
    assert "pad=" not in after


def made_size(filters):
    found = re.search(r"@of(\d+)x(\d+)=", MAKING_FILTER + filters)
    return tuple(map(int, found.groups()))


def put_back_on(filters):
    return tuple(map(int, re.search(r"pad=(\d+):(\d+):", filters).groups()))


def test_every_piece_of_a_shot_too_large_to_make_is_made_at_one_scale(prepared):
    eight_k = a_video_file(width=7680, height=4320)
    push = frame_move(zoom=[{"at": 0, "value": 1}, {"at": 2, "value": 2}])
    whole, zoomed = (
        prepared((3840, 2160), WHOLE, SLOW, span, push, file=eight_k)[1]
        for span in [(0, 1), (60, 30)]
    )
    assert put_back_on(whole) == put_back_on(zoomed) == (3840, 2160)
    for filters in (whole, zoomed):
        assert np.prod(made_size(filters)) <= timing.LARGEST_PICTURE_TO_MAKE


def test_a_followed_shot_is_only_cut_so_that_it_moves_by_the_clips_pixels(prepared):
    path = (FollowPoint(0, 0.1, 0), FollowPoint(1, 0.2, 0))
    before, after = prepared((240, 540), (0.1, 0, 0.25, 1), SLOW._replace(follow=path))
    assert cut_to(before)
    assert "flags=lanczos" not in before
    assert put_back_on(after) == (3840, 2160)


def test_a_followed_shot_too_large_to_make_is_made_whole(prepared):
    path = (FollowPoint(0, 0.1, 0), FollowPoint(1, 0.2, 0))
    following = SLOW._replace(follow=path)
    huge = a_video_file(width=7680, height=4320)
    before, _ = prepared((240, 540), (0.1, 0, 0.25, 1), following, file=huge)
    assert not cut_to(before)


def test_pictures_are_never_made_too_small_for_minterpolate(prepared):
    small = a_video_file(width=320, height=240)
    _, after = prepared((32, 24), file=small)
    assert min(made_size(after)) >= 32


def test_a_clip_with_wide_pixels_shows_the_same_part_as_made_whole(tmp_path):
    clip = tmp_path / "wide_pixels.mp4"
    source = "testsrc2=s=360x240:r=30:d=1,setsar=4/3"
    ffmpeg("-f", "lavfi", "-i", source, "-pix_fmt", "yuv420p", clip)
    file = a_video_file(width=480, height=240)
    folder = open_folder(tmp_path)

    def pictures(whole_picture):
        filters, (width, height) = compose.prepare(
            folder,
            file,
            WHOLE,
            (240, 120),
            30,
            Look(preset=None),
            True,
            SLOW,
            (0, 10),
            None,
            (frame_move(zoom=3, x=0.3),),
            grading="",
            whole_picture=whole_picture,
        )
        raw = run_tool(
            *("ffmpeg", "-i", clip, "-vf", f"{filters}format=gbrp"),
            *("-frames:v", "10", "-pix_fmt", "gray", "-f", "rawvideo"),
        )
        return np.frombuffer(raw, np.uint8).reshape(-1, height, width).astype(int)

    assert np.abs(pictures(False) - pictures(True)).mean() < 4


@pytest.mark.parametrize(
    ("inner", "uses", "made"),
    [
        ([1080, 1920], (), (1620, 2880)),
        ([720, 1280], (), (1080, 1920)),
        ([1080, 1920], (frame_move(zoom=1.5),), (2160, 3840)),
        ([2160, 3840], (), (2160, 3840)),
    ],
)
def test_a_steadied_shot_is_made_with_room_for_being_enlarged(inner, uses, made):
    assert compose.size_to_steady((2160, 3840), (2160, 3840), inner, uses, 30) == made


@pytest.mark.parametrize(
    ("read_wide", "drawn"),
    [
        pytest.param(720, (1440, 2560), id="a small copy"),
        pytest.param(2160, (2160, 3840), id="the original"),
        pytest.param(180, (720, 1280), id="less than is shown"),
    ],
)
def test_a_moving_shot_is_drawn_at_most_twice_as_large_as_it_is_read(read_wide, drawn):
    crop = compose._pixels_worth_drawing((2160.0, 3840.0), read_wide, 720)
    assert crop == drawn


@pytest.mark.parametrize(
    ("kind", "final", "drawn"),
    [
        pytest.param("video", False, (2560, 1440), id="a draft of a video"),
        pytest.param("video", True, (3840, 2160), id="a final of a video"),
        pytest.param("photo", False, (3840, 2160), id="a draft of a photo"),
        pytest.param("photo", True, (3840, 2160), id="a final of a photo"),
    ],
)
def test_only_a_moving_video_in_a_draft_is_drawn_smaller(
    tmp_path, monkeypatch, kind, final, drawn
):
    crops = []
    monkeypatch.setattr(
        moves, "stage", lambda uses, crop, *_: crops.append(crop) or ((), "")
    )
    file = UHD.model_copy(update={"kind": kind})
    shown = (WHOLE, (1280, 720), 30, final, Playback(1), (0, 30), [frame_move()], None)
    compose.geometry(open_folder(tmp_path), file, *shown)
    assert crops == [drawn]
