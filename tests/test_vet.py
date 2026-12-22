import json

import numpy as np
import pytest
import test_transitions
from helpers import build_two_shots, pmag
from typer.testing import CliRunner

from pocketmagpie import effects, sheets
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.sheets import changed_box, parts_to_show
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
    three_shots(folder, monkeypatch)
    pmag("vet")
    pmag("vet", "c2,e1", "good", "--seen", "whole and steady")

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
    assert len(list((folder.state / "renders").glob("*.mp4"))) == 1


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

    bad, unseen = sorted(
        pmag("review-pack")["to_fix"], key=lambda entry: entry["what"] != "vetted_bad"
    )

    assert bad == {
        "what": "vetted_bad",
        "at": 0.5,
        "shots": [1, 2],
        "detail": "c1 was judged bad: a flash of white",
    }
    assert unseen["detail"] == (
        "2 cuts and transitions nobody has looked at: start, end. Run pmag vet."
    )


def test_a_verdict_on_an_id_that_is_not_in_the_edit_saves_nothing(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)

    result = CliRunner().invoke(app, ["vet", "c1,t1", "good", "--seen", "fine"])

    assert "Not in the current edit: t1" in result.stderr
    assert not judged(folder)


def test_drawn_words_and_shapes_are_places_and_looks_are_not(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    box = white_box(0.6, 1.0, mask=None)
    vignette = {"effect": "vignette", "from": 0, "to": 1, "settings": {}}
    add_effects(box, vignette)

    found = places(folder)

    assert list(found) == ["start", "c1", "e1", "end"]
    assert found["e1"].place.what == "effect flat"


def test_a_look_over_the_whole_reel_keeps_verdicts_when_an_early_shot_is_trimmed(
    folder, monkeypatch
):
    def grain(end):
        return {"effect": "grain", "from": 0, "to": end, "settings": {}}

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
    ],
)
def test_what_can_look_different_after_its_times_change_is_judged_again(
    folder, monkeypatch, effect, settings
):
    def over_the_reel(end):
        if effect == "flat":
            use = white_box(0, end, **settings)
        else:
            use = {"effect": effect, "from": 0, "to": end, "settings": settings}
        return use

    three_shots(folder, monkeypatch, box=False)
    add_effects(over_the_reel(1.4))
    pmag("vet")
    pmag("vet", "c2", "good", "--seen", "whole and steady")

    three_shots(folder, monkeypatch, first=0.2, box=False)
    add_effects(over_the_reel(1.3))

    assert judged(folder) == set()


def test_a_drawn_flare_and_border_are_places_and_new_looks_are_not(folder, monkeypatch):
    two_shots(folder, monkeypatch, CUT)
    looks = ["glow", "lens", "tape", "halftone", "rays", "mirror"]
    drawn = ["flare", "gate"]
    add_effects(
        *(
            {
                "effect": name,
                "from": 0,
                "to": 1,
                "settings": effects.find(name).examples[0],
            }
            for name in [*drawn, *looks]
        )
    )

    whats = [each.place.what for each in vetted(folder) if each.place.kind == "masked"]

    assert whats == ["effect flare", "effect gate"]
