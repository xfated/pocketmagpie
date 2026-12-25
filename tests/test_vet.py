import contextlib
import json
from concurrent.futures import ThreadPoolExecutor
from itertools import count

import cv2
import map_data
import numpy as np
import pytest
import test_transitions
from helpers import build_two_shots, fails, pmag
from typer.testing import CliRunner

from pocketmagpie import beat_cuts, effects, health, sheets, state
from pocketmagpie import draft as drafting
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.draft import make_draft
from pocketmagpie.presets import change_folder
from pocketmagpie.render import render, render_step
from pocketmagpie.sheets import changed_box, parts_to_show
from pocketmagpie.song import load_song
from pocketmagpie.state import locked
from pocketmagpie.vet import vetted

CUT = {"transition": "cut"}

trip = test_transitions.trip
folder = test_transitions.folder
two_shots = test_transitions.two_shots


def mix(length=0.2):
    return {"transition": "mix", "length": length}


def white_box(start, end, **settings):
    wipe = {"matte": "wipe", "settings": {"angle": 0.0}}
    box = {"colour": "white", "x": 0.5, "y": 0.5, "width": 0.3, "height": 0.2}
    settings = box | {"mask": wipe} | settings
    return {"effect": "flat", "from": start, "to": end, "settings": settings}


def add_effects(*effects):
    edit = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    pmag("build", json.dumps(edit | {"effects": list(effects)}))


def dip(colour):
    return {"transition": "dip", "length": 0.2, "settings": {"colour": colour}}


def three_shots(
    folder, monkeypatch, first=0.3, second_in=1.0, then=CUT, box=True, over_the_cut=None
):
    build_two_shots(folder, monkeypatch)
    moved = first - 0.3
    plan = [
        {"clip": "c001", "in": 0, "until": first},
        {"clip": "c001", "in": second_in, "until": 0.8 + moved, "then": then},
        {"clip": "c002", "in": 0.5, "until": 1.4 + moved},
    ]
    opening = [
        {"at": 0.9 + moved, "value": 0.5},
        {"at": 1.1 + moved, "value": 1.0},
    ]
    effects = [white_box(0.9 + moved, 1.2 + moved, opacity=opening)] if box else []
    if over_the_cut:
        effects.append(white_box(0.7, 0.9, mask=None, colour=over_the_cut))
    pmag("build", json.dumps({"clips": plan, "effects": effects}))


def beat_on_every_tenth(folder, monkeypatch):
    tune = load_song(folder)
    tune.beats = [number / 10 for number in range(40)]
    tune.save(folder.artifacts / "beats.json")
    monkeypatch.setattr(beat_cuts, "hits_in_reel", lambda folder, song: [])


def places(folder):
    return {each.place.id: each for each in vetted(folder)}


def judged(folder):
    return {id for id, each in places(folder).items() if each.verdict}


@pytest.mark.parametrize(
    ("then", "border", "frames"),
    [(CUT, "c1", [14, 15]), (mix(), "t1", [11, 13, 14, 16, 18])],
)
def test_the_places_of_a_cut_and_their_frames(
    folder, monkeypatch, then, border, frames
):
    two_shots(folder, monkeypatch, then)
    add_effects(white_box(0.7, 1.0))

    found = places(folder)

    assert list(found) == ["start", border, "e1", "end"]
    assert found[border].place.frames == frames
    assert found["e1"].place.frames == [21, 24, 26, 29]
    assert found["end"].place.frames == [32]


def test_a_verdict_stays_with_a_place_that_moves_along_the_reel(folder, monkeypatch):
    beat_on_every_tenth(folder, monkeypatch)
    three_shots(folder, monkeypatch)
    pmag("vet")
    pmag("vet", "c2, e1", "good", "--seen", "whole and steady")

    three_shots(folder, monkeypatch, first=0.5)

    assert judged(folder) == {"c2", "e1"}


@pytest.mark.parametrize(
    ("before", "after", "place"),
    [
        ({}, {"second_in": 1.2}, "c2"),
        ({"then": dip("white")}, {"then": dip("black")}, "t2"),
        ({"over_the_cut": "white"}, {"over_the_cut": "black"}, "c2"),
    ],
    ids=["shot", "transition", "effect"],
)
def test_a_verdict_dies_with_a_change_of_what_shows(
    folder, monkeypatch, before, after, place
):
    three_shots(folder, monkeypatch, box=False, **before)
    pmag("vet")
    pmag("vet", place, "good", "--seen", "whole and steady")
    assert judged(folder) == {place}

    three_shots(folder, monkeypatch, box=False, **after)

    assert place in places(folder) and not judged(folder)


