import numpy as np
import pytest
from contracts import checks
from looks import look_frames, made_filter

from pocketmagpie import effects

SIZES = [64, 128]
SAME_WITHIN = 0.1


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
    picture = effects.EFFECTS["overlay"].make(
        on, **checks.settings_of(effects.EFFECTS["overlay"], {"picture": "logo"})
    )
    blur = effects.EFFECTS["blur"].make(on, amount=0.08)
    blurred_first = checks.run_effect(f"{blur},{picture}")[15]
    overlay_alone = checks.run_effect(picture)[15]
    inside = (slice(26, 38), slice(26, 38))
    assert (blurred_first[inside] == overlay_alone[inside]).all()


DOT = "drawbox=x=iw/2-2:y=ih/2-2:w=4:h=4:color=white:t=fill"


def spread(frame: np.ndarray, degrees: float) -> tuple[float, float]:
    light = frame[..., 0]
    edge = light.shape[0]
    y, x = np.mgrid[:edge, :edge] - (edge - 1) / 2
    turn = np.radians(degrees)
    along = x * np.cos(turn) + y * np.sin(turn)
    across = y * np.cos(turn) - x * np.sin(turn)
    return tuple(
        float(np.sqrt((light * axis**2).sum() / light.sum()))
        for axis in (along, across)
    )


def dot(edge: int, **settings) -> np.ndarray:
    return look_frames("blur", edge, "black", frames=1, painted=DOT, **settings)[0]


@pytest.mark.parametrize("angle", [0, 45, 90, 135])
def test_an_angle_blurs_along_that_line_only(angle):
    along, across = spread(dot(128, amount=0.03, angle=angle), angle)
    assert along > 2.5 * across


def test_a_blur_along_a_line_spreads_as_far_as_the_round_one():
    stripe = "drawbox=x=iw/2-2:y=0:w=4:h=ih:color=white:t=fill"
    line, round_ = (
        spread(
            look_frames(
                "blur", 256, "black", frames=1, painted=stripe, amount=0.03, **way
            )[0, 128:129].repeat(256, 0),
            0,
        )[0]
        for way in ({"angle": 0}, {})
    )
    assert line == pytest.approx(round_, rel=0.15)


def test_a_blur_without_an_angle_is_the_filter_it_was():
    assert made_filter("blur", 100, 200, amount=0.05) == (
        "gblur@blur=sigma=10.000000:sigmaV=10.000000:"
        "enable='gte(t,-0.016667)*lt(t,0.983333)'"
    )
    assert "angle" not in effects.check("blur", {"amount": 0.05})
    assert effects.check("blur", {"amount": 0.05, "angle": 0})["angle"] == 0


def test_a_keyed_amount_drives_a_blur_along_a_line():
    keys = [{"at": 0, "value": 0}, {"at": 2 / 30, "value": 0.08}]
    frames = look_frames("blur", 64, source="testsrc2", frames=3, amount=keys, angle=30)
    soft = [sharpness(frames[n : n + 1]) for n in range(3)]
    assert soft[0] > soft[1] > soft[2]
