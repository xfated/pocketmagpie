import json

import pytest
from typer.testing import CliRunner

from pocketmagpie.assemble import (
    Clip,
    Edit,
    Head,
    add_revision,
    load_revision,
    move_head,
    note_edit,
)
from pocketmagpie.cli import app
from pocketmagpie.comments import (
    add_comment,
    comments,
    describe,
    finish_comment,
    reopen_comment,
)
from pocketmagpie.keys import Key
from pocketmagpie.project import project_folder
from pocketmagpie.scan import File, Library
from pocketmagpie.state import UserError, activities, open_folder


def clip(slot, start, out, speed=1.0):
    return Clip.model_validate(
        {
            "slot": slot,
            "shot": f"s{slot}",
            "file": f"f{slot}",
            "in": start,
            "out": out,
            "speed": speed,
            "why": "",
        }
    )


def slots(shown):
    return [c["slot"] for c in shown["clips"]]


@pytest.fixture
def folder(tmp_path):
    folder = open_folder(tmp_path)
    files = [
        File(id="f1", path="a.mp4", copies=[], kind="video", clip="c001"),
        File(id="f2", path="b.mp4", copies=[], kind="video", clip="c002", missing=True),
    ]
    Library(files=files).save(folder.state / "library.json")
    two_seconds = clip(1, 0, 2)
    three_seconds_at_half_speed = clip(2, 4, 5.5, 0.5)
    add_revision(folder, None, "build", [two_seconds, three_seconds_at_half_speed])
    return folder


def pmag(*args):
    return CliRunner().invoke(app, args)


def test_a_comment_keeps_its_moment_text_and_revision(folder):
    shown = describe(folder, add_comment(folder, " the sky ", 3.0))
    assert (shown["text"], shown["start"], shown["revision"]) == ("the sky", 3.0, 1)


def test_a_moment_says_the_clip_and_second_on_screen(folder):
    shown = describe(folder, add_comment(folder, "the sky", 3.0))
    assert [(c["slot"], c["clip"], c["second"]) for c in shown["clips"]] == [
        (2, None, 4.5)
    ]


def test_a_part_names_every_clip_that_it_covers(folder):
    shown = describe(folder, add_comment(folder, "both", 1, 5))
    assert slots(shown) == [1, 2]
    assert shown["clips"][0]["clip"] == "c001"


def test_the_end_of_the_reel_is_about_the_last_clip(folder):
    assert slots(describe(folder, add_comment(folder, "the end", 5))) == [2]


def test_a_part_that_ends_where_a_clip_starts_is_not_about_that_clip(folder):
    assert slots(describe(folder, add_comment(folder, "first", 1, 2))) == [1]


def test_a_moment_at_zero_is_allowed(folder):
    assert slots(describe(folder, add_comment(folder, "start", 0))) == [1]


def test_a_boundary_made_of_float_sums_still_starts_the_next_clip(folder):
    add_revision(
        folder, None, "small", [clip(1, 0, 0.1), clip(2, 0, 0.2), clip(3, 0, 1)]
    )
    assert slots(describe(folder, add_comment(folder, "x", 0.3))) == [3]
    assert slots(describe(folder, add_comment(folder, "y", 0.1, 0.3))) == [2]


def test_a_moment_past_the_reel_is_refused(folder):
    with pytest.raises(UserError, match="from 0 to 5.00"):
        add_comment(folder, "late", 5.1)


@pytest.mark.parametrize("text", ["  ", "x" * 1001])
def test_text_of_no_use_or_too_long_is_refused(folder, text):
    with pytest.raises(UserError, match="1 to 1,000 characters"):
        add_comment(folder, text, 1)


def test_a_thousand_characters_are_allowed(folder):
    assert len(add_comment(folder, "x" * 1000, 1).text) == 1000


@pytest.mark.parametrize(
    "which", [{"revision": 1, "alternative": "z"}, {"alternative": "b"}]
)
def test_an_unknown_alternative_or_one_without_a_revision_is_refused(folder, which):
    with pytest.raises(UserError, match="which revision"):
        add_comment(folder, "x", 1, **which)