def test_vet_crops_to_what_an_effect_changes_and_keeps_that_draft_out_of_sight(
    folder, monkeypatch
):
    two_shots(folder, monkeypatch, CUT)
    add_effects(white_box(0.6, 1.0))
    crops = []

    def spy(boxes, width, height):
        crops.append(((width, height), parts_to_show(boxes, width, height)))
        return crops[-1][1]

    monkeypatch.setattr(sheets, "parts_to_show", spy)
    revision = load_revision(folder).revision

    shown = pmag("vet")

    [((width, height), [(left, top, right, bottom)])] = crops
    assert 0.25 * width < left <= 0.35 * width and 0.65 * width <= right < 0.75 * width
    assert (
        0.34 * height < top <= 0.4 * height and 0.6 * height <= bottom < 0.66 * height
    )
    assert [place["id"] for place in shown["places"]] == ["start", "c1", "e1", "end"]
    assert set(shown["places"][1]) >= {"off_by", "off_hit", "sheet"}
    assert len(shown["sheets"]) == 2
    assert load_revision(folder).revision == revision
    assert len(list((folder.output).glob("*.mp4"))) == 1


def test_vet_says_when_an_effect_shows_nothing_and_shows_judged_places_only_if_asked(
    folder, monkeypatch
):
    two_shots(folder, monkeypatch, CUT)
    add_effects(white_box(0.6, 1.0, opacity=0))
    pmag("vet")
    pmag("vet", "start,c1,end", "good", "--seen", "whole")

    [place] = pmag("vet")["places"]

    assert "shows nothing" in place["what"]
    assert len(pmag("vet", "--all")["places"]) == 4


def test_a_changed_box_leaves_out_specks_and_grows_and_splits_a_whole_picture():
    before = np.zeros((200, 100, 3), np.uint8)
    after = before.copy()
    after[50:70, 20:40] = 200
    after[150:152, 80:82] = 255
    after[:, :, 0] += 8

    box = changed_box(before, after)

    assert box == pytest.approx((20, 50, 40, 70), abs=1)
    [(left, top, right, bottom)] = parts_to_show([box], 100, 200)
    assert (right - left, bottom - top) == pytest.approx((28, 28), abs=3)
    assert parts_to_show([(0, 10, 100, 190)], 100, 200) == [
        (0, 0, 100, 100),
        (0, 100, 100, 200),
    ]


