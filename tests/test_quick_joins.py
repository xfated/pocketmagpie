from pathlib import Path

import numpy as np
import pytest
from contracts.checks import rgb_frames

from pocketmagpie.state import UserError
from pocketmagpie.transitions import Then, Window, graph

FPS = 30
EDGE = 64
FRAMES = 18
CUT_AT = FRAMES // 2


def joined(name, before="red", after="blue", frames=FRAMES, **settings):
    then = Then(transition=name, length=frames / FPS, settings=settings)
    drawn = graph(then, Window(EDGE, EDGE, FPS, frames, Path(".")))
    shots = [
        f"color=c=black:s={EDGE}x{EDGE}:r={FPS},format=gbrp,{paint(picture)},"
        f"trim=end_frame={frames}[{label}]"
        for label, picture in (("a", before), ("b", after))
    ]
    script = f"{';'.join(shots)};{drawn}"
    return rgb_frames(["-filter_complex", script], EDGE, EDGE).astype(int)


def paint(picture):
    if picture.startswith("line"):
        row = int(picture.removeprefix("line"))
        lit = f"'255*between(Y,{row},{row + 3})'"
        return f"geq=r={lit}:g={lit}:b={lit}"
    if picture == "bright":
        return "geq=r='200+X/2':g='200+Y/2':b='220'"
    if picture.startswith("grey"):
        level = picture.removeprefix("grey")
        return f"geq=r={level}:g={level}:b={level}"
    red, green, blue = {"red": (255, 0, 0), "blue": (0, 0, 255)}.get(picture, (0,) * 3)
    return f"geq=r={red}:g={green}:b={blue}"


def middle_of_line(frame):
    levels = frame[:, EDGE // 2, 0].astype(float)
    return (levels * (np.arange(EDGE) + 0.5)).sum() / levels.sum()


@pytest.mark.parametrize("way", ["up", "down"])
def test_over_shows_no_black_edge_and_cuts_without_mixing(way):
    bright = joined("over", "bright", "bright", way=way, height=1)
    assert len(bright) == FRAMES
    assert bright.min() >= 198
    shots = joined("over", way=way)
    assert (shots[:CUT_AT, ..., 2] < 5).all()
    assert (shots[CUT_AT:, ..., 0] < 5).all()


@pytest.mark.parametrize(("way", "row", "held_at"), [("up", 14, 24), ("down", 46, 40)])
def test_over_climbs_about_one_edge_hangs_round_the_cut_and_lands(way, row, held_at):
    line = f"line{row}"
    shown = joined("over", line, line, way=way, height=0.5, hang=0.3)
    places = [middle_of_line(frame) for frame in shown]
    plain = row + 2
    assert places[0] == pytest.approx(plain, abs=0.1)
    assert places[-1] == pytest.approx(plain, abs=0.1)
    assert places[CUT_AT - 3 : CUT_AT + 3] == pytest.approx([held_at] * 6, abs=0.3)
    assert abs(places[1] - places[0]) < abs(places[3] - places[2])


def levels(shown):
    return shown[:, EDGE // 2, EDGE // 2]


@pytest.mark.parametrize("level", [60, 240])
def test_lights_darkens_by_exposure_and_is_darkest_on_both_sides_of_the_cut(level):
    grey = f"grey{level}"
    shown = levels(joined("lights", grey, grey, dark=2.2))[:, 0]
    assert shown[0] == shown[-1] == level
    assert shown[CUT_AT - 1 : CUT_AT + 1] == pytest.approx([level / 2] * 2, abs=1)
    assert (np.diff(shown[:CUT_AT]) < 0).all()
    assert (np.diff(shown[CUT_AT:]) >= 0).all()


def test_the_darkness_of_lights_can_be_tinted():
    shown = levels(joined("lights", "grey200", "grey200", colour="#0000ff"))
    red, _, blue = shown[CUT_AT]
    assert blue > red + 100
    assert list(shown[0]) == list(shown[-1]) == [200] * 3


def test_each_blink_of_lights_drops_back_to_the_dark():
    shown = levels(joined("lights", "grey200", "grey200", flicker=2))[CUT_AT:, 0]
    dark = shown[0]
    lit = shown > dark + 5
    assert np.count_nonzero(lit[1:] & ~lit[:-1]) == 3
    assert shown[-1] == 200


def test_lights_refuses_more_than_three_flashes_in_a_second():
    with pytest.raises(UserError, match="Fix:"):
        joined("lights", flicker=3)
    assert len(joined("lights", frames=90, flicker=3)) == 90


@pytest.mark.parametrize("soft", [0, 0.2, 1])
@pytest.mark.parametrize("drift", [0, 0.12, 0.5])
def test_lift_brings_the_next_shot_from_the_top_with_no_bar_or_strip(drift, soft):
    bright = joined("lift", "bright", "bright", drift=drift, soft=soft)
    assert bright.min() >= 198
    shown = joined("lift", drift=drift, soft=soft)
    red, blue = shown[..., 0], shown[..., 2]
    assert (np.abs(red + blue - 255) <= 3).all()
    assert (np.diff(blue.astype(int), axis=1) <= 2).all()
    mixed = ((red > 5) & (blue > 5)).sum(axis=1)
    assert mixed.max() <= soft * EDGE + 1
    assert (red[0] > 250).all() and (blue[-1] > 250).all()
    assert blue[CUT_AT, 0].mean() > 200 or soft == 1
    assert red[CUT_AT, -1].mean() > 250 or soft == 1


def test_lift_drifts_both_pictures_down():
    old = joined("lift", "line40", "black", drift=0.25, soft=0)
    assert middle_of_line(old[5]) > 42.5
    new = joined("lift", "black", "line20", drift=0.25, soft=0)
    assert middle_of_line(new[12]) < 21.5
    assert middle_of_line(new[-1]) == pytest.approx(22, abs=0.1)
