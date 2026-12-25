import re
from pathlib import Path

import pytest
from helpers import a_video_file

from pocketmagpie import compose, moves, zones
from pocketmagpie.project import Look
from pocketmagpie.state import open_folder
from pocketmagpie.steady import Reading, Stabilising, Steady
from pocketmagpie.timing import MAKING_FILTER, FollowPoint, Playback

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
            UHD,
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
    assert "scale=1920:1080:flags=area," in before
    assert "pad=1920:1080:0:0," in after


def test_pictures_are_never_made_larger_than_the_clip(prepared):
    before, after = prepared(size=(7680, 4320))
    assert "flags=area" not in before
    assert "pad=" not in after


def test_only_the_part_that_a_zoom_shows_is_made_and_put_back_in_place(prepared):
    before, after = prepared((3840, 2160), WHOLE, SLOW, (0, 30), frame_move(zoom=2))
    assert cut_to(before) == (2048, 1232, 896, 464)
    assert "pad=3840:2160:896:464," in after


def test_the_part_is_cut_before_the_colours_are_converted_and_made_smaller(prepared):
    before, _ = prepared((960, 540), WHOLE, SLOW, (0, 30), frame_move(zoom=2))
    order = [before.index(each) for each in ("crop=", "zscale=", "flags=area")]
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
    assert "flags=area" not in before
    assert "pad=" not in after


def test_a_steadied_shot_is_made_whole(prepared, tmp_path):
    stabilising = Stabilising(
        Steady(smoothing=0.1, edges="black"),
        Reading(0, 30),
        Path(tmp_path / "trace.trf"),
        0.5,
        30,
        "",
        True,
        None,
        (3840, 2160),
    )
    before, after = prepared(size=(1920, 1080), stabilising=stabilising)
    assert "flags=area" not in before
    assert "pad=" not in after
