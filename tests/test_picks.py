import json

import pytest
from helpers import cut, fails, pmag
from test_moments import make_folder
from typer.testing import CliRunner

from pocketmagpie.assemble import Clip, Head, Revision, last_revision
from pocketmagpie.cli import app
from pocketmagpie.moments import add_moment
from pocketmagpie.picks import waiting_changes
from pocketmagpie.project import ProjectSettings, change_settings, project_settings
from pocketmagpie.state import activities


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "you-terminal")
    return make_folder(tmp_path)


@pytest.fixture
def claude(monkeypatch):
    def become(actor="claude"):
        monkeypatch.setenv("PMAG_ACTOR", actor)

    return become


def rows():
    return {row["clip"]: row for row in pmag("picks", "list")["picks"]}


def ticked():
    return [clip for clip, row in rows().items() if row["ticked"]]


def use_clips(folder, *ids):
    files = {"a.mp4": ids[0], "b.mov": ids[1]}
    library = json.loads((folder.analysis / "library.json").read_text())
    for file in library["files"]:
        file["path"] = next(
            (path for path, id in files.items() if id == file["id"]), file["path"]
        )
    (folder.analysis / "library.json").write_text(json.dumps(library))
    cut(folder, {})
    head = Head(alternative="a", revision=1)
    head.save(folder.artifacts / "edits/head.json")


def test_without_a_cut_the_good_clips_are_ticked(folder):
    add_moment(folder, "c002", 1, 2, "car", "", "A car passes.")
    assert ticked() == ["c002"]
    assert rows()["c002"]["good"]
    pmag("picks", "not-good", "c002")
    pmag("picks", "good", "c003")
    assert ticked() == ["c003"]


def test_with_a_cut_its_clips_are_ticked_until_a_tick_is_saved(folder):
    use_clips(folder, "a", "b")
    assert ticked() == ["c001", "c002"]
    pmag("picks", "tick", "c003")
    pmag("picks", "untick", "c001")
    assert ticked() == ["c002", "c003"]
    assert rows()["c003"]["by"] == "you" and "changed" not in rows()["c003"]


def test_ticking_a_left_out_clip_brings_it_back_and_keeps_the_edit(folder):
    use_clips(folder, "a", "b")
    change_settings(folder, {"exclude_clips": ["c001", "c002"]})
    assert rows()["c001"]["ticked"] is False
    pmag("picks", "tick", "c001")
    assert project_settings(folder).exclude_clips == ["c002"]
    assert last_revision(folder).revision == 1


def test_claude_does_not_change_the_owners_tick_unless_asked(folder, claude):
    pmag("picks", "untick", "c001")
    claude()
    said = fails("picks", "tick", "c002", "c001")
    assert "c001" in said and "--asked" in said and ticked() == []
    pmag("picks", "tick", "c001", "--asked")
    assert rows()["c001"]["changed"] == "added"
    pmag("picks", "untick", "c001")
    assert "changed" not in rows()["c001"] and rows()["c001"]["by"] == "you"
    fails("picks", "tick", "c001")


def test_undo_puts_back_only_what_claude_changed(folder, claude):
    pmag("picks", "tick", "c001", "--part", "1-2")
    claude()
    pmag("picks", "untick", "c001", "--asked")
    pmag("picks", "tick", "c002", "--why", "the toast", "--part", "0.5-1.5")
    assert rows()["c002"]["why"] == "the toast"
    logged = "picks tick c002 --why <text> --part 0.5-1.5 --json"
    assert activities(folder)[-2].command == logged
    claude("you-ui")
    pmag("picks", "tick", "c003")
    assert pmag("picks", "undo") == {"undone": ["c001", "c002"]}
    assert ticked() == ["c001", "c003"]
    assert rows()["c001"]["part"] == [1, 2] and "why" not in rows()["c002"]


def test_a_cleared_tick_is_as_if_never_said_and_keeps_the_good_mark(folder):
    use_clips(folder, "a", "b")
    pmag("picks", "good", "c002")
    pmag("picks", "tick", "c002", "c003", "--asked")
    pmag("picks", "untick", "c001")
    assert pmag("picks", "clear", "c001", "c002", "c003") == {
        "cleared": ["c001", "c002", "c003"]
    }
    assert ticked() == ["c001", "c002"] and rows()["c002"]["good"]
    assert not any("by" in row or "part" in row for row in rows().values())
    saved = json.loads((folder.artifacts / "picks.json").read_text())["picks"]
    assert list(saved) == ["b"]


@pytest.mark.parametrize("claude_changed_it", [False, True])
def test_claude_does_not_clear_the_owners_tick_unless_asked(
    folder, claude, claude_changed_it
):
    pmag("picks", "untick", "c001")
    claude()
    if claude_changed_it:
        pmag("picks", "tick", "c001", "--asked")
    said = fails("picks", "clear", "c002", "c001")
    assert "c001" in said and "--asked" in said
    pmag("picks", "clear", "c001", "--asked")
    assert "by" not in rows()["c001"] and "changed" not in rows()["c001"]


def test_only_a_person_marks_changes_as_seen(folder, claude):
    claude()
    pmag("picks", "tick", "c001")
    fails("picks", "seen")
    claude("you-terminal")
    pmag("picks", "seen")
    assert "changed" not in rows()["c001"]
    assert pmag("picks", "undo") == {"undone": []}


