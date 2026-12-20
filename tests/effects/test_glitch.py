import re

import numpy as np
import pytest
from looks import look_frames, made_filter

EDGE = 64
FRAMES = 30
SEEDS = range(10)
ABOUT = 0.35


def frames_of(first: int = 0, frames: int = FRAMES, **settings) -> np.ndarray:
    return look_frames(
        "glitch", EDGE, source="testsrc2", frames=frames, first=first, **settings
    )


def glitched(first: int = 0, frames: int = FRAMES, **settings) -> list[bool]:
    plain = frames_of(first, frames, rate=0.1, amount=0)
    changed = frames_of(first, frames, **settings) != plain
    return list(changed.any(axis=(1, 2, 3)))


@pytest.mark.parametrize("rate", [5, 15])
def test_about_rate_frames_in_a_second_are_glitched(rate):
    counts = [sum(glitched(rate=rate, seed=seed)) for seed in SEEDS]
    assert np.mean(counts) == pytest.approx(rate, rel=ABOUT)


def test_the_same_settings_give_the_same_frames_and_another_seed_others():
    first = frames_of(rate=15, seed=3)
    assert (first == frames_of(rate=15, seed=3)).all()
    assert glitched(rate=15, seed=3) != glitched(rate=15, seed=4)


def test_shots_at_other_reel_frames_glitch_on_other_frames():
    early = glitched(0, 15, rate=15, seed=3)
    late = glitched(15, 15, rate=15, seed=3)
    assert early != late
    assert late == glitched(15, 15, rate=15, seed=3)


def test_a_shot_starting_later_glitches_as_the_whole_effect_does_there():
    whole = glitched(rate=15, seed=3)
    assert glitched(10, 20, rate=15, seed=3) == whole[10:]


def test_a_glitch_swaps_two_strips_of_amount_and_splits_red_and_blue():
    plain = frames_of(rate=0.1, amount=0)[5]
    out = frames_of(rate=30, strips=1, amount=0.25, seed=1)[5]
    green_rows = np.where((out[..., 1] != plain[..., 1]).any(axis=1))[0]
    strip = EDGE // 4
    assert 0 < len(set(green_rows // strip)) <= 2
    outside = np.ones(EDGE, bool)
    outside[np.isin(np.arange(EDGE) // strip, green_rows // strip)] = False
    for channel in (0, 2):
        assert (out[outside][..., channel] != plain[outside][..., channel]).any()


@pytest.mark.parametrize("amount", [0.3, 0.5])
def test_the_split_stays_in_the_range_of_rgbashift_and_is_the_same_part_at_two_sizes(
    amount,
):
    def split_of(width: int) -> list[int]:
        text = made_filter(
            "glitch", width, width * 9 // 16, rate=30, amount=amount, seed=2
        )
        return [int(number) for number in re.findall(r" [rb]h (-?\d+)", text)]

    draft, final = split_of(640), split_of(3840)
    assert max(abs(pixels) for pixels in final) <= 255
    assert final[0] / 3840 == pytest.approx(draft[0] / 640, abs=1 / 640)


def test_draft_and_final_swap_the_same_strips_as_parts_of_the_frame():
    def rows_of(height: int) -> list[float]:
        text = made_filter(
            "glitch", height * 16 // 9, height, rate=30, strips=5, amount=0.37, seed=2
        )
        return [int(row) / height for row in re.findall(r" y[12] (\d+)", text)]

    draft, final = rows_of(360), rows_of(1080)
    assert draft == pytest.approx(final, abs=1 / 360)


def test_no_two_strips_share_a_slot():
    text = made_filter("glitch", 640, 360, rate=30, strips=8, amount=0.5, seed=2)
    for line in text.split(";"):
        rows = re.findall(r" y[12] (\d+)", line)
        assert len(rows) == len(set(rows))


def test_columns_swap_strips_across_the_frame_and_rows_down_it():
    plain = frames_of(rate=0.1, amount=0)[5]
    out = frames_of(rate=30, strips=1, amount=0.25, seed=1, way="columns")[5]
    green_columns = np.where((out[..., 1] != plain[..., 1]).any(axis=0))[0]
    assert 0 < len(set(green_columns // (EDGE // 4))) <= 2


def test_a_rate_keyed_from_none_to_every_frame_glitches_only_late():
    keys = [{"at": 0.4, "value": 0.1}, {"at": 0.5, "value": 30}]
    early, late = glitched(rate=keys, seed=2)[:10], glitched(rate=keys, seed=2)[20:]
    assert not any(early)
    assert sum(late) > len(late) / 2


def test_an_amount_keyed_from_none_swaps_nothing_until_it_grows():
    keys = [{"at": 0.4, "value": 0}, {"at": 0.5, "value": 0.4}]
    frames = glitched(rate=30, amount=keys, seed=2)
    assert not any(frames[:10]) and any(frames[20:])
