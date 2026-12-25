import pytest

from pocketmagpie import timing
from pocketmagpie.keys import Key


def ramp(first, last, ease="linear", length=1):
    return [Key(at=0, value=first), Key(at=length, value=last, ease=ease)]


def test_a_plain_number_maps_time_as_it_always_did():
    assert timing.clip_time(2, 3) == 6
    assert timing.reel_time(2, 3) == 1.5
    assert timing.retime(2, 10, 30, 30) == "PTS/2"


def test_clip_time_adds_up_the_speed_and_reel_time_undoes_it():
    assert timing.clip_time(ramp(1, 3), 1) == pytest.approx(2)
    assert timing.clip_time(ramp(1, 3, "cubic-in-out", 2), 2) == pytest.approx(4)
    assert timing.clip_time(ramp(1, 3, "hold"), 2) == pytest.approx(1 + 3)
    assert timing.clip_time(ramp(1, 3), 3) == pytest.approx(2 + 2 * 3)
    assert timing.reel_time(ramp(1, 3), 2) == pytest.approx(1)
    assert timing.reel_time(ramp(1, 3), 8) == pytest.approx(3)


def test_the_slowest_speed_of_keys_is_the_lowest_key():
    assert timing.slowest(ramp(1, 3)) == 1


def test_the_expression_is_a_balanced_tree_of_straight_pieces():
    text = timing.retime(ramp(0.25, 1.75, length=4), 0, 120, 30)
    assert text.count("if(lt(T,") == 119
    open_now, deepest = 0, 0
    for letter in text:
        open_now += (letter == "(") - (letter == ")")
        deepest = max(deepest, open_now)
    assert deepest < 40


def test_reel_time_of_a_negative_footage_time_undoes_clip_time():
    speed = ramp(2, 4)
    assert timing.clip_time(speed, timing.reel_time(speed, -1)) == pytest.approx(-1)
    assert timing.reel_time(speed, -1) == pytest.approx(-0.5)


def test_only_pictures_too_large_for_minterpolate_are_made_smaller():
    def made(picture_size):
        return timing.on_reel_frames(
            "PTS/0.5", 30, making=True, picture_size=picture_size
        )

    assert "scale=" not in made((5312, 2988))
    assert "scale=3120:2080:flags=area,minterpolate" in made((6240, 4160))
    assert "scale=4096:2160:flags=area,minterpolate" in made((12288, 6480))
    assert ",scale=6240:4160:flags=lanczos," in made((6240, 4160))
