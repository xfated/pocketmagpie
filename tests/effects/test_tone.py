import numpy as np
import pytest
from contracts.checks import FPS
from looks import look_frames

from pocketmagpie.colour import DISPLAY_GAMMA
from pocketmagpie.effects.tone import _exposed

EDGE = 32
BLUE = "#3060c0"
FLAT_WITHIN = 2


def frame(frames=1, **settings) -> np.ndarray:
    return look_frames("tone", EDGE, backdrop=BLUE, frames=frames, **settings)


def colourless(picture: np.ndarray) -> bool:
    return bool((picture.max(axis=-1) - picture.min(axis=-1) <= FLAT_WITHIN).all())


def test_the_defaults_leave_the_picture_unchanged():
    assert (
        frame() == look_frames("flat", EDGE, backdrop=BLUE, frames=1, opacity=0)
    ).all()


def test_no_saturation_makes_it_black_and_white():
    assert colourless(frame(saturation=-1)[0])
    assert not colourless(frame()[0])


def test_more_exposure_brightens_until_it_is_white():
    plain, brighter, blown = (frame(exposure=stops)[0] for stops in (0, 1, 3))
    assert plain.mean() < brighter.mean() < blown.mean()
    assert plain.max() < 250 <= blown.max(axis=-1).min()


def test_no_contrast_leaves_flat_middle_grey():
    picture = frame(contrast=-1)[0]
    assert picture == pytest.approx(np.full_like(picture, 128), abs=FLAT_WITHIN)


def test_a_hold_key_snaps_from_black_and_white_to_colour_on_its_frame():
    snap = 4
    keys = [{"at": 0, "value": -1}, {"at": snap / FPS, "value": 0, "ease": "hold"}]
    frames = frame(frames=snap + 2, saturation=keys)
    assert all(colourless(each) for each in frames[:snap])
    assert not any(colourless(each) for each in frames[snap:])


def test_a_box_changes_only_its_part_of_the_frame():
    picture = frame(saturation=-1, x=0.25, y=0.5, width=0.5, height=1)[0]
    assert colourless(picture[:, : EDGE // 2 - 1])
    assert not colourless(picture[:, EDGE // 2 + 1 :])


def exposed_level(level, gain):
    expression = _exposed("r", gain)
    return eval(
        expression, {"pow": pow, "min": min, "r": lambda x, y: level, "X": 0, "Y": 0}
    )


@pytest.mark.parametrize("level", [0, 1, 64, 128, 200, 255])
def test_a_gain_of_one_returns_the_same_level(level):
    assert exposed_level(level, "1") == pytest.approx(level, abs=1e-6)


@pytest.mark.parametrize("level", [1, 16, 64, 128])
def test_one_stop_doubles_the_linear_light(level):
    after = exposed_level(level, "pow(2,1)")
    assert (after / 255) ** DISPLAY_GAMMA == pytest.approx(
        2 * (level / 255) ** DISPLAY_GAMMA
    )


def test_a_gain_past_white_stops_at_white_and_a_gain_below_one_darkens():
    assert exposed_level(200, "pow(2,3)") == pytest.approx(255)
    assert exposed_level(128, "pow(2,-1)") == pytest.approx(
        255 * (0.5 * (128 / 255) ** DISPLAY_GAMMA) ** (1 / DISPLAY_GAMMA)
    )


def test_the_exposed_level_is_written_out_with_the_display_gamma():
    assert _exposed("g", "G") == (
        f"255*pow(min(1,pow(g(X,Y)/255,{DISPLAY_GAMMA})*G),{1 / DISPLAY_GAMMA:.9f})"
    )
