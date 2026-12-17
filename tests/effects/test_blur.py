import numpy as np
import pytest
from contracts import checks
from looks import look_frames

from pocketmagpie import effects

SIZES = [64, 128]
SAME_WITHIN = 0.1
EDGE_BLURRED = 20


def edge_step(edge: int, **settings) -> float:
    frame = look_frames("blur", edge, source="testsrc2", frames=1, **settings)[0]
    return float(np.abs(np.diff(frame, axis=1)).max())


def sharpness(frames: np.ndarray) -> float:
    return float(np.abs(np.diff(frames, axis=2)).mean())


def test_more_amount_is_softer():
    plain = sharpness(look_frames("blur", 64, source="testsrc2", amount=0))
    soft = sharpness(look_frames("blur", 64, source="testsrc2", amount=0.03))
    softer = sharpness(look_frames("blur", 64, source="testsrc2", amount=0.08))
    assert plain > soft > softer


def test_two_sizes_blur_by_the_same_part_of_the_frame():
    small, large = (
        sharpness(look_frames("blur", edge, source="testsrc2", amount=0.05))
        / sharpness(look_frames("blur", edge, source="testsrc2", amount=0))
        for edge in SIZES
    )
    assert small == pytest.approx(large, abs=SAME_WITHIN)


def test_a_blur_comes_in_and_goes_out_with_its_keys(library):
    tool = effects.EFFECTS["blur"]
    on = checks.effect_canvas(library)
    covered = effects.covered_frames(on)
    middle = covered[len(covered) // 2]
    keys = [
        {"at": covered[0] / checks.FPS, "value": 0},
        {"at": middle / checks.FPS, "value": 0.08},
        {"at": covered[-1] / checks.FPS, "value": 0},
    ]
    settings = checks.settings_of(tool, {"amount": keys})
    frames = checks.run_effect(tool.make(on, **settings))
    soft = [sharpness(frames[n : n + 1]) for n in (covered[0], middle, covered[-1])]
    assert soft[1] < soft[0] * 0.6 and soft[1] < soft[2] * 0.6


def test_a_shot_that_starts_inside_the_effect_has_the_value_of_its_frame():
    keys = [{"at": 0, "value": 0.08}, {"at": 0.5, "value": 0.0, "ease": "hold"}]
    late = look_frames("blur", 64, source="testsrc2", frames=3, first=6, amount=keys)
    still = look_frames("blur", 64, source="testsrc2", frames=3, first=6, amount=0.08)
    assert (late == still).all()


def test_a_blur_before_an_overlay_leaves_the_overlay_sharp(library):
    on = checks.effect_canvas(library)
    blur = effects.EFFECTS["blur"].make(on, amount=0.08)
    picture = effects.EFFECTS["overlay"].make(
        on, **checks.settings_of(effects.EFFECTS["overlay"], {"picture": "logo"})
    )
    blurred_first = checks.run_effect(f"{blur},{picture}")[15]
    overlay_alone = checks.run_effect(picture)[15]
    blur_alone = checks.run_effect(blur)[15]
    inside = (slice(26, 38), slice(26, 38))
    assert overlay_alone[inside][..., 0].min() > 200
    assert overlay_alone[inside][..., 1:].max() < 60
    assert (blurred_first[inside] == overlay_alone[inside]).all()
    assert np.abs(blur_alone - checks.run_effect("null")[15]).max() > EDGE_BLURRED
