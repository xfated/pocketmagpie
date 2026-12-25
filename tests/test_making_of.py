import json

import numpy as np
import pytest
from helpers import build_two_shots, look_at_every_clip, make_trip, pmag
from test_zones import (
    GREYED,
    MARKER,
    REEL_FPS,
    a_shape,
    a_zone,
    build_mix,
    colours_through,
    fails,
    marker_on,
    moving,
    pan_cut,
    project,
    rendered_frames,
)

from pocketmagpie import making_of, render, zones
from pocketmagpie.assemble import load_revision
from pocketmagpie.layers import text as drawing
from pocketmagpie.making_of import MakingOf
from pocketmagpie.proxies import make_proxies
from pocketmagpie.song import Beats
from pocketmagpie.state import open_folder

__all__ = ["moving", "project"]

STEPS = {"start": 0.2, "every": 0.2, "steps": True, "fade": 0}
WHOLE_DARKER = {"exposure": -1}


def made(**given):
    return MakingOf.model_validate(given)


def apart(one, other):
    return np.abs(one - other).mean()


@pytest.mark.parametrize(
    "zone",
    [
        {"key": {"light": (0.4, 1)}},
        {"shape": {"points": [(0, 0), (1, 0), (1, 1)], "at": 0}},
        {"key": {"light": (0.7, 1)}, "invert": True},
    ],
    ids=["key", "shape", "inverted key"],
)
def test_a_stage_comes_in_by_its_amount(tmp_path, zone):
    zone = a_zone(grade={"exposure": -1}, **zone)
    mask = None
    if zone.windowed:
        mask = zones.amount_video(tmp_path, [0.8], 30)
    stage = zones.stage(tmp_path / "cubes", zone, mask)
    source = "color=c=0x9a7050:s=64x64:r=30,format=rgb24"

    def through(*stages):
        return colours_through(zones.Zoned(stages), tmp_path, source)

    before, after = through(), through(stage)
    assert apart(before, after) > 0.02
    for amount in (0, 0.5, 1):
        video = zones.amount_video(tmp_path, [amount], 30)
        found = through(stage._replace(amount=video))
        wanted = before + amount * (after - before)
        assert found == pytest.approx(wanted, abs=2 / 255)


def test_amounts_rise_from_each_landing_and_run_backwards_when_reversed():
    given = made(start=0.2, every=0.2, steps=True, fade=0.1)
    grade, zone = making_of.amounts(given, 1, 0, 1, 10, (-1, 8), False)
    assert grade == [0, 0, 0, 0.5, 1, 1, 1, 1]
    assert zone == [0, 0, 0, 0, 0, 0.5, 1, 1]
    backwards, _ = making_of.amounts(given, 1, 0, 1, 10, (0, 4), True)
    assert backwards == [1, 0.5, 0, 0]
    from_the_first_frame = made(start=0, every=0.2, steps=True, fade=0.1)
    grade, _ = making_of.amounts(from_the_first_frame, 1, 0, 1, 10, (0, 3), False)
    assert grade == [1, 1, 1]
    assert making_of.amounts(made(outlines={}), 1, 0, 1, 10, (0, 4), False) is None


def timed(uses):
    return [
        (use.effect, use.from_, use.to, use.settings.get("words", use.settings))
        for use in uses
    ]


def test_labels_and_outlines_follow_the_schedule():
    masks = [
        a_zone(name="sky", key={"light": (0.6, 1)}),
        a_zone(shape=a_shape()),
    ]
    labels = made(start=0.5, every=1, steps=True, labels={})
    assert timed(making_of.uses(labels, masks, 2, 4, 10)) == [
        ("text", 2, 2.5, "Original"),
        ("text", 2.5, 3.5, "Whole picture graded"),
        ("text", 3.5, 4.5, "Mask 1: sky"),
        ("text", 4.5, 5.5, "Mask 2"),
    ]
    without_steps = made(start=0.5, every=1, labels={"numbered": False})
    assert timed(making_of.uses(without_steps, masks, 2, 4, 10)) == [
        ("text", 2, 3.5, "Whole picture graded"),
        ("text", 3.5, 4.5, "sky"),
        ("text", 4.5, 5.5, "Mask 2"),
    ]
    lines = making_of.uses(made(start=0.5, every=1, outlines={}), masks, 2, 4, 10)
    [(effect, from_, to, settings)] = timed(lines)
    assert (effect, from_, to) == ("trace", 4.3, 5.3)
    assert settings["around"] == {"zone": 2}
    assert making_of.uses(made(steps=True), masks, 2, 4, 10) == []


