import itertools
import re

import numpy as np
import pytest
from looks import layer_frames, look_frames

from pocketmagpie.effects import flicker
from pocketmagpie.layers import film

GREY = 128
FPS = 30
FRAMES = 24
EDGE = 128


@pytest.fixture
def flickered(tmp_path):
    def frames(**settings) -> np.ndarray:
        return look_frames("flicker", EDGE, frames=FRAMES, cache=tmp_path, **settings)

    return frames


def gains(strength: float, fps: int = FPS) -> np.ndarray:
    return np.array(
        [
            [
                flicker._gain(seed, frame / fps, strength) - 1
                for frame in range(10 * fps, 30 * fps)
            ]
            for seed in (0, 1, 2, 184)
        ]
    )


@pytest.mark.parametrize(
    ("strength", "usual", "most", "jump"),
    [(0.4, 0.03, 0.07, 0.04), (0.5, 0.03, 0.07, 0.045), (1, 0.06, 0.18, 0.09)],
)
def test_brightness_wobbles_within_limits_without_strobing(strength, usual, most, jump):
    swing = gains(strength)
    assert np.percentile(np.abs(swing), 90) < usual
    assert np.abs(swing).max() < most
    assert np.abs(np.diff(swing, axis=1)).max() < jump
    assert swing.min() < 0 < swing.max()


def test_the_wobble_turns_around_several_times_a_second():
    swing = gains(0.5, 60)
    turns = (np.diff(np.sign(np.diff(swing, axis=1)), axis=1) != 0).sum(axis=1)
    assert (turns / 20).min() > 5


def scripted_gains(fps: int, strength=0.5) -> list[float]:
    on = flicker.Canvas(EDGE, EDGE, fps, 0, 3, None, 0, fps, "flicker")
    made = flicker._gain_filter(on, strength, 1, range(fps, 2 * fps))
    return [float(value) for value in re.findall(r" rr ([\d.]+)", made)]


def test_the_brightness_follows_seconds_not_frames():
    assert scripted_gains(30) == scripted_gains(60)[::2]


def test_keys_count_in_reel_time_not_from_the_start_of_the_effect():
    keys = [flicker.Key(at=0, value=0), flicker.Key(at=1, value=1)]
    assert scripted_gains(30, keys) == scripted_gains(30, 1)


def test_a_keyed_strength_builds_up_the_flicker(flickered):
    keys = [{"at": 0, "value": 0}, {"at": 1, "value": 1}]
    means = flickered(strength=keys).mean(axis=(1, 2, 3))
    assert np.abs(means[:3] - GREY).max() < 1
    assert np.abs(means[10:] - GREY).max() > 3


@pytest.mark.parametrize("mark", ["dust", "scratches"])
def test_keyed_marks_start_clean_and_build_up(flickered, mark):
    keys = [{"at": 0, "value": 0}, {"at": 1, "value": 1}]
    frames = flickered(strength=0, **{mark: keys})
    assert (frames[0] == GREY).all()
    assert (frames[10:] != GREY).any()


@pytest.mark.parametrize("mark", ["dust", "scratches"])
def test_dust_and_scratches_keys_count_in_reel_time(mark, monkeypatch, tmp_path):
    made = []

    def layer(name, draw, seed, amounts, *rest):
        made.append(amounts)
        return tmp_path / "layer.mkv"

    monkeypatch.setattr(film, "layer", layer)
    on = flicker.Canvas(EDGE, EDGE, FPS, 1, 2, tmp_path, 0, 2 * FPS, "flicker")
    keys = [flicker.Key(at=1, value=0), flicker.Key(at=2, value=1)]
    flicker.flicker(on, strength=0, **{mark: keys})
    amounts = made[0]
    assert amounts[0] == 0
    assert amounts[15] == pytest.approx(0.5)


def test_strength_zero_leaves_the_picture_alone(flickered):
    assert (flickered(strength=0) == GREY).all()


def test_a_seed_gives_the_same_flicker_and_another_seed_another(flickered):
    first = flickered(strength=0.5, seed=1)
    assert (first == flickered(strength=0.5, seed=1)).all()
    assert (first != flickered(strength=0.5, seed=2)).any()


