import numpy as np
import pytest
from contracts.checks import FPS
from looks import look_frames

from pocketmagpie import effects
from pocketmagpie.state import UserError

WIDE, TALL = 71, 45
PATTERN = "geq=r='X*3':g='Y*5':b='mod(X*7+Y*11,256)'"


def made(width=WIDE, height=TALL, **settings) -> np.ndarray:
    return look_frames(
        "mirror",
        width,
        source="rgbtestsrc",
        painted=PATTERN,
        frames=1,
        frame_height=height,
        **settings,
    )[0]


def shot(width=WIDE, height=TALL) -> np.ndarray:
    return look_frames(
        "blur",
        width,
        source="rgbtestsrc",
        painted=PATTERN,
        frames=1,
        frame_height=height,
        amount=0,
    )[0]


def folded(length: int, kept: int) -> list[int]:
    around = [n % (2 * kept) for n in range(length)]
    return [n if n < kept else 2 * kept - 1 - n for n in around]


@pytest.mark.parametrize("line", [0.5, 0.3, 0.1, 0.8])
def test_the_left_is_kept_and_reflected_without_any_black(line):
    kept = round(line * WIDE)
    assert (made(side="left", line=line) == shot()[:, folded(WIDE, kept)]).all()


def test_the_other_sides_keep_their_own_part():
    plain = shot()
    right = plain[:, ::-1][:, folded(WIDE, WIDE - round(0.5 * WIDE))][:, ::-1]
    top = plain[folded(TALL, round(0.5 * TALL))]
    bottom = plain[::-1][folded(TALL, TALL - round(0.5 * TALL))][::-1]
    assert (made(side="right") == right).all()
    assert (made(side="top") == top).all()
    assert (made(side="bottom") == bottom).all()


def test_corners_are_the_top_left_quarter_four_ways():
    across, down = folded(WIDE, round(0.5 * WIDE)), folded(TALL, round(0.5 * TALL))
    assert (made(side="corners") == shot()[down][:, across]).all()


def test_two_mirrors_on_one_shot_have_their_own_labels():
    tool = effects.EFFECTS["mirror"]
    first, second = (
        tool.make(effects.Canvas(64, 64, 30, 0, 1, None, 0, 30, name), side="left")
        for name in ("one", "two")
    )
    assert "one" in first and "one" not in second


def test_a_mask_and_a_blend_do_not_mix_up_the_streams_of_the_mirror(tmp_path):
    settings = {"source": "rgbtestsrc", "painted": PATTERN, "frame_height": TALL}
    shot = look_frames("lens", WIDE, **settings)
    joined = look_frames(
        "mirror",
        WIDE,
        cache=tmp_path,
        mask={"matte": "wipe"},
        blend="screen",
        **settings,
    )
    assert np.abs(joined - shot).max() <= 1


SQUARE = 64


def wedged(cache, frames=1, **settings) -> np.ndarray:
    return look_frames(
        "mirror",
        SQUARE,
        source="rgbtestsrc",
        painted=PATTERN,
        frames=frames,
        cache=cache,
        **settings,
    )


def test_wedges_are_the_shot_from_the_top_and_mirrors_of_each_other(tmp_path):
    plain = shot(SQUARE, SQUARE)
    half = SQUARE // 2
    made = wedged(tmp_path, parts=4)[0]
    top_right = made[:half, half:]
    assert (top_right == plain[:half, half:]).all()
    assert np.abs(made[:half, :half] - top_right[:, ::-1]).max() <= 1
    assert np.abs(made[half:] - made[:half][::-1]).max() <= 1
    six = wedged(tmp_path, parts=6)[0]
    assert (six[4:12, half + 1 : half + 5] == plain[4:12, half + 1 : half + 5]).all()


def test_turn_moves_the_wedges_over_the_picture_on_its_key(tmp_path):
    keys = [{"at": 0, "value": 0}, {"at": 2 / FPS, "value": 90, "ease": "hold"}]
    keyed = wedged(tmp_path, frames=3, parts=4, turn=keys)
    held = wedged(tmp_path, frames=3, parts=4)
    still = held[0]
    assert (held == still).all()
    turned = wedged(tmp_path, parts=4, turn=90)[0]
    assert (keyed[0] == still).all() and (keyed[2] == turned).all()
    half = SQUARE // 2
    lower_right = shot(SQUARE, SQUARE)[half:, half:]
    assert np.abs(turned[:half, half:] - np.rot90(lower_right)).max() <= 12


@pytest.mark.parametrize("parts", [2, 6, 12])
def test_wedges_round_any_point_leave_nothing_empty(tmp_path, parts):
    white = "geq=r=200:g=200:b=200"
    frame = look_frames(
        "mirror",
        WIDE,
        frames=1,
        frame_height=TALL,
        painted=white,
        cache=tmp_path,
        parts=parts,
        turn=-200,
        x=0.95,
        y=0,
    )
    assert (frame == 200).all()


@pytest.mark.parametrize("odd", [3, 11])
def test_an_odd_number_of_parts_is_refused(odd):
    with pytest.raises(ValueError, match="even number"):
        effects.check("mirror", {"parts": odd})


@pytest.mark.parametrize("fold", [{"side": "left"}, {"line": 0.5}])
def test_parts_refuse_the_settings_of_a_fold(fold):
    with pytest.raises(UserError, match=f"no {next(iter(fold))}"):
        effects.check("mirror", {"parts": 4} | fold)


def test_a_fold_is_the_same_with_side_and_line_left_out():
    assert (made() == made(side="left", line=0.5)).all()
