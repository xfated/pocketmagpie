import json
import os
import shutil
from datetime import datetime
from types import SimpleNamespace

import pytest

from pocketmagpie import chat, workflows
from pocketmagpie.analyse import analyse_step
from pocketmagpie.assemble import Head, Revision, add_revision, load_revision
from pocketmagpie.comments import Comment, Comments
from pocketmagpie.moments import _named_in_any_brief
from pocketmagpie.notes import brief, set_brief
from pocketmagpie.project import (
    ProjectSettings,
    change_settings,
    project_settings,
    video_prefix,
    workflow_of_video,
)
from pocketmagpie.proxies import proxies_step
from pocketmagpie.render import render_step, rendered
from pocketmagpie.song import song_path
from pocketmagpie.state import (
    Folder,
    UserError,
    active_folder,
    activities,
    open_folder,
    recorded,
    saved_workflows,
    workflows_path,
)


@pytest.fixture
def one_workflow_project(tmp_path, monkeypatch):
    monkeypatch.delenv("PMAG_WORKFLOW", raising=False)
    root = tmp_path / "Trip"
    root.mkdir()
    folder = open_folder(root)
    set_brief(folder, {"mood": "calm", "people": ["Ana"]})
    change_settings(folder, {"length": 20})
    song_path(folder).parent.mkdir(parents=True)
    song_path(folder).write_bytes(b"song")
    cut = Revision(
        alternative="a",
        revision=1,
        parent=None,
        command="assemble",
        settings=ProjectSettings(),
        clips=[],
    )
    edits = folder.artifacts / "edits"
    cut.save(edits / "a/r0001.json")
    Head(alternative="a", revision=1).save(edits / "head.json")
    return folder


def files(folder):
    return {
        path.relative_to(folder.state).as_posix(): path.read_bytes()
        for path in folder.state.rglob("*")
        if path.is_file() and path.suffix != ".lock" and path.name != "activity.jsonl"
    }


def answered(pmag, *args):
    result = pmag(*args, "--json")
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


