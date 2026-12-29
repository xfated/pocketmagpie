from pathlib import Path

import numpy as np
import pytest
from contracts.checks import FPS
from looks import look_frames, made_filter

from pocketmagpie.presets import MAX_EDGE

FLAT = 200
FRAME = (180, 320)


def lens(edge=128, source="testsrc2", **settings) -> np.ndarray:
    return look_frames("lens", edge, "black", source=source, **settings)


def gray(width: int, height: int, **settings) -> np.ndarray:
    return look_frames(
        "lens",
        width,
        frames=1,
        frame_height=height,
        painted="geq=r=200:g=200:b=200",
        **settings,
    )[0]


def square_of(side: float) -> str:
    half = f"H*{side / 2}"
    inside = f"lt(abs(X-W/2),{half})*lt(abs(Y-H/2),{half})"
    return f"geq=r='255*{inside}':g='255*{inside}':b='255*{inside}'"


def lit_share(frame: np.ndarray) -> float:
    return float((frame[..., 0] > 127).mean())


def test_a_lens_with_nothing_set_is_the_shot():
    assert made_filter("lens", 64, 64) == "null"
    keys = [{"at": 0, "value": 0}, {"at": 0.5, "value": 0}]
    plain = lens(bulge=0, fringe=0)
    assert (lens(bulge=keys, fringe=keys) == plain).all()


