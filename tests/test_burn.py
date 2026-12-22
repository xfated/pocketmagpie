import numpy as np
from graphs import flat, joined

from pocketmagpie import transitions

BEFORE, AFTER = flat("0x203040"), flat("0x104020")
SHOT_BEFORE, SHOT_AFTER = (32, 48, 64), (16, 64, 32)
FRAMES, CUT = 12, 6


def burnt(tmp_path, **settings):
    return joined(tmp_path, "burn", BEFORE, AFTER, **settings)


def lit(frame, shot):
    return np.abs(frame - shot).max(axis=2) > 12


def test_it_starts_on_the_shot_before_and_ends_on_the_next_exactly(tmp_path):
    frames = burnt(tmp_path)
    plain = joined(tmp_path, "cut", BEFORE, AFTER)
    assert len(frames) == FRAMES
    assert (frames[0] == plain[0]).all()
    assert (frames[-1] == plain[-1]).all()


def test_the_cut_is_hidden_in_white_when_cover_is_full(tmp_path):
    frames = burnt(tmp_path)
    assert frames[CUT - 1].min() == 255
    assert frames[CUT].min() == 255


def test_heat_comes_in_from_the_edges(tmp_path):
    part = lit(burnt(tmp_path)[2], SHOT_BEFORE)
    rim = np.concatenate([part[0], part[-1], part[:, 0], part[:, -1]])
    assert rim.mean() > part[50:110, 25:65].mean() + 0.3


def test_with_an_angle_it_comes_from_that_side(tmp_path):
    part = lit(burnt(tmp_path, angle=0)[2], SHOT_BEFORE)
    assert part[:, -20:].mean() > part[:, :20].mean() + 0.3


def test_the_outer_heat_has_the_colour_and_the_core_is_whiter(tmp_path):
    frame = burnt(tmp_path)[3]
    added = (frame - SHOT_BEFORE)[lit(frame, SHOT_BEFORE)]
    part_way = added[added[:, 0] < 180]
    assert (part_way[:, 0] > part_way[:, 2]).mean() > 0.95
    assert added[:, 2].max() > 150 > added[:, 2].min()
    blue = burnt(tmp_path, colour="#1030ff")[3]
    assert (blue[..., 2] > blue[..., 0]).mean() > 0.3


def test_less_cover_lets_the_shot_show_at_the_cut(tmp_path):
    white = [
        (burnt(tmp_path, cover=cover)[CUT].min(axis=2) > 250).mean()
        for cover in (0, 0.5, 1)
    ]
    assert white[0] < 0.1
    assert 0.35 < white[1] < 0.65
    assert white[2] == 1


def test_a_hold_keeps_it_white(tmp_path):
    frames = burnt(tmp_path, hold=4 / 30)
    assert all(frames[number].min() == 255 for number in range(CUT - 3, CUT + 3))
    assert burnt(tmp_path)[CUT - 3].min() < 255


def test_the_blobs_move_between_frames_of_the_same_heat(tmp_path):
    frames = joined(tmp_path, "burn", BEFORE, BEFORE, cover=0.4, hold=0.2, frames=24)
    assert np.abs(frames[10] - frames[13]).mean() > 1


def test_another_seed_burns_elsewhere(tmp_path):
    first, second = (burnt(tmp_path, seed=seed)[3] for seed in (1, 2))
    assert np.abs(first - second).mean() > 25


def test_a_draft_and_a_final_burn_alike(tmp_path):
    small = burnt(tmp_path)[3]
    large = burnt(tmp_path, frame=(270, 480))[3]
    shrunk = large.reshape(160, 3, 90, 3, 3).mean(axis=(1, 3))
    assert np.abs(shrunk - small).mean() < 6


def test_burn_needs_no_spare_footage():
    assert not transitions.needs_overlap("burn")
