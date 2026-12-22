import cv2
import numpy as np
import pytest
from looks import flat, joined

FRAME = (90, 160)
FRAMES = 24
MIDDLE = FRAMES // 2
RED, BLUE = flat("0xc02020"), flat("0x2030c0")
STRIPES = "nullsrc=d=9,format=gbrp,geq=r='200*lt(X,W/2)':g=40:b='200*gte(X,W/2)'"
SKY_OVER_LAND = "nullsrc=d=9,format=gbrp,geq=r=30:g='200*gte(Y,H/2)':b='200*lt(Y,H/2)'"
ROWS = "nullsrc=d=9,format=gbrp,geq=r='255*Y/H':g=60:b='255-255*Y/H'"


def shown(tmp_path, name, before=RED, after=BLUE, frames=FRAMES, **settings):
    return joined(tmp_path, name, before, after, frame=FRAME, frames=frames, **settings)


def is_next(frame):
    return frame[..., 2] > frame[..., 0]


def test_a_half_open_puddle_is_even_where_the_water_bends_it(tmp_path):
    settings = {"x": 0.5, "y": 0.5, "count": 1, "size": 0.3, "bend": 1, "shine": 0}
    frames = shown(tmp_path, "drops", frames=48, **settings)
    middle = frames[:, 70:90, 35:55, 2]
    assert np.ptp(middle, axis=(1, 2)).max() < 6


def holes(frame):
    return cv2.connectedComponents((frame[..., 2] > 150).astype("u1"))[0] - 1


def test_the_first_puddle_opens_at_its_place(tmp_path):
    frames = shown(tmp_path, "drops", x=0.3, y=0.7, count=1, drizzle=0, frames=48)
    first = next(frame for frame in frames if is_next(frame).sum() > 60)
    rows, columns = np.nonzero(is_next(first))
    assert columns.mean() / FRAME[0] == pytest.approx(0.3, abs=0.08)
    assert rows.mean() / FRAME[1] == pytest.approx(0.7, abs=0.05)


@pytest.mark.parametrize("settings", [{}, {"count": 8, "size": 0.3}])
def test_what_a_puddle_has_opened_stays_open(tmp_path, settings):
    frames = shown(tmp_path, "drops", drizzle=0, bend=0, shine=0, **settings)
    fallen = np.maximum.accumulate(frames[..., 2], axis=0) - frames[..., 2]
    assert fallen.max() < 0.15 * 160


@pytest.mark.parametrize("seed", range(4))
def test_drops_never_make_a_cluster_of_holes(tmp_path, seed):
    settings = {"count": 3, "drizzle": 100, "shine": 0, "seed": seed}
    frames = shown(tmp_path, "drops", frames=48, **settings)
    assert max(holes(frame) for frame in frames) in (2, 3)


def test_puddles_only_grow(tmp_path):
    opened = [is_next(frame).mean() for frame in shown(tmp_path, "drops")]
    assert opened == sorted(opened)
    assert opened[0] == 0
    assert opened[-1] == 1


def test_the_next_shot_fades_in_inside_a_puddle(tmp_path):
    frames = shown(tmp_path, "drops", x=0.5, y=0.5, count=1, frames=48)
    blue = frames[:, 78:82, 43:47, 2].mean(axis=(1, 2))
    assert np.diff(blue).max() < 0.4 * (blue[-1] - blue[0])


def test_drizzle_ripples_without_opening_the_next_shot(tmp_path):
    calm, wet = (
        shown(tmp_path, "drops", STRIPES, STRIPES, drizzle=many, bend=1)[4]
        for many in (0, 100)
    )
    assert np.abs(wet - calm).max() > 8
    alone = shown(tmp_path, "drops", count=1, drizzle=100, shine=0, frames=48)[12]
    assert holes(alone) <= 1


def test_a_planet_has_the_land_inside_and_the_sky_around_it(tmp_path):
    frame = shown(tmp_path, "planet", SKY_OVER_LAND, SKY_OVER_LAND, spin=0)[MIDDLE]
    land = frame[..., 1] > frame[..., 2]
    down, across = np.mgrid[: FRAME[1], : FRAME[0]]
    away = np.hypot(across + 0.5 - FRAME[0] / 2, down + 0.5 - FRAME[1] / 2)
    radius = 0.32 * FRAME[0]
    assert land[away < radius - 3].all()
    assert not land[away > radius + 3].any()


@pytest.mark.parametrize(("spin", "side"), [(1, 1), (-1, -1)])
def test_a_planet_spins_clockwise_unless_told_otherwise(tmp_path, spin, side):
    def top(turns):
        frame = shown(tmp_path, "planet", STRIPES, STRIPES, spin=turns, frames=48)[19]
        beside = FRAME[0] // 2 + side * 15
        return is_next(frame[45:55, beside - 3 : beside + 3]).mean()

    assert top(0) == (side > 0)
    assert top(spin) == (side < 0)


