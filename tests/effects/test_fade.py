import pytest
from looks import look_frames, made_filter

LAST = 29


def faded(**settings):
    return look_frames("fade", 16, backdrop="white", frames=30, **settings)[:, :, :, 0]


def test_a_fade_left_as_it_was_is_the_plain_fade_filter():
    made = made_filter("fade", 16, 16, way="out", ease="linear", amount=1)
    assert made.startswith("fade=t=out:st=0.000000:d=0.966667:color=black:")


def test_an_amount_fades_only_part_of_the_way():
    whole = faded(way="out")
    half = faded(way="out", amount=0.5)
    assert whole[LAST].max() == 0
    assert half[LAST].mean() == pytest.approx(255 / 2, abs=1)
    assert half[0].mean() == 255


def test_an_eased_fade_follows_its_ease():
    plain = faded(way="out")[15].mean()
    slow_start = faded(way="out", ease="cubic-in")
    assert plain == pytest.approx(255 * (1 - 15 / 29), abs=2)
    assert slow_start[15].mean() == pytest.approx(255 * (1 - (15 / 29) ** 3), abs=2)
    assert slow_start[LAST].max() == 0
    rising = faded(way="in", ease="cubic-out", colour="black")
    assert rising[0].max() == 0
    assert rising[15].mean() == pytest.approx(255 * (1 - (1 - 15 / 30) ** 3), abs=2)
