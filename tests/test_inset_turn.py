import json
import re
import shutil
from pathlib import Path

import numpy as np
import pytest
from helpers import fails, pmag
from test_insets import GREEN, box, draft_frames, shots, trip

from pocketmagpie import compose
from pocketmagpie.state import FolderSettings, open_folder

__all__ = ["trip"]

FRAME_WIDTH, FRAME_HEIGHT = 180, 320
CENTRE = (90, 160)
BAR = box(0.5, 0.5, 0.5, 0.1)


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def inset(**more):
    return {"clip": GREEN, "in": 0, "from": 0.2, "to": 0.8, "box": BAR} | more


def built(*insets):
    return pmag("build", json.dumps(shots(*insets)))


def rendered(*insets):
    built(*insets)
    return draft_frames().astype(int)


def keys(*values, ease="linear"):
    return [{"at": at, "value": value, "ease": ease} for at, value in values]


def green(frame):
    red, level, blue = np.moveaxis(frame, -1, 0)
    return (level > 60) & (red < 60) & (blue < 60)


def extent(mask):
    rows, columns = np.nonzero(mask)
    return (
        int(columns.min()),
        int(rows.min()),
        int(columns.max()) + 1,
        int(rows.max()) + 1,
    )


def grown_by_pixels(mask, reach):
    for axis in (0, 1):
        mask = np.logical_or.reduce(
            [np.roll(mask, by, axis) for by in range(-reach, reach + 1)]
        )
    return mask


def middle(mask):
    rows, columns = np.nonzero(mask)
    return float(columns.mean()) + 0.5, float(rows.mean()) + 0.5


def drawn_chains(monkeypatch):
    stack, chains = compose.stack, []

    def seen(*args, **named):
        parts, label = stack(*args, **named)
        chains.extend(parts)
        return parts, label

    monkeypatch.setattr(compose, "stack", seen)
    pmag("render", "--draft")
    return ";".join(chains)


@pytest.mark.parametrize("shadow", [{}, {"shadow": {}}], ids=["bare", "shadow"])
def test_an_unturned_unblurred_box_is_drawn_by_the_same_filters_as_before(
    folder, monkeypatch, shadow
):
    built(inset(box=MOVING | {"rotation": 0, "motion_blur": 0}, **shadow))
    chains = drawn_chains(monkeypatch)
    for added in ("premultiply", "rotate=", "gblur@", "black@0", "floor("):
        assert added not in chains
    over = r"\[inset0\]overlay=x='main_w\*[^']*-overlay_w/2':y='main_h\*[^']*-overlay_h/2':"
    assert re.search(over, chains)


def test_a_turned_box_stands_on_its_end_around_the_same_centre(folder):
    frames = rendered(inset(box=BAR | {"rotation": 90}))
    left, top, right, bottom = extent(green(frames[12]))
    assert (right - left, bottom - top) == pytest.approx((32, 90), abs=2)
    assert middle(green(frames[12])) == pytest.approx(CENTRE, abs=1)


def test_a_box_turns_clockwise(folder):
    mask = green(rendered(inset(box=BAR | {"rotation": 30}))[12])
    rows, columns = np.nonzero(mask)
    left_end, right_end = rows[columns < 60].mean(), rows[columns > 120].mean()
    assert right_end - left_end > 25


def test_keyed_rotation_settles_past_its_end_and_keeps_its_centre(folder):
    turn = [
        {"at": 0.2, "value": 0},
        {"at": 0.6, "value": 90, "ease": {"settle": 0.2}},
    ]
    frames = rendered(inset(box=BAR | {"rotation": turn}))

    def lean(number):
        rows, columns = np.nonzero(green(frames[number]))
        return np.cov(columns, rows)[0, 1]

    assert min(lean(number) for number in range(7, 17)) < -20
    assert abs(lean(22)) < 2
    for number in range(6, 24):
        assert middle(green(frames[number])) == pytest.approx(CENTRE, abs=1.5)


MOVING = BAR | {"x": keys((0.3, 0.3), (0.6, 0.7))}


