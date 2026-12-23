import math

import cv2
import numpy as np
import pytest
from looks import look_frames
from pydantic import ValidationError

from pocketmagpie import effects
from pocketmagpie.layers import path as drawing

EDGE = 100
LINE = 0.04
ACROSS = [[0.1, 0.5], [0.9, 0.5]]
CORNER = [[0.1, 0.2], [0.8, 0.2], [0.8, 0.9]]
TRIANGLE = [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8]]
DRAWN_OVER_A_SECOND = [{"at": 0, "value": 0}, {"at": 29 / 30, "value": 1}]


@pytest.fixture
def drawn(tmp_path):
    def frames(
        points=ACROSS, count: int = 1, edge: int = EDGE, **settings
    ) -> np.ndarray:
        given = {"points": points, "line": LINE} | settings
        return (
            look_frames(
                "path", edge, "black", frames=count, cache=tmp_path, **given
            ).mean(axis=3)
            / 255
        )

    return frames


def lit(frame: np.ndarray, x: float, y: float) -> bool:
    return bool(frame[round(y * frame.shape[0]), round(x * frame.shape[1])] > 0.6)


def columns_lit(frame: np.ndarray) -> np.ndarray:
    return np.flatnonzero((frame > 0.5).any(axis=0))


def test_a_line_passes_through_its_points_and_not_elsewhere(drawn):
    frame = drawn(CORNER)[0]
    assert all(lit(frame, *point) for point in [*CORNER, (0.5, 0.2), (0.8, 0.5)])
    assert not lit(frame, 0.45, 0.55)
    assert not lit(frame, 0.5, 0.3)


def test_a_smooth_line_passes_through_every_point_and_bends_between_them(drawn):
    points = [[0.1, 0.7], [0.35, 0.3], [0.65, 0.3], [0.9, 0.7]]
    straight, smooth = drawn(points)[0], drawn(points, smooth=True)[0]
    assert all(lit(smooth, *point) for point in points)
    assert lit(straight, 0.5, 0.3) and not lit(smooth, 0.5, 0.3)


def test_draw_to_shows_the_first_part_by_length(drawn):
    frame = drawn(CORNER, draw_to=0.5)[0]
    assert lit(frame, 0.75, 0.2)
    assert not lit(frame, 0.8, 0.4)


def test_draw_from_hides_the_beginning(drawn):
    frame = drawn(draw_from=0.5)[0]
    assert not lit(frame, 0.3, 0.5)
    assert lit(frame, 0.7, 0.5)


def test_nothing_is_drawn_when_from_reaches_to(drawn):
    assert drawn(draw_from=0.5, draw_to=0.5, start="dot", end="arrow").max() == 0


def test_an_arrow_points_outwards_at_the_drawn_end_and_moves_with_it(drawn):
    def heights(frame: np.ndarray) -> np.ndarray:
        return (frame > 0.5).sum(axis=0)

    for draw_to in (0.5, 1):
        frame = drawn(end="arrow", head=6, draw_to=draw_to)[0]
        tip = round((0.1 + 0.8 * draw_to) * EDGE)
        assert columns_lit(frame).max() == pytest.approx(tip - 1, abs=1)
        assert heights(frame)[tip - 30] == 4
        assert heights(frame)[tip - 22] > 18
        assert heights(frame)[tip - 2] <= 2


def test_an_arrow_at_the_start_points_backwards(drawn):
    frame = drawn(start="arrow", head=6)[0]
    assert columns_lit(frame).min() == pytest.approx(10, abs=1)
    assert (frame > 0.5).sum(axis=0)[32] > 18


@pytest.mark.parametrize("end", ["dot", "bar"])
def test_a_dot_and_a_bar_sit_on_the_end(drawn, end):
    frame = drawn(end=end, head=6)[0]
    assert lit(frame, 0.9, 0.59)
    assert not lit(frame, 0.1, 0.59)
    assert lit(frame, 0.98, 0.5) is (end == "dot")


def test_a_closed_path_joins_its_last_point_to_its_first(drawn):
    assert not lit(drawn(TRIANGLE)[0], 0.5, 0.5)
    closed = drawn(TRIANGLE, form="closed")[0]
    assert lit(closed, 0.5, 0.5)
    assert not lit(closed, 0.65, 0.35)


