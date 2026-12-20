import numpy as np
import pytest
from contracts.checks import CLIP_FRAMES, EDGE, FPS, decode, drawn, source
from pydantic import ValidationError

from pocketmagpie import moves

FRAMES = 240
SAME_WITHIN = 1e-6
WIDE = (EDGE * 2, EDGE)
SHAKE = {"amount": 0.05, "speed": 8, "turn": 4, "seed": 3}


def use(**settings) -> moves.Use:
    return moves.Use(move="shake", settings=moves.check("shake", settings))


def view_of(settings: dict, *, size: tuple[int, int], first_frame: int = 0):
    on = moves.Canvas(size[0], size[1], FPS, first_frame, FRAMES)
    tool = moves.find("shake")
    return tool.make(on, **dict(tool.settings.model_validate(settings)))


def path(settings: dict, *, size: tuple[int, int]) -> np.ndarray:
    view = view_of(settings, size=size)
    return np.array([view.pose_on_frame(n) for n in range(FRAMES)])


def test_the_path_stays_within_the_amount_of_the_frames_height():
    poses = path(SHAKE, size=WIDE)
    assert abs(poses[:, 2] - 0.5).max() <= SHAKE["amount"]
    assert abs(poses[:, 1] - 0.5).max() <= SHAKE["amount"] * 0.5
    assert abs(poses[:, 3]).max() <= SHAKE["turn"]


def test_the_path_moves_by_a_good_part_of_the_amount():
    assert abs(path(SHAKE, size=WIDE)[:, 2] - 0.5).max() > SHAKE["amount"] / 4


def test_a_draft_and_a_final_give_the_same_path_as_parts_of_the_frame():
    draft = path(SHAKE, size=(160, 90))
    final = path(SHAKE, size=(1920, 1080))
    assert np.allclose(draft[:, 1:3], final[:, 1:3], atol=SAME_WITHIN)


def test_the_same_seed_gives_the_same_path_and_another_seed_another():
    same = path(SHAKE, size=(EDGE, EDGE))
    assert np.array_equal(same, path(SHAKE, size=(EDGE, EDGE)))
    assert not np.array_equal(same, path(SHAKE | {"seed": 4}, size=(EDGE, EDGE)))


def test_a_negative_seed_is_refused():
    with pytest.raises(ValidationError):
        moves.check("shake", {"seed": -3})


def test_a_keyed_amount_follows_the_clips_own_time_after_the_first_frame():
    keys = [{"at": 0, "value": 0}, {"at": 20 / FPS, "value": 0.1}]
    later = view_of({"amount": keys, "seed": 3}, size=WIDE, first_frame=7)
    whole = view_of({"amount": keys, "seed": 3}, size=WIDE)
    assert later.pose_on_frame(5) == pytest.approx(whole.pose_on_frame(12))


def test_the_picture_moves_when_drawn():
    source_args = source("a")
    shaken, _ = drawn([use(**SHAKE | {"amount": 0.1})], source_args)
    plain = decode([*source_args, "-vf", "format=gbrp"])
    assert shaken.shape[0] == CLIP_FRAMES
    assert abs(shaken - plain).mean() > 1


def test_a_keyed_turn_is_none_at_first_and_follows_its_keys_in_pose_and_in_the_picture():
    keys = [{"at": 0, "value": 0}, {"at": 20 / FPS, "value": 10}]
    settings = {"turn": keys, "seed": 3, "speed": 8}
    angles = path(settings, size=WIDE)[:, 3]
    assert angles[0] == 0
    assert abs(angles[:20]).max() > 1
    assert all(abs(angles[n]) <= 10 * n / 20 + 1e-9 for n in range(20))
    keyed, _ = drawn([use(**settings)])
    plain, _ = drawn([use(**settings | {"turn": 10})])
    assert abs(keyed[0] - plain[0]).max() > 5
    assert abs(keyed[20] - plain[20]).max() < 3