def as_claude(monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")


def chat_is_running(monkeypatch):
    monkeypatch.setattr(
        chat, "running_chat", lambda: SimpleNamespace(started=None, page=False)
    )


def test_reading_an_old_project_writes_nothing(pmag, one_workflow_project):
    before = files(one_workflow_project)
    assert pmag("active").stdout.startswith(f"Folder: {one_workflow_project.root}\n")
    assert answered(pmag, "status")["workflow"] is None
    assert "workflow" not in answered(pmag, "active")
    [first] = answered(pmag, "workflow")["workflows"]
    assert (first["id"], first["current"], first["revision"]) == ("first", True, 1)
    assert pmag("workflow", "switch", "first").exit_code == 0
    assert files(one_workflow_project) == before
    folder = active_folder()
    assert folder.artifacts == folder.state / "workflows/first/artifacts"
    assert video_prefix(folder) == "trip"
    assert not workflows_path(folder.root).exists()


def test_workflows_keep_the_video_apart_and_share_the_footage(
    pmag, one_workflow_project
):
    first = active_folder()
    assert answered(pmag, "workflow", "new", "Grand scenic")["workflow"] == {
        "id": "grand-scenic",
        "name": "Grand scenic",
    }
    grand = active_folder()
    assert grand.artifacts == grand.state / "workflows/grand-scenic/artifacts"
    assert brief(grand).mood == ""
    assert project_settings(grand) == ProjectSettings()
    assert not song_path(grand).exists()
    with pytest.raises(UserError, match="no cut yet"):
        load_revision(grand)
    assert brief(first).mood == "calm"
    assert _named_in_any_brief(grand) == ["Ana"]
    assert grand.analysis == first.analysis
    for step in (proxies_step, analyse_step):
        assert step(grand).stamps == step(first).stamps
        assert step(grand).lock == step(first).lock
    for final in (False, True):
        mine, theirs = render_step(grand, final=final), render_step(first, final=final)
        assert mine.stamps != theirs.stamps
        assert mine.lock != theirs.lock
    assert pmag("active").stdout.startswith(
        f"Folder: {grand.root} (workflow: Grand scenic)\n"
    )
    assert answered(pmag, "status")["workflow"]["id"] == "grand-scenic"


def test_a_copy_starts_the_same_and_leaves_its_source_as_it_was(
    pmag, one_workflow_project
):
    before = files(one_workflow_project)
    answered(pmag, "plan", "save", "The tide")
    answered(pmag, "workflow", "new", "Couple", "--copy")
    copy = active_folder()
    assert brief(copy).mood == "calm"
    assert answered(pmag, "plan", "show")["text"] == "The tide"
    assert song_path(copy).read_bytes() == b"song"
    set_brief(copy, {"mood": "wild"})
    cut = load_revision(copy)
    change_settings(copy, {"length": 45})
    add_revision(copy, cut, "set", [])
    assert load_revision(copy).revision == 2
    after = files(one_workflow_project)
    assert {name: after[name] for name in before} == before


def test_claude_stays_on_its_workflow_when_the_user_switches(
    pmag, one_workflow_project, monkeypatch
):
    pmag("workflow", "new", "Grand")
    pmag("workflow", "switch", "First workflow")
    chat_is_running(monkeypatch)
    answer = answered(pmag, "workflow", "switch", "Grand")
    assert "Claude carries on in First workflow" in answer["note"]
    assert active_folder().workflow == "grand"
    as_claude(monkeypatch)
    assert active_folder().workflow == "first"
    shown = answered(pmag, "active")
    assert (shown["workflow"]["id"], shown["user_workflow"]["id"]) == ("first", "grand")
    assert "the user is looking at Grand" in pmag("active").stdout
    rows = answered(pmag, "workflow")["workflows"]
    assert [row["yours"] for row in rows] == [True, False]
    answered(pmag, "workflow", "switch", "grand")
    assert active_folder().workflow == "grand"


def test_a_new_chat_starts_on_the_workflow_of_the_user(
    pmag, one_workflow_project, monkeypatch
):
    pmag("workflow", "new", "Grand")
    chat_is_running(monkeypatch)
    pmag("workflow", "switch", "first")
    assert saved_workflows(one_workflow_project.root).claude == "grand"
    monkeypatch.setattr(chat, "require_claude", lambda: None)
    monkeypatch.setattr(chat, "start_app", lambda *args: None)
    monkeypatch.setattr(chat.tools, "run_attached", lambda *args: 0)
    chat.start(0, None)
    assert saved_workflows(one_workflow_project.root).claude is None


def test_a_command_stays_on_one_workflow(one_workflow_project):
    workflows.new_workflow(
        one_workflow_project.root, "Grand", copy=False, chat_running=False
    )
    with recorded("render"):
        assert active_folder().workflow == "grand"
        workflows.switch_workflow(
            one_workflow_project.root, "first", chat_running=False
        )
        assert active_folder().workflow == "grand"
    assert active_folder().workflow == "first"


def test_a_conversation_of_one_workflow_keeps_it(
    pmag, one_workflow_project, monkeypatch
):
    pmag("workflow", "new", "Grand")
    pmag("workflow", "new", "Couple")
    monkeypatch.setenv("PMAG_WORKFLOW", "grand")
    as_claude(monkeypatch)
    assert active_folder().workflow == "grand"
    answer = answered(pmag, "workflow", "switch", "first")
    assert "stays on its workflow" in answer["note"]
    assert saved_workflows(one_workflow_project.root).claude is None
    assert active_folder().workflow == "grand"
    monkeypatch.setenv("PMAG_WORKFLOW", "gone")
    with pytest.raises(UserError, match="PMAG_WORKFLOW"):
        active_folder()
    assert pmag("workflow").exit_code == 0


def test_one_command_can_work_on_another_workflow(
    pmag, one_workflow_project, monkeypatch
):
    as_claude(monkeypatch)
    made = answered(pmag, "workflow", "new", "Grand scenic", "--stay")
    assert made["current"]["id"] == "first"
    listed = answered(pmag, "workflow")["workflows"]
    assert {each["id"]: each["yours"] for each in listed} == {
        "first": True,
        "grand-scenic": False,
    }
    answered(pmag, "--workflow", "grand-scenic", "brief", "set", "--mood", "wild")
    assert "PMAG_WORKFLOW" not in os.environ
    assert answered(pmag, "brief")["mood"] == "calm"
    assert answered(pmag, "--workflow", "grand-scenic", "brief")["mood"] == "wild"
    assert answered(pmag, "--workflow=grand-scenic", "brief")["mood"] == "wild"
    assert "--workflow names no workflow" in pmag("--workflow", "gone", "brief").stderr
    assert "needs an id" in pmag("--workflow", "", "brief").stderr
    assert (
        "pmag draft --help" in pmag("--workflow", "grand-scenic", "draft", "-x").stderr
    )
    logged = [a.command for a in activities(one_workflow_project)]
    assert "grand" not in " ".join(logged)
    assert logged.count("brief --json") == 3


def test_videos_are_listed_by_the_workflow_that_made_them(one_workflow_project):
    for name in ("Grand", "Grand scenic"):
        workflows.new_workflow(
            one_workflow_project.root, name, copy=False, chat_running=False
        )
    made = {
        "first": "trip-reel-r1-draft-0123abcd.mp4",
        "grand": "trip--grand-reel-r1-draft-0123abcd.mp4",
        "grand-scenic": "trip--grand-scenic-reel-r2b-draft-0123abcd.mp4",
    }
    renders = one_workflow_project.output
    renders.mkdir()
    of_a_gone_workflow = renders / "trip--gone-reel-r1-draft-0123abcd.mp4"
    of_a_gone_workflow.write_bytes(b"video")
    for workflow, name in made.items():
        folder = Folder(one_workflow_project.root, workflow)
        folder.output.mkdir(parents=True, exist_ok=True)
        (folder.output / name).write_bytes(b"video")
        assert workflow_of_video(folder, name) == workflow
        assert name in [video.name for video in rendered(folder, None).values()]
    for workflow in ("grand", "grand-scenic"):
        listed = rendered(Folder(one_workflow_project.root, workflow), None)
        assert [path.name for path in listed] == [made[workflow]]
    root = one_workflow_project.root
    exports = root / "Exports"
    exports.mkdir(exist_ok=True)
    for minute, path in enumerate(
        [
            of_a_gone_workflow,
            Folder(root, "grand-scenic").output / made["grand-scenic"],
            exports / "trip--grand-scenic-reel-r2b-0123abcd.mp4",
            Folder(root, "first").output / made["first"],
            Folder(root, "first").output / "trip-reel-r2-draft-0123abcd.mp4",
            exports / "trip-reel_with_bars-r1-0123abcd.mp4",
        ]
    ):
        path.touch()
        os.utime(path, (minute * 60, minute * 60))
    set_brief(Folder(root, "first"), {"mood": "calm", "occasion": "a week away"})
    set_brief(Folder(root, "grand-scenic"), {"occasion": "a birthday"})
    workflows.new_workflow(root, "Empty", copy=False, chat_running=False)
    note = Comment(
        id=1,
        at=datetime.now().astimezone(),
        actor="you-ui",
        alternative="a",
        revision=1,
        start=0.5,
        text="Slower",
    )
    for workflow in ("first", "grand-scenic"):
        artifacts = Folder(root, workflow).artifacts
        Comments(next_id=2, comments=[note]).save(artifacts / "comments.json")
    facts = {
        each["id"]: tuple(
            each[fact]
            for fact in ("latest", "draft_number", "drafts", "about", "changes")
        )
        for each in workflows.listing(root)["workflows"]
    }
    assert facts == {
        "first": ("draft", 2, 3, "calm", None),
        "grand": ("draft", 1, 1, None, None),
        "grand-scenic": ("final", 1, 1, "a birthday", 1),
        "empty": (None, None, 0, None, None),
    }
    workflows.remove_workflow(one_workflow_project.root, "Grand", chat_running=False)
    assert workflow_of_video(one_workflow_project, made["grand"]) == "grand"


def test_removing_a_workflow_deletes_nothing_and_it_comes_back(
    pmag, one_workflow_project
):
    pmag("workflow", "new", "Grand")
    set_brief(active_folder(), {"mood": "big"})
    answer = answered(pmag, "workflow", "remove", "grand")
    assert answer["current"]["id"] == "first"
    assert "last workflow" in pmag("workflow", "remove", "first").stderr
    assert brief(Folder(one_workflow_project.root, "grand")).mood == "big"
    assert answered(pmag, "workflow", "new", "Grand")["workflow"]["id"] == "grand-2"
    pmag("workflow", "rename", "grand-2", "Big two")
    back = answered(pmag, "workflow", "restore", "grand", "--as", "Grander")
    assert back["workflow"] == {"id": "grand", "name": "Grander"}
    assert [each["id"] for each in answered(pmag, "workflow")["workflows"]] == [
        "first",
        "grand",
        "grand-2",
    ]


def test_workflow_names_stay_out_of_the_activity_log(pmag, one_workflow_project):
    pmag("workflow", "new", "Secret wish")
    pmag("workflow", "rename", "Secret wish", "Other secret")
    pmag("workflow", "switch", "Secret nothing")
    pmag("workflow", "Secret")
    lines = activities(one_workflow_project)
    assert [line.command for line in lines][:2] == [
        "workflow new <text>",
        "workflow rename <text> <text>",
    ]
    assert not any("ecret " in f"{line.command} {line.result} " for line in lines)


@pytest.mark.parametrize("workflow", ["../x", "a/b", "A", "-a"])
def test_an_id_that_could_leave_the_folder_is_refused(one_workflow_project, workflow):
    with pytest.raises(UserError):
        Folder(one_workflow_project.root, workflow)
    listed = [{"id": "first", "name": "First"}, {"id": workflow, "name": "Other"}]
    workflows_path(one_workflow_project.root).write_text(
        json.dumps({"current": workflow, "workflows": listed})
    )
    with pytest.raises(UserError, match=r"workflows.json is broken"):
        active_folder()


def test_a_workflow_folder_that_is_a_link_is_refused(one_workflow_project, tmp_path):
    workflows.new_workflow(
        one_workflow_project.root, "Grand", copy=False, chat_running=False
    )
    os.symlink(tmp_path, one_workflow_project.state / "workflows/grand")
    with pytest.raises(UserError, match="is a link"):
        active_folder()


def test_export_and_import_keep_the_workflows(pmag, one_workflow_project, tmp_path):
    pmag("workflow", "new", "Grand", "--copy")
    before = files(one_workflow_project)
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    workflows_path(one_workflow_project.root).unlink()
    (one_workflow_project.state / "workflows/grand/artifacts/brief.json").unlink()
    result = pmag("import", zip_path, "--project")
    assert result.exit_code == 0, result.stderr
    after = files(one_workflow_project)
    assert after.pop("workflows.json") and before.pop("workflows.json")
    assert after == before
    assert saved_workflows(one_workflow_project.root).open_ids() == ["first", "grand"]


def test_importing_adds_the_workflows_a_folder_does_not_have(
    pmag, one_workflow_project, tmp_path
):
    pmag("workflow", "new", "Couple")
    set_brief(active_folder(), {"mood": "close"})
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    workflows_path(one_workflow_project.root).unlink()
    shutil.rmtree(one_workflow_project.state / "workflows/couple")
    pmag("workflow", "new", "Other")
    for flags in (["--dry-run"], [], ["--replace"]):
        assert pmag("import", zip_path, "--project", *flags).exit_code == 0
        wanted = ["first", "other"] + ([] if flags == ["--dry-run"] else ["couple"])
        kept = saved_workflows(one_workflow_project.root)
        assert (kept.open_ids(), kept.current) == (wanted, "other")
    assert brief(Folder(one_workflow_project.root, "couple")).mood == "close"


def test_claude_stops_when_the_user_removes_its_workflow(
    pmag, one_workflow_project, monkeypatch
):
    pmag("workflow", "new", "Grand")
    chat_is_running(monkeypatch)
    assert pmag("workflow", "remove", "grand").exit_code == 0
    assert active_folder().workflow == "first"
    as_claude(monkeypatch)
    assert "removed the workflow you were on" in pmag("brief").stderr
    assert "removed the workflow you were on" in pmag("brief").stderr
    assert pmag("workflow", "list").exit_code == 0
    pmag("workflow", "switch", "first")
    assert active_folder().workflow == "first"


def test_an_id_finds_its_workflow_before_a_name_does(pmag, one_workflow_project):
    for _ in range(2):
        pmag("workflow", "new", "Grand")
        pmag("workflow", "remove", "Grand")
    assert "give its id" in pmag("workflow", "restore", "Grand").stderr
    assert answered(pmag, "workflow", "restore", "grand")["workflow"]["id"] == "grand"
    pmag("workflow", "rename", "first", "Couple")
    assert "has that name" in pmag("workflow", "new", "First").stderr


@pytest.mark.parametrize("empty", [False, True])
def test_an_imported_list_never_hides_a_project_that_was_there(
    pmag, one_workflow_project, tmp_path, empty
):
    pmag("workflow", "new", "Couple")
    pmag("workflow", "remove", "first")
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    if empty:
        shutil.rmtree(one_workflow_project.state)
    workflows_path(one_workflow_project.root).unlink(missing_ok=True)
    assert pmag("import", zip_path, "--project").exit_code == 0
    kept = saved_workflows(one_workflow_project.root)
    wanted = ("couple", ["couple"]) if empty else ("first", ["first", "couple"])
    assert (kept.current, kept.open_ids()) == wanted


def test_a_restored_id_never_equals_the_name_of_another_workflow(
    pmag, one_workflow_project
):
    pmag("workflow", "new", "Grand")
    pmag("workflow", "remove", "grand")
    pmag("workflow", "new", "Grand")
    assert (
        "rename that one" in pmag("workflow", "restore", "grand", "--as", "Old").stderr
    )
    pmag("workflow", "rename", "Grand", "Bigger")
    assert pmag("workflow", "restore", "grand", "--as", "Old").exit_code == 0


@pytest.mark.parametrize("names", [["Work trip"], ["Work", "Work"]])
def test_an_export_holds_a_workflow_whose_name_looks_like_scratch(
    pmag, one_workflow_project, tmp_path, names
):
    for name in names[:-1]:
        pmag("workflow", "new", name)
        pmag("workflow", "remove", name)
    assert pmag("workflow", "new", names[-1]).exit_code == 0
    set_brief(active_folder(), {"mood": "wild"})
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    shutil.rmtree(one_workflow_project.state)
    assert pmag("import", zip_path, "--project").exit_code == 0
    assert brief(active_folder()).mood == "wild"


@pytest.mark.parametrize("others", [[], ["Grand"]])
def test_a_lost_list_gets_the_first_workflows_name_back(
    pmag, one_workflow_project, tmp_path, others
):
    pmag("workflow", "rename", "first", "Couple story")
    for name in others:
        pmag("workflow", "new", name)
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    workflows_path(one_workflow_project.root).unlink()
    assert pmag("import", zip_path, "--project").exit_code == 0
    kept = saved_workflows(one_workflow_project.root)
    assert [workflow.name for workflow in kept.workflows] == ["Couple story", *others]


def test_a_removed_first_workflow_never_takes_the_name_of_an_open_one(
    pmag, one_workflow_project, tmp_path
):
    pmag("workflow", "rename", "first", "Couple story")
    pmag("workflow", "new", "Grand")
    pmag("workflow", "remove", "first")
    pmag("workflow", "new", "Couple story")
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    workflows_path(one_workflow_project.root).unlink()
    assert pmag("import", zip_path, "--project").exit_code == 0
    names = [
        workflow.name
        for workflow in saved_workflows(one_workflow_project.root).workflows
    ]
    assert names == ["First workflow", "Grand", "Couple story"]


def test_a_zip_with_a_workflow_name_that_could_fool_the_terminal_is_refused(
    pmag, one_workflow_project, tmp_path
):
    pmag("workflow", "new", "Grand")
    kept = saved_workflows(one_workflow_project.root)
    kept.named("grand").name = "Gr\x1b[2Jand"
    kept.save(workflows_path(one_workflow_project.root))
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    workflows_path(one_workflow_project.root).unlink()
    result = pmag("import", zip_path, "--project")
    assert "list of workflows is broken" in result.stderr


def test_an_imported_workflow_never_shares_a_name(pmag, one_workflow_project, tmp_path):
    pmag("workflow", "new", "Grand")
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    workflows_path(one_workflow_project.root).unlink()
    pmag("workflow", "rename", "first", "Grand")
    assert pmag("import", zip_path, "--project").exit_code == 0
    names = [
        workflow.name
        for workflow in saved_workflows(one_workflow_project.root).workflows
    ]
    assert names == ["Grand", "Grand (2)"]
    assert "the id of another" in pmag("workflow", "remove", "grand").stderr
    for name, found in [("Grand", "first"), ("Grand (2)", "grand")]:
        assert answered(pmag, "workflow", "switch", name)["current"]["id"] == found


def test_an_import_reports_no_list_that_it_did_not_write(
    pmag, one_workflow_project, tmp_path
):
    pmag("workflow", "rename", "first", "Couple")
    pmag("workflow", "rename", "Couple", "First workflow")
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    workflows_path(one_workflow_project.root).unlink()
    assert answered(pmag, "import", zip_path, "--project")["added"] == []


def test_workflows_with_swapped_names_and_ids_can_still_be_restored(
    pmag, one_workflow_project
):
    pmag("workflow", "new", "2024")
    pmag("workflow", "new", "2025")
    pmag("workflow", "remove", "2024")
    pmag("workflow", "rename", "2025", "2024")
    pmag("workflow", "remove", "2024")
    pmag("workflow", "restore", "2024", "--as", "2025")
    pmag("workflow", "remove", "2025")
    for name in ("2024", "2025"):
        assert answered(pmag, "workflow", "restore", name)["workflow"]["name"] == name
        pmag("workflow", "remove", name)
