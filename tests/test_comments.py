import json

import pytest
from typer.testing import CliRunner

from pocketmagpie.assemble import Clip, add_revision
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
from pocketmagpie.state import UserError, open_folder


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
    # Two seconds, then three more at half speed.
    add_revision(folder, None, "build", [clip(1, 0, 2), clip(2, 4, 5.5, 0.5)])
    return folder


def test_a_comment_keeps_its_moment_and_can_be_done_and_opened_again(folder):
    with pytest.raises(UserError, match="from 0 to 5.00"):
        add_comment(folder, "late", 5.1)
    with pytest.raises(UserError, match="Write something"):
        add_comment(folder, "  ", 1)

    made = add_comment(folder, " the sky ", 3.0)
    shown = describe(folder, made)
    assert (shown["text"], shown["revision"]) == ("the sky", 1)
    assert [(c["slot"], c["clip"], c["second"]) for c in shown["clips"]] == [
        (2, None, 4.5)
    ]
    part = add_comment(folder, "both", 1, 5, revision=1)
    assert slots(describe(folder, part)) == [1, 2]
    assert describe(folder, part)["clips"][0]["clip"] == "c001"
    assert slots(describe(folder, add_comment(folder, "the end", 5))) == [2]
    assert slots(describe(folder, add_comment(folder, "first", 1, 2))) == [1]
    with pytest.raises(UserError, match="which revision"):
        add_comment(folder, "x", 1, revision=1, alternative="z")
    with pytest.raises(UserError, match="which revision"):
        add_comment(folder, "x", 1, alternative="b")

    finish_comment(folder, made.id, "Graded it")
    assert comments(folder)[0].done.note == "Graded it"
    reopen_comment(folder, made.id)
    assert comments(folder)[0].done is None
    with pytest.raises(UserError, match="no comment 9"):
        finish_comment(folder, 9, "x")


def test_the_second_of_a_clip_follows_its_speed_ramp(folder):
    ramp = [Key(at=0, value=1), Key(at=2, value=3)]
    add_revision(folder, None, "ramp", [clip(1, 0, 4, ramp)])
    made = add_comment(folder, "faster", 1.0)
    assert describe(folder, made)["clips"][0]["second"] == pytest.approx(1.5)


def test_a_revision_that_cannot_be_read_has_no_clips(folder):
    made = add_comment(folder, "x", 1)
    (project_folder(folder) / "edits/a/r0001.json").write_text("{")
    assert describe(folder, made)["clips"] == []


def test_comments_are_added_and_listed_with_open_ones_first_by_the_cli(folder):
    def pmag(*args):
        return CliRunner().invoke(app, args)

    assert pmag("comment", "--at", "1", "--", "- hold on").exit_code == 0
    assert pmag("comment", "again", "--at", "1", "--to", "3", "--json").exit_code == 0
    refused = pmag("comments", "--done", "1")
    assert refused.exit_code != 0 and "--note" in refused.output
    assert comments(folder)[0].done is None

    pmag("comments", "--done", "1", "--note", "Held")
    listed = json.loads(pmag("comments", "--json").stdout)["comments"]
    assert [(c["id"], c["text"]) for c in listed] == [(2, "again"), (1, "- hold on")]
    assert listed[1]["done"]["note"] == "Held"
    assert pmag("comments", "--reopen", "1").exit_code == 0
    assert comments(folder)[0].done is None
