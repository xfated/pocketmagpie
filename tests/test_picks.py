import json

import pytest
from helpers import cut, fails, pmag
from test_moments import make_folder
from typer.testing import CliRunner

from pocketmagpie.assemble import Clip, Head, Revision, last_revision, used_parts
from pocketmagpie.cards import scene_summary
from pocketmagpie.cli import app
from pocketmagpie.moments import add_moment
from pocketmagpie.picks import (
    clip_rows,
    follow_swaps,
    pick_gaps,
    strictly,
    tick_scenes,
)
from pocketmagpie.project import ProjectSettings, change_settings, project_settings
from pocketmagpie.proxies import proxy_path
from pocketmagpie.scan import library
from pocketmagpie.scenes import SCENES_VERSION, Changes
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
    use_clips(folder, "a", "b")
    pmag("picks", "untick", "c001", "c002")
    claude()
    said = fails("picks", "tick", "c003", "c001")
    assert "took out c001" in said and "--asked" in said and ticked() == []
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
    assert rows()["c001"]["parts"] == [[1, 2]] and "why" not in rows()["c002"]


def test_a_cleared_tick_is_as_if_never_said_and_keeps_the_good_mark(folder):
    use_clips(folder, "a", "b")
    pmag("picks", "good", "c002")
    pmag("picks", "tick", "c002", "c003", "--asked")
    pmag("picks", "untick", "c001")
    assert pmag("picks", "clear", "c001", "c002", "c003") == {
        "cleared": ["c001", "c002", "c003"]
    }
    assert ticked() == ["c001", "c002"] and rows()["c002"]["good"]
    assert not any("by" in row or "parts" in row for row in rows().values())
    saved = json.loads((folder.artifacts / "picks.json").read_text())["picks"]
    assert list(saved) == ["b"]