def test_start_and_every_take_beats():
    beats = Beats([0, 0.5, 1], 30, 1)
    given = {"start": "0 beats", "every": "1 beat", "steps": True}
    found = MakingOf.model_validate(given, context=beats)
    assert (found.start, found.every) == (0, 0.5)


def one_zone_shot(folder, monkeypatch, **shot):
    zone = {"grade": GREYED, "shape": a_shape()}
    pan_cut(
        folder,
        monkeypatch,
        formats="landscape_1080",
        **{"grade": WHOLE_DARKER, "zones": [zone]} | shot,
    )
    return rendered_frames(folder, "landscape_1080")


def test_a_shot_goes_from_ungraded_to_the_finished_grade(project, monkeypatch):
    finished = one_zone_shot(project, monkeypatch)
    ungraded = one_zone_shot(project, monkeypatch, grade={}, zones=[])
    stepped = one_zone_shot(project, monkeypatch, making_of=STEPS)
    assert apart(stepped[1], ungraded[1]) < 1.5
    assert apart(stepped[4], ungraded[4]) > 15
    assert apart(stepped[4], finished[4]) > 1
    assert apart(stepped[10], finished[10]) < 1.5


def test_a_reversed_shot_steps_forwards_in_reel_time(project, monkeypatch):
    finished = one_zone_shot(project, monkeypatch, reverse=True)
    ungraded = one_zone_shot(project, monkeypatch, reverse=True, grade={}, zones=[])
    stepped = one_zone_shot(project, monkeypatch, reverse=True, making_of=STEPS)
    assert apart(stepped[1], ungraded[1]) < 1.5
    assert apart(stepped[10], finished[10]) < 1.5


def test_a_shot_keeps_its_first_and_last_step_through_a_transition(
    project, monkeypatch
):
    build_mix(project, monkeypatch)
    plain = rendered_frames(project, "landscape_1080")
    parts = pmag("build")["clips"]
    for part in parts:
        part["grade"] = WHOLE_DARKER
    pmag("build", json.dumps({"clips": parts}))
    finished = rendered_frames(project, "landscape_1080")
    for part in parts:
        part["making_of"] = {"start": 0.3, "steps": True, "fade": 0}
    pmag("build", json.dumps({"clips": parts}))
    stepped = rendered_frames(project, "landscape_1080")
    border = round(0.6 * REEL_FPS)
    assert apart(stepped[1], plain[1]) < 1.5
    assert apart(stepped[border - 4], finished[border - 4]) < 1.5
    assert apart(stepped[border + 2], plain[border + 2]) < apart(
        finished[border + 2], plain[border + 2]
    )
    assert apart(stepped[-1], finished[-1]) < 1.5


def line_box(traced, plain):
    rows, columns = np.nonzero(np.abs(traced - plain).max(axis=-1) > 60)
    assert len(rows)
    return np.array([columns.min(), rows.min(), columns.max() + 1, rows.max() + 1])


def test_a_trace_goes_round_a_zone_and_stays_on_it(project, monkeypatch):
    zone = {"grade": {"warmth": 0.1}, "shape": a_shape(soft=0.2)}
    plain = one_zone_shot(project, monkeypatch, grade={}, zones=[zone])
    use = {"effect": "trace", "from": 0, "to": 1}
    use["settings"] = {"around": {"zone": 1}, "colour": "#0000ff", "line": 0.01}
    pmag("build", json.dumps({"effects": [use]}))
    traced = rendered_frames(project, "landscape_1080")
    for number in (1, 7, 13):
        left, top = marker_on(2 * number)
        wanted = np.array([left, top, left + MARKER, top + MARKER])
        assert np.abs(line_box(traced[number], plain[number]) - wanted).max() <= 3
    keyed = {"grade": GREYED, "key": {"light": [0.6, 1]}}
    pmag("edit", "zones", 1, json.dumps([keyed]))
    assert "picks by colour alone" in fails("render")


@pytest.fixture
def two_shots(tmp_path, monkeypatch):
    folder = open_folder(make_trip(tmp_path, 192))
    monkeypatch.setattr(drawing, "installed_font", lambda name: (name, name))
    build_two_shots(folder, monkeypatch)
    return folder


