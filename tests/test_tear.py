import numpy as np
import pytest
from looks import joined, layer_frames

from pocketmagpie import transitions
from pocketmagpie.layers import paper as drawing
from pocketmagpie.layers import tear as torn

SIZE = (90, 160)
FRAMES = 12
BEFORE, NEXT = "testsrc2=rate=30", "color=c=#204080"


def torn_frames(cache, before=BEFORE, frame=SIZE, **settings) -> np.ndarray:
    return joined(cache, "tear", before, NEXT, frame=frame, frames=FRAMES, **settings)


def shot(cache, source, frame=SIZE) -> np.ndarray:
    return joined(cache, "cut", source, source, frame=frame, frames=FRAMES)


def is_next(cache, frame: np.ndarray) -> np.ndarray:
    return (frame == shot(cache, NEXT)[0]).all(axis=-1)


def reddish(frame: np.ndarray) -> np.ndarray:
    red, green, blue = (frame[..., channel] for channel in range(3))
    return (red > 180) & (green < 90) & (blue < 90)


@pytest.mark.parametrize(
    "settings",
    [
        {},
        {"angle": 0, "y": 0.3, "rim": 0.05, "rough": 1, "seed": 2},
        {"angle": 45, "x": 0.2, "turn": 20},
        {"rim": 0, "shadow": 1},
        {"pieces": 1},
        {"pieces": 1, "angle": 315, "turn": 20, "rim": 0.05, "rough": 1},
        {"pieces": 1, "angle": 180, "turn": 0, "shadow": 0},
    ],
)
def test_the_first_and_last_frames_are_the_two_shots(tmp_path, settings):
    made = torn_frames(tmp_path, **settings)
    assert (made[0] == shot(tmp_path, BEFORE)[0]).all()
    assert is_next(tmp_path, made[-1]).all()


@pytest.mark.parametrize("frame", [(160, 90), (108, 136)])
@pytest.mark.parametrize("pieces", [1, 2])
def test_every_shape_of_frame_starts_and_ends_on_its_shots(tmp_path, pieces, frame):
    made = torn_frames(tmp_path, "color=c=gray", frame=frame, pieces=pieces)
    assert (made[0] == shot(tmp_path, "color=c=gray", frame)[0]).all()
    assert (made[-1] == shot(tmp_path, NEXT, frame)[0]).all()


@pytest.mark.parametrize("pieces", [1, 2])
def test_no_rim_shows_before_the_sheet_opens(tmp_path, pieces):
    made = torn_frames(
        tmp_path,
        "color=c=gray",
        pieces=pieces,
        rim=0.05,
        rim_colour="#ff0000",
    )
    assert not reddish(made[0]).any()
    assert max(reddish(frame).sum() for frame in made) > 20


def test_the_halves_cover_the_shot_between_them(tmp_path):
    rip = drawing.Rip(SIZE[1], 1, 1, 0.01, 0)
    screen = torn.Screen(*SIZE, 30, tmp_path)
    look = torn.Look((255, 255, 255), 0)
    under, over = (
        layer_frames(piece.alpha, SIZE)[0]
        for piece in torn.pieces_lowest_first(rip, look, screen, 2, (0.5, 0.5), 70, 0)
    )
    assert (under[over < 255] == 255).all()
    assert (over == 0).any() and (under == 0).any()


def test_two_pieces_part_at_right_angles_to_the_tear(tmp_path):
    made = torn_frames(tmp_path, "color=c=white", angle=90, turn=0, ease="linear")
    part_way = made[FRAMES // 3]
    uncovered = is_next(tmp_path, part_way)
    assert uncovered[:, SIZE[0] // 2].all()
    assert not uncovered[:, 0].any() and not uncovered[:, -1].any()


def test_one_piece_leaves_the_way_the_angle_points(tmp_path):
    made = torn_frames(
        tmp_path, "color=c=white", pieces=1, angle=90, turn=0, ease="linear"
    )
    uncovered = is_next(tmp_path, made[FRAMES // 2])
    assert uncovered[: SIZE[1] // 4].all()
    assert not uncovered[-SIZE[1] // 4 :].any()


def test_one_piece_leaving_diagonally_is_torn_along_both_trailing_sides(tmp_path):
    made = torn_frames(
        tmp_path,
        "color=c=white",
        pieces=1,
        angle=45,
        turn=0,
        shadow=0,
        ease="linear",
        rim=0.05,
        rim_colour="#ff0000",
    )
    part_way = reddish(made[FRAMES // 3])
    along_the_left_side = part_way[SIZE[1] * 3 // 4 :, : SIZE[0] * 3 // 4]
    along_the_top = part_way[: SIZE[1] * 3 // 4, SIZE[0] * 3 // 4 :]
    assert along_the_left_side.sum() > 20
    assert along_the_top.sum() > 20


def test_a_draft_tears_like_the_final(tmp_path):
    final_size = (360, 640)
    draft = torn_frames(tmp_path, "color=c=gray", turn=0, shadow=0)
    final = torn_frames(tmp_path, "color=c=gray", frame=final_size, turn=0, shadow=0)
    shrunk = final.reshape(FRAMES, SIZE[1], 4, SIZE[0], 4, 3).mean(axis=(2, 4))
    assert np.abs(shrunk - draft).mean() < 3


def test_the_two_shots_overlap():
    assert transitions.needs_overlap("tear")
