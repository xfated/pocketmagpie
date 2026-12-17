import numpy as np
from contracts.checks import CLIP_FRAMES, EDGE, FPS, decode

from pocketmagpie import moves

FRAMES = 240
SAME_WITHIN = 1e-6
SHAKE = {"amount": 0.05, "speed": 8, "turn": 4, "seed": 3}


def use(**settings) -> moves.Use:
    return moves.Use(move="shake", settings=moves.check("shake", settings))


def path(settings: dict, *, size: tuple[int, int], fps: float = FPS) -> np.ndarray:
    on = moves.Canvas(size[0], size[1], fps, 0, FRAMES)
    view = moves.find("shake").make(
        on, **dict(moves.find("shake").settings.model_validate(settings))
    )
    return np.array([view.pose_on_frame(n) for n in range(FRAMES)])


def test_the_path_stays_within_the_amount_of_the_frames_height():
    poses = path(SHAKE, size=(EDGE * 2, EDGE))
    assert abs(poses[:, 2] - 0.5).max() <= SHAKE["amount"]
    assert abs(poses[:, 1] - 0.5).max() <= SHAKE["amount"] * 0.5
    assert abs(poses[:, 3]).max() <= SHAKE["turn"]
    assert abs(poses[:, 2] - 0.5).max() > SHAKE["amount"] / 4


def test_a_draft_and_a_final_give_the_same_path_as_parts_of_the_frame():
    draft = path(SHAKE, size=(160, 90))
    final = path(SHAKE, size=(1920, 1080))
    assert abs(draft[:, 2] - final[:, 2]).max() < SAME_WITHIN
    assert abs(draft[:, 1] - final[:, 1]).max() < SAME_WITHIN


def test_the_same_seed_gives_the_same_path_and_another_seed_another():
    same = path(SHAKE, size=(EDGE, EDGE))
    assert (same == path(SHAKE, size=(EDGE, EDGE))).all()
    assert (same != path(SHAKE | {"seed": 4}, size=(EDGE, EDGE))).any()


def test_the_picture_moves_when_drawn():
    source = ["-f", "lavfi", "-i", f"testsrc2=s={EDGE}x{EDGE}:r={FPS}:d=1"]

    _, stage = moves.stage(
        [use(**SHAKE | {"amount": 0.1})], (EDGE, EDGE), [EDGE, EDGE], FPS, 0
    )
    shaken = decode([*source, "-vf", f"format=gbrp,{stage}"])
    plain = decode([*source, "-vf", "format=gbrp"])
    assert shaken.shape[0] == CLIP_FRAMES
    assert abs(shaken - plain).mean() > 1