@pytest.mark.parametrize(
    "args",
    [
        ["c009"],
        ["c001", "c002", "--why", "both"],
        ["c001", "--part", "3-99"],
    ],
)
def test_a_tick_that_cannot_be_kept_changes_nothing(folder, args):
    result = CliRunner().invoke(app, ["picks", "tick", *args])
    assert result.exit_code == 1 and ticked() == []


def test_a_note_the_owner_wrote_stays_unless_asked(folder, claude):
    pmag("notes", "set", "c001", "The balloon.")
    claude()
    fails("notes", "set", "c001", "A yellow cloth.")
    fails("notes", "remove", "c001")
    pmag("notes", "set", "c002", "A dog.")
    listed = pmag("notes", "list")["clips"]
    assert [row.get("by") for row in listed] == ["you", "claude", None]
    pmag("notes", "set", "c001", "A red balloon.", "--asked")
    assert pmag("notes", "list")["clips"][0]["by"] == "claude"


def test_saved_results_say_what_the_owner_wrote(folder, claude):
    pmag("notes", "set", "c001", "The balloon.")
    claude()
    assert pmag("watch", "c001", "--results")["owner_says"] == "The balloon."
    assert "owner_says" not in pmag("watch", "c002", "--results")
    summary = pmag("watch", "--results")["clips"]
    assert [row.get("owner_says") for row in summary] == ["The balloon.", None, None]


def build(folder, *files):
    head = Head(alternative="a", revision=2)
    clips = [
        Clip(slot=n, shot=f"s{n}", file=file, **{"in": 0}, out=2, why="")
        for n, file in enumerate(files, 1)
    ]
    Revision(
        **head.model_dump(),
        parent=1,
        command="build",
        settings=ProjectSettings(),
        clips=clips,
    ).save(folder.artifacts / "edits/a/r0002.json")
    head.save(folder.artifacts / "edits/head.json")


def test_after_a_build_ticking_again_keeps_claudes_change(folder, claude):
    use_clips(folder, "a", "b")
    claude()
    pmag("picks", "tick", "c003", "--why", "the view")
    pmag("picks", "untick", "c001")
    build(folder, "b", "c")
    pmag("picks", "tick", "c003", "--part", "1-2")
    pmag("picks", "untick", "c001")
    third = rows()["c003"]
    assert (third["changed"], third["why"], third["part"]) == (
        "added",
        "the view",
        [1, 2],
    )
    assert rows()["c001"]["changed"] == "taken_out"


def test_undo_after_a_build_restores_what_was_ticked(folder, claude):
    use_clips(folder, "a", "b")
    claude()
    pmag("picks", "tick", "c003")
    pmag("picks", "untick", "c001")
    build(folder, "b", "c")
    claude("you-ui")
    pmag("picks", "undo")
    assert ticked() == ["c001", "c002"]


@pytest.mark.parametrize("put_back", ["undo", "untick", "clear"])
def test_taking_back_a_tick_leaves_the_clip_out_again(folder, claude, put_back):
    change_settings(folder, {"exclude_clips": ["c001"]})
    claude()
    pmag("picks", "tick", "c001")
    pmag("picks", put_back, *([] if put_back == "undo" else ["c001"]))
    assert project_settings(folder).exclude_clips == ["c001"]
    assert rows()["c001"]["ticked"] is False and "changed" not in rows()["c001"]


@pytest.mark.parametrize("asked", [[], ["--asked"]], ids=["own", "owners"])
def test_taking_a_change_back_keeps_the_new_part_and_reason(folder, claude, asked):
    use_clips(folder, "a", "b")
    if asked:
        pmag("picks", "tick", "c001")
    claude()
    pmag("picks", "untick", "c001", *asked)
    pmag("picks", "tick", "c001", "--part", "1-2", "--why", "better", *asked)
    row = rows()["c001"]
    assert (row["ticked"], row["part"], row["why"]) == (True, [1, 2], "better")
    assert "changed" not in row


def test_taking_a_change_back_does_not_move_the_owners_part(folder, claude):
    pmag("picks", "tick", "c001", "--part", "1-2")
    claude()
    pmag("picks", "untick", "c001", "--asked")
    assert "--asked" in fails("picks", "tick", "c001", "--part", "2-3")


def test_undo_knows_whose_part_it_puts_back(folder, claude):
    claude()
    pmag("picks", "tick", "c001", "--part", "1-2")
    claude("you-ui")
    pmag("picks", "tick", "c001")
    claude()
    pmag("picks", "untick", "c001", "--asked")
    claude("you-ui")
    pmag("picks", "undo")
    claude()
    pmag("picks", "tick", "c001", "--part", "2-3")
    assert rows()["c001"]["part"] == [2, 3]


def test_claude_does_not_move_the_owners_part_unless_asked(folder, claude):
    pmag("picks", "tick", "c001", "--part", "1-2")
    claude()
    said = fails("picks", "tick", "c001", "--part", "2-3")
    assert "c001" in said and "--asked" in said and rows()["c001"]["part"] == [1, 2]
    pmag("picks", "tick", "c001")
    pmag("picks", "tick", "c001", "--part", "2-3", "--asked")
    pmag("picks", "tick", "c001", "--part", "3-4")
    assert rows()["c001"]["part"] == [3, 4]


def test_a_missing_clip_is_not_a_change_to_look_at(folder, claude):
    claude()
    pmag("picks", "tick", "c003")
    library = json.loads((folder.analysis / "library.json").read_text())
    library["files"][2]["missing"] = True
    (folder.analysis / "library.json").write_text(json.dumps(library))
    assert waiting_changes(folder) == 0
