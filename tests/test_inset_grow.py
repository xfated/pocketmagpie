import json

import numpy as np
import pytest
from helpers import fails, pmag
from test_insets import FPS, GRADIENT, draft_frames, folder, shots, trip

from pocketmagpie.inset_canvas import Canvas
from pocketmagpie.insets import SCALE, InsetBox
from pocketmagpie.keys import Key, on_frames

__all__ = ["folder", "trip"]

GROWS = [{"at": 0.2, "value": 0.5}, {"at": 0.4, "value": 8, "ease": "cubic-in"}]
CIRCLE = {"matte": "shape", "settings": {"shape": "circle", "from": 0.05, "to": 0.06}}


def grown(edge, box=None, **more):
    scale = [{**key, "value": key["value"] / edge} for key in GROWS]
    return {
        "clip": GRADIENT,
        "in": 0.5,
        "from": 0.2,
        "to": 0.45,
        "box": {"x": 0.5, "y": 0.5, "width": edge, "height": edge, "scale": scale}
        | (box or {}),
        **more,
    }


def frames_with(inset):
    pmag("build", json.dumps(shots(inset)))
    return draft_frames().astype(int)


MOVED = {
    "x": [{"at": 0.2, "value": 0.2}, {"at": 0.4, "value": 0.8}],
    "y": [{"at": 0.2, "value": 0.5}, {"at": 0.4, "value": 0.3}],
}
TURNED = {"rotation": [{"at": 0.2, "value": 0}, {"at": 0.4, "value": 50}]}
FROM_THE_CORNER = {
    "x": [{"at": 0.2, "value": -1}, {"at": 0.4, "value": 0.5}],
    "y": [{"at": 0.2, "value": -0.8}, {"at": 0.4, "value": 0.5}],
    "rotation": 20,
}
FADED = {"opacity": [{"at": 0.2, "value": 0.2}, {"at": 0.4, "value": 1}]}


@pytest.mark.parametrize(
    ("box", "more"),
    [
        ({}, {}),
        (MOVED | TURNED, {"matte": CIRCLE}),
        (FROM_THE_CORNER, {}),
        (MOVED | {"motion_blur": 1, "soft": 0.02}, {"matte": CIRCLE}),
        (MOVED | FADED, {"matte": CIRCLE, "outline": {"width": 0.0125}}),
    ],
    ids=["plain", "turned", "from the corner", "blurred", "faded and outlined"],
)
def test_an_inset_enlarged_after_it_is_cut_looks_like_one_drawn_whole(
    folder, box, more
):
    cut, whole = (frames_with(grown(edge, box, **more)) for edge in (1, 2))

    assert abs(cut - whole).mean(axis=(1, 2, 3)).max() < 3
    assert abs(whole[int(0.4 * FPS)] - whole[int(0.25 * FPS)]).mean() > 5


@pytest.mark.parametrize(
    "box",
    [{}, MOVED | TURNED, MOVED | FADED, MOVED | {"motion_blur": 1}],
    ids=["plain", "turned", "faded", "blurred"],
)
def test_an_inset_zoomed_after_the_crop_looks_like_one_drawn_large(folder, box):
    drawn_large = {"shadow": {"opacity": 0}}
    zoomed, large = (frames_with(grown(1, box, **more)) for more in ({}, drawn_large))

    levels_a_pixel_of_rounding_makes = 8
    assert (
        abs(zoomed - large).mean(axis=(1, 2, 3)).max()
        < levels_a_pixel_of_rounding_makes
    )
    beside_it = zoomed[int(0.2 * FPS), 3, 3] - large[int(0.2 * FPS), 3, 3]
    assert abs(beside_it).max() <= 1
    assert abs(zoomed[int(0.4 * FPS)] - zoomed[int(0.25 * FPS)]).mean() > 5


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
    away = {"x": [{"at": 0.2, "value": -1.8}, {"at": 0.4, "value": 0.5}]}
    without = frames_with(
        {
            **grown(1),
            "to": 0.25,
            "box": {"x": -2, "y": 0.5, "width": 1, "height": 1},
        }
    )
    frames = frames_with(grown(1, away | {"scale": 1}))

    assert np.array_equal(frames[int(0.27 * FPS)], without[int(0.27 * FPS)])
    assert not np.array_equal(frames[int(0.42 * FPS)], without[int(0.42 * FPS)])


def test_a_still_box_too_large_to_draw_is_refused(folder):
    assert "scale 5 needs keys" in fails(
        "build", json.dumps(shots(grown(1, {"scale": 5})))
    )

    small = {"scale": 8, "width": 0.5, "height": 0.5}
    pmag("build", json.dumps(shots(grown(1, small))))


@pytest.mark.parametrize("width", [0.33, 0.62])
def test_a_box_of_any_width_can_grow_past_the_frame(folder, width):
    scale = [{"at": 0.2, "value": 0.5}, {"at": 0.4, "value": 16}]
    box = {"width": width, "height": width, "scale": scale}
    grey = frames_with(grown(1, box, shadow={"size": 0.01}))[int(0.42 * FPS)]

    assert np.ptp(grey, axis=2).max() < 5


def test_overshoot_stays_in_the_old_range_unless_a_key_is_past_it():
    settling = {"at": 1, "ease": {"settle": 0.5}}

    def highest(to):
        keys = [Key(at=0, value=1), Key.model_validate({**settling, "value": to})]
        on_frame = on_frames(keys, FPS, SCALE)
        return max(on_frame(frame) for frame in range(FPS + 1))

    assert highest(4) == 4
    assert 3 < highest(3) <= 4
    assert highest(8) == 8


def test_a_turned_inset_far_outside_is_drawn_only_as_wide_as_the_frame_needs():
    box = InsetBox(
        x=-2, y=-2, width=1, height=1, rotation=20, scale=[Key(at=0, value=16)]
    )
    canvas = Canvas(box, [(0, 0)], 0, FPS, (1080, 1920))

    wide, high = canvas.size((13000, 13000))

    assert wide < 6.1 * 1080
    assert high < 6.1 * 1920
