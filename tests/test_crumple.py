import numpy as np
from looks import look_frames

from pocketmagpie import effects
from pocketmagpie.layers import crumple


def saved(**settings):
    return effects.check("paper", settings)


def sheet(cache, **settings) -> np.ndarray:
    return look_frames(
        "paper", 160, cache=cache, width=0.8, height=0.8, torn=[], shadow=0, **settings
    )[0]


def test_a_draft_is_crumpled_like_the_final():
    draft = crumple.shading((90, 160), 160, 3)
    final = crumple.shading((360, 640), 640, 3)
    shrunk = final.reshape(160, 4, 90, 4).mean(axis=(1, 3))
    assert np.corrcoef(shrunk.ravel(), draft.ravel())[0, 1] > 0.9
    assert -1 <= final.min() < -0.3 and 0.3 < final.max() <= 1


def test_a_smooth_sheet_is_saved_and_cached_as_before(tmp_path):
    assert "crumple" not in saved()
    assert "crumple" not in saved(crumple=0)
    plain = sheet(tmp_path)
    made = sorted(path.name for path in tmp_path.glob("paper-*"))
    assert (sheet(tmp_path, crumple=0) == plain).all()
    assert sorted(path.name for path in tmp_path.glob("paper-*")) == made


def test_crumple_shades_the_face(tmp_path):
    assert saved(crumple=0.5)["crumple"] == 0.5
    flat = sheet(tmp_path, colour="#808080", grain=0, rim=0)
    crumpled = sheet(tmp_path, colour="#808080", grain=0, rim=0, crumple=1)
    middle = slice(50, 110)
    assert flat[middle, middle].std() < 1
    assert crumpled[middle, middle].std() > 5
