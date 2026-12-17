import numpy as np
from contracts.checks import CLIP_FRAMES, EDGE, FPS, decode

from pocketmagpie import moves

GRADIENT = (
    f"color=s={EDGE}x{EDGE}:r={FPS}:d={CLIP_FRAMES / FPS},format=gbrp,"
    "geq=r='X*3':g='Y*3':b='128'"
)
SAME_WITHIN = 2.5


def use(**settings) -> moves.Use:
    return moves.Use(move="frame", settings=moves.check("frame", settings))


def drawn(*uses: moves.Use, source: str = GRADIENT) -> np.ndarray:
    _, stage = moves.stage(
        list(uses), (EDGE, EDGE), [EDGE, EDGE], FPS, (0, CLIP_FRAMES)
    )
    return decode(["-f", "lavfi", "-i", source, "-vf", f"{stage}"])


def scaled_crop(size: int, left: int, top: int) -> np.ndarray:
    chain = f"crop={size}:{size}:{left}:{top},scale={EDGE}:{EDGE}:flags=bicubic"
    return decode(["-f", "lavfi", "-i", GRADIENT, "-vf", chain])


def test_a_zoom_shows_the_middle_enlarged():
    shown = drawn(use(zoom=2))
    assert (
        abs(shown - scaled_crop(EDGE // 2, EDGE // 4, EDGE // 4)).mean() < SAME_WITHIN
    )


def test_x_and_y_move_the_centre_of_the_view():
    shown = drawn(use(zoom=2, x=0.75, y=0.25))
    wanted = scaled_crop(EDGE // 2, EDGE // 2, 0)
    assert abs(shown - wanted).mean() < SAME_WITHIN


def test_two_moves_are_joined_into_one_view():
    twice = drawn(use(zoom=2), use(zoom=2))
    once = drawn(use(zoom=4))
    assert abs(twice - once).mean() < SAME_WITHIN


def test_a_rotation_turns_the_picture_clockwise():
    corner = f"color=black:s={EDGE}x{EDGE}:r={FPS}:d=1,drawbox=x=0:y=0:w=16:h=16:color=white:t=fill"
    shown = drawn(use(rotation=90), source=corner)[0].mean(axis=2)
    assert shown[:16, -16:].mean() > 200
    assert shown[:16, :16].mean() < 50


def test_what_is_outside_the_picture_is_black():
    shown = drawn(use(zoom=0.5))[0]
    assert shown[:8].max() == 0
    assert shown[EDGE // 2, EDGE // 2].max() > 0


def test_a_key_changes_the_view_on_the_frame_at_its_time():
    hold = {"at": 10 / FPS, "value": 2, "ease": "hold"}
    shown = drawn(use(zoom=[{"at": 0, "value": 1}, hold]))
    plain = drawn(use())
    assert (shown[9] == plain[9]).all()
    assert abs(shown[10] - scaled_crop(EDGE // 2, EDGE // 4, EDGE // 4)[10]).mean() < 1


def reel_edges(*uses: moves.Use, frames: int = CLIP_FRAMES):
    return moves.edges(list(uses), (EDGE, EDGE), FPS, frames)


def test_edges_are_found_where_the_view_leaves_the_picture():
    assert reel_edges(use(zoom=1.5, x=0.6)) == []
    assert reel_edges(use(zoom=0.5)) == [(0, CLIP_FRAMES / FPS)]
    ramp = [{"at": 0, "value": 1}, {"at": 1, "value": 0.5}]
    [(first, last)] = reel_edges(use(zoom=ramp))
    assert 0 < first < last == CLIP_FRAMES / FPS
    assert reel_edges(use(zoom=1.2, x=0.95))
    assert reel_edges(use(rotation=10))


def test_a_move_after_a_zoom_is_measured_in_the_zoomed_view():
    assert reel_edges(use(zoom=2), use(x=0.6)) == []
    assert reel_edges(use(zoom=2), use(zoom=0.4))