def middle_of_a_level_line_past_its_ends(bulge: float) -> float:
    edge = 256
    line = "255*lt(abs(Y-H/4),2)"
    frame = look_frames(
        "lens",
        edge,
        "black",
        frames=1,
        painted=f"geq=r='{line}':g='{line}':b='{line}'",
        bulge=bulge,
    )[0, : edge // 2, :, 0]
    rows = (frame * np.arange(edge // 2)[:, None]).sum(0) / frame.sum(0)
    return float((rows[[edge // 8, -edge // 8]].mean() - rows[edge // 2]) / edge)


def test_a_bulge_bows_lines_outwards_and_a_pinch_bows_them_inwards():
    assert middle_of_a_level_line_past_its_ends(0) == pytest.approx(0, abs=0.001)
    assert middle_of_a_level_line_past_its_ends(0.6) > 0.02
    assert middle_of_a_level_line_past_its_ends(-1) < -0.01


def test_a_bulge_grows_the_middle():
    plain, bulged = (
        lit_share(lens(source=None, painted=square_of(0.3), bulge=bulge)[0])
        for bulge in (0, 1)
    )
    assert bulged > plain * 1.3


@pytest.mark.parametrize("centre", [{}, {"x": 0, "y": 0.2}, {"x": 0.9, "y": 1}])
@pytest.mark.parametrize("bulge", [-1, -0.3, 0.05, 0.5, 1])
def test_no_corner_is_ever_empty(bulge, centre):
    assert gray(*FRAME, bulge=bulge, fringe=0.05, **centre).min() >= FLAT - 2


def test_two_sizes_bulge_the_same():
    small, large = (
        lit_share(lens(edge=edge, source=None, painted=square_of(0.3), bulge=0.8)[0])
        for edge in (256, 768)
    )
    assert small == pytest.approx(large, rel=0.04)


def fringe_at(width: int, column_share: float, fringe: float) -> tuple[float, float]:
    column = f"round(W*{column_share})"
    bar = f"255*lt(abs(X-{column}),W/40)"
    frame = look_frames(
        "lens",
        width,
        "black",
        frames=1,
        frame_height=width // 2,
        painted=f"geq=r='{bar}':g='{bar}':b='{bar}'",
        fringe=fringe,
    )[0]
    row = frame[width // 4]
    centres = [(row[:, c] * np.arange(width)).sum() / row[:, c].sum() for c in range(3)]
    return float((centres[0] - centres[2]) / width), float(
        (centres[1] - centres[2]) / width
    )


def test_fringes_are_nothing_in_the_middle_and_the_given_share_near_the_edge():
    middle, _ = fringe_at(800, 0.5, 0.04)
    red, green = fringe_at(800, 0.9, 0.04)
    left, _ = fringe_at(800, 0.1, 0.04)
    assert middle == pytest.approx(0, abs=0.002)
    assert red == pytest.approx(0.04 * 0.8, abs=0.003)
    assert green == pytest.approx(red / 2, abs=0.003)
    assert left == pytest.approx(-red, abs=0.003)


def test_a_keyed_bulge_moves_smoothly():
    keys = [{"at": 0, "value": 1}, {"at": 1, "value": 0}]
    frames = look_frames(
        "lens",
        256,
        "black",
        frames=29,
        painted=square_of(0.3),
        bulge=keys,
    )
    halfway = look_frames(
        "lens", 256, "black", frames=1, painted=square_of(0.3), bulge=0.5
    )[0]
    assert np.abs(frames[15] - halfway).mean() < 0.5
    shares = [lit_share(frame) for frame in frames]
    steps = np.diff(shares)
    assert shares[0] > shares[-1] * 1.3
    assert (steps <= 0.001).all()
    assert steps.min() > -(shares[0] - shares[-1]) / 8


def test_a_lens_keeps_an_odd_sized_frame_and_its_frames():
    frames = look_frames(
        "lens", 71, source="rgbtestsrc", frame_height=129, bulge=0.4, fringe=0.01
    )
    assert frames.shape == (3, 129, 71, 3)


def test_ripple_and_swirl_at_nothing_are_the_shot(tmp_path):
    keys = [{"at": 0, "value": 0}, {"at": 0.5, "value": 0}]
    assert made_filter("lens", 64, 64, ripple=keys, swirl=keys) == "null"
    rising = lens(
        cache=tmp_path, swirl=[{"at": 0, "value": 0}, {"at": 0.1, "value": 90}]
    )
    plain = lens()
    assert (rising[0] == plain[0]).all()
    assert np.abs(rising[2] - plain[2]).max() > 50


def distance_from_centre(cache: Path, frames: int = 1, **settings) -> np.ndarray:
    distance = "hypot(X+0.5-W/2,Y+0.5-H/2)"
    return look_frames(
        "lens",
        256,
        "black",
        frames=frames,
        cache=cache,
        painted=f"geq=r='{distance}':g='{distance}':b='{distance}'",
        **settings,
    )[..., 0]


def pushed_outwards(cache: Path, frames: int = 1, **settings) -> np.ndarray:
    ray = slice(128, 250)
    plain = distance_from_centre(cache)[0, 128, ray]
    return plain - distance_from_centre(cache, frames, **settings)[:, 128, ray]


def test_the_waves_of_a_ripple_run_outwards(tmp_path):
    wave = 0.25 * 256
    shifts = pushed_outwards(tmp_path, 9, ripple=1, ripple_size=0.25, ripple_speed=1)
    assert np.abs(shifts[0]).max() == pytest.approx(0.12 * wave, abs=1.5)
    moved = round(wave * 8 / FPS)
    past_the_fade = int(wave)
    later = shifts[8][past_the_fade + moved :]
    assert (
        np.abs(later - shifts[0][past_the_fade : len(later) + past_the_fade]).max() < 2
    )
    assert np.abs(shifts[8] - shifts[0]).max() > 3


def turned_at(cache: Path, out: int, **settings) -> float:
    edge = 256
    right_half = "255*gt(X,W/2)"
    frame = look_frames(
        "lens",
        edge,
        "black",
        frames=1,
        cache=cache,
        painted=f"geq=r='{right_half}':g='{right_half}':b='{right_half}'",
        **settings,
    )[0, ..., 0]
    around = np.linspace(0, 2 * np.pi, 720, endpoint=False)
    across = (edge / 2 + out * np.sin(around)).astype(int)
    down = (edge / 2 - out * np.cos(around)).astype(int)
    lit = frame[down, across] > 127
    return float(np.degrees(np.angle(np.exp(1j * around[lit]).sum())) - 90)


def test_a_swirl_turns_the_middle_clockwise_and_leaves_the_far_corner(tmp_path):
    farthest = float(np.hypot(128, 128))
    for out in (6, 90):
        left = (1 - out / farthest) ** 2
        assert turned_at(tmp_path, out, swirl=90) == pytest.approx(90 * left, abs=4)
    plain, swirled = (
        lens(edge=128, cache=tmp_path, swirl=swirl)[0] for swirl in (0, 180)
    )
    assert np.abs(swirled[:3, :3] - plain[:3, :3]).max() < 40


@pytest.mark.parametrize("centre", [{}, {"x": 0, "y": 0.2}, {"x": 0.9, "y": 1}])
def test_a_ripple_and_a_swirl_leave_no_corner_empty(tmp_path, centre):
    bent = gray(*FRAME, cache=tmp_path, ripple=1, swirl=-180, bulge=-1, **centre)
    assert bent.min() >= FLAT - 2


def test_a_swirl_of_nearly_nothing_keeps_the_picture_in_place_at_the_largest_size(
    tmp_path,
):
    levels_a_pixel = 8
    ramp = f"{levels_a_pixel}*mod(X,32)"
    still, swirled = (
        look_frames(
            "lens",
            MAX_EDGE,
            frame_height=64,
            frames=1,
            cache=tmp_path,
            painted=f"geq=r='{ramp}':g='{ramp}':b='{ramp}'",
            swirl=swirl,
        )[0]
        for swirl in (0, 0.0001)
    )
    half_a_pixel = levels_a_pixel / 2
    assert np.abs(swirled - still).mean() < half_a_pixel
