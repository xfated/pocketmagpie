import numpy as np
import pytest
from looks import through_effect

BELOW = [
    ("step", {"rate": 8, "smear": 0}),
    ("step", {"rate": 8, "smear": 1}),
    ("tape", {"tracking": 1}),
    ("halftone", {"size": 0.1}),
]
LAYERS = [
    ("gate", {"ratio": [{"at": 0, "value": 2}, {"at": 1, "value": 3}]}),
    ("gate", {"scale": 0.5}),
    ("grain", {"amount": 1}),
]


@pytest.mark.parametrize("layer", LAYERS, ids=["keyed gate", "gate", "grain"])
@pytest.mark.parametrize("end", [20, 60], ids=["effect ends", "shot ends"])
@pytest.mark.parametrize(("name", "settings"), BELOW)
def test_a_layer_after_an_effect_is_on_every_frame(
    tmp_path, name, settings, end, layer
):
    clip = np.random.default_rng(1).integers(40, 200, (30, 64, 36, 3), np.uint8)
    given = {"end": end, "cache": tmp_path, **settings}
    below = through_effect(name, clip, **given)
    both = through_effect(name, clip, then=(layer,), **given)
    changed = np.abs(both.astype(int) - below)[: min(end, 30)].max(axis=(1, 2, 3))
    assert (changed > 3).all()
