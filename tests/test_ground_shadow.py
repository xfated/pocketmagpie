import json
import shutil

import cv2
import numpy as np
import pytest
from helpers import fails, pmag
from test_insets import GREEN, box, draft_frames, shots, trip

from pocketmagpie import compose
from pocketmagpie.insets import Ground
from pocketmagpie.layers import ground
from pocketmagpie.state import open_folder

__all__ = ["trip"]

SHARP = {"size": 0, "opacity": 1}
RIGHT_AND_NEARER = {"x": 1, "y": 0.5, "fade": 0}
BOX = box(0.4, 0.4, 0.3, 0.2)
DISC = {"matte": "gate", "settings": {"round": 0.5}}
SIZE = (60, 80)


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def inset(**more):
    return {"clip": GREEN, "in": 0, "from": 0.2, "to": 0.8, "box": BOX} | more


def rendered(**more):
    pmag("build", json.dumps(shots(inset(**more))))
    return draft_frames().astype(int)


def shaded(frame, bare):
    return (bare - frame).max(axis=2) > 80


def laid(boxes, tmp_path, sigma=0.0, room=(999, 999), size=SIZE, **settings):
    width, height = size
    drawn = "+".join(
        f"between(X,{left},{right - 1})*between(Y,{top},{feet - 1})*eq(N,{n})"
        for n, (left, top, right, feet) in enumerate(boxes)
    )
    chain = f"color=black:s={width}x{height}:r=25,format=gray,geq=lum='255*({drawn})'"
    made = ground.layer(
        chain, Ground(**settings), sigma, size, room, len(boxes), 25, tmp_path
    )
    video = cv2.VideoCapture(str(made.movie))
    frames = [video.read()[1][..., 0].astype(int) for _ in boxes]
    return made.margins, frames


def edges(frame, margins):
    rows, columns = np.nonzero(frame > 127)
    return [
        int(edge) - margin
        for edge, margin in zip(
            (columns.min(), rows.min(), columns.max() + 1, rows.max() + 1),
            margins * 2,
            strict=True,
        )
    ]


def test_the_shape_lies_from_its_feet_in_every_frame(tmp_path):
    margin, frames = laid(
        [(20, 20, 30, 60), (20, 10, 30, 50)], tmp_path, x=1, y=0.5, fade=0
    )
    assert edges(frames[0], margin) == pytest.approx([20, 60, 70, 80], abs=1)
    assert edges(frames[1], margin) == pytest.approx([20, 50, 70, 70], abs=1)


def test_a_shadow_behind_rises_from_the_feet(tmp_path):
    margin, [frame] = laid([(20, 20, 30, 60)], tmp_path, x=-1, y=-0.25, fade=0)
    assert edges(frame, margin) == pytest.approx([-18, 50, 28, 60], abs=1)


def test_the_canvas_holds_the_whole_blurred_shadow(tmp_path):
    for x, y in ((3, 1), (-3, -2), (0.1, 2)):
        _, [frame] = laid([(5, 5, 55, 75)], tmp_path, 4.0, x=x, y=y, fade=0)
        rim = np.concatenate([frame[0], frame[-1], frame[:, 0], frame[:, -1]])
        assert rim.max() <= 2


def test_the_shadow_is_sharp_and_dark_at_the_feet_and_soft_and_pale_far_off(tmp_path):
    (_, margin), [frame] = laid([(20, 0, 40, 80)], tmp_path, 5.0, x=0, y=1, fade=0.5)
    near, far = frame[80 + margin + 10], frame[80 + margin + 65]

    def rim(row):
        return int(((row > 0.1 * row.max()) & (row < 0.9 * row.max())).sum())

    assert rim(near) * 2 < rim(far)
    assert near.max() > far.max() * 1.4
    assert far.max() > 80


def test_the_canvas_ends_where_the_frame_does(tmp_path):
    shape = [(20, 20, 30, 60)]
    whole, [wide] = laid(shape, tmp_path, x=3, y=1)
    cut, [narrow] = laid(shape, tmp_path, room=(15, 5), x=3, y=1)
    assert cut == (15, 5)
    left, top = whole[0] - 15, whole[1] - 5
    kept = wide[top : top + narrow.shape[0], left : left + narrow.shape[1]]
    assert np.abs(kept - narrow).max() <= 1


def test_a_long_shadow_of_a_full_frame_needs_no_more_room_than_the_frame(folder):
    full = box(0.5, 0.5, 1, 1)
    rendered(box=full, matte=DISC, shadow={"ground": {"x": 3, "y": 1}})
    movies = list((folder.state / "cache/effects").glob("ground-*.mkv"))
    assert movies
    assert all(wide <= 260 and high <= 400 for wide, high in map(ground._size, movies))


def test_a_large_shadow_is_drawn_smaller_and_says_its_margins_in_full_size(tmp_path):
    size = (300, 1440)
    margins, [frame] = laid(
        [(100, 600, 140, 1400)], tmp_path, 12.0, size=size, x=0.5, y=0.25, fade=0
    )
    drawn_height, drawn_width = frame.shape
    assert drawn_width * 2 == size[0] + 2 * margins[0]
    assert drawn_height * 2 == size[1] + 2 * margins[1]
    halved = [margin / 2 for margin in margins]
    assert edges(frame, halved) == pytest.approx([50, 700, 268, 800], abs=18)
    assert margins[0] == pytest.approx(240 + 3 * 12, abs=6)