def test_a_moving_box_is_smeared_along_its_way_only_and_symmetrically(folder):
    plain = rendered(inset(box=MOVING))
    smeared = rendered(inset(box=MOVING | {"motion_blur": 1}))
    number, row = 13, CENTRE[1]
    sharp, soft = (
        frames[number, row, :, 1].astype(float) for frames in (plain, smeared)
    )
    left, _, right, _ = extent(green(plain[number]))
    edge = slice(left - 12, left + 12)
    steps = np.diff(soft[edge])
    assert (steps >= -2).all()
    under, over = sharp[left - 12], sharp[left + 20]
    between = (soft[edge] > under + 8) & (soft[edge] < over - 8)
    sharply = (sharp[edge] > under + 8) & (sharp[edge] < over - 8)
    assert between.sum() >= sharply.sum() + 4
    centre = (left + right - 1) / 2
    across = np.arange(FRAME_WIDTH)
    mirrored = np.interp(2 * centre - across, across, soft)
    assert np.abs(mirrored - soft)[left - 8 : right + 8].max() < 20
    column = slice(CENTRE[1] - 30, CENTRE[1] + 30)
    inside = int(centre)
    assert (
        np.abs(smeared[number, column, inside] - plain[number, column, inside]).max()
        <= 4
    )


def test_a_blurred_box_that_stands_still_is_drawn_as_without_blur(folder):
    plain = rendered(inset(box=MOVING))
    smeared = rendered(inset(box=MOVING | {"motion_blur": 1}))
    for number in (6, 7, 8, 20, 23):
        assert np.abs(smeared[number] - plain[number]).max() <= 4
    assert np.abs(smeared[13] - plain[13]).max() > 40


def test_a_turned_and_blurred_white_inset_on_white_stays_white(folder):
    white = {"fill": "white"}
    under = inset(box=box(0.5, 0.5, 1, 1), **white)
    over = inset(box=MOVING | {"rotation": 30, "motion_blur": 1}, **white)
    frames = rendered(under, over)
    for number in range(6, 24):
        assert frames[number].min() >= 250


def test_a_shadow_turns_with_its_box_and_so_does_the_way_it_falls(folder):
    turned = BAR | {"rotation": 90}
    shadow = {"size": 0, "opacity": 1, "colour": "#0000ff", "x": 0, "y": 0.05}
    frame = rendered(inset(box=turned, shadow=shadow))[12]
    left, _, right, _ = extent(green(frame))
    row = CENTRE[1]
    assert frame[row, left - 8][2] > 180
    assert frame[row, right + 8][2] < 100


def test_the_shadow_stays_under_an_inset_that_turns_and_grows(folder):
    grown = BAR | {
        "rotation": keys((0.2, 0), (0.7, 137)),
        "scale": keys((0.2, 0.6), (0.7, 1.7), ease={"settle": 0.2}),
        "x": keys((0.2, 0.1), (0.7, 0.6)),
    }
    shadow = {"size": 0, "opacity": 1, "colour": "white", "x": 0, "y": 0}
    frames = rendered(inset(box=grown, shadow=shadow))
    for number in range(6, 24):
        covered = green(frames[number])
        near = grown_by_pixels(covered, 2)
        white = frames[number].min(axis=-1) > 120
        assert not (white & ~near).any(), number


NUDGE = keys((0.2, 0.5), (0.4, 0.52))


@pytest.mark.parametrize("shadow", [{}, {"shadow": {}}], ids=["bare", "shadow"])
@pytest.mark.parametrize(
    ("to", "scales"),
    [(0.8, (1, 1.6)), (0.8, (0.3, 1)), (1.1, (0.3, 3))],
    ids=["grows", "grows to full", "to the reel's end"],
)
def test_a_blurred_box_still_fits_its_canvas_on_the_frame_after_its_last(
    folder, to, scales, shadow
):
    FolderSettings(presets={"draft": {"long_edge": 960}}).save(
        folder.state / "folder.json"
    )
    grown = BAR | {
        "x": NUDGE,
        "scale": keys((0.2, scales[0]), (to, scales[1])),
        "motion_blur": 0.5,
    }
    built(inset(to=to, box=grown, **shadow))
    [video] = pmag("render", "--draft")["files"]
    assert Path(video).exists()


@pytest.mark.parametrize(
    "changes",
    [{"rotation": 10}, {"motion_blur": 0.5}],
    ids=["rotation", "motion_blur"],
)
def test_a_window_is_neither_turned_nor_blurred(folder, changes):
    plan = shots(inset(window=True, box=BAR | changes))
    assert "is not allowed with window" in fails("build", json.dumps(plan))


def test_a_box_that_is_not_turned_or_blurred_is_printed_and_keyed_as_before(folder):
    built(inset(box=MOVING | {"rotation": 0, "motion_blur": 0}))
    printed = pmag("build")["insets"][0]["box"]
    assert "rotation" not in printed
    assert "motion_blur" not in printed
