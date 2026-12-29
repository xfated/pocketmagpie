import json

import numpy as np
import pytest
from helpers import fails, pmag, save_fake_cutouts, song_and_lengths
from test_zones import (
    GREYED,
    HIGH,
    WIDE,
    a_shape,
    corners,
    file_of,
    graded_parts,
    marker_on,
    moving,
    project,
    rendered_frames,
)

from pocketmagpie import render, shape_follow, sheets, vet, zones
from pocketmagpie.assemble import load_revision
from pocketmagpie.cutouts import Of, cut_out_size
from pocketmagpie.shot_object import clip_of_inset

__all__ = ["moving", "project"]

WHOLE = {"x": 0.5, "y": 0.5, "width": 1, "height": 1}
LANDSCAPE = "landscape_1080"
LATE = [{"at": 0.3, "value": 0}, {"at": 0.9, "value": 1}]


@pytest.fixture
def two_shots(project, monkeypatch):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    song_and_lengths(project)
    pmag("set", f"formats={LANDSCAPE}")
    return project


def clip_of(folder, name):
    return file_of(folder, name).clip


def build(folder, clips, insets=()):
    pmag("build", json.dumps({"clips": clips, "insets": list(insets)}))


def patch_shots(folder):
    patch = clip_of(folder, "patch.mp4")
    return [
        {"clip": patch, "in": 0, "until": 0.5},
        {"clip": patch, "in": 1, "until": 1},
    ]


def an_inset(folder, **more):
    pan = clip_of(folder, "pan.mp4")
    return {"clip": pan, "in": 0, "from": 0, "to": 1, "box": WHOLE} | more


def as_a_shot(folder, zones, **played):
    pan = clip_of(folder, "pan.mp4")
    build(folder, [{"clip": pan, "in": 0, "until": 1, "zones": zones} | played])
    return rendered_frames(folder, LANDSCAPE)


def as_an_inset(folder, zones, **played):
    build(folder, patch_shots(folder), [an_inset(folder, zones=zones, **played)])
    return rendered_frames(folder, LANDSCAPE)


