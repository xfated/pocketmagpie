import numpy as np
import pytest
from looks import look_frames
from pydantic import ValidationError

from pocketmagpie import effects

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


def test_the_same_seed_draws_the_same_wobble(drawn):
    wobbly = {"wobble": 0.05, "seed": 4}
    assert (drawn(**wobbly) == drawn(**wobbly)).all()
    assert (drawn(**wobbly) != drawn(**(wobbly | {"seed": 5}))).any()


def test_wobble_every_makes_a_new_wobble(drawn):
    still = drawn(count=20, wobble=0.05)
    assert (still == still[0]).all()
    boiling = drawn(count=20, wobble=0.05, wobble_every=0.5)
    assert (boiling[:15] == boiling[0]).all()
    assert (boiling[15] != boiling[0]).any()


@pytest.mark.parametrize("line", [0.004, 0.013])
def test_a_thin_line_keeps_its_ink_on_a_small_frame(drawn, line):
    slanted = [[0.1, 0.2], [0.9, 0.7]]
    small = drawn(slanted, edge=64, line=line)[0].sum() / 64**2
    large = drawn(slanted, edge=640, line=line)[0].sum() / 640**2
    assert small == pytest.approx(large, rel=0.1)


def test_rotation_turns_around_the_middle_of_the_points(drawn):
    points = [[0.1, 0.3], [0.5, 0.3]]
    frame = drawn(points, rotation=90)[0]
    assert lit(frame, 0.3, 0.15) and lit(frame, 0.3, 0.45)
    assert not lit(frame, 0.45, 0.3)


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