def test_a_planet_begins_and_ends_on_the_plain_shots(tmp_path):
    fine = "nullsrc=d=9,format=gbrp,geq=r='255*mod(X+Y,2)':g=60:b='255*mod(Y,2)'"
    for name, frame in (("first", 0), ("last", -1)):
        both = {"before": fine, "after": fine, "frame": (270, 480), "frames": 12}
        shot = joined(tmp_path, "planet", **both)[frame]
        rows, columns = np.mgrid[:480, :270]
        assert np.abs(shot[..., 0] - 255 * ((rows + columns) % 2)).max() < 6, name


def test_silk_draws_one_line_out_over_the_frame(tmp_path):
    still = {"sway": 0, "folds": 0}
    threads = shown(tmp_path, "silk", ROWS, ROWS, row=0.25, next_row=0.25, **still)
    assert np.ptp(threads[MIDDLE][..., 0]) < 5
    assert threads[MIDDLE][..., 0].mean() == pytest.approx(0.25 * 255, abs=3)


def test_silk_shrinks_back_from_the_line_of_the_next_shot(tmp_path):
    high, low = (
        shown(tmp_path, "silk", ROWS, ROWS, row=0.25, next_row=row)[-8][..., 0].mean()
        for row in (0.25, 0.75)
    )
    assert low - high > 80


def test_folds_light_and_shade_the_silk(tmp_path):
    flat_cloth, folded = (
        shown(tmp_path, "silk", RED, RED, folds=folds)[MIDDLE] for folds in (0, 1)
    )
    assert np.ptp(flat_cloth[..., 0]) < 4
    assert folded[..., 0].min() < 192 - 40
    assert folded[..., 0].max() > 192 + 5


def test_silk_sways_sideways(tmp_path):
    straight, swaying = (
        shown(tmp_path, "silk", STRIPES, STRIPES, folds=0, sway=sway)[MIDDLE]
        for sway in (0, 1)
    )
    edges = [np.ptp((each[..., 0] > 100).sum(axis=1)) for each in (straight, swaying)]
    assert edges[0] <= 1
    assert edges[1] >= 4


def test_the_tide_rises_with_the_next_shot_under_it(tmp_path):
    frames = shown(tmp_path, "tide", waves=0, murk=0)
    levels = [is_next(frame).mean() for frame in frames]
    assert levels == sorted(levels)
    half = is_next(next(frame for frame in frames if is_next(frame).mean() > 0.4))
    assert half[-10:].all()
    assert not half[:10].any()


def test_the_water_colours_the_shot_under_it_and_clears(tmp_path):
    white = flat("0xf0f0f0")
    frames = shown(tmp_path, "tide", RED, white, water="#0000ff", murk=0.5)
    under = frames[MIDDLE][-20:].mean(axis=(0, 1))
    assert under[0] < 150
    assert under[2] > 200
    assert np.ptp(frames[-1][-20:].mean(axis=(0, 1))) < 3


def test_waves_bend_the_surface(tmp_path):
    def surface(waves):
        frame = shown(tmp_path, "tide", waves=waves, murk=0)[8]
        return np.ptp(is_next(frame).sum(axis=0))

    assert surface(0) <= 1
    assert surface(1) >= 5


def test_outlines_leave_only_the_edges_in_the_dark(tmp_path):
    frame = shown(tmp_path, "outlines", STRIPES, STRIPES, colour="#00ff00")[7]
    middle = FRAME[0] // 2
    assert frame[:, middle - 2 : middle + 2, 1].max() > 200
    assert frame[70:90, 25:35].max() < 40
    assert frame[70:90, middle - 2 : middle + 2, 0].max() < 60


def test_outlines_start_at_the_point(tmp_path):
    frame = shown(tmp_path, "outlines", x=0, y=1)[4]
    bright = frame.max(axis=2)
    assert bright[-20:, :20].mean() < 0.6 * bright[:20, -20:].mean()


def test_more_detail_lights_fainter_edges(tmp_path):
    faint = "nullsrc=d=9,format=gbrp,geq=r=90:g='90+14*lt(mod(X,16),8)':b=90"
    few, many = (
        shown(tmp_path, "outlines", faint, faint, detail=detail)[MIDDLE].mean()
        for detail in (0, 1)
    )
    assert many > 1.5 * few


def test_no_glow_leaves_the_middle_dark(tmp_path):
    frame = shown(tmp_path, "outlines", STRIPES, STRIPES, glow=0)[7]
    assert frame[60:100, 30:60].max() < 25


@pytest.mark.parametrize("name", ["drops", "planet", "silk", "tide", "outlines"])
def test_a_draft_and_a_final_look_alike(tmp_path, name):
    small = shown(tmp_path, name, STRIPES, ROWS)[8]
    large = joined(tmp_path, name, STRIPES, ROWS, frame=(270, 480), frames=FRAMES)[8]
    shrunk = large.reshape(160, 3, 90, 3, 3).mean(axis=(1, 3))
    assert np.abs(shrunk - small).mean() < 8
