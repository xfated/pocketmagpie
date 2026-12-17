import pytest

from pocketmagpie import timing
from pocketmagpie.keys import Key


def ramp(first, last, ease="linear", length=1):
    return [Key(at=0, value=first), Key(at=length, value=last, ease=ease)]


def test_a_plain_number_maps_time_as_it_always_did():
    assert timing.clip_time(2, 3) == 6
    assert timing.reel_time(2, 3) == 1.5
    assert timing.retime(2, 10, 30, 30) == "PTS/2"
    assert timing.spare_after(0.5, 99, 3, 30) == pytest.approx(0.05)


def test_clip_time_adds_up_the_speed_and_reel_time_undoes_it():
    assert timing.clip_time(ramp(1, 3), 1) == pytest.approx(2)
    assert timing.clip_time(ramp(1, 3, "cubic-in-out", 2), 2) == pytest.approx(4)
    assert timing.clip_time(ramp(1, 3, "hold"), 2) == pytest.approx(1 + 3)
    assert timing.clip_time(ramp(1, 3), 3) == pytest.approx(2 + 2 * 3)
    assert timing.reel_time(ramp(1, 3), 2) == pytest.approx(1)
    assert timing.reel_time(ramp(1, 3), 8) == pytest.approx(3)


def test_the_spare_footage_of_a_window_uses_the_speed_at_the_ends():
    speed = ramp(1, 3)
    assert timing.spare_after(speed, 1, 30, 30) == pytest.approx(3)
    assert timing.spare_before(speed, 30, 30) == pytest.approx(1)
    assert timing.slowest(speed) == 1


def test_the_expression_is_a_balanced_tree_of_straight_pieces():
    text = timing.retime(ramp(0.25, 1.75, length=4), 0, 120, 30)
    assert text.count("if(lt(T,") == 119
    open_now, deepest = 0, 0
    for letter in text:
        open_now += (letter == "(") - (letter == ")")
        deepest = max(deepest, open_now)
    assert deepest < 40