def test_dust_darkens_and_is_new_on_each_frame(flickered):
    frames = flickered(strength=0, dust=1)
    assert frames.min() < GREY - 30
    assert frames.max() == GREY
    assert (frames[0] != frames[1]).any()


def test_scratches_lighten(flickered):
    frames = flickered(strength=0, scratches=1)
    assert frames.max() > GREY + 8
    assert frames.min() == GREY


def lit_columns(alpha: np.ndarray) -> np.ndarray:
    return np.flatnonzero(alpha.max(axis=0))


def test_scratches_run_from_the_top_row_to_the_bottom_row_and_stand_upright():
    for frame in range(60):
        alpha = film.scratch_alpha(2, 1, frame, (640, 360), FPS)
        assert ((alpha[0] > 0) == (alpha[-1] > 0)).all()
        assert ((alpha > 0).any(axis=0) == (alpha[0] > 0)).all()
        assert (alpha[0] > 0).any()


def test_a_scratch_keeps_its_place_for_seconds():
    width = 640
    left = [
        lit_columns(film.scratch_alpha(1, 0.2, frame, (width, 360), FPS))
        for frame in range(150)
    ]
    steps = [
        abs(one[0] - two[0])
        for one, two in itertools.pairwise(left)
        if one.size and two.size
    ]
    assert len(steps) > 40
    assert np.mean(np.array(steps) <= 0.004 * width) > 0.9


def test_few_scratches_at_once_on_a_low_setting_and_a_worn_film_on_a_high_one():
    def at_once(amount: float, frame: int) -> int:
        slots = film.SCRATCH_SLOTS
        return sum(
            film.scratch_at(0, slot, frame / FPS, amount) is not None
            for slot in range(slots)
            if slot < slots * amount
        )

    few = [at_once(0.4, frame) for frame in range(0, 1200, 7)]
    assert max(few) <= 3
    assert np.mean(few) < 1.5
    assert np.mean([at_once(1, frame) for frame in range(0, 1200, 7)]) >= 4


def test_dust_comes_in_a_different_number_on_each_frame():
    marked = [
        (film.dust_alpha(0, 1, frame, (320, 180), FPS) > 0).sum() for frame in range(30)
    ]
    assert min(marked) < 0.2 * max(marked)


def test_a_little_dust_leaves_frames_clean():
    marked = [
        film.dust_alpha(0, 0.05, frame, (320, 180), FPS).any() for frame in range(60)
    ]
    assert not all(marked)
    assert any(marked)


def test_everything_on_flickers_the_same_in_two_stretches_of_a_shot(tmp_path):
    settings = {"strength": 0.5, "dust": 0.5, "scratches": 0.5, "seed": 3}
    whole = look_frames("flicker", EDGE, frames=8, cache=tmp_path / "a", **settings)
    later = look_frames(
        "flicker", EDGE, frames=3, first=5, cache=tmp_path / "b", **settings
    )
    assert (whole[5:] == later).all()


def test_brightness_still_moves_when_dust_and_scratches_are_on(flickered):
    means = flickered(strength=1, dust=0.5, scratches=0.5).mean(axis=(1, 2, 3))
    assert means.std() > 0.5


def test_dust_and_scratches_differ_with_their_seed_in_one_cache(flickered):
    for mark in ("dust", "scratches"):
        first = flickered(strength=0, seed=1, **{mark: 1})
        assert (first != flickered(strength=0, seed=2, **{mark: 1})).any()


def test_a_layer_is_drawn_for_the_reel_frames_it_is_made_for(tmp_path):
    size = (EDGE, EDGE)
    for name, draw in [("dust", film.dust_alpha), ("scratches", film.scratch_alpha)]:
        made = film.layer(name, draw, 4, [1.0] * 3, 7, size, FPS, tmp_path)
        for number, frame in enumerate(layer_frames(made, size)):
            assert (frame == draw(4, 1.0, 7 + number, size, FPS)).all()


