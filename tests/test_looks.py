import pytest

from pocketmagpie.looks import Look, checked, look_at, record_looks
from pocketmagpie.sheets import MAX_STILLS, _stills, check_command, stills_needed
from pocketmagpie.state import CheckSettings, FolderSettings, open_folder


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
