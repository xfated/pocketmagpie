import numpy as np
import pytest
from contracts.checks import FPS
from looks import look_frames, made_filter, through_effect

from pocketmagpie.colour import DISPLAY_GAMMA, LUMA
from pocketmagpie.effects.tone import CONTRAST, EXPOSURE, SATURATION
from pocketmagpie.keys import UNIT, WIDTH, Key, on_frames

EDGE = 32
BLUE = "#3060c0"
FLAT_WITHIN = 2
WIDE, TALL = 33, 21
FRAMES = 12
ONE_LEVEL = 1
AT_REST = {
    "saturation": 0,
    "exposure": 0,
    "contrast": 0,
    "x": 0.5,
    "y": 0.5,
    "width": 1,
    "height": 1,
}
BOUNDS = {
    "saturation": SATURATION,
    "exposure": EXPOSURE,
    "contrast": CONTRAST,
    "x": UNIT,
    "y": UNIT,
    "width": WIDTH,
    "height": WIDTH,
}


def frame(frames=1, **settings) -> np.ndarray:
    return look_frames("tone", EDGE, backdrop=BLUE, frames=frames, **settings)


def colourless(picture: np.ndarray) -> bool:
    return bool((picture.max(axis=-1) - picture.min(axis=-1) <= FLAT_WITHIN).all())


def noise(frames=FRAMES, wide=WIDE, tall=TALL) -> np.ndarray:
    clip = np.random.default_rng(7).integers(0, 256, (frames, tall, wide, 3))
    clip[:, 0, :8] = [[0, 0, 0], [255, 255, 255], [255, 0, 0], [0, 255, 0]] * 2
    return clip.astype(np.uint8)


def keys(*values, ease="linear"):
    last = (FRAMES - 3) / (len(values) - 1)
    return [
        {"at": round(1 + number * last) / FPS, "value": value, "ease": ease}
        for number, value in enumerate(values)
    ]


def value_on(number: int, name: str, setting) -> float:
    if isinstance(setting, list):
        setting = [Key.model_validate(key) for key in setting]
    return on_frames(setting, FPS, BOUNDS[name])(number)


def covered(centre: float, length: float, size: int) -> np.ndarray:
    middles = np.arange(size) + 0.5
    low, high = (centre - length / 2) * size, (centre + length / 2) * size
    return (middles >= low) & (middles <= high)


def toned(picture: np.ndarray, number: int, settings: dict) -> np.ndarray:
    now = {
        name: value_on(number, name, settings.get(name, rest))
        for name, rest in AT_REST.items()
    }
    gain = 2 ** now["exposure"]
    light = (picture / 255) ** DISPLAY_GAMMA * gain
    exposed = 255 * np.minimum(1, light) ** (1 / DISPLAY_GAMMA)
    steep, colourful = 1 + now["contrast"], 1 + now["saturation"]
    contrasted = 128 + steep * (exposed - 128)
    luma = (128 + steep * (exposed @ LUMA - 128))[..., None]
    mixed = np.clip(luma + colourful * (contrasted - luma), 0, 255)
    tall, wide, _ = picture.shape
    box = np.outer(
        covered(now["y"], now["height"], tall), covered(now["x"], now["width"], wide)
    )
    return np.where(box[..., None], mixed, picture), box


@pytest.mark.parametrize(
    "settings",
    [
        {"saturation": -0.35, "contrast": 0.14},
        {"saturation": -1, "contrast": 0.2},
        {"saturation": 0.8, "contrast": -0.3},
        {"saturation": 1, "contrast": 1},
        {"saturation": 1},
        {"contrast": 1},
        {"contrast": -1},
        {"exposure": 1.3},
        {"exposure": 3},
        {"exposure": -2},
        {"exposure": 1, "saturation": -0.5, "contrast": 0.4},
        {"saturation": keys(-1, 1, 0), "contrast": 0.2},
        {"saturation": keys(-1, 0.5, ease="hold"), "contrast": keys(0, 1)},
        {"saturation": keys(-1, 1, ease={"settle": 0.5}), "contrast": 1},
        {"contrast": keys(-1, 1, ease={"settle": 0.3})},
        {"exposure": keys(0, 3, -1, ease="cubic-in")},
        {"exposure": keys(-3, 0), "saturation": keys(0, -1), "contrast": -0.2},
        {"saturation": -1, "x": 0.25, "y": 0.5, "width": 0.5, "height": 1},
        {"contrast": 0.6, "x": 0.4, "y": 0.7, "width": 0.3, "height": 0.45},
        {"exposure": 2, "x": 1, "y": 0, "width": 0.6, "height": 0.6},
        {"contrast": 1, "x": 0.5, "y": 0.5, "width": 0.01, "height": 0.01},
        {"contrast": 1, "x": 0, "y": 0.5, "width": 0.01},
        {"contrast": -1, "x": keys(0, 1), "width": 0.4},
        {
            "saturation": keys(-1, 0),
            "exposure": keys(0, 1),
            "x": keys(0.1, 0.9, ease={"settle": 0.2}),
            "y": keys(0.8, 0.2),
            "width": keys(0.01, 1),
            "height": keys(1, 0.2, ease="hold"),
        },
    ],
)
def test_every_pixel_is_the_formula_within_one_level(settings):
    clip = noise()
    made = through_effect("tone", clip, **settings).astype(float)
    assert len(made) == len(clip)
    for number, (before, after) in enumerate(zip(clip, made, strict=True)):
        expected, box = toned(before.astype(float), number, settings)
        assert np.abs(after - expected).max() <= ONE_LEVEL, number
        assert (after[~box] == before[~box]).all(), number


@pytest.mark.parametrize(
    "settings",
    [
        {},
        {"x": 0.3, "width": 0.5},
        {"saturation": keys(0, 0), "contrast": keys(0, 0), "exposure": keys(0, 0)},
    ],
)
def test_settings_at_rest_leave_the_picture_unchanged(settings):
    clip = noise()
    assert (through_effect("tone", clip, **settings) == clip).all()


@pytest.mark.parametrize("box", [{}, {"width": 0.5}])
def test_frames_outside_the_effects_time_are_unchanged(box):
    clip, start, end = noise(), 3, 7
    settings = {"exposure": 1, "saturation": -1}
    made = through_effect("tone", clip, start=start, end=end, **box, **settings)
    changed = [bool((a != b).any()) for a, b in zip(made, clip, strict=True)]
    assert changed == [start <= number < end for number in range(len(clip))]


def test_a_value_that_stays_is_sent_once():
    made = made_filter(
        "tone", EDGE, EDGE, saturation=keys(-0.5, -0.5), x=keys(0.25, 0.25)
    )
    assert made.count("colorchannelmixer@tone rr ") == 1
    assert made.count("drawbox@tone x ") == 1


def test_no_saturation_makes_it_black_and_white():
    assert colourless(frame(saturation=-1)[0])
    assert not colourless(frame()[0])


def test_more_exposure_brightens_until_it_is_white():
    plain, brighter, blown = (frame(exposure=stops)[0] for stops in (0, 1, 3))
    assert plain.mean() < brighter.mean() < blown.mean()
    assert plain.max() < 250 <= blown.max(axis=-1).min()


def test_a_hold_key_snaps_from_black_and_white_to_colour_on_its_frame():
    snap = 4
    snapping = [{"at": 0, "value": -1}, {"at": snap / FPS, "value": 0, "ease": "hold"}]
    frames = frame(frames=snap + 2, saturation=snapping)
    assert all(colourless(each) for each in frames[:snap])
    assert not any(colourless(each) for each in frames[snap:])
