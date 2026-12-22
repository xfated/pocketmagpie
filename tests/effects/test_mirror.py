import numpy as np
import pytest
from looks import look_frames

from pocketmagpie import effects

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
