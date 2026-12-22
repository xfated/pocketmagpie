import numpy as np
import pytest
from contracts.checks import EDGE, FPS, ROUNDING, rgb_frames
from looks import look_frames

from pocketmagpie import mattes
from pocketmagpie.transitions.base import Window

FRAMES = 4


def matte_frames(wide: int, tall: int, cache, **settings) -> np.ndarray:
    tool = mattes.find("gate")
    on = Window(wide, tall, FPS, FRAMES, cache)
    graph = tool.make(on, **dict(tool.settings.model_validate(settings)))
    return rgb_frames(["-filter_complex", graph], wide, tall)[..., 0].astype(int)


@pytest.mark.parametrize(("wide", "tall"), [(90, 160), (320, 180)])
def test_the_matte_is_white_where_the_gate_effect_leaves_the_shot(wide, tall, tmp_path):
    settings = {"ratio": 1.33, "scale": 0.8, "x": 0.4, "y": 0.6, "round": 0.3}
    shot = look_frames(
        "gate", wide, backdrop="white", frame_height=tall, cache=tmp_path, **settings
    )[0, ..., 0]
    matte = matte_frames(wide, tall, tmp_path, **settings)
    assert len(matte) == FRAMES
    assert (matte == matte[0]).all()
    assert np.abs(matte[0] - shot).max() <= ROUNDING


def test_without_a_ratio_the_matte_has_the_shape_of_the_frame(tmp_path):
    frame = matte_frames(90, 160, tmp_path, round=0.4)[0]
    black_rows, black_columns = np.nonzero(frame < 128)
    assert len(black_rows) > 0
    assert (np.minimum(black_rows, 159 - black_rows) < 18).all()
    assert (np.minimum(black_columns, 89 - black_columns) < 18).all()
    assert (frame[[0, -1], 45] == 255).all() and (frame[80, [0, -1]] == 255).all()


@pytest.mark.parametrize(
    "pace", [{"way": "close"}, {"from": 0.2}, {"to": 0.5}, {"ease": "cubic-in"}]
)
def test_the_gate_matte_refuses_pacing_because_it_is_a_fixed_shape(pace):
    with pytest.raises(ValueError, match="fixed shape.*pace"):
        mattes.check("gate", pace)


def test_a_blur_masked_by_the_inverted_gate_matte_softens_only_outside(tmp_path):
    def blurred(**settings) -> np.ndarray:
        return look_frames(
            "blur", EDGE, source="testsrc2", cache=tmp_path, amount=0.1, **settings
        )[0]

    window = {"matte": "gate", "settings": {"scale": 0.5}, "invert": True}
    masked = blurred(mask=window)
    plain = look_frames("gate", EDGE, source="testsrc2", cache=tmp_path, opacity=0)[0]
    inside = slice(EDGE // 4 + 1, 3 * EDGE // 4 - 1)
    assert np.abs(masked - plain)[inside, inside].max() <= ROUNDING
    assert np.abs(masked - plain)[: EDGE // 4 - 1].max() > ROUNDING
