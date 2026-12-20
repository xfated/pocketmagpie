import pytest

from pocketmagpie.looks import Look, checked, look_at, record_looks
from pocketmagpie.sheets import (
    MAX_STILLS,
    CheckSpan,
    _fitting,
    _stills,
    check_command,
    stills_needed,
)
from pocketmagpie.state import CheckSettings, FolderSettings, UserError, open_folder


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def looked(folder, first, last, spacing, file="a", frame_seconds=0, reaches_end=False):
    record_looks(
        folder,
        [
            Look(
                file=file,
                first=first,
                last=last,
                spacing=spacing,
                frame_seconds=frame_seconds,
                reaches_end=reaches_end,
            )
        ],
    )


def test_a_span_is_checked_when_close_stills_cover_it(folder):
    looked(folder, 15, 18, 0.5)
    assert checked(folder, "a", 15.3, 18)
    assert not checked(folder, "a", 14, 18)
    assert not checked(folder, "b", 15.3, 18)
    looked(folder, 20, 23, 1, file="c")
    assert not checked(folder, "c", 21, 21.5)


def test_stills_as_close_as_the_frames_of_a_slow_proxy_check_a_span(folder):
    FolderSettings(checks=CheckSettings(gap=0.1)).save(folder.state / "folder.json")
    looked(folder, 1, 2, 1 / 3, frame_seconds=1 / 3)
    assert checked(folder, "a", 1.2, 1.9)
    assert checked(folder, "a", 0.85, 2.15)
    assert not checked(folder, "a", 0.5, 2)


def test_stills_a_gap_and_a_frame_apart_check_a_span_on_a_3_fps_proxy(folder):
    stills = _stills("c1", 3, 20, 4.62, 5.107, stills_needed(4.62, 5.107, 0.5))
    record_looks(folder, [look_at("a", stills.times, 1 / 3, stills.reaches_end)])
    assert checked(folder, "a", 4.62, 5.107)


def test_stills_ending_on_the_last_decoded_frame_check_a_span_past_it(folder):
    looked(folder, 8, 9.9, 0.5, reaches_end=True)
    assert checked(folder, "a", 9, 12)
    looked(folder, 20, 21, 0.5, file="b")
    assert not checked(folder, "b", 20.5, 25)


def test_stills_up_to_the_decoded_end_say_so():
    assert _stills("c1", 10, 10, 8, 12, 5).reaches_end
    assert not _stills("c1", 10, 10, 2, 5, 5).reaches_end


def test_two_touching_looks_check_their_union(folder):
    looked(folder, 10, 12, 0.5)
    looked(folder, 12.5, 14, 0.5)
    assert checked(folder, "a", 11, 13.5)
    assert not checked(folder, "a", 11, 15)


def test_the_check_command_never_prints_more_stills_than_fit_after_rounding():
    command = check_command("c015", 8.5465, 79.0465, 0.5)
    assert all(int(piece.split()[-1]) <= MAX_STILLS for piece in command.split(" and "))


def test_the_check_command_counts_the_stills_a_gap_apart():
    assert (
        check_command("c015", 7.5, 8.5, 0.5)
        == "pmag frames c015 --start 7.5 --end 8.5 --count 3"
    )


def test_a_span_that_needs_too_many_stills_is_split_into_equal_pieces():
    command = check_command("c015", 0, 60, 0.5)
    pieces = command.split(" and ")
    assert len(pieces) == 3
    assert pieces[0] == "pmag frames c015 --start 0 --end 20 --count 41"


def test_a_look_at_one_still_has_no_spacing_and_two_have_theirs():
    assert look_at("a", [2], 0.1, False).spacing == 0
    assert look_at("a", [2, 2.5], 0.1, False).spacing == 0.5


def test_a_check_command_prints_times_to_the_millisecond():
    command = check_command("c1", 0, 100.1, 1)
    assert "--start 33.367 --end 66.733" in command


def test_a_span_that_needs_exactly_the_most_stills_is_one_piece():
    assert check_command("c1", 0, 23.5, 0.5) == (
        f"pmag frames c1 --start 0 --end 23.5 --count {MAX_STILLS}"
    )


def test_stills_without_an_end_run_to_the_end_of_the_clip():
    assert _stills("c1", 10, 10, 8, None, 5).reaches_end


def test_stills_of_a_start_after_the_end_are_refused_with_the_length():
    with pytest.raises(UserError, match="no picture from 5 to 3 s. c1 is 10.00 s long"):
        _stills("c1", 10, 10, 5, 3, 5)


def test_one_still_is_made_when_the_start_is_the_end():
    assert _stills("c1", 10, 10, 2, 2, 5).frames == [20]


def test_stills_from_the_first_frame_past_the_clip_are_refused():
    with pytest.raises(UserError, match="is 10.00 s long"):
        _stills("c1", 10, 10, 10, 10, 5)


def test_fewer_frames_than_asked_are_made_when_the_span_has_fewer():
    assert _stills("c1", 10, 10, 2, 2.3, 5).frames == [20, 21, 22]


def test_a_span_of_the_most_stills_is_shown_and_not_split():
    shown, left, too_long = _fitting(
        [CheckSpan(id="m1", clip="c1", start=0, end=47)], 1
    )
    assert (len(shown), left, too_long) == (1, [], {})


def test_spans_that_exactly_fill_the_sheet_are_all_shown():
    spans = [CheckSpan(id=f"m{n}", clip="c1", start=0, end=23) for n in (1, 2)]
    shown, left, _ = _fitting(spans, 1)
    assert (len(shown), left) == (2, [])


def test_a_span_that_does_not_fit_after_others_is_left_for_the_next_call():
    spans = [CheckSpan(id=f"m{n}", clip="c1", start=0, end=20) for n in (1, 2, 3)]
    shown, left, _ = _fitting(spans, 1)
    assert ([span.id for span in shown], left) == (["m1", "m2"], ["m3"])