def test_another_ground_makes_another_shadow(tmp_path):
    for x in (1, 2):
        laid([(20, 20, 30, 60)], tmp_path, x=x)
    assert len(list(tmp_path.iterdir())) == 2


GROWN = [{"at": 0.2, "value": 0.3}, {"at": 0.5, "value": 1.7}, {"at": 0.7, "value": 1}]
SLIGHTLY_GROWN = [{"at": 0.2, "value": 1}, {"at": 0.7, "value": 1.02}]
RISEN = [{"at": 0.4, "value": 0.5}, {"at": 0.5, "value": 0}]
CROSSED = [{"at": 0.2, "value": 0.1}, {"at": 0.4, "value": 0.9}]


@pytest.mark.parametrize(
    ("keyed", "blur", "falls"),
    [
        ({"scale": GROWN}, 0, (3, 2)),
        ({"x": CROSSED, "motion_blur": 1}, 0, (3, 2)),
        ({"y": CROSSED}, 0.1, (1, 2)),
        ({"rotation": 40}, 0, (3, 2)),
        ({"width": 0.0661, "scale": SLIGHTLY_GROWN}, 0, (3, 2)),
        (
            {"rotation": 90, "x": 0.5, "y": RISEN, "height": 0.4, "motion_blur": 1},
            0,
            (3, -0.3),
        ),
    ],
    ids=["scale", "motion blur", "down", "turned", "narrow", "turned and smeared"],
)
def test_a_shadow_that_ends_past_the_frame_looks_as_if_it_went_on(
    folder, monkeypatch, keyed, blur, falls
):
    right, down = falls
    settings = {
        "box": box(0.35, 0.4, 0.3, 0.3) | keyed,
        "shadow": {
            "size": blur,
            "opacity": 1,
            "ground": {"x": right, "y": down, "fade": 0},
        },
    }
    cut = rendered(**settings)
    monkeypatch.setattr(compose, "_room_to_the_frame", lambda *_: (9999, 9999))
    whole = rendered(**settings)
    solid = [
        cv2.erode(np.uint8(frame.sum(axis=2) < 100), np.ones((5, 5))) > 0
        for frame in whole
    ]
    assert any(each[:, -1].any() or each[-1].any() for each in solid)
    assert np.abs(cut - whole)[solid].max() <= 12


def test_a_frame_with_nothing_in_it_has_no_shadow(tmp_path):
    _, frames = laid([(20, 20, 30, 60), (0, 0, 0, 0)], tmp_path)
    assert frames[0].max() > 100 and frames[1].max() == 0


def test_a_saved_shadow_is_used_again(tmp_path):
    first = laid([(20, 20, 30, 60)], tmp_path, x=2)
    [movie] = tmp_path.iterdir()
    made_at = movie.stat().st_mtime_ns
    assert laid([(20, 20, 30, 60)], tmp_path, x=2)[0] == first[0]
    assert movie.stat().st_mtime_ns == made_at


def test_it_lies_beside_the_inset_on_both_sides_of_a_cut(folder):
    plain = rendered(matte=DISC)
    frames = rendered(matte=DISC, shadow=SHARP | {"ground": RIGHT_AND_NEARER})
    for number in (10, 20):
        found = shaded(frames[number], plain[number])
        rows, columns = np.nonzero(found)
        assert rows.min() == pytest.approx(160, abs=5)
        assert rows.max() == pytest.approx(192, abs=5)
        assert columns.max() == pytest.approx(158, abs=6)
        assert np.abs(frames[number, 128, 72] - plain[number, 128, 72]).max() <= 4
    assert np.abs(frames[2] - plain[2]).max() <= 4


def test_it_grows_and_moves_with_the_box(folder):
    keyed = BOX | {
        "x": [{"at": 0.2, "value": 0.3}, {"at": 0.7, "value": 0.5}],
        "scale": [{"at": 0.2, "value": 1}, {"at": 0.7, "value": 1.6}],
    }
    plain = rendered(box=keyed)
    frames = rendered(box=keyed, shadow=SHARP | {"ground": RIGHT_AND_NEARER})
    feet = [np.nonzero(shaded(frames[n], plain[n]))[0].min() for n in (6, 22)]
    assert feet == pytest.approx([0.5 * 320, 0.56 * 320], abs=4)


@pytest.mark.parametrize(
    ("changes", "said"),
    [
        ({"paint": {}}, "not allowed with paint"),
        ({"shadow": {"y": 0.1, "ground": {}}}, "its own x and y have no use"),
        ({"shadow": {"ground": {"y": 0}}}, "must be 0.02 or more"),
    ],
    ids=["paint", "x-and-y", "flat"],
)
def test_a_shadow_that_cannot_lie_is_refused(folder, changes, said):
    plan = shots(inset(**({"shadow": {"ground": {}}} | changes)))
    assert said in fails("build", json.dumps(plan))