def test_a_comment_on_an_older_revision_is_about_that_revision(folder):
    add_revision(folder, None, "shorter", [clip(1, 0, 1)])
    older = add_comment(folder, "old", 3.0, revision=1)
    assert (older.alternative, older.revision) == ("a", 1)
    assert slots(describe(folder, older)) == [2]
    with pytest.raises(UserError, match="from 0 to 1.00"):
        add_comment(folder, "newer", 3.0)


def test_a_revision_without_an_alternative_is_of_the_alternative_being_watched(folder):
    add_revision(folder, None, "other", [clip(1, 0, 1)], alternative="b")
    made = add_comment(folder, "x", 0.5, revision=1)
    assert (made.alternative, made.revision) == ("b", 1)


def test_a_revision_that_does_not_exist_is_refused_with_a_fix(folder):
    with pytest.raises(UserError, match="no revision 7.*Fix:"):
        add_comment(folder, "x", 1, revision=7)


def test_the_second_of_a_clip_follows_its_speed_ramp(folder):
    ramp = [Key(at=0, value=1), Key(at=2, value=3)]
    add_revision(folder, None, "ramp", [clip(1, 0, 4, ramp)])
    made = add_comment(folder, "faster", 1.0)
    assert describe(folder, made)["clips"][0]["second"] == pytest.approx(1.5)


def test_a_comment_can_be_done_and_opened_again(folder):
    made = add_comment(folder, "the sky", 3.0)
    finish_comment(folder, made.id, "Graded it")
    assert comments(folder)[0].done.note == "Graded it"
    reopen_comment(folder, made.id)
    assert comments(folder)[0].done is None


def test_a_comment_that_is_not_there_cannot_be_finished(folder):
    with pytest.raises(UserError, match="no comment 9"):
        finish_comment(folder, 9, "x")


def test_a_revision_that_cannot_be_read_has_no_clips(folder):
    made = add_comment(folder, "x", 1)
    (project_folder(folder) / "edits/a/r0001.json").write_text("{")
    assert describe(folder, made)["clips"] == []


def test_a_library_that_cannot_be_read_gives_clips_without_ids(folder):
    made = add_comment(folder, "x", 1)
    (folder.state / "library.json").write_text("{")
    assert [(c["slot"], c["clip"]) for c in describe(folder, made)["clips"]] == [
        (1, None)
    ]
    assert pmag("comment", "y", "--at", "1", "--json").exit_code == 0
    assert pmag("comments", "--json").exit_code == 0


def test_a_comment_is_added_and_listed_by_the_cli_with_open_ones_first(folder):
    assert pmag("comment", "--at", "1", "--", "- hold on").exit_code == 0
    assert pmag("comment", "again", "--at", "1", "--to", "3", "--json").exit_code == 0
    pmag("comments", "--done", "1", "--note", "Held")
    listed = json.loads(pmag("comments", "--json").stdout)["comments"]
    assert [(c["id"], c["text"]) for c in listed] == [(2, "again"), (1, "- hold on")]
    assert listed[1]["done"]["note"] == "Held"


def test_a_comment_is_reopened_by_the_cli(folder):
    add_comment(folder, "x", 1)
    pmag("comments", "--done", "1", "--note", "Held")
    assert pmag("comments", "--reopen", "1").exit_code == 0
    assert comments(folder)[0].done is None


def test_done_needs_a_note(folder):
    add_comment(folder, "x", 1)
    refused = pmag("comments", "--done", "1")
    assert refused.exit_code != 0 and "--note" in refused.output
    assert comments(folder)[0].done is None


@pytest.mark.parametrize("text", ["At 51.5072, -0.1276", "At 51\u00b0 north"])
def test_a_comment_that_says_where_a_clip_was_filmed_is_refused_and_not_saved(
    folder, text
):
    refused = pmag("comment", "--at", "1", "--", text)
    assert refused.exit_code != 0 and "where a clip was filmed" in refused.output
    assert comments(folder) == []


def test_a_done_note_that_says_where_a_clip_was_filmed_is_refused(folder):
    add_comment(folder, "x", 1)
    refused = pmag("comments", "--done", "1", "--note", "Moved to 51.5072, -0.1276")
    assert refused.exit_code != 0 and "where a clip was filmed" in refused.output
    assert comments(folder)[0].done is None


