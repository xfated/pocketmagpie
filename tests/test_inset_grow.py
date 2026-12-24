import json

import numpy as np
import pytest
from helpers import fails, pmag
from test_insets import FPS, GRADIENT, draft_frames, folder, shots, trip

__all__ = ["folder", "trip"]

GROWS = [{"at": 0.2, "value": 0.5}, {"at": 0.7, "value": 8, "ease": "cubic-in"}]
CIRCLE = {"matte": "shape", "settings": {"shape": "circle", "from": 0.05, "to": 0.06}}


def grown(edge, box=None, **more):
    scale = [{**key, "value": key["value"] / edge} for key in GROWS]
    return {
        "clip": GRADIENT,
        "in": 0.5,
        "from": 0.2,
        "to": 0.8,
        "box": {"x": 0.5, "y": 0.5, "width": edge, "height": edge, "scale": scale}
        | (box or {}),
        **more,
    }


def frames_with(inset):
    pmag("build", json.dumps(shots(inset)))
    return draft_frames().astype(int)


MOVED = {
    "x": [{"at": 0.2, "value": 0.2}, {"at": 0.7, "value": 0.8}],
    "y": [{"at": 0.2, "value": 0.5}, {"at": 0.7, "value": 0.3}],
}
TURNED = {"rotation": [{"at": 0.2, "value": 0}, {"at": 0.7, "value": 50}]}
FADED = {"opacity": [{"at": 0.2, "value": 0.2}, {"at": 0.7, "value": 1}]}


@pytest.mark.parametrize(
    ("box", "more"),
    [
        ({}, {}),
        (MOVED, {"matte": CIRCLE}),
        (MOVED | TURNED, {"matte": CIRCLE}),
        (MOVED | {"motion_blur": 1, "soft": 0.02}, {"matte": CIRCLE}),
        (FADED, {"matte": CIRCLE}),
        (MOVED, {"matte": CIRCLE, "outline": {"width": 0.0125}}),
    ],
    ids=["plain", "moved", "turned", "blurred", "faded", "outlined"],
)
def test_an_inset_enlarged_after_it_is_cut_looks_like_one_drawn_whole(
    folder, box, more
):
    cut, whole = (frames_with(grown(edge, box, **more)) for edge in (1, 2))

    assert abs(cut - whole).mean(axis=(1, 2, 3)).max() < 3
    assert abs(whole[int(0.7 * FPS)] - whole[int(0.3 * FPS)]).mean() > 5


def test_the_shadow_of_an_enlarged_inset_stays_with_it(folder):
    cut, whole = (
        frames_with(
            grown(
                edge,
                MOVED,
                matte=CIRCLE,
                shadow={
                    "size": 0.005 * edge,
                    "x": 0.01 * edge,
                    "y": 0.01 * edge,
                    "opacity": 1,
                },
            )
        )
        for edge in (1, 2)
    )

    assert abs(cut - whole).mean(axis=(1, 2, 3)).max() < 3


def test_an_inset_can_wait_two_frames_outside_the_picture(folder):
    away = {"x": [{"at": 0.2, "value": -2.5}, {"at": 0.7, "value": 0.5}]}
    without = frames_with(
        {
            **grown(1, {"scale": 1}),
            "to": 0.25,
            "box": {"x": -3, "y": 0.5, "width": 1, "height": 1},
        }
    )
    frames = frames_with(grown(1, away | {"scale": 1}))

    assert np.array_equal(frames[int(0.3 * FPS)], without[int(0.3 * FPS)])
    assert not np.array_equal(frames[int(0.75 * FPS)], without[int(0.75 * FPS)])


def test_a_still_box_too_large_to_draw_is_refused(folder):
    assert "scale 5 needs keys" in fails(
        "build", json.dumps(shots(grown(1, {"scale": 5})))
    )

    small = {"scale": 8, "width": 0.5, "height": 0.5}
    pmag("build", json.dumps(shots(grown(1, small))))
