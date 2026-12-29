import cv2
import numpy as np
import pytest
from contracts.checks import FPS, rgb_frames
from looks import flat, joined

from pocketmagpie.layers.warp import Look, Picture, warped
from pocketmagpie.transitions.base import Window

FRAME = (90, 160)
FRAMES = 24
MIDDLE = FRAMES // 2
RED, BLUE = flat("0xc02020"), flat("0x2030c0")
STRIPES = "nullsrc=d=9,format=gbrp,geq=r='200*lt(X,W/2)':g=40:b='200*gte(X,W/2)'"
SKY_OVER_LAND = "nullsrc=d=9,format=gbrp,geq=r=30:g='200*gte(Y,H/2)':b='200*lt(Y,H/2)'"
ROWS = "nullsrc=d=9,format=gbrp,geq=r='255*Y/H':g=60:b='255-255*Y/H'"


def grey(level):
    return f"nullsrc=d=9,format=gbrp,geq=r='{level}':g='{level}':b='{level}'"


def shown(tmp_path, name, before=RED, after=BLUE, frames=FRAMES, **settings):
    return joined(tmp_path, name, before, after, frame=FRAME, frames=frames, **settings)


def is_next(frame):
    return frame[..., 2] > frame[..., 0]


def puddles_seen(frame):
    return cv2.connectedComponents(is_next(frame).astype("u1"))[0] - 1


def test_the_first_puddle_spreads_round_from_the_point_where_it_lands(tmp_path):
    settings = {"x": 0.3, "y": 0.7, "count": 1, "size": 0.2, "drizzle": 0}
    frames = shown(tmp_path, "drops", frames=48, **settings)
    spreading = [is_next(frame) for frame in frames if is_next(frame).any()][:5]
    areas = [puddle.sum() for puddle in spreading]
    assert areas == sorted(set(areas))
    assert areas[0] < 0.25 * areas[-1]
    rows, columns = np.nonzero(spreading[-1])
    assert columns.mean() / FRAME[0] == pytest.approx(0.3, abs=0.04)
    assert rows.mean() / FRAME[1] == pytest.approx(0.7, abs=0.03)
    assert np.ptp(rows) == pytest.approx(np.ptp(columns), abs=3)


def test_later_drops_nudge_the_edge_of_the_first_puddle(tmp_path, monkeypatch):
    def opened(cache):
        frames = shown(cache, "drops", count=1, drizzle=0, frames=48)
        return [is_next(frame).mean() for frame in frames]

    fed = opened(tmp_path / "fed")
    monkeypatch.setattr("pocketmagpie.transitions.drops.FEEDS", 0)
    alone = opened(tmp_path / "alone")
    assert fed[6] == alone[6]
    assert np.subtract(fed, alone).max() > 0.004


@pytest.mark.parametrize("seed", range(4))
def test_drops_never_make_a_cluster_of_holes(tmp_path, seed):
    settings = {"count": 3, "drizzle": 100, "shine": 0, "seed": seed}
    frames = shown(tmp_path, "drops", frames=48, **settings)
    assert max(puddles_seen(frame) for frame in frames) in (2, 3)


@pytest.mark.parametrize("seed", range(4))
def test_a_single_puddle_stays_one_in_a_short_window(tmp_path, seed):
    settings = {"count": 1, "size": 0.3, "seed": seed}
    frames = shown(tmp_path, "drops", frames=9, **settings)
    assert max(puddles_seen(frame) for frame in frames) == 1


CORNER = {"count": 1, "x": 0, "y": 0, "size": 0.03}


@pytest.mark.parametrize("settings", [{}, {"count": 8, "size": 0.3}, CORNER])
def test_puddles_fill_the_frame_and_hardly_draw_back(tmp_path, settings):
    opened = [is_next(each).mean() for each in shown(tmp_path, "drops", **settings)]
    assert opened[0] == 0
    assert opened[-1] == 1
    assert np.diff(opened).min() > -0.01


def test_drizzle_ripples_without_opening_the_next_shot(tmp_path):
    calm, wet = (
        shown(tmp_path, "drops", STRIPES, STRIPES, drizzle=many, bend=1, shine=0)[4]
        for many in (0, 100)
    )
    assert np.abs(wet - calm).max() > 8
    alone = shown(tmp_path, "drops", count=1, drizzle=100, shine=0, frames=48)[12]
    assert puddles_seen(alone) <= 1


def test_light_shines_on_the_rims_of_the_puddles(tmp_path):
    dull, lit = (
        shown(tmp_path, "drops", drizzle=0, bend=0, shine=shine)[8] for shine in (0, 1)
    )
    assert (lit - dull)[..., 1].max() > 60


def test_the_puddles_settle_on_the_plain_next_shot(tmp_path):
    still = shown(tmp_path, "drops", RED, STRIPES, bend=1, shine=1)[-1]
    plain = shown(tmp_path, "mix", STRIPES, STRIPES)[-1]
    assert np.abs(still - plain).max() <= 4