def test_a_filled_path_fills_the_inside_and_draws_no_line(drawn):
    frame = drawn(TRIANGLE, form="filled", line=0.3)[0]
    assert lit(frame, 0.65, 0.35)
    assert not lit(frame, 0.3, 0.7)
    assert not lit(frame, 0.85, 0.5)


@pytest.mark.parametrize(
    ("settings", "said"),
    [
        ({"points": ACROSS, "form": "closed"}, "3 points"),
        ({"points": ACROSS, "form": "filled"}, "3 points"),
        ({"points": TRIANGLE, "form": "filled", "draw_to": 0.5}, "filled"),
        ({"points": TRIANGLE, "form": "filled", "draw_from": 0.5}, "filled"),
        ({"points": TRIANGLE, "form": "closed", "end": "arrow"}, "no ends"),
        ({"points": TRIANGLE, "form": "filled", "start": "dot"}, "no ends"),
        ({"points": [[0.5, 0.5], [0.5, 0.5]]}, "same"),
        ({"points": [*ACROSS, ACROSS[0]], "form": "filled"}, "3 different"),
        (
            {"points": [[0.1, 0.1], [0.5, 0.5], [0.9, 0.9]], "form": "filled"},
            "one line",
        ),
        ({"points": ACROSS, "dash": 0.0005, "gap": 0.1}, "0.001"),
        ({"points": ACROSS, "dash": 0.1, "gap": 0.0005}, "0.001"),
        ({"points": ACROSS, "dash": 0.1}, "together"),
        ({"points": ACROSS, "gap": 0.1}, "together"),
    ],
)
def test_a_path_that_cannot_be_drawn_is_refused_with_a_fix(settings, said):
    with pytest.raises(ValidationError, match=rf"{said}.*Fix:"):
        effects.check("path", settings)


def test_two_equal_neighbouring_points_do_no_harm(drawn):
    doubled = [ACROSS[0], ACROSS[0], ACROSS[1], ACROSS[1]]
    for smooth in (False, True):
        assert (drawn(doubled, smooth=smooth) == drawn(smooth=smooth)).all()


def test_points_off_the_frame_work(drawn):
    frame = drawn([[-0.5, 0.5], [1.5, 0.5]], end="arrow")[0]
    assert lit(frame, 0.0, 0.5) and lit(frame, 0.99, 0.5)


def test_dashes_leave_gaps(drawn):
    frame = drawn(dash=0.1, gap=0.1)[0]
    assert lit(frame, 0.15, 0.5) and lit(frame, 0.35, 0.5)
    assert not lit(frame, 0.25, 0.5)


def test_dashes_stay_put_while_the_line_draws_on(drawn):
    frames = drawn(count=30, dash=0.07, gap=0.05, draw_to=DRAWN_OVER_A_SECOND)
    finished = frames[-1]
    for number in (10, 20):
        shown = columns_lit(frames[number]).max() - 1
        assert shown > 20
        assert np.abs(frames[number][:, :shown] - finished[:, :shown]).max() < 0.05


def rows_of_the_middle(frame: np.ndarray) -> np.ndarray:
    weights = frame[:, 30:-30]
    return (weights.T @ np.arange(frame.shape[0])) / weights.sum(axis=0)


def test_wobble_strays_no_further_than_its_size(drawn):
    frame = drawn(edge=200, wobble=0.05, wobble_length=0.1, line=0.02)[0]
    strays = np.abs(rows_of_the_middle(frame) + 0.5 - 100)
    assert 3 < strays.max() <= 0.05 * 200 + 1


def test_the_same_seed_draws_the_same_wobble(tmp_path):
    def wobbly(cache: str, seed: int = 4) -> np.ndarray:
        settings = {"points": ACROSS, "line": LINE, "wobble": 0.05, "seed": seed}
        return look_frames("path", EDGE, frames=1, cache=tmp_path / cache, **settings)

    assert (wobbly("one") == wobbly("two")).all()
    assert (wobbly("one") != wobbly("one", seed=5)).any()