def left_half_of_the_moving_marker(folder):
    size = cut_out_size(file_of(folder, "pan.mp4").video)

    def matte(frame):
        found = np.zeros((size[1], size[0]), bool)
        found[:, : max(1, size[0] // 2 - 3 * frame)] = True
        return found

    pan, shape = clip_of(folder, "pan.mp4"), (size[1], size[0])
    for end in (1, 2):
        save_fake_cutouts(folder, pan, 0, end, Of.things, (0.2, 0.5), shape, matte)
    return {"grade": GREYED, "object": {"at": [0.2, 0.5], "soft": 0}}


ZONES = {
    "key": lambda folder: {"grade": {"exposure": -2}, "key": {"light": [0.5, 1]}},
    "shape": lambda folder: {
        "grade": {"exposure": -2},
        "shape": a_shape() | {"points": corners(*marker_on(0), side=96)},
    },
    "keyed": lambda folder: {"grade": {"exposure": -2}, "amount": LATE},
    "object": left_half_of_the_moving_marker,
}
PLAYED = {
    "plain": {},
    "double": {"speed": 2},
    "slow": {"speed": 0.5},
    "reverse": {"reverse": True},
    "freeze": {"freeze": True, "in": 0.6},
    "steady": {"steady": {"smoothing": 1, "edges": "zoom"}},
}


@pytest.mark.parametrize(
    ("kind", "played"),
    [
        *((kind, "plain") for kind in ZONES),
        *(("shape", played) for played in PLAYED if played != "plain"),
        ("object", "double"),
        ("object", "reverse"),
        ("keyed", "steady"),
    ],
)
def test_an_inset_over_the_whole_frame_is_zoned_as_the_same_shot(
    two_shots, kind, played
):
    zones = [ZONES[kind](two_shots)]
    shot = as_a_shot(two_shots, zones, **PLAYED[played])
    inset = as_an_inset(two_shots, zones, **PLAYED[played])
    bare = as_an_inset(two_shots, [], **PLAYED[played])

    assert np.abs(inset - shot).mean(axis=(1, 2, 3)).max() < 2
    assert graded_parts(inset, shot).mean(axis=(1, 2)).max() < 0.002
    assert graded_parts(bare, shot).mean(axis=(1, 2)).max() > 0.02


def test_two_insets_with_zones_are_on_at_once(two_shots):
    grey = {"grade": GREYED, "key": {"light": [0, 1]}}
    dark = {"grade": {"exposure": -2}, "key": {"light": [0, 1]}}
    half = {"y": 0.5, "width": 0.5, "height": 1}
    build(
        two_shots,
        patch_shots(two_shots),
        [
            an_inset(two_shots, zones=[grey], box=half | {"x": 0.25}),
            an_inset(two_shots, zones=[dark], box=half | {"x": 0.75}),
        ],
    )
    picture = rendered_frames(two_shots, LANDSCAPE)[10]
    middle = picture.shape[1] // 2
    left, right = picture[:, : middle - 4], picture[:, middle + 4 :]

    assert np.ptp(left, axis=-1).mean() < 8 < np.ptp(right, axis=-1).mean()
    assert right.mean() < 0.6 * left.mean()


def test_a_painted_inset_is_drawn_from_its_zoned_picture(two_shots):
    grey = {"grade": GREYED, "shape": a_shape()}
    everywhere = [(-0.2, -0.2), (1.2, -0.2), (1.2, 1.2), (-0.2, 1.2)]
    grey["shape"] |= {"points": everywhere, "follow": "none"}
    paint = {"kind": "oil", "tier": "full", "hold": 0.3}
    build(
        two_shots,
        patch_shots(two_shots),
        [an_inset(two_shots, zones=[grey], paint=paint, freeze=True)],
    )
    picture = rendered_frames(two_shots, LANDSCAPE)[-2]

    assert np.ptp(picture, axis=-1).mean() < 10


@pytest.mark.parametrize(
    ("more", "said"),
    [
        ({"fill": "white"}, "fill"),
        ({"zones": [{"grade": GREYED, "shape": a_shape() | {"at": 9}}]}, "shape.at"),
        ({"clip": "photo", "zones": [{"grade": GREYED, "amount": LATE}]}, "is a photo"),
    ],
)
def test_zones_that_an_inset_cannot_show_are_refused_with_a_fix(two_shots, more, said):
    if more.get("clip") == "photo":
        cv2 = pytest.importorskip("cv2")
        cv2.imwrite(str(two_shots.root / "still.png"), np.zeros((HIGH, WIDE, 3)))
        pmag("scan")
        more = more | {"clip": clip_of(two_shots, "still.png")}
    zoned = [{"grade": GREYED, "shape": a_shape()}]
    plan = {
        "clips": patch_shots(two_shots),
        "insets": [an_inset(two_shots, zones=zoned) | more],
    }
    refusal = fails("build", json.dumps(plan))

    assert said in refusal
    assert "Fix:" in refusal


def test_only_an_inset_with_zones_changes_what_a_render_depends_on(two_shots):
    build(two_shots, patch_shots(two_shots), [an_inset(two_shots)])
    cut = load_revision(two_shots)
    assert "zones" not in cut.fingerprinted()["insets"][0]
    assert "zones" not in render.render_inputs(two_shots, cut)

    thing = left_half_of_the_moving_marker(two_shots)
    build(two_shots, patch_shots(two_shots), [an_inset(two_shots, zones=[thing])])
    inputs = render.render_inputs(two_shots, load_revision(two_shots))

    assert inputs["zones"] == str(zones.ZONES_VERSION)
    assert inputs["zones/follow"] == str(shape_follow.FOLLOW_VERSION)
    assert "zones/inputs" in inputs


def test_a_verdict_dies_when_the_zones_of_an_inset_are_drawn_another_way(
    two_shots, monkeypatch
):
    dark = {"grade": {"exposure": -2}, "key": {"light": [0, 1]}}
    build(two_shots, patch_shots(two_shots), [an_inset(two_shots, zones=[dark])])
    before = [each.fingerprint for each in vet.vetted(two_shots)]
    monkeypatch.setattr(zones, "ZONES_VERSION", zones.ZONES_VERSION + 1)

    after = [each.fingerprint for each in vet.vetted(two_shots)]
    assert before and not set(before) & set(after)


def test_a_missing_cut_out_of_an_insets_zone_is_named(two_shots):
    thing = {"grade": GREYED, "object": {"at": [0.6, 0.5]}}
    build(two_shots, patch_shots(two_shots), [an_inset(two_shots, zones=[thing])])
    pan = clip_of(two_shots, "pan.mp4")

    assert f"pmag cutouts {pan} --start 0 --end 1" in fails("render")


def test_scene_light_and_the_darker_check_leave_an_insets_zones_out(two_shots):
    dark = {"grade": {"exposure": -2}, "key": {"light": [0, 1]}}
    build(two_shots, patch_shots(two_shots), [an_inset(two_shots)])
    bare = pmag("scene-light", 1)["filmed"]
    build(two_shots, patch_shots(two_shots), [an_inset(two_shots, zones=[dark])])

    assert pmag("scene-light", 1)["filmed"] == bare
    plain = sheets._without_grades_and_effects(load_revision(two_shots), ())
    assert clip_of_inset(plain.insets[0]).zones == []
