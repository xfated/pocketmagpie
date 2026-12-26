import numpy as np
import pytest
from contracts.checks import CLIP_FRAMES, EDGE, FPS, decode_gray, drawn

from pocketmagpie import moves

OVERSHOOTING = [0.3, 2, 0.6, 1]


def use(**settings) -> moves.Use:
    return moves.Use(move="lean", settings=moves.check("lean", settings))


def view(**settings) -> moves.base.View:
    found = moves.find("lean")
    on = moves.Canvas(EDGE, EDGE, FPS, 0, CLIP_FRAMES)
    return found.make(on, **dict(found.settings.model_validate(settings)))


def keys(first: float, last: float, **ease) -> list[dict]:
    return [{"at": 0, "value": first}, {"at": 20 / FPS, "value": last} | ease]


def test_the_spot_is_in_the_middle_at_a_full_lean_unless_that_would_show_an_edge():
    assert view(zoom=2, x=0.3, y=0.6).pose_on_frame(0) == pytest.approx(
        (2, 0.3, 0.6, 0)
    )
    assert view(zoom=2, x=0, y=1).pose_on_frame(0) == pytest.approx((2, 0.25, 0.75, 0))
    assert view(x=0.1, y=0.9, pull=0).pose_on_frame(0) == (1, 0.5, 0.5, 0)


@pytest.mark.parametrize(("x", "y"), [(0, 0), (1, 1), (0, 1)])
def test_a_lean_never_shows_an_edge_also_when_it_overshoots(x, y):
    pull = keys(0, 1, ease=OVERSHOOTING)
    leaning = use(x=x, y=y, zoom=3, pull=pull)
    assert max(view(zoom=3, pull=pull).pose_on_frame(f).zoom for f in range(30)) > 3
    assert moves.edges([leaning], (EDGE, EDGE), FPS, CLIP_FRAMES) == []


def test_the_largest_zoom_counts_an_overshoot_between_keys():
    overshooting = view(zoom=3, pull=keys(0, 1, ease=OVERSHOOTING))
    reached = max(overshooting.pose_on_frame(f).zoom for f in range(30))
    assert reached > 3
    assert overshooting.largest_zoom == pytest.approx(reached)


def test_the_filter_draws_the_same_view_as_the_pose_says():
    leaning = view(zoom=2.5, x=keys(0, 0.9), y=0.2, pull=keys(0, 1, ease=OVERSHOOTING))
    for name, scale in (("zoom", 50), ("x", 250), ("y", 250)):
        expression = getattr(leaning, name).replace("(in-1+", "(N+")
        said = decode_gray(f"{scale}*({expression})", CLIP_FRAMES)
        meant = [scale * getattr(leaning.pose_on_frame(f), name) for f in range(30)]
        assert np.abs(np.array(said) - meant).max() <= 1, name


def test_a_slow_lean_moves_evenly_from_frame_to_frame():
    right_half = (
        f"color=black:s={EDGE}x{EDGE}:r={FPS}:d=1,format=gbrp,"
        f"geq=r='clip((X-{EDGE * 0.7})*64,0,255)':g=0:b=0"
    )
    slow = use(zoom=1.3, x=0.5, pull=[{"at": 0, "value": 0}, {"at": 1, "value": 1}])
    frames, _ = drawn([slow], ["-f", "lavfi", "-i", right_half])
    edge = EDGE - frames[:, EDGE // 2, :, 0].sum(axis=1) / 255
    steps = np.diff(edge)
    assert steps.min() > 0
    assert steps.max() < 2 * steps.min()