@pytest.mark.parametrize("claude_changed_it", [False, True])
def test_claude_does_not_clear_the_owners_tick_unless_asked(
    folder, claude, claude_changed_it
):
    use_clips(folder, "a", "b")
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
        ["c001", "--also"],
        ["c001", "c002", "--part", "1-2"],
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
    assert (third["changed"], third["why"], third["parts"]) == (
        "added",
        "the view",
        [[1, 2]],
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
    assert (row["ticked"], row["parts"], row["why"]) == (True, [[1, 2]], "better")
    assert "changed" not in row


def test_taking_a_change_back_does_not_move_the_owners_part(scenes, claude):
    pmag("picks", "tick", "c001", "--part", "1-2")
    claude()
    pmag("picks", "untick", "c001", "--asked")
    assert "--asked" in fails("picks", "tick", "c001", "--part", "2-3")
    pmag("picks", "tick", "c001")
    assert rows()["c001"]["parts"] == [[1, 2]]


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
    assert rows()["c001"]["parts"] == [[2, 3]]


def test_claude_does_not_move_the_owners_part_unless_asked(folder, claude):
    pmag("picks", "tick", "c001", "--part", "1-2")
    claude()
    said = fails("picks", "tick", "c001", "--part", "2-3")
    assert "c001" in said and "--asked" in said and rows()["c001"]["parts"] == [[1, 2]]
    pmag("picks", "tick", "c001", "--why", "the view")
    assert rows()["c001"]["parts"] == [[1, 2]]
    pmag("picks", "tick", "c001", "--part", "2-3", "--asked")
    pmag("picks", "tick", "c001", "--part", "3-4")
    assert rows()["c001"]["parts"] == [[3, 4]]


def test_a_missing_clip_is_not_a_change_to_look_at(folder, claude):
    claude()
    pmag("picks", "tick", "c003")
    library = json.loads((folder.analysis / "library.json").read_text())
    library["files"][2]["missing"] = True
    (folder.analysis / "library.json").write_text(json.dumps(library))
    found = clip_rows(folder)
    assert all(row.changed is None for row in found["a"].scenes)
    assert "c" not in found


def found_scenes(folder, *cuts, length=40):
    for file in library(folder).files:
        path = folder.state / "cache/scenes"
        path /= f"{proxy_path(folder, file).stem}-{SCENES_VERSION}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        changes = [0.9 if second in cuts else 0.0 for second in range(length)]
        Changes(changes=changes, length=length).save(path)
    stored = library(folder)
    for file in stored.files:
        file.video.duration = length
    stored.save(folder.analysis / "library.json")


@pytest.fixture
def scenes(folder, claude):
    found_scenes(folder, 10, 20, 30)
    return folder


def tiles(folder, clip="a"):
    return [
        (row.parts or True) if row.ticked else False
        for row in clip_rows(folder)[clip].scenes
    ]


def saved(folder, clip="a"):
    return json.loads((folder.artifacts / "picks.json").read_text())["picks"][clip]


def click(folder, start, ticked=True, part=None):
    tick_scenes(folder, {"c001": [(start, start + 10)]}, ticked, part=part)


@pytest.mark.parametrize(
    "before,clicks,parts,shown",
    [
        (
            ["tick"],
            [(10, False)],
            [[0, 10], [20, 40]],
            [True, False, True, True],
        ),
        (
            [],
            [(10, True), (20, True)],
            [[10, 20], [20, 30]],
            [False, True, True, False],
        ),
        (["tick"], [(10, True)], None, [True, True, True, True]),
        (
            ["tick", "--part", "7-13"],
            [],
            [[7, 13]],
            [[(7, 10)], [(10, 13)], False, False],
        ),
        (
            ["tick", "--part", "7-13"],
            [(10, False)],
            [[7, 10]],
            [[(7, 10)], False, False, False],
        ),
        (
            ["tick", "--part", "0-11"],
            [(0, False)],
            None,
            [False, False, False, False],
        ),
        (
            ["tick", "--part", "22-24"],
            [(20, False)],
            None,
            [False, False, False, False],
        ),
        (
            ["tick"],
            [(10, True, (12, 15))],
            [[0, 10], [12, 15], [20, 40]],
            [True, [(12, 15)], True, True],
        ),
        (
            ["tick", "--part", "8-23"],
            [(20, True), (10, False)],
            [[20, 30]],
            [False, False, True, False],
        ),
    ],
    ids=[
        "untick in the middle of a whole clip",
        "tick a neighbour",
        "a whole clip holds its scenes",
        "a part crosses scenes",
        "a crossing part loses one side",
        "a small leftover goes",
        "the last scene leaves nothing saved",
        "trim",
        "a stretch inside another goes",
    ],
)
def test_the_stretches_of_a_clip_follow_each_click(
    scenes, before, clicks, parts, shown
):
    if before:
        pmag("picks", before[0], "c001", *before[1:])
    for click_on in clicks:
        click(scenes, *click_on)
    row = saved(scenes)
    if parts:
        assert row["part"] == (parts if len(parts) > 1 else parts[0])
        assert row["ticked"]
    else:
        assert row["part"] is None
        assert row["ticked"] is (True if any(shown) else None)
    assert tiles(scenes) == shown


def test_the_first_click_keeps_the_scenes_that_the_cut_shows(scenes):
    use_clips(scenes, "a", "b")
    assert tiles(scenes) == [True, False, False, False]
    assert "parts" not in rows()["c001"]
    click(scenes, 20)
    assert saved(scenes)["part"] == [[0, 10], [20, 30]]


def test_the_command_adds_and_takes_out_parts(scenes):
    pmag("picks", "tick", "c001", "--part", "0-10", "--part", "0-10")
    assert saved(scenes)["part"] == [0, 10]
    pmag("picks", "tick", "c001", "--part", "1-2")
    pmag("picks", "tick", "c001", "--also", "--part", "31-36")
    pmag("picks", "tick", "c001", "--also", "--part", "0-5")
    assert rows()["c001"]["parts"] == [[0, 5], [31, 36]]
    pmag("picks", "untick", "c001", "--part", "0-10")
    assert rows()["c001"]["parts"] == [[31, 36]]
    pmag("picks", "tick", "c001", "--part", "0-40")
    assert "parts" not in rows()["c001"] and saved(scenes)["part"] is None


def test_each_scene_has_its_own_star(scenes):
    add_moment(scenes, "c001", 12, 14, "car", "", "A car passes.")
    good = lambda: [row.good for row in clip_rows(scenes)["a"].scenes]
    assert good() == [False, True, False, False] and tiles(scenes)[1] is True
    pmag("picks", "good", "c001", "--part", "30-40")
    assert good() == [False, True, False, True]
    pmag("picks", "not-good", "c001", "--part", "10-20")
    assert good() == [False, False, False, True]
    pmag("picks", "clear", "c001")
    assert good() == [False, False, False, True]
    pmag("picks", "not-good", "c001", "--part", "30-40")
    assert good() == [False] * 4
    pmag("picks", "good", "c001")
    assert good() == [True] * 4 and "good_parts" not in saved(scenes)


def test_claude_does_not_change_the_owners_parts_of_a_clip(scenes, claude):
    pmag("picks", "tick", "c001")
    claude()
    for change in (["untick", "--part", "0-10"], ["tick", "--part", "0-10"]):
        said = fails("picks", change[0], "c001", *change[1:])
        assert "--asked" in said and "chose how much of c001" in said
    pmag("picks", "tick", "c001", "--also", "--part", "0-10")
    pmag("picks", "tick", "c001", "--part", "0-40")
    assert tiles(scenes) == [True] * 4 and "changed" not in rows()["c001"]


def test_each_scene_claude_changed_is_marked_and_undone_by_clip(scenes, claude):
    pmag("picks", "tick", "c001", "--part", "0-10", "--part", "31-36")
    claude()
    changed = lambda: [row.changed for row in clip_rows(scenes)["a"].scenes]
    pmag("picks", "tick", "c001", "--part", "1-9", "--part", "31-36", "--asked")
    assert changed() == [None] * 4
    pmag("picks", "tick", "c001", "--also", "--part", "20-30", "--asked")
    assert changed() == [None, None, "added", None]
    assert rows()["c001"]["changed"] == "added"
    pmag("picks", "untick", "c001", "--part", "20-30", "--asked")
    assert changed() == [None] * 4
    pmag("picks", "untick", "c001", "--part", "0-10", "--asked")
    assert changed() == ["taken_out", None, None, None]
    assert rows()["c001"]["changed"] == "taken_out"
    claude("you-ui")
    pmag("picks", "undo")
    assert tiles(scenes) == [[(1, 9)], False, False, [(31, 36)]]


def test_claude_adds_a_scene_to_a_clip_that_only_the_cut_shows(scenes, claude):
    use_clips(scenes, "a", "b")
    claude()
    pmag("picks", "tick", "c001", "--also", "--part", "20-30")
    changed = [row.changed for row in clip_rows(scenes)["a"].scenes]
    assert changed == [None, None, "added", None]


def test_a_scene_of_a_left_out_clip_comes_back_alone(scenes):
    pmag("picks", "tick", "c001")
    change_settings(scenes, {"exclude_clips": ["c001"]})
    click(scenes, 10)
    assert tiles(scenes) == [False, True, False, False]


def test_the_last_scene_can_be_ticked_when_its_end_rounds_past_the_clip(scenes):
    stored = library(scenes)
    stored.files[0].video.duration = 39.9996
    stored.save(scenes.analysis / "library.json")
    click(scenes, 30)
    assert tiles(scenes) == [False, False, False, True]


def test_an_old_file_with_one_part_is_saved_the_same(scenes):
    old = {"picks": {"a": {"ticked": True, "part": [1.0, 2.0], "actor": "you-ui"}}}
    path = scenes.artifacts / "picks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(old))
    assert rows()["c001"]["parts"] == [[1, 2]]
    pmag("picks", "good", "c002")
    assert "good_parts" not in saved(scenes)
    assert saved(scenes)["part"] == [1, 2] and saved(scenes)["before_part"] is None
    assert saved(scenes, "b")["part"] is None


def test_an_old_change_from_before_scenes_marks_and_undoes_what_the_cut_shows(
    scenes, claude
):
    use_clips(scenes, "a", "b")
    old = {"ticked": False, "actor": "claude", "before": "unset", "before_ticked": True}
    path = scenes.artifacts / "picks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"picks": {"a": old}}))
    changed = [row.changed for row in clip_rows(scenes)["a"].scenes]
    assert changed == ["taken_out", None, None, None]
    claude("you-ui")
    pmag("picks", "undo")
    assert tiles(scenes) == [True, False, False, False]
    assert saved(scenes)["ticked"] is None


def test_claude_may_send_the_owners_part_again_however_it_is_rounded(scenes, claude):
    stored = library(scenes)
    stored.files[0].video.duration = 40.3414
    stored.save(scenes.analysis / "library.json")
    owners = {"ticked": True, "part": [10.0, 40.3414], "actor": "you-ui"}
    path = scenes.artifacts / "picks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"picks": {"a": owners}}))
    claude()
    pmag("picks", "tick", "c001", "--part", "10.0-40.3414")
    assert saved(scenes)["part"] == owners["part"]
    assert saved(scenes)["part_by_claude"] is False


def test_a_tick_is_used_or_not_part_by_part(scenes):
    pmag("picks", "tick", "c001", "--part", "0-10", "--part", "31-36")
    pmag("picks", "tick", "c002")
    pmag("picks", "untick", "c003")
    gaps = pick_gaps(scenes, {"a": [(2, 4), (12, 14)], "c": [(0, 1)]})
    assert gaps.missing == ["c001 31-36 s", "c002"]
    assert gaps.unticked == ["c001 12-14 s"]
    assert gaps.taken_out == gaps.dont_use == []

    pmag("picks", "tick", "c001", "--part", "0-40", "--asked")
    pmag("picks", "untick", "c001", "--part", "10-20", "--asked")
    assert "c001 20-40 s" not in pick_gaps(scenes, {"a": [(2, 4)]}).missing
    assert "c001 20-40 s" in pick_gaps(scenes, {}).missing


def shot(folder, file, start, end):
    head = Head(alternative="a", revision=2)
    clip = Clip(slot=1, shot="s1", file=file, **{"in": start}, out=end, why="")
    Revision(
        **head.model_dump(),
        parent=1,
        command="build",
        settings=ProjectSettings(),
        clips=[clip],
    ).save(folder.artifacts / "edits/a/r0002.json")
    head.save(folder.artifacts / "edits/head.json")


@pytest.mark.parametrize(
    "in_cut,unticked",
    [(False, 10), (True, 10), (True, 20)],
    ids=["never in a draft", "a scene of the draft", "a scene beside the draft"],
)
def test_an_untick_only_takes_out_what_the_draft_shows(
    scenes, claude, in_cut, unticked
):
    use_clips(scenes, "a", "b")
    if in_cut:
        shot(scenes, "a", 10, 20)
    else:
        shot(scenes, "b", 0, 2)
    click(scenes, unticked)
    click(scenes, unticked, ticked=False)
    taken = in_cut and unticked == 10
    gaps = pick_gaps(scenes, {"a": [(12, 14)]} if taken else {"a": [(22, 24)]})
    assert gaps.taken_out == (["c001"] if taken else [])
    claude()
    part = f"{unticked}-{unticked + 10}"
    again = ["picks", "tick", "c001", "--also", "--part", part]
    if not taken:
        pmag(*again)
        return
    assert "took out c001" in fails(*again)
    shot(scenes, "b", 0, 2)
    assert pick_gaps(scenes, {"a": [(12, 14)]}).unticked == ["c001"]
    pmag(*again)


def test_dont_use_lies_over_the_ticks(scenes, claude):
    pmag("picks", "tick", "c001")
    assert pmag("picks", "dont-use", "c001", "--part", "10-20") == {
        "dont_use": ["c001"]
    }
    assert tiles(scenes) == [True, False, True, True]
    assert [row.dont_use for row in clip_rows(scenes)["a"].scenes] == [
        False,
        True,
        False,
        False,
    ]
    assert rows()["c001"]["dont_use"] == [[10, 20]] and saved(scenes)["part"] is None
    gaps = pick_gaps(scenes, {"a": [(13, 17), (22, 24)]})
    assert (gaps.dont_use, gaps.missing, gaps.unticked) == (["c001 13-17 s"], [], [])
    assert "doesn't want: c001 13-17 s" in gaps.line()
    click(scenes, 0, ticked=False)
    assert pick_gaps(scenes, {}).missing == ["c001 20-40 s"]
    taken_back = pmag("picks", "dont-use", "c001", "--part", "10-20", "--take-back")
    assert taken_back == {"taken_back": ["c001"]}
    assert tiles(scenes) == [False, True, True, True]
    assert "dont_use" not in saved(scenes)
    pmag("picks", "tick", "c001", "--part", "0-40")

    pmag("picks", "dont-use", "c001", "--part", "10-20")
    claude()
    pmag("picks", "untick", "c001", "--asked")
    pmag("picks", "tick", "c001")
    assert "changed" not in rows()["c001"]
    claude("you-ui")
    pmag("picks", "dont-use", "c001")
    claude()
    pmag("picks", "untick", "c001", "--asked")
    assert "changed" not in rows()["c001"]
    claude("you-ui")
    pmag("picks", "undo")
    assert saved(scenes)["dont_use"] == [[0, 40]] and not rows()["c001"]["ticked"]
    assert pick_gaps(scenes, {}).missing == []
    click(scenes, 10)
    assert tiles(scenes) == [False, True, False, False]
    assert saved(scenes)["dont_use"] == [[0, 10], [20, 40]]
    claude()
    pmag("picks", "untick", "c001", "--asked")
    changed = [row.changed for row in clip_rows(scenes)["a"].scenes]
    assert changed == [None, "taken_out", None, None]
    claude("you-ui")
    pmag("picks", "undo")
    assert saved(scenes)["dont_use"] == [[0, 10], [20, 40]]
    use_clips(scenes, "a", "b")
    shot(scenes, "a", 22, 24)
    assert scene_summary(scenes, [], strictly, [])["taken_out"] == 1

    stored = library(scenes)
    stored.files[2].kind, stored.files[2].video.duration = "photo", 1
    stored.save(scenes.analysis / "library.json")
    pmag("picks", "dont-use", "c003")
    assert pick_gaps(scenes, {"c": [(0, 3)]}).dont_use == ["c003"]


@pytest.mark.parametrize("tick", ["saved", "unticked", "none"])
def test_undo_gives_back_the_marks_that_claudes_tick_removed(scenes, claude, tick):
    use_clips(scenes, "a", "b")
    shot(scenes, "a", 10, 20)
    if tick == "saved":
        pmag("picks", "tick", "c001")
    pmag("picks", "dont-use", "c001", "--part", "20-30")
    if tick == "unticked":
        click(scenes, 10, ticked=False)
        asked = ["10-20", "20-30"]
    else:
        pmag("picks", "dont-use", "c001", "--part", "10-20")
        asked = ["20-30", "10-20"]
    marks = lambda: [saved(scenes).get(key) for key in ("dont_use", "taken_out")]
    before, shown = marks(), tiles(scenes)
    claude()
    for part in asked:
        pmag("picks", "tick", "c001", "--also", "--part", part, "--asked")
    pmag("picks", "tick", "c001", "--why", "the best wave")
    assert marks() == [None, None]
    changed = [row.changed for row in clip_rows(scenes)["a"].scenes]
    assert changed == [None, "added", "added", None]
    assert "--asked" in fails("picks", "clear", "c001")
    claude("you-ui")
    pmag("picks", "undo")
    assert [sorted(each or []) for each in marks()] == [
        sorted(each or []) for each in before
    ]
    assert tiles(scenes) == shown


def test_a_scene_claude_took_out_on_request_has_one_state_after_undo(scenes, claude):
    use_clips(scenes, "a", "b")
    shot(scenes, "a", 10, 20)
    claude()
    pmag("picks", "untick", "c001", "--part", "10-20", "--asked")
    assert "--asked" in fails("picks", "clear", "c001")
    claude("you-ui")
    pmag("picks", "undo")
    assert tiles(scenes) == [False, True, False, False]
    assert "taken_out" not in saved(scenes)


def test_ticking_or_taking_back_a_scene_leaves_no_scraps_of_dont_use(scenes):
    pmag("picks", "dont-use", "c001", "--part", "10-22")
    pmag("picks", "tick", "c001", "--part", "12-14")
    assert "dont_use" not in saved(scenes)
    pmag("picks", "dont-use", "c001", "--part", "10-22")
    pmag("picks", "dont-use", "c001", "--part", "10-20", "--take-back")
    assert not any(row.dont_use for row in clip_rows(scenes)["a"].scenes)
    pmag("picks", "dont-use", "c001", "--part", "10-20")
    pmag("picks", "dont-use", "c001", "--part", "12-16", "--take-back")
    assert "dont_use" not in saved(scenes)


def test_what_the_owner_takes_back_stays_taken_back_after_undo(scenes, claude):
    pmag("picks", "dont-use", "c001", "--part", "10-20")
    claude()
    pmag("picks", "tick", "c001", "--also", "--part", "10-20", "--asked")
    claude("you-ui")
    pmag("picks", "dont-use", "c001", "--part", "12-16", "--take-back")
    pmag("picks", "undo")
    assert "dont_use" not in saved(scenes)


def test_claude_keeps_off_what_the_owner_does_not_want(scenes, claude):
    pmag("picks", "dont-use", "c001", "--part", "10-20")
    claude()
    said = fails("picks", "tick", "c001", "--part", "10-20")
    assert "doesn't want c001 10-20 s" in said
    for change in (["dont-use", "c002"], ["dont-use", "c001", "--take-back"]):
        assert "--asked" in fails("picks", *change)
    assert "--asked" in fails("picks", "clear", "c001")
    pmag("picks", "tick", "c001")
    assert tiles(scenes) == [True, False, True, True]
    assert "changed" not in rows()["c002"]
    pmag("picks", "tick", "c001", "--part", "10-20", "--asked")
    assert "dont_use" not in saved(scenes)


@pytest.mark.parametrize("seen", [False, True])
def test_claude_adds_a_scene_beside_the_owners_without_moving_theirs(
    scenes, claude, seen
):
    pmag("picks", "tick", "c001", "--part", "11-19")
    claude()
    for change in (["tick", "--also", "--part", "12-22"], ["tick", "--part", "0-10"]):
        said = fails("picks", change[0], "c001", *change[1:])
        assert "chose how much of c001" in said
    pmag("picks", "tick", "c001", "--also", "--part", "20-30")
    assert tiles(scenes) == [False, [(11, 19)], True, False]
    assert "--asked" in fails("picks", "untick", "c001", "--part", "11-19")
    if not seen:
        pmag("picks", "untick", "c001", "--part", "20-30")
        assert rows()["c001"]["parts"] == [[11, 19]] and "changed" not in rows()["c001"]
        return
    claude("you-ui")
    pmag("picks", "seen")
    claude()
    assert "--asked" in fails("picks", "untick", "c001", "--part", "20-30")


@pytest.mark.parametrize("shown", [False, True])
def test_an_old_untick_takes_out_only_what_the_draft_shows(scenes, claude, shown):
    use_clips(scenes, "a", "b")
    shot(scenes, "a" if shown else "b", 0, 2)
    path = scenes.artifacts / "picks.json"
    path.write_text(json.dumps({"picks": {"a": {"ticked": False, "actor": "you-ui"}}}))
    claude()
    if not shown:
        pmag("picks", "tick", "c001")
        return
    assert "took out c001" in fails("picks", "tick", "c001")
    claude("you-ui")
    click(scenes, 10)
    assert pick_gaps(scenes, {"a": [(0, 2)]}).taken_out == ["c001 0-2 s"]


def show(folder, **shots):
    clips = [
        Clip(slot=n, shot=file, file=file, **{"in": start}, out=end, why="")
        for n, (file, (start, end)) in enumerate(
            ((file, part) for file, parts in shots.items() for part in parts), 1
        )
    ]
    head = Head(alternative="a", revision=1)
    Revision(
        **head.model_dump(),
        parent=None,
        command="by-hand",
        settings=project_settings(folder),
        clips=clips,
    ).save(folder.artifacts / "edits/a/r0001.json")
    head.save(folder.artifacts / "edits/head.json")


@pytest.mark.parametrize(
    ("ticks", "other_shots", "new", "parts"),
    [
        (["tick"], [], (22, 24), None),
        (["tick"], [(32, 34)], None, None),
        (["tick"], [], None, "unset"),
        (["tick", "--part", "12-14"], [], (15, 17), [[15, 17]]),
        (
            ["tick", "--part", "12-14", "--part", "32-34"],
            [(32, 34)],
            (2, 4),
            [[2, 4], [32, 34]],
        ),
        (["untick"], [(32, 34)], (2, 4), [[2, 4]]),
        (None, [(32, 34)], (2, 4), [[2, 4], [30, 40]]),
        (["tick", "--part", "12-14"], [], None, "unset"),
        (None, [], None, "unset"),
    ],
)
def test_ticks_follow_a_swapped_shot_and_keep_the_other_ones(
    scenes, claude, ticks, other_shots, new, parts
):
    show(scenes, a=[(12, 14), *other_shots])
    if ticks:
        pmag("picks", ticks[0], "c001", *ticks[1:])
    before = rows()["c001"]
    chosen = {"a": [new]} if new else {"b": [(1, 2)]}
    show(scenes, **chosen | {"a": [*chosen.get("a", []), *other_shots]})

    follow_swaps(scenes, {"a": [(12, 14)]}, chosen)

    after = rows()["c001"]
    assert not pick_gaps(scenes, used_parts(last_revision(scenes))).missing
    if parts == "unset":
        assert "by" not in after and not after["ticked"]
        return
    assert after.get("parts") == parts
    assert after["by"] == "you" and before.get("by") in (None, "you")
    if new:
        claude()
        assert "The user" in fails(
            "picks", "untick", "c001", "--part", f"{new[0]}-{new[1]}"
        )