def test_wobble_every_makes_a_new_wobble(drawn):
    still = drawn(count=20, wobble=0.05)
    assert (still == still[0]).all()
    boiling = drawn(count=20, wobble=0.05, wobble_every=0.5)
    assert (boiling[:15] == boiling[0]).all()
    assert (boiling[15] != boiling[0]).any()


def drawn_alpha(
    points,
    size: tuple[int, int],
    line: float,
    closing: drawing.Closing = "open",
    smooth: bool = False,
    end: drawing.End = "none",
    head: float = 4,
    dash: float = 0,
    scale: float = 1,
    wobble: float = 0,
) -> np.ndarray:
    width, height = size
    form = drawing.Form(
        points=tuple((x * width, y * height) for x, y in points),
        closing=closing,
        smooth=smooth,
        start="none",
        end=end,
        head_in_lines=head,
        dash=dash * height,
        gap=dash * height,
        wobble=wobble * height,
        wobble_length=0.05 * height,
        seed=3,
    )
    pose = drawing.Pose(0, 0, scale, 0, line * height, 0, 1, 1, 0)
    return drawing.alpha(form, pose, size) / 255


@pytest.mark.parametrize("height", [480, 1920])
@pytest.mark.parametrize("width", [0.0005, 0.001, 0.0015, 0.003, 0.006])
@pytest.mark.parametrize(
    "points", [ACROSS, [[0.1, 0.2], [0.9, 0.7]], [[0.1, 0.1], [0.9, 0.55]]]
)
def test_a_thin_line_has_the_ink_of_its_width(points, width, height):
    size = (height * 9 // 16, height)
    length = math.dist(*[(x * size[0], y * size[1]) for x, y in points])
    pixels = width * height
    asked = length * pixels + math.pi * pixels**2 / 4
    assert drawn_alpha(points, size, width).sum() == pytest.approx(asked, rel=0.1)


def test_a_dash_is_as_long_as_asked():
    frame = drawn_alpha(ACROSS, (1000, 1000), 0.02, dash=0.002)
    assert frame.sum() == pytest.approx(800 / 2 * 20, rel=0.05)


def test_the_parts_of_a_long_line_that_miss_the_frame_change_nothing():
    zigzag = [[(n % 5) / 4, (n % 7) / 6] for n in range(30)]
    size, far = (90, 160), 6
    for dash in (0, 0.03):
        near = drawn_alpha(zigzag, size, 0.01, scale=far, dash=dash, smooth=True)
        whole = drawn_alpha(
            [[(x * far - 0.5) / 5, (y * far - 0.5) / 5] for x, y in zigzag],
            (size[0] * 5, size[1] * 5),
            0.002,
            dash=dash / 5,
            smooth=True,
        )
        cut = whole[320:480, 180:270]
        assert near.sum() > 0
        assert np.abs(near - cut).mean() < 0.01


@pytest.mark.parametrize("scale", [0.02, 0.2])
def test_a_small_path_wobbles_as_little_as_it_is_small(scale):
    size = (400, 400)
    frame = drawn_alpha(ACROSS, size, 0.005, scale=scale, wobble=0.1)
    rows = np.flatnonzero((frame > 0.5).any(axis=1))
    assert rows.max() - rows.min() <= 2 * 40 * scale + 3


@pytest.mark.parametrize("length", [0.3, 0.7, 1.1])
def test_a_closed_wobble_has_the_same_bends_at_every_size(length):
    def bends(height: int) -> int:
        form = drawing.Form(
            points=tuple((x * height, y * height) for x, y in TRIANGLE),
            closing="closed",
            smooth=True,
            start="none",
            end="none",
            head_in_lines=4,
            dash=0,
            gap=0,
            wobble=0.02 * height,
            wobble_length=length / 7 * height,
            seed=0,
        )
        return drawing.bends_round(form, height)

    assert len({bends(height) for height in (160, 480, 854, 1920, 4320)}) == 1


def test_a_closed_wobble_has_no_jump_at_the_seam():
    ring = [
        [0.5 + 0.3 * math.cos(n * math.pi / 4), 0.5 + 0.3 * math.sin(n * math.pi / 4)]
        for n in range(8)
    ]
    frame = drawn_alpha(
        ring, (400, 400), 0.01, closing="closed", smooth=True, wobble=0.04
    )
    pieces, _ = cv2.connectedComponents((frame > 0.5).astype(np.uint8))
    outlines, _ = cv2.findContours(
        (frame > 0.5).astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE
    )
    assert (pieces, len(outlines)) == (2, 2)


@pytest.mark.parametrize(
    "points",
    [
        [[0.2, 0.5], [0.8, 0.5], [0.8, 0.52], [0.75, 0.52]],
        [[0.2, 0.5], [0.8, 0.5], [0.7, 0.51]],
        [[0.2, 0.8], [0.3, 0.3], [0.7, 0.3], [0.75, 0.6]],
    ],
)
def test_the_line_enters_the_base_of_its_arrow(points):
    size, head = (400, 400), 40
    bare = drawn_alpha(points, size, 0.01, smooth=True)
    with_head = drawn_alpha(points, size, 0.01, smooth=True, end="arrow", head=10)
    tip = np.array(points[-1]) * size
    ys, xs = np.mgrid[0:400, 0:400] + 0.5
    from_tip = np.hypot(xs - tip[0], ys - tip[1])
    crossing = (np.abs(from_tip - head) < 2) & (bare > 0.9)
    entered = [
        (x, y)
        for x, y in zip(xs[crossing], ys[crossing], strict=True)
        if _inside_a_head_aimed_from((x, y), tip, with_head, head)
    ]
    assert entered


def _inside_a_head_aimed_from(point, tip, frame, head) -> bool:
    towards = (tip - point) / np.hypot(*(tip - point))
    across = np.array([-towards[1], towards[0]])
    base = tip - towards * head
    return all(
        frame[int(y), int(x)] > 0.9
        for x, y in (base + towards * 3 + across * side for side in (-14, 0, 14))
    )


def test_a_sharp_corner_has_a_round_joint():
    corner = [[0.2, 0.8], [0.5, 0.2], [0.8, 0.8]]
    frame = drawn_alpha(corner, (400, 400), 0.1)
    assert frame[80 - 16, 200] > 0.9
    assert frame[80 - 24, 200] == 0


def test_a_smooth_line_through_uneven_points_makes_no_loop():
    uneven = [[0.1, 0.5], [0.45, 0.5], [0.5, 0.45], [0.52, 0.9]]
    frame = drawn_alpha(uneven, (400, 400), 0.005, smooth=True)
    holes, _ = cv2.findContours(
        (frame > 0.3).astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE
    )
    assert len(holes) == 1


def test_points_shift_and_wobble_are_parts_of_a_tall_frame(tmp_path):
    def tall(**settings) -> np.ndarray:
        given = {"points": [[0.2, 0.25], [0.7, 0.25]], "line": 0.01} | settings
        frame = look_frames(
            "path", 180, "black", 1, frame_height=320, cache=tmp_path, **given
        )[0]
        return frame.mean(axis=2) / 255

    def middle_rows(frame: np.ndarray) -> np.ndarray:
        columns = frame[:, frame.sum(axis=0) > 1]
        return (columns.T @ np.arange(320)) / columns.sum(axis=0) + 0.5

    plain, shifted = tall(), tall(x=0.1, y=0.5)
    assert columns_lit(plain)[[0, -1]] == pytest.approx([36, 125], abs=2)
    assert middle_rows(plain) == pytest.approx(80, abs=1)
    assert columns_lit(shifted)[[0, -1]] == pytest.approx([54, 143], abs=2)
    assert middle_rows(shifted) == pytest.approx(240, abs=1)
    strays = np.abs(middle_rows(tall(wobble=0.05, wobble_length=0.1)) - 80)
    assert 5 < strays.max() <= 0.05 * 320 + 1


def test_rotation_turns_clockwise_around_the_middle_of_the_points(drawn):
    points = [[0.1, 0.3], [0.5, 0.3]]
    frame = drawn(points, rotation=90, end="dot", head=6)[0]
    assert lit(frame, 0.3, 0.15) and lit(frame, 0.3, 0.45)
    assert not lit(frame, 0.45, 0.3)
    assert lit(frame, 0.39, 0.5) and not lit(frame, 0.39, 0.1)


def test_scale_grows_around_the_middle_and_keeps_the_line_width(drawn):
    points = [[0.4, 0.5], [0.6, 0.5]]
    plain, grown = drawn(points)[0], drawn(points, scale=3)[0]
    assert columns_lit(grown).min() == pytest.approx(18, abs=1)
    assert columns_lit(grown).max() == pytest.approx(81, abs=1)
    assert grown[:, 50].sum() == pytest.approx(plain[:, 50].sum(), abs=0.1)
    assert drawn(points, scale=0).max() == 0


def test_x_and_y_shift_the_whole_line(drawn):
    frame = drawn(x=0.05, y=0.25)[0]
    assert lit(frame, 0.94, 0.75)
    assert not lit(frame, 0.5, 0.5)


def test_motion_fps_holds_each_picture_and_ends_on_the_last(drawn):
    moving = {"draw_to": DRAWN_OVER_A_SECOND}
    every = drawn(count=30, **moving)
    held = drawn(count=30, motion_fps=10, **moving)
    assert (held[:3] == every[0]).all()
    assert (held[3:6] == every[3]).all()
    assert (held[27:29] == every[27]).all()
    assert (held[29] == every[29]).all()


def test_motion_fps_holds_the_wobble(drawn):
    boiling = {"wobble": 0.05, "wobble_every": 1 / 30}
    every = drawn(count=30, **boiling)
    held = drawn(count=30, motion_fps=10, **boiling)
    assert (every[1] != every[0]).any()
    assert (held[:3] == every[0]).all()
    assert (held[3:6] == every[3]).all()


def widths(frame: np.ndarray, *at: float) -> list[int]:
    return [int((frame[:, round(x * frame.shape[1])] > 0.5).sum()) for x in at]


def test_taper_thins_the_line_towards_the_start_of_the_drawn_part(drawn):
    whole = drawn(line=0.1, taper=0.8, edge=200)[0]
    tail, front = widths(whole, 0.15, 0.85)
    assert tail < front / 2
    assert front == pytest.approx(19, abs=2)
    streak = drawn(line=0.1, taper=0.8, edge=200, draw_from=0.5)[0]
    assert widths(streak, 0.55)[0] < widths(whole, 0.55)[0] / 2


def test_a_taper_of_1_comes_to_a_point(drawn):
    frame = drawn(line=0.1, taper=1, edge=200)[0]
    assert widths(frame, 0.11) == [0]


def test_no_taper_and_no_glow_draw_and_save_as_before(drawn):
    assert (drawn(count=1, taper=0, glow=0) == drawn(count=1)).all()
    saved = effects.check("path", {"points": ACROSS, "taper": 0, "glow": 0})
    assert not {"taper", "glow"} & saved.keys()


def test_glow_is_light_round_the_line_that_fades_out_within_its_reach(drawn):
    frame = drawn(line=0.03, glow=0.1, edge=200)[0]
    middle = frame[:, 100]
    core_edge, reach = 103, 20
    beside = middle[[core_edge + 2, core_edge + 8, core_edge + 14]]
    assert beside[0] > beside[1] > beside[2] > 0
    assert 0.3 < beside[0] < 0.7
    assert middle[core_edge + reach + 6 :].max() == 0
    assert drawn(line=0.03, edge=200)[0][:, 100][core_edge + 2] == 0


def test_glow_reaches_into_the_frame_from_a_line_just_outside_it(drawn):
    frame = drawn([[0.1, -0.03], [0.9, -0.03]], line=0.02, glow=0.1, edge=200)[0]
    assert 0 < frame[0, 100] < 0.7


@pytest.mark.parametrize(
    ("settings", "said"),
    [
        ({"points": ACROSS, "taper": 0.5, "dash": 0.1, "gap": 0.1}, "solid"),
        ({"points": TRIANGLE, "taper": 0.5, "form": "closed"}, "open"),
        ({"points": TRIANGLE, "taper": 0.5, "form": "filled"}, "open"),
    ],
)
def test_a_taper_with_no_tail_to_thin_is_refused_with_a_fix(settings, said):
    with pytest.raises(ValidationError, match=rf"{said}.*Fix:"):
        effects.check("path", settings)