def test_the_review_pack_names_places_not_vetted_and_judged_bad(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    pmag("vet")
    pmag("vet", "c1", "bad", "--seen", "a flash of white")

    pack = pmag("review-pack")
    unseen, bad = pack["to_fix"]
    assert [each["what"] for each in pack["optional_notes"]] == ["no_look"]
    assert bad == {
        "what": "vetted_bad",
        "at": 0.5,
        "shots": [1, 2],
        "detail": "c1 was judged bad: a flash of white",
    }
    assert (
        unseen["detail"] == "2 places nobody has looked at: start, end. Run pmag vet."
    )


def test_a_verdict_on_an_id_that_is_not_in_the_edit_saves_nothing(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)

    result = CliRunner().invoke(app, ["vet", "c1,t1", "good", "--seen", "fine"])

    assert "Not in the current edit: t1" in result.stderr
    assert not judged(folder)


def test_a_look_over_the_whole_reel_keeps_verdicts_when_an_early_shot_is_trimmed(
    folder, monkeypatch
):
    def grain(end):
        return {"effect": "grain", "from": 0, "to": end, "settings": {}}

    beat_on_every_tenth(folder, monkeypatch)
    three_shots(folder, monkeypatch, box=False)
    add_effects(grain(1.4))
    pmag("vet")
    pmag("vet", "c2,end", "good", "--seen", "whole and steady")

    three_shots(folder, monkeypatch, first=0.2, box=False)
    add_effects(grain(1.3))

    assert judged(folder) == {"c2", "end"}


def test_a_verdict_on_a_place_not_shown_as_it_is_now_is_refused(folder, monkeypatch):
    three_shots(folder, monkeypatch, box=False)
    pmag("vet")
    three_shots(folder, monkeypatch, second_in=1.2, box=False)

    result = CliRunner().invoke(app, ["vet", "start,c2", "good", "--seen", "fine"])

    assert "c2 has changed since you looked. Fix: pmag vet" in result.stderr
    assert not judged(folder)


@pytest.mark.parametrize(
    ("effect", "settings"),
    [
        ("flat", {"mask": None}),
        ("grain", {"mask": {"matte": "noise"}}),
        ("fade", {"way": "out"}),
        ("step", {}),
    ],
    ids=["drawn", "masked", "over its span", "by the reel's frames"],
)
def test_what_can_look_different_after_its_times_change_is_judged_again(
    folder, monkeypatch, effect, settings
):
    def over_the_reel(end):
        if effect == "flat":
            return white_box(0, end, **settings)
        return {"effect": effect, "from": 0, "to": end, "settings": settings}

    beat_on_every_tenth(folder, monkeypatch)
    three_shots(folder, monkeypatch, box=False)
    add_effects(over_the_reel(1.4))
    pmag("vet")
    pmag("vet", "c2", "good", "--seen", "whole and steady")
    assert "c2" in judged(folder)

    three_shots(folder, monkeypatch, first=0.2, box=False)
    add_effects(over_the_reel(1.3))

    assert "c2" not in judged(folder)


def test_what_draws_on_the_picture_is_a_place_and_a_look_is_not(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    looks = ["glow", "lens", "tape", "halftone", "rays", "mirror", "vignette"]
    drawn = ["flare", "gate", "map"]
    map_data.install(monkeypatch)
    add_effects(
        white_box(0.6, 1.0, mask=None),
        *(
            {
                "effect": name,
                "from": 0,
                "to": 1,
                "settings": {"show": ["Japan"]}
                if name == "map"
                else effects.find(name).examples[0],
            }
            for name in [*drawn, *looks]
        ),
    )

    whats = [each.place.what for each in vetted(folder) if each.place.kind == "drawn"]

    assert sorted(whats) == [
        f"effect {name}" for name in ["flare", "flat", "gate", "map"]
    ]


def add_to_the_edit(**more):
    edit = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    pmag("build", json.dumps(edit | more))


def test_collages_and_insets_with_no_matte_are_places(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    box = {"x": 0.5, "y": 0.5, "width": 0.5, "height": 0.5}
    inset = {"clip": "c002", "in": 0.5, "from": 0, "to": 0.4, "box": box}
    cells = [
        {"clip": "c002", "in": 0.5, "column": column, "row": 1, "lands": lands}
        for column, lands in [(1, 0.6), (2, 0.8)]
    ]
    collage = {"from": 0.6, "to": 1.0, "columns": 2, "rows": 1, "cells": cells}
    add_to_the_edit(insets=[inset], collages=[collage])

    shown = {place["id"]: place for place in pmag("vet")["places"]}

    assert [shown["i1"]["kind"], shown["g1"]["kind"]] == ["inset", "collage"]
    assert places(folder)["g1"].place.frames == [18, 24]


def test_a_verdict_dies_when_the_cut_out_settings_change_under_a_trace(
    folder, monkeypatch
):
    two_shots(folder, monkeypatch, CUT)
    around = {"at": [0.5, 0.5]}
    add_effects(
        {"effect": "trace", "from": 0.6, "to": 1.0, "settings": {"around": around}}
    )
    before = places(folder)["e1"].fingerprint

    pmag("set-folder", "cutouts.follow=0.5")

    assert places(folder)["e1"].fingerprint != before


def test_a_cut_that_slides_off_the_beat_is_judged_again(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    pmag("vet")
    pmag("vet", "start, c1", "good", "--seen", "whole and steady")

    pmag("set", "song.start=0.2")

    assert judged(folder) == {"start"}


def test_each_shape_of_the_edit_is_vetted_for_itself(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    pmag("set", "formats=reels_vertical,feed_portrait")

    shown = pmag("vet")
    pmag("vet", "c1@feed_portrait", "good", "--seen", "whole and steady")

    named = {place["id"]: place["format"] for place in shown["places"]}
    assert named["c1@reels_vertical"] == "reels_vertical"
    assert named["c1@feed_portrait"] == "feed_portrait"
    assert len(named) == 6
    assert judged(folder) == {"c1@feed_portrait"}


def test_the_stills_of_a_sheet_stand_on_grey(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)

    [sheet] = pmag("vet")["sheets"]

    picture = cv2.imread(sheet)
    assert picture[-1, -1] == pytest.approx([128] * 3, abs=4)


def test_the_stills_that_vet_compares_need_memory(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    add_effects(white_box(0.6, 1.0))
    pmag("vet")
    add_effects(white_box(0.6, 0.9))
    asked = []

    def short_after_the_draft(settings):
        asked.append(settings)
        if len(asked) > 1:
            raise health.ShortOfMemory("short of memory")

    monkeypatch.setattr(health, "require_room", short_after_the_draft)

    result = CliRunner().invoke(app, ["vet", "--all"])

    assert "short of memory" in result.stderr


@pytest.mark.parametrize(
    ("start", "end", "other_shot"),
    [(0.4, 0.5, 1), (0.5, 0.6, 0)],
    ids=["the shot after shows through", "the shot before shows through"],
)
def test_a_verdict_over_part_of_a_mix_dies_with_a_change_of_the_other_shot(
    folder, monkeypatch, start, end, other_shot
):
    two_shots(folder, monkeypatch, mix())
    add_effects(white_box(start, end))
    before = places(folder)["e1"].fingerprint
    edit = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    edit["clips"][other_shot]["in"] += 0.2

    pmag("build", json.dumps(edit))

    assert places(folder)["e1"].fingerprint != before


@pytest.mark.parametrize("differs", ["mode", "clips", "insets", "collages"])
def test_formats_of_one_shape_that_frame_differently_are_vetted_apart(
    folder, monkeypatch, differs
):
    two_shots(folder, monkeypatch, CUT)
    story = {"size": "360x640", "fps": 30, "bitrate_mbps": 8, "max_upscale": 4}
    if differs == "mode":
        story["mode"] = "fit"
    change_folder(folder, {"presets": {"formats": {"story": story}}})
    pmag("set", "formats=reels_vertical,story")
    crops = {"crops": {"story": {"x": 0.1}}}
    box = {"x": 0.5, "y": 0.5, "width": 0.5, "height": 0.5}
    inset = {"clip": "c002", "in": 0.5, "from": 0, "to": 0.4, "box": box}
    cell = {"clip": "c002", "in": 0.5, "column": 1, "row": 1, "lands": 0.6}
    collage = {"from": 0.6, "to": 1.0, "columns": 1, "rows": 1, "cells": [cell]}
    edit = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    if differs == "clips":
        edit["clips"][0] |= crops
    if differs == "insets":
        edit["insets"] = [inset | crops]
    if differs == "collages":
        edit["collages"] = [collage | {"cells": [cell | crops]}]

    pmag("build", json.dumps(edit))

    assert {"c1@reels_vertical", "c1@story"} <= set(places(folder))


@pytest.mark.parametrize(
    ("lag", "kept"), [(0.3, True), (0.03, False)], ids=["far", "near"]
)
def test_only_a_hit_near_a_cut_is_part_of_its_verdict(folder, monkeypatch, lag, kept):
    two_shots(folder, monkeypatch, CUT)
    monkeypatch.setattr(beat_cuts, "hits_in_reel", lambda folder, song: [1.5])
    before = places(folder)["c1"].fingerprint

    monkeypatch.setattr(beat_cuts, "hits_in_reel", lambda folder, song: [0.5 + lag])

    assert (places(folder)["c1"].fingerprint == before) == kept


def test_a_render_says_what_is_not_checked_yet_and_what_was_judged_bad(
    folder, monkeypatch
):
    two_shots(folder, monkeypatch, CUT)
    assert pmag("render")["vetting"] == {"places": 3, "not_vetted": 3, "bad": 0}
    pmag("vet")
    pmag("vet", "c1", "bad", "--seen", "a flash of white")

    said = CliRunner().invoke(app, ["render"]).stdout.splitlines()

    assert "Not checked yet: 2 of 3 places. Next: pmag vet" in said
    assert "Judged bad: 1 place. Next: pmag review-pack" in said
    pmag("vet", "start,c1,end", "good", "--seen", "whole")
    said = CliRunner().invoke(app, ["render"]).stdout
    assert "Not checked" not in said and "Judged bad" not in said


def test_a_second_vet_draws_only_the_places_that_changed(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    hidden = white_box(0.1, 0.3, opacity=0.0)
    add_effects(hidden, white_box(0.6, 1.0))
    first = pmag("vet")
    drawn = drawn_places(monkeypatch)

    again = pmag("vet")
    unchanged = list(drawn)
    add_effects(hidden, white_box(0.6, 1.0, height=0.4))
    pmag("vet")

    assert again == first
    assert unchanged == []
    assert drawn == ["e2"]


def two_boxes(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    add_effects(white_box(0.1, 0.4), white_box(0.6, 1.0))


def no_time_left(monkeypatch):
    later_every_time = count(step=10_000).__next__
    monkeypatch.setattr(sheets, "monotonic", later_every_time)
    monkeypatch.setattr(drafting, "monotonic", later_every_time)


def drawn_places(monkeypatch):
    drawn = []
    draw = sheets._draw_pair_sheet
    monkeypatch.setattr(
        sheets,
        "_draw_pair_sheet",
        lambda *given: drawn.append(given[-1].place.id) or draw(*given),
    )
    return drawn


def test_vet_out_of_time_says_what_is_left_and_gets_further_each_call(
    folder, monkeypatch
):
    two_shots(folder, monkeypatch, CUT)
    boxes = [(0.1, 0.3), (0.3, 0.5), (0.6, 1.0)]
    add_effects(*(white_box(*box) for box in boxes))
    no_time_left(monkeypatch)

    first = pmag("vet")
    refused = fails("vet", "e3", "good", "--seen", "whole")
    second = CliRunner().invoke(app, ["vet"]).stdout
    third = pmag("vet")

    assert [each["id"] for each in first["places"]] == ["start", "e1", "c1", "end"]
    assert first["left"] == 2 and "e3" in refused
    assert "1 place is left. Run pmag vet again." in second
    assert third["left"] == 0 and len(third["places"]) == 6


def test_later_pages_of_a_draft_draw_no_more_places(folder, monkeypatch):
    two_boxes(folder, monkeypatch)
    no_time_left(monkeypatch)
    drawn = drawn_places(monkeypatch)

    first = pmag("draft", "--rough")
    second = make_draft(folder, None, None, [], page=2, rough=True).vet

    assert drawn == ["e1"]
    assert first["vet"]["left"] == second.left == 1


def test_a_place_that_moves_or_gets_another_number_is_not_drawn_again(
    folder, monkeypatch
):
    three_shots(folder, monkeypatch)
    pmag("vet")
    drawn = drawn_places(monkeypatch)

    three_shots(folder, monkeypatch, first=0.5)
    moved = json.loads(CliRunner().invoke(app, ["build"]).stdout)["effects"]
    add_effects(white_box(0.0, 0.2), *moved)
    shown = pmag("vet")

    assert drawn == ["e1"]
    assert {"e1", "e2"} <= {each["id"] for each in shown["places"]}


def test_a_draft_after_a_change_leaves_what_the_last_draft_left(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    add_effects(white_box(0.1, 0.3), white_box(0.3, 0.5), white_box(0.6, 1.0))
    no_time_left(monkeypatch)
    drawn = drawn_places(monkeypatch)
    pmag("draft", "--rough")

    last = [{"set": "effects/3/settings/width", "to": 0.2}]
    changed_last = pmag("draft", "--rough", "--changes", json.dumps(last))
    first = [{"set": "effects/1/settings/width", "to": 0.2}]
    pmag("build", "--changes", json.dumps(first))
    changed_first = pmag("draft", "--rough")
    assert drawn == ["e1", "e3", "e1"]
    assert changed_last["vet"]["left"] == changed_first["vet"]["left"] == 1

    pmag("vet")
    assert drawn == ["e1", "e3", "e1", "e2"]


def test_a_draft_without_a_change_draws_what_the_last_draft_left(folder, monkeypatch):
    two_boxes(folder, monkeypatch)
    no_time_left(monkeypatch)
    drawn = drawn_places(monkeypatch)

    pmag("draft", "--rough")
    second = pmag("draft", "--rough")

    assert drawn == ["e1", "e2"]
    assert second["vet"]["left"] == 0


def test_a_render_gets_its_turn_while_vet_is_between_places(folder, monkeypatch):
    two_boxes(folder, monkeypatch)
    pmag("render")
    meanwhile = []
    draw = sheets._draw_pair_sheet

    def render_meanwhile(*given):
        with ThreadPoolExecutor(1) as another:
            another.submit(render, folder, final=False).result()
        meanwhile.append(pmag("status"))
        draw(*given)

    monkeypatch.setattr(sheets, "_draw_pair_sheet", render_meanwhile)

    pmag("vet")

    assert [status["vetting"] for status in meanwhile] == [True, True]
    assert "vetting" not in pmag("status")


def test_vet_gives_what_it_drew_when_another_render_takes_over(folder, monkeypatch):
    two_boxes(folder, monkeypatch)
    pmag("render")
    monkeypatch.setattr(state, "PATIENCE", 0.1)
    step = render_step(folder, final=False)
    draw = sheets._draw_pair_sheet

    with ThreadPoolExecutor(1) as another, contextlib.ExitStack() as held:

        def draw_then_lose_the_lock(*given):
            draw(*given)
            lock = locked(step.lock)
            another.submit(lock.__enter__).result()
            held.callback(
                lambda: another.submit(lock.__exit__, None, None, None).result()
            )

        monkeypatch.setattr(sheets, "_draw_pair_sheet", draw_then_lose_the_lock)
        shown = pmag("vet")

    assert shown["left"] == 1
    assert "e1" in [each["id"] for each in shown["places"]]