def test_making_of_is_set_printed_built_and_taken_off(two_shots):
    folder = two_shots
    before = render.render_inputs(folder, load_revision(folder))
    assert "making_of" not in before
    assert "making_of" not in load_revision(folder).fingerprinted()["clips"][0]
    pmag("edit", "grade", "--clip", 1, "--warmth", 0.2)
    sample = {"start": 0.1, "every": 0.2, "steps": True, "outlines": {}, "labels": {}}
    pmag("edit", "making-of", 1, json.dumps(sample))
    clip = load_revision(folder).clips[0]
    assert clip.pinned and clip.making_of == made(**sample)
    assert pmag("build")["clips"][0]["making_of"] == sample
    pmag("build", json.dumps({"clips": pmag("build")["clips"]}))
    assert load_revision(folder).clips[0].making_of == made(**sample)
    stamped = render.render_inputs(folder, load_revision(folder))
    assert stamped["making_of"] == str(making_of.VERSION)
    assert "effects/text" in stamped
    assert load_revision(folder).effects == []
    pmag("edit", "making-of", 1, "null")
    assert load_revision(folder).clips[0].making_of is None
    pmag("edit", "making-of", 1, json.dumps(sample))
    make_proxies(folder)
    look_at_every_clip(folder)
    pmag("analyse")
    pmag("edit", "swap", 1, pmag("shots")["shots"][0]["id"])
    assert load_revision(folder).clips[0].making_of is None


def test_a_making_of_that_can_show_nothing_is_refused_with_a_fix(two_shots):
    def refused(given):
        said = fails("edit", "making-of", 1, json.dumps(given))
        assert "Fix:" in said
        return said

    assert "no grade and no zone" in refused({"steps": True})
    pmag("edit", "grade", "--clip", 1, "--warmth", 0.2)
    assert "set steps, outlines or labels" in refused({"start": 0.1})
    assert "set start to at most 0.33" in refused({"steps": True, "start": 2})
    assert "can't have words" in refused({"labels": {"style": {"words": "x"}}})
    assert "labels.style" in refused({"labels": {"style": {"size": 7}}})
    zone = {"grade": GREYED, "key": {"light": [0.6, 1]}}
    pmag("edit", "zones", 1, json.dumps([zone]))
    assert "set every to at most 0.23" in refused({"steps": True, "start": 0.1})
    part = {"clip": "c001", "until": 0.5, "in": 0, "making_of": {"steps": True}}
    assert "Shot 1: making_of" in fails("build", json.dumps({"clips": [part]}))
    assert load_revision(two_shots).clips[0].making_of is None


def test_a_label_style_is_checked_on_the_labels_that_are_shown(two_shots):
    pmag("edit", "grade", "--clip", 1, "--warmth", 0.2)
    timing = {"gap": 0.05, "in_time": 0, "out_time": 0}
    word_by_word = {"piece": "word", "one_at_a_time": True, **timing}
    sample = {"start": 0.1, "labels": {"style": word_by_word}}

    said = fails("edit", "making-of", 1, json.dumps(sample | {"steps": True}))
    assert "labels.style: one_at_a_time has nothing to swap" in said

    pmag("edit", "making-of", 1, json.dumps(sample))


def test_an_edit_that_leaves_no_room_for_the_last_step_is_refused(two_shots):
    pmag("edit", "grade", "--clip", 1, "--warmth", 0.2)
    zone = {"grade": GREYED, "shape": a_shape()}
    pmag("edit", "zones", 1, json.dumps([zone]))
    sample = {"start": 0.1, "every": 0.2, "steps": True}
    pmag("edit", "making-of", 1, json.dumps(sample))
    said = fails("edit", "zones", 1, json.dumps([zone, zone]))
    assert "pmag edit making-of 1 null" in said
    assert "set every to at most 0.11," in said
    pmag("edit", "zones", 1, "[]")
    assert "no grade and no zone" in fails("edit", "grade", "--clip", 1, "--reset")


def test_a_long_lead_shows_every_outline_from_the_step_before():
    mask = a_zone(shape=a_shape())
    given = made(start=0.2, every=0.5, outlines={"lead": 9})
    assert [
        each[:3] for each in timed(making_of.uses(given, [mask, mask], 0, 2, 10))
    ] == [
        ("trace", 0.2, 0.7),
        ("trace", 0.7, 1.2),
    ]


def test_a_making_of_that_stopped_fitting_does_not_block_other_edits(
    two_shots, monkeypatch
):
    pmag("edit", "grade", "--clip", 1, "--warmth", 0.2)
    pmag("edit", "making-of", 1, json.dumps({"start": 0.1, "steps": True}))
    monkeypatch.setattr(
        making_of, "refusal", lambda shot, *rest: shot.making_of and "no"
    )
    pmag("edit", "move", 2, "--to", 1)
    assert load_revision(two_shots).clips[1].making_of