@pytest.mark.parametrize("bent_shots", [("before", "next"), ("before",), ("next",)])
def test_a_half_faded_shot_is_even_where_only_part_of_it_is_bent(tmp_path, bent_shots):
    on = Window(*FRAME, FPS, 2, tmp_path)

    def draw(grid, frame):
        def look(shot):
            bend = 9 * (grid.y > FRAME[1] / 2) if shot in bent_shots else 0
            return Look(shot, grid.x + bend, grid.y)

        return Picture(look("before"), look("next"), np.full_like(grid.x, 0.5))

    graph = warped(on, "planet", [bent_shots], draw)
    shots = ["-f", "lavfi", "-i", f"{RED}:s=90x160:r={FPS}"]
    shots += ["-f", "lavfi", "-i", f"{BLUE}:s=90x160:r={FPS}"]
    first = "[0:v]format=gbrp,trim=end_frame=2[a];[1:v]format=gbrp,trim=end_frame=2[b]"
    frames = rgb_frames([*shots, "-filter_complex", f"{first};{graph}"], *FRAME)
    assert np.ptp(frames.astype(int), axis=(1, 2)).max() <= 3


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
        shots = joined(tmp_path, "planet", fine, fine, frame=(270, 480), frames=12)
        shot = shots[frame]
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


def test_the_light_of_the_next_shot_arrives_before_its_picture(tmp_path):
    grey_stripes = grey("80+80*mod(floor(X/9),2)")
    lit = shown(tmp_path, "pass_light", grey_stripes, flat("0xe09020"), amount=1)
    plain = shown(tmp_path, "pass_light", grey_stripes, flat("0xe09020"), amount=0)
    before_the_melt = MIDDLE - 1
    assert np.abs(plain[before_the_melt] - plain[0]).max() <= 3
    reds, blues = lit[before_the_melt][..., 0], lit[before_the_melt][..., 2]
    assert reds.mean() > plain[0][..., 0].mean() + 60
    assert blues.mean() < plain[0][..., 2].mean() - 40
    assert np.ptp(lit[before_the_melt][80, :, 1]) > 25


def test_a_bright_shot_goes_dark_before_a_dark_one(tmp_path):
    frame = shown(tmp_path, "pass_light", flat("0xf0f0f0"), flat("0x101010"), amount=1)
    assert frame[MIDDLE - 1].mean() < 100


def test_a_flat_shot_gains_the_contrast_of_the_next_one(tmp_path):
    soft, hard = grey("120+16*lt(X,W/2)"), grey("70+116*lt(X,W/2)")
    frames = shown(tmp_path, "pass_light", soft, hard, amount=1)
    assert np.ptp(frames[MIDDLE - 1]) > np.ptp(frames[0]) + 3


@pytest.mark.parametrize("frames", [2, 3])
def test_a_very_short_melt_still_starts_and_ends_on_the_plain_shots(tmp_path, frames):
    shots = shown(tmp_path, "pass_light", RED, BLUE, frames=frames)
    assert (shots[0][..., 0] > 150).all()
    assert (shots[-1][..., 2] > 150).all()


def test_each_height_takes_the_light_of_the_same_height(tmp_path):
    frame = shown(tmp_path, "pass_light", flat("0x808080"), SKY_OVER_LAND)[MIDDLE - 1]
    assert frame[10, 45, 2] > frame[10, 45, 1] + 40
    assert frame[150, 45, 1] > frame[150, 45, 2] + 40


def test_the_bright_parts_of_the_next_shot_melt_in_first(tmp_path):
    halves = grey("20+220*gte(X,W/2)")
    frame = shown(tmp_path, "pass_light", flat("0x808080"), halves, amount=0)[17]
    dark_side, bright_side = frame[80, 15, 0], frame[80, 75, 0]
    assert (128 - dark_side) / 108 < (bright_side - 128) / 112 - 0.2


def test_the_next_shot_hangs_upside_down_from_the_waterline_first(tmp_path):
    settings = {"waterline": 0.5, "ripples": 0}
    frame = shown(tmp_path, "dive", flat("0x808080"), SKY_OVER_LAND, **settings)[7]
    land, sky = (frame[..., at] > frame[..., 3 - at] + 60 for at in (1, 2))
    rows = np.arange(FRAME[1])[:, None]
    assert not (land | sky)[:60].any()
    assert 60 < (rows * land).sum() / land.sum() < (rows * sky).sum() / sky.sum()


def test_the_dive_lands_on_the_plain_next_shot(tmp_path):
    corners = "nullsrc=d=9,format=gbrp,geq=r='220*X/W':g='220*Y/H':b=60"
    landed = shown(tmp_path, "dive", RED, corners, ripples=1)[-1]
    plain = shown(tmp_path, "mix", corners, corners)[-1]
    assert np.abs(landed - plain).max() <= 4


