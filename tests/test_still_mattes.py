import numpy as np
import pytest
from contracts.checks import FPS, ROUNDING, rgb_frames

from pocketmagpie import mattes
from pocketmagpie.transitions.base import Window

FRAMES = 4
WIDE, TALL = 90, 160


def matte_frames(name: str, settings: dict, cache) -> np.ndarray:
    tool = mattes.find(name)
    on = Window(WIDE, TALL, FPS, FRAMES, cache)
    checked = tool.settings.model_validate(settings)
    graph = tool.make(
        on, **{key: getattr(checked, key) for key in type(checked).model_fields}
    )
    return rgb_frames(["-filter_complex", graph], WIDE, TALL)[..., 0].astype(int)


@pytest.mark.parametrize(
    ("name", "settings"),
    [
        ("wipe", {"angle": 30}),
        ("band", {"angle": 0}),
        ("shape", {"shape": "circle"}),
        ("noise", {}),
        ("tiles", {}),
        ("tiles", {"strips": 3}),
        ("tiles", {"layout": "scatter"}),
    ],
)
@pytest.mark.parametrize("way", ["open", "close"])
def test_a_matte_with_the_same_from_and_to_stands_still(name, settings, way, tmp_path):
    still = matte_frames(
        name, settings | {"way": way, "from": 0.42, "to": 0.42}, tmp_path
    )
    nearly = matte_frames(
        name, settings | {"way": way, "from": 0.42, "to": 0.4201}, tmp_path
    )

    assert len(still) == FRAMES and (still == still[0]).all()
    assert 0 < still[0].mean() < 255
    assert np.abs(still - nearly).mean() <= ROUNDING


@pytest.mark.parametrize(
    "settings", [{}, {"order": "rows"}, {"strips": 3}, {"layout": "scatter"}]
)
def test_tiles_that_stand_at_the_end_are_all_open(settings, tmp_path):
    assert (
        matte_frames("tiles", settings | {"from": 1, "to": 1}, tmp_path) == 255
    ).all()