def test_a_note_without_done_is_refused(folder):
    refused = pmag("comments", "--note", "Held")
    assert refused.exit_code != 0 and "Fix:" in refused.output


def test_done_and_reopen_together_are_refused(folder):
    add_comment(folder, "x", 1)
    refused = pmag("comments", "--done", "1", "--note", "Held", "--reopen", "1")
    assert refused.exit_code != 0 and "Fix:" in refused.output
    assert comments(folder)[0].done is None


def test_a_comment_without_clips_does_not_name_a_slot(folder):
    add_comment(folder, "x", 1)
    (project_folder(folder) / "edits/a/r0001.json").write_text("{")
    assert "slot" not in pmag("comments").output


def test_the_text_of_a_comment_is_not_logged(folder):
    pmag("comment", "--at", "1", "--", "- the lake house")
    pmag("comments", "--done", "1", "--note", "the lake house")
    assert all("lake" not in line.command for line in activities(folder))


@pytest.fixture
def as_claude(monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")


def edited(folder):
    add_revision(folder, load_revision(folder), "edit", [clip(1, 0, 1)])


def test_claude_marks_a_comment_done_only_after_an_edit_made_since(folder, as_claude):
    add_comment(folder, "shorter", 1)
    refused = pmag("comments", "--done", "1", "--note", "Shorter")
    assert refused.exit_code == 1
    assert "Nothing changed since comment 1" in refused.output
    assert "Fix: make the change with pmag edit or pmag build" in refused.output
    assert comments(folder)[0].done is None
    edited(folder)
    accepted = pmag("comments", "--done", "1", "--note", "Shorter")
    assert accepted.exit_code == 0
    done = comments(folder)[0].done
    assert (done.alternative, done.revision) == ("a", 2)
    assert "Done in revision 2a: Shorter" in accepted.output


def test_claude_cannot_finish_a_comment_by_undoing_back_to_the_watched_revision(
    folder, as_claude
):
    add_comment(folder, "shorter", 1)
    edited(folder)
    watched = load_revision(folder, Head(alternative="a", revision=1))
    move_head(folder, watched)
    note_edit(folder, watched, "edit undo")
    refused = pmag("comments", "--done", "1", "--note", "Shorter")
    assert refused.exit_code == 1 and "Nothing changed" in refused.output
    assert comments(folder)[0].done is None


def test_claude_cannot_finish_a_comment_on_an_older_revision_without_an_edit_since(
    folder, as_claude
):
    add_revision(folder, None, "shorter", [clip(1, 0, 1)])
    add_comment(folder, "old", 1, revision=1)
    refused = pmag("comments", "--done", "1", "--note", "Fixed")
    assert refused.exit_code == 1 and "Nothing changed" in refused.output


def test_claude_cannot_finish_a_comment_when_there_is_no_history(folder, as_claude):
    add_comment(folder, "x", 1)
    (project_folder(folder) / "history.jsonl").unlink()
    refused = pmag("comments", "--done", "1", "--note", "Fixed")
    assert refused.exit_code == 1 and "Nothing changed" in refused.output


@pytest.mark.parametrize("who", ["you-terminal", "you-ui"])
def test_a_person_may_mark_a_comment_done_without_an_edit(folder, monkeypatch, who):
    monkeypatch.setenv("PMAG_ACTOR", who)
    add_comment(folder, "x", 1)
    assert pmag("comments", "--done", "1", "--note", "Won't do").exit_code == 0
    assert comments(folder)[0].done.revision == 1


def test_an_edit_made_at_the_very_moment_of_the_comment_does_not_count(
    folder, as_claude
):
    made = add_comment(folder, "x", 1)
    edited(folder)
    path = project_folder(folder) / "history.jsonl"
    last = Edit.model_validate_json(path.read_text().splitlines()[-1])
    path.unlink()
    last.model_copy(update={"at": made.at}).append(path)
    refused = pmag("comments", "--done", "1", "--note", "Fixed")
    assert refused.exit_code == 1 and "Nothing changed" in refused.output
