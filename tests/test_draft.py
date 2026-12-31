import json
from pathlib import Path

import numpy as np
import pytest
import test_transitions
from helpers import build_two_shots, fails, pmag
from test_cutouts import finder_finds, follower_keeps_the_first_outline
from typer.testing import CliRunner

from pocketmagpie import cli, draft, sheets
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.cutout_checks import set_check
from pocketmagpie.notes import set_brief
from pocketmagpie.state import Busy

trip = test_transitions.trip
folder = test_transitions.folder


@pytest.fixture
def two_shots(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    return folder


def middle_of(picture):
    matte = np.zeros_like(picture)
    height, width = matte.shape
    matte[height // 4 : 3 * height // 4, width // 4 : 3 * width // 4] = True
    return [(np.packbits(matte), True)]


@pytest.fixture
def finder(monkeypatch):
    follower_keeps_the_first_outline(monkeypatch)
    return finder_finds(monkeypatch, middle_of)


def edit_with_a_new_cut_out():
    piece = {"at": [0.5, 0.5], "lands": 0.3, "of": "people"}
    inset = {
        "clip": "c002",
        "in": 0.5,
        "from": 0.2,
        "to": 0.8,
        "freeze": True,
        "window": True,
        "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1},
        "matte": {"matte": "subject", "settings": {"pieces": [piece]}},
    }
    clips = [
        {"clip": "c001", "in": 1, "until": 0.5},
        {"clip": "c002", "in": 0.5, "until": 1.1},
    ]
    return json.dumps({"clips": clips, "insets": [inset]})


def test_a_draft_builds_reviews_and_gives_each_new_cut_out_for_a_look(folder, finder):
    made = pmag("draft", edit_with_a_new_cut_out(), "--rough")

    assert made["build"]["revision"] == 2
    assert set(made["build"]) == {"revision", "warnings", "cells", "opens"}
    [cutout] = made["cutouts"]
    assert (cutout["clip"], cutout["of"], cutout["at"]) == (
        "c002",
        "people",
        [0.5, 0.5],
    )
    assert cutout["empty_share"] == 0 and "jump" in cutout
    assert Path(cutout["sheet"]).exists()
    assert made["review"]["revision"] == "2a"
    assert Path(made["review"]["video"]).exists()
    places = made["vet"]["places"]
    assert places and all(Path(each["sheet"]).exists() for each in places)
    assert made["vet"].keys() == {"places", "left"}
    assert "nobody has checked" in fails("render", "--draft")
    assert "nobody has checked" in fails("render", "--final")

    set_check(folder, cutout["id"], True, "the box", "all of it")
    again = pmag("draft", "--rough")

    assert again["build"] is None and again["cutouts"] == []
    assert again["review"]["revision"] == "2a"


def test_a_draft_takes_changes_and_prints_what_its_parts_print(two_shots, finder):
    changes = json.dumps([{"set": "clips/2/until", "to": 1.2}])

    result = CliRunner().invoke(app, ["draft", "--changes", changes])

    assert result.exit_code == 0, result.stderr
    assert "Revision 3: 2 clips, 1.2 s." in result.stdout
    assert "Revision 3a, 1.20 s" in result.stdout
    assert "c1 0.50 s" in result.stdout
    result = CliRunner().invoke(app, ["draft", edit_with_a_new_cut_out()])
    assert result.exit_code == 0, result.stderr
    assert "pmag check-cutout " in result.stdout
    assert "Cut-out of c002" in result.stdout


def test_a_draft_that_cannot_be_finished_says_that_its_revision_is_saved(
    two_shots, finder
):
    [cutout] = pmag("draft", edit_with_a_new_cut_out(), "--rough")["cutouts"]
    set_check(two_shots, cutout["id"], False, "the box", "half of it")

    changes = '[{"set": "clips/2/until", "to": 1.2}]'
    refusal = fails("draft", "--rough", "--changes", changes)

    assert "Revision 4 is saved, but its draft isn't finished: " in refusal
    assert "was judged bad: half of it" in refusal


def test_a_draft_is_given_when_another_render_keeps_vet_from_drawing(
    two_shots, finder, monkeypatch
):
    def taken(*_):
        raise Busy("Another render is running")

    monkeypatch.setattr(sheets, "render_lock", taken)

    drafted = pmag("draft", edit_with_a_new_cut_out(), "--rough")

    assert drafted["build"]["revision"] == 3
    assert drafted["vet"]["left"] == 1
    assert drafted["vet"]["places"]


def test_a_draft_leaves_out_the_edit_that_build_prints(two_shots, monkeypatch):
    of_the_edit = {"shots", "effects", "insets", "mix", "sounds"}
    of_the_song = {"song_start", "song_delay"}

    monkeypatch.setenv("PMAG_ACTOR", "you-ui")
    set_brief(two_shots, {"mood": "calm"})
    monkeypatch.delenv("PMAG_ACTOR")

    built = pmag("build", CliRunner().invoke(app, ["build"]).stdout, "--dry-run")
    drafted = pmag("draft")["review"]
    packed = pmag("review-pack")

    assert built["brief_waiting"] == drafted["brief_waiting"] == ["mood"]
    assert of_the_edit | of_the_song <= set(packed)
    assert set(drafted) == set(packed) - of_the_edit - of_the_song
    assert not {f"review.{name}" for name in of_the_edit} & set(cli.DRAFT_LISTS)


def test_the_pages_of_a_draft_are_cut_from_one_answer_without_building_again(
    two_shots, monkeypatch
):
    monkeypatch.setattr(cli, "PAGE_LIMIT", 100)
    edit = json.loads(CliRunner().invoke(app, ["build"]).stdout)

    first = pmag("draft", json.dumps(edit))

    assert first["pages"] > 1
    refused = fails("draft", json.dumps(edit), "--page", "2")
    assert "without the edit" in refused
    pages = [first] + [pmag("draft", "--page", n) for n in range(2, first["pages"] + 1)]
    assert [page["pages"] for page in pages] == [first["pages"]] * len(pages)
    assert [page["build"]["revision"] for page in pages] == [2] * len(pages)
    assert len([cut for page in pages for cut in page["review"]["cuts"]]) == 1


def set_draft_close_ups(value):
    pmag("set-folder", f"checks.draft_close_ups={value}")


def draw_no_close_ups(*_, **__):
    raise AssertionError("pmag draft drew close-up sheets")


def test_a_draft_without_close_ups_gives_no_vet_and_draws_none(two_shots, monkeypatch):
    set_draft_close_ups("false")
    monkeypatch.setattr(draft, "vet_sheets", draw_no_close_ups)
    monkeypatch.setattr(cli, "PAGE_LIMIT", 100)

    first = pmag("draft")
    second = pmag("draft", "--page", "2")
    printed = CliRunner().invoke(app, ["draft"])

    assert first["pages"] > 1
    assert "vet" not in first and "vet" not in second
    assert "review" in first and first["next"]
    assert printed.exit_code == 0, printed.stderr
    assert "Revision 2a" in printed.stdout


def test_a_rough_draft_without_close_ups_does_not_count_as_one_to_judge(two_shots):
    set_draft_close_ups("false")

    pmag("draft", "--rough")
    after_rough = draft._had_a_draft_to_judge(two_shots)
    pmag("draft")
    pmag("draft", "--rough")

    assert not after_rough
    assert draft._had_a_draft_to_judge(two_shots)


@pytest.mark.parametrize("page", [(), ("--page", "2")], ids=["next draft", "page 2"])
def test_close_ups_turned_on_again_come_back(two_shots, finder, monkeypatch, page):
    set_draft_close_ups("false")
    pmag("draft", edit_with_a_new_cut_out(), "--rough")
    set_draft_close_ups("true")
    if page:
        monkeypatch.setattr(cli, "PAGE_LIMIT", 100)

    shown = pmag("draft", "--rough", *page)

    assert "vet" in shown
    if not page:
        assert all(Path(each["sheet"]).exists() for each in shown["vet"]["places"])


def test_build_takes_changes_to_the_printed_edit_but_not_with_a_whole_edit(two_shots):
    changes = '[{"set": "clips/2/until", "to": 1.2}]'
    edit = CliRunner().invoke(app, ["build"]).stdout

    tried = pmag("build", "--changes", changes, "--dry-run")
    made = pmag("build", "--changes", changes)

    assert (tried["revision"], tried["length"]) == (None, 1.2)
    assert (made["revision"], made["length"]) == (3, 1.2)
    assert "give one of them" in fails("build", edit, "--changes", changes)
    assert "give one of them" in fails("draft", edit, "--changes", changes)


def test_claude_is_refused_until_it_has_read_what_the_user_changed(
    two_shots, monkeypatch
):
    def be(session):
        monkeypatch.setenv("PMAG_ACTOR", "claude" if session else "you-ui")
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", session)

    def until(seconds):
        return ("--changes", json.dumps([{"set": "clips/2/until", "to": seconds}]))

    def state():
        return [
            (two_shots.artifacts / name).read_text()
            for name in ("edits/head.json", "project.json", "history.jsonl")
        ]

    def refused(*command):
        before = state()
        said = fails(*command)
        assert "The user changed the edit since you read it" in said, said
        assert state() == before

    be("")
    pmag("build", *until(1.2))
    be("first")
    pmag("build", *until(1.3))
    be("")
    pmag("build", *until(1.2))

    be("first")
    refused("build", *until(1.3))
    refused("build", *until(1.3), "--dry-run")
    refused("draft", *until(1.3))
    refused("edit", "move", "2", "--to", "1")
    refused("edit", "undo")
    refused("edit", "fork", "b")
    refused("set", "pacing.mid=2 bars")
    refused("assemble")

    be("second")
    pmag("build", "--outline")
    pmag("build", *until(1.25))
    be("first")
    refused("build", *until(1.4))
    CliRunner().invoke(app, ["build"])
    pmag("build", *until(1.4))
    pmag("edit", "move", "2", "--to", "1")

    be("")
    pmag("set", "formats=square")
    here = load_revision(two_shots).revision
    pmag("edit", "undo")
    pmag("edit", "restore", here)
    be("first")
    pmag("edit", "grade", "--warmth", 0.1)

    grain = [{"effect": "grain", "from": 0, "to": 1}]
    for change in (
        ("edit", "grade", "--warmth", 0.2),
        ("build", "--changes", json.dumps([{"set": "effects", "to": grain}])),
    ):
        be("")
        pmag(*change)
        be("first")
        refused("edit", "undo")
        CliRunner().invoke(app, ["build"])

    be("")
    CliRunner().invoke(app, ["build"])
    pmag("edit", "restore", "3")
    be("first")
    refused("edit", "move", "2", "--to", "1")
    be("second")
    pmag("build", "--outline")
    be("after-clear")
    refused("edit", "move", "2", "--to", "1")
    pmag("build", "--outline")
    pmag("edit", "move", "2", "--to", "1")
