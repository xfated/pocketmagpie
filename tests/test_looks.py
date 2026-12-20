import pytest

from pocketmagpie.looks import Look, checked, record_looks
from pocketmagpie.sheets import MAX_STILLS, check_command
from pocketmagpie.state import open_folder


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def looked(folder, first, last, spacing, file="a"):
    record_looks(folder, [Look(file=file, first=first, last=last, spacing=spacing)])


def test_a_span_is_checked_when_close_stills_cover_it(folder):
    looked(folder, 15, 18, 0.5)
    assert checked(folder, "a", 15.3, 18)
    assert not checked(folder, "a", 14, 18)
    assert not checked(folder, "b", 15.3, 18)


def test_stills_a_second_apart_check_nothing(folder):
    looked(folder, 15, 18, 1)
    assert not checked(folder, "a", 16, 16.5)


def test_two_touching_looks_check_their_union(folder):
    looked(folder, 10, 12, 0.5)
    looked(folder, 12.5, 14, 0.5)
    assert checked(folder, "a", 11, 13.5)
    assert not checked(folder, "a", 11, 15)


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
    assert all(int(piece.split()[-1]) <= MAX_STILLS for piece in pieces)