@pytest.mark.parametrize("draw", [film.dust_alpha, film.scratch_alpha])
def test_the_same_ink_per_area_falls_on_a_draft_and_on_4k(draw):
    draft, big = (
        np.mean([draw(0, 1, frame, size, FPS).mean() for frame in range(8)])
        for size in [(540, 960), (2160, 3840)]
    )
    assert draft == pytest.approx(big, rel=0.15)


def test_scratches_are_in_the_same_place_at_the_same_second_at_any_frame_rate():
    size = (640, 360)
    for second in range(1, 6):
        fine, coarse = (
            lit_columns(film.scratch_alpha(0, 1, second * fps, size, fps))
            for fps in (60, 30)
        )
        near = 0.004 * size[0]
        assert all(np.abs(coarse - column).min() <= near for column in fine)
        assert all(np.abs(fine - column).min() <= near for column in coarse)


@pytest.mark.parametrize("draw", [film.dust_alpha, film.scratch_alpha])
def test_more_dust_or_scratches_only_adds_marks(draw):
    ink = np.zeros(2)
    for frame in range(0, 600, 20):
        few, many = (
            draw(0, amount, frame, (EDGE, EDGE), FPS) > 0 for amount in (0.3, 0.8)
        )
        assert (few <= many).all()
        ink += [few.sum(), many.sum()]
    assert ink[0] < ink[1]


def drawn_specks(count: int, size_share: float = 0.9) -> list[np.ndarray]:
    height = 1080
    specks = []
    for mark in film._marks(
        5, count, 3, film.SPECK_SALT, film.LUMP_PLACE_PARTS + film.LUMP_SHAPE_PARTS
    ):
        mark[:3] = [0.5, 0.5, size_share]
        canvas = np.zeros((height, height), np.uint8)
        film._draw_speck(canvas, mark)
        rows, columns = np.nonzero(canvas)
        specks.append(
            canvas[rows.min() : rows.max() + 1, columns.min() : columns.max() + 1]
        )
    return specks


def test_specks_are_soft_uneven_lumps_not_plain_ellipses():
    specks = drawn_specks(12)
    elongation, lopsided = [], []
    for speck in specks:
        rows, columns = np.nonzero(speck)
        spread = np.linalg.eigvalsh(
            np.cov(np.stack([rows, columns]), aweights=speck[rows, columns])
        )
        elongation.append(np.sqrt(spread[1] / spread[0]))
        lopsided.append(
            np.abs(speck.astype(float) - speck[::-1, ::-1]).sum() / speck.sum()
        )
        assert len(np.unique(speck)) > 8
        assert np.median(speck[speck > 0]) < 0.8 * speck.max()
    assert np.median(elongation) > 1.3
    assert np.median(lopsided) > 0.05


def test_a_tiny_speck_is_a_faint_soft_dot_not_a_plus_sign():
    (tiny,) = drawn_specks(1, size_share=0.0)
    assert tiny.max() < 0.8 * 255 and len(np.unique(tiny)) > 3


def test_a_hair_bends_smoothly_is_uneven_and_thin_at_the_ends():
    bends = []
    for mark in film._marks(5, 8, 3, film.HAIR_SALT, film.HAIR_PARTS):
        points, widths = film._hair_outline(mark, 1080)
        steps = np.diff(points, axis=0)
        heading = np.unwrap(np.arctan2(steps[:, 1], steps[:, 0]))
        assert np.abs(np.diff(heading)).max() < 0.5
        assert widths.std() > 0.15 * widths.mean()
        assert widths[[0, -1]].max() < 0.6 * widths.max()
        bends.append(np.ptp(heading))
    assert np.median(bends) > 0.4


def test_dust_draws_hairs(monkeypatch):
    def frames():
        return [film.dust_alpha(0, 1, number, (640, 360), FPS) for number in range(20)]

    with_hairs = frames()
    monkeypatch.setattr(film, "HAIRS_PER_SQUARE_HEIGHT", 0)
    without = frames()
    assert sum((a > b).any() for a, b in zip(with_hairs, without)) > 10