def test_the_shore_in_front_shows_no_reflection_at_first(tmp_path):
    def next_shot_at_the_bottom(shore):
        frame = shown(tmp_path, "dive", RED, BLUE, shore=shore, ripples=0)[4]
        return frame[150:, :, 2].mean()

    assert next_shot_at_the_bottom(0.8) < next_shot_at_the_bottom(1) - 15


def test_ripples_move_the_reflection_and_not_the_land(tmp_path):
    def frame(ripples):
        return shown(tmp_path, "dive", RED, STRIPES, ripples=ripples)[7]

    moved = np.abs(frame(1) - frame(0)).max(axis=(1, 2))
    assert moved[:60].max() <= 3
    assert moved[90:].max() > 60


@pytest.mark.parametrize(
    ("name", "settings"),
    [
        ("drops", {}),
        ("planet", {"spin": 1}),
        ("silk", {}),
        ("tide", {"waves": 1}),
        ("outlines", {}),
        ("pass_light", {}),
        ("dive", {}),
        ("turn_over", {}),
        ("turn_over", {"form": "cube"}),
        ("turn_over", {"form": "doors"}),
    ],
)
def test_the_next_shot_settles_without_a_jump(tmp_path, name, settings):
    frames = shown(tmp_path, name, ROWS, STRIPES, frames=48, **settings)
    steps = np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2, 3))
    assert steps[-1] < 1.2
    assert steps[-12:].max() < 25


@pytest.mark.parametrize(
    "name",
    ["drops", "planet", "silk", "tide", "outlines", "pass_light", "dive", "turn_over"],
)
def test_a_draft_and_a_final_look_alike(tmp_path, name):
    small = shown(tmp_path, name, STRIPES, ROWS)[8]
    large = joined(tmp_path, name, STRIPES, ROWS, frame=(270, 480), frames=FRAMES)[8]
    shrunk = large.reshape(160, 3, 90, 3, 3).mean(axis=(1, 3))
    assert np.abs(shrunk - small).mean() < 8


FORMS = ["card", "cube", "doors"]
GREEN = flat("0x20c020")


def turned(tmp_path, before=RED, after=BLUE, **settings):
    return shown(tmp_path, "turn_over", before, after, frames=13, **settings)


@pytest.mark.parametrize("way", ["left", "right", "up", "down"])
@pytest.mark.parametrize("form", FORMS)
def test_a_turn_starts_and_ends_on_the_plain_shots(tmp_path, form, way):
    settings = {"form": form, "way": way, "perspective": 0.3, "background": "#20c020"}
    frames = turned(tmp_path, STRIPES, ROWS, **settings)
    before = shown(tmp_path, "cut", STRIPES, STRIPES, frames=13)
    after = shown(tmp_path, "cut", ROWS, ROWS, frames=13)
    assert np.abs(frames[0] - before[0]).max() == 0
    assert np.abs(frames[-1] - after[-1]).max() == 0


def red_is_left_of_blue(frame):
    red = (frame[..., 0] > 80) & (frame[..., 2] < 60)
    blue = (frame[..., 2] > 80) & (frame[..., 0] < 60)
    return np.nonzero(red)[1].mean() < np.nonzero(blue)[1].mean()


@pytest.mark.parametrize("way", ["left", "up"])
@pytest.mark.parametrize("form", FORMS)
def test_the_next_shot_is_never_seen_in_mirrored_writing(tmp_path, form, way):
    frames = turned(tmp_path, GREEN, STRIPES, form=form, way=way)
    for frame in (frames[8], frames[10]):
        assert red_is_left_of_blue(frame)


@pytest.mark.parametrize(
    ("way", "edge"), [("left", "right"), ("right", "left"), ("up", "low")]
)
def test_the_next_face_of_the_cube_comes_round_from_the_far_side(tmp_path, way, edge):
    frame = turned(tmp_path, form="cube", way=way)[5]
    height, width = frame.shape[:2]
    sides = {
        "left": frame[height // 2, 3],
        "right": frame[height // 2, width - 4],
        "low": frame[height * 4 // 5, width // 2],
    }
    assert [name for name, pixel in sides.items() if pixel[2] > pixel[0]] == [edge]


def test_a_card_edge_on_shows_only_the_background(tmp_path):
    frame = turned(tmp_path, background="#20c020")[6]
    assert np.abs(frame - frame[0, 0]).max() == 0
    assert frame[0, 0][1] > 150


def test_a_face_darkens_as_it_turns_away_by_the_shade(tmp_path):
    def middle(shade):
        return turned(tmp_path, shade=shade)[5][80, 45, 0]

    assert middle(1) < 0.4 * middle(0)


def test_the_doors_open_from_the_middle_onto_the_next_shot(tmp_path):
    frame = turned(tmp_path, form="doors")[5]
    assert frame[80, 45][2] > 150
    assert frame[80, 2][0] > 100
    assert frame[80, -3][0] > 100
