import json
import os
import shutil
from types import SimpleNamespace

import pytest

from pocketmagpie import chat, tracks
from pocketmagpie.analyse import analyse_step
from pocketmagpie.assemble import Head, Revision, add_revision, load_revision
from pocketmagpie.moments import _named_in_any_brief
from pocketmagpie.notes import brief, set_brief
from pocketmagpie.project import (
    ProjectSettings,
    analysis_folder,
    change_settings,
    project_folder,
    project_settings,
    track_of_video,
    video_prefix,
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
    saved_tracks,
    tracks_path,
)


@pytest.fixture
def old_project(tmp_path, monkeypatch):
    monkeypatch.delenv("PMAG_TRACK", raising=False)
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
    edits = project_folder(folder) / "edits"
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


def test_reading_an_old_project_writes_nothing(pmag, old_project):
    before = files(old_project)
    assert pmag("active").stdout.startswith(f"Folder: {old_project.root}\n")
    assert answered(pmag, "status")["track"] is None
    assert "track" not in answered(pmag, "active")
    [first] = answered(pmag, "track")["tracks"]
    assert (first["id"], first["current"], first["revision"]) == ("first", True, 1)
    assert pmag("track", "switch", "first").exit_code == 0
    assert files(old_project) == before
    folder = active_folder()
    assert project_folder(folder) == folder.state / "project"
    assert video_prefix(folder) == "trip"
    assert not tracks_path(folder.root).exists()


def test_tracks_keep_the_video_apart_and_share_the_footage(pmag, old_project):
    first = active_folder()
    assert answered(pmag, "track", "new", "Grand scenic")["track"] == {
        "id": "grand-scenic",
        "name": "Grand scenic",
    }
    grand = active_folder()
    assert grand.own == grand.state / "tracks/grand-scenic"
    assert brief(grand).mood == ""
    assert project_settings(grand) == ProjectSettings()
    assert not song_path(grand).exists()
    with pytest.raises(UserError, match="no cut yet"):
        load_revision(grand)
    assert brief(first).mood == "calm"
    assert _named_in_any_brief(grand) == ["Ana"]
    assert analysis_folder(grand) == project_folder(first)
    for step in (proxies_step, analyse_step):
        assert step(grand).stamps == step(first).stamps
    for final in (False, True):
        mine, theirs = render_step(grand, final=final), render_step(first, final=final)
        assert mine.stamps != theirs.stamps
        assert mine.lock == theirs.lock
    assert pmag("active").stdout.startswith(
        f"Folder: {grand.root} (track: Grand scenic)\n"
    )
    assert answered(pmag, "status")["track"]["id"] == "grand-scenic"


def test_a_copy_starts_the_same_and_leaves_its_source_as_it_was(pmag, old_project):
    before = files(old_project)
    answered(pmag, "plan", "save", "The tide")
    answered(pmag, "track", "new", "Couple", "--copy")
    copy = active_folder()
    assert brief(copy).mood == "calm"
    assert answered(pmag, "plan", "show")["text"] == "The tide"
    assert song_path(copy).read_bytes() == b"song"
    set_brief(copy, {"mood": "wild"})
    cut = load_revision(copy)
    change_settings(copy, {"length": 45})
    add_revision(copy, cut, "set", [])
    assert load_revision(copy).revision == 2
    after = files(old_project)
    assert {name: after[name] for name in before} == before


def test_claude_stays_on_its_track_when_the_user_switches(
    pmag, old_project, monkeypatch
):
    pmag("track", "new", "Grand")
    pmag("track", "switch", "First track")
    chat_is_running(monkeypatch)
    answer = answered(pmag, "track", "switch", "Grand")
    assert "Claude carries on in First track" in answer["note"]
    assert active_folder().track == "grand"
    as_claude(monkeypatch)
    assert active_folder().track == "first"
    shown = answered(pmag, "active")
    assert (shown["track"]["id"], shown["user_track"]["id"]) == ("first", "grand")
    assert "the user is looking at Grand" in pmag("active").stdout
    rows = answered(pmag, "track")["tracks"]
    assert [row["yours"] for row in rows] == [True, False]
    answered(pmag, "track", "switch", "grand")
    assert active_folder().track == "grand"


def test_a_new_chat_starts_on_the_track_of_the_user(pmag, old_project, monkeypatch):
    pmag("track", "new", "Grand")
    chat_is_running(monkeypatch)
    pmag("track", "switch", "first")
    assert saved_tracks(old_project.root).claude == "grand"
    monkeypatch.setattr(chat, "require_claude", lambda: None)
    monkeypatch.setattr(chat, "start_app", lambda *args: None)
    monkeypatch.setattr(chat.tools, "run_attached", lambda *args: 0)
    chat.start(0, None)
    assert saved_tracks(old_project.root).claude is None


def test_a_command_stays_on_one_track(old_project):
    tracks.new_track(old_project.root, "Grand", copy=False, chat_running=False)
    with recorded("render"):
        assert active_folder().track == "grand"
        tracks.switch_track(old_project.root, "first", chat_running=False)
        assert active_folder().track == "grand"
    assert active_folder().track == "first"


def test_a_conversation_of_one_track_keeps_it(pmag, old_project, monkeypatch):
    pmag("track", "new", "Grand")
    pmag("track", "new", "Couple")
    monkeypatch.setenv("PMAG_TRACK", "grand")
    as_claude(monkeypatch)
    assert active_folder().track == "grand"
    answer = answered(pmag, "track", "switch", "first")
    assert "stays on its track" in answer["note"]
    assert saved_tracks(old_project.root).claude is None
    assert active_folder().track == "grand"
    monkeypatch.setenv("PMAG_TRACK", "gone")
    with pytest.raises(UserError, match="PMAG_TRACK"):
        active_folder()
    assert pmag("track").exit_code == 0


def test_one_command_can_work_on_another_track(pmag, old_project, monkeypatch):
    as_claude(monkeypatch)
    made = answered(pmag, "track", "new", "Grand scenic", "--stay")
    assert made["current"]["id"] == "first"
    listed = answered(pmag, "track")["tracks"]
    assert {each["id"]: each["yours"] for each in listed} == {
        "first": True,
        "grand-scenic": False,
    }
    answered(pmag, "--track", "grand-scenic", "brief", "set", "--mood", "wild")
    assert "PMAG_TRACK" not in os.environ
    assert answered(pmag, "brief")["mood"] == "calm"
    assert answered(pmag, "--track", "grand-scenic", "brief")["mood"] == "wild"
    assert answered(pmag, "--track=grand-scenic", "brief")["mood"] == "wild"
    assert "--track names no track" in pmag("--track", "gone", "brief").stderr
    assert "needs an id" in pmag("--track", "", "brief").stderr
    assert "pmag draft --help" in pmag("--track", "grand-scenic", "draft", "-x").stderr
    logged = [a.command for a in activities(old_project)]
    assert "grand" not in " ".join(logged)
    assert logged.count("brief --json") == 3


def test_videos_are_listed_by_the_track_that_made_them(old_project):
    for name in ("Grand", "Grand scenic"):
        tracks.new_track(old_project.root, name, copy=False, chat_running=False)
    made = {
        "first": "trip-reel-r1-draft-0123abcd.mp4",
        "grand": "trip--grand-reel-r1-draft-0123abcd.mp4",
        "grand-scenic": "trip--grand-scenic-reel-r2b-draft-0123abcd.mp4",
    }
    renders = old_project.state / "renders"
    renders.mkdir()
    for name in [*made.values(), "trip--gone-reel-r1-draft-0123abcd.mp4"]:
        (renders / name).write_bytes(b"video")
    for track, name in made.items():
        folder = Folder(old_project.root, track)
        assert track_of_video(folder, name) == track
        assert name in [video.name for video in rendered(folder, None).values()]
    for track in ("grand", "grand-scenic"):
        listed = rendered(Folder(old_project.root, track), None)
        assert [path.name for path in listed] == [made[track]]
    tracks.remove_track(old_project.root, "Grand", chat_running=False)
    assert track_of_video(old_project, made["grand"]) == "grand"


def test_removing_a_track_deletes_nothing_and_it_comes_back(pmag, old_project):
    pmag("track", "new", "Grand")
    set_brief(active_folder(), {"mood": "big"})
    answer = answered(pmag, "track", "remove", "grand")
    assert answer["current"]["id"] == "first"
    assert "last track" in pmag("track", "remove", "first").stderr
    assert brief(Folder(old_project.root, "grand")).mood == "big"
    assert answered(pmag, "track", "new", "Grand")["track"]["id"] == "grand-2"
    pmag("track", "rename", "grand-2", "Big two")
    back = answered(pmag, "track", "restore", "grand", "--as", "Grander")
    assert back["track"] == {"id": "grand", "name": "Grander"}
    assert [each["id"] for each in answered(pmag, "track")["tracks"]] == [
        "first",
        "grand",
        "grand-2",
    ]


def test_track_names_stay_out_of_the_activity_log(pmag, old_project):
    pmag("track", "new", "Secret wish")
    pmag("track", "rename", "Secret wish", "Other secret")
    pmag("track", "switch", "Secret nothing")
    pmag("track", "Secret")
    lines = activities(old_project)
    assert [line.command for line in lines][:2] == [
        "track new <text>",
        "track rename <text> <text>",
    ]
    assert not any("ecret " in f"{line.command} {line.result} " for line in lines)


@pytest.mark.parametrize("track", ["../x", "a/b", "A", "-a"])
def test_an_id_that_could_leave_the_folder_is_refused(old_project, track):
    with pytest.raises(UserError):
        Folder(old_project.root, track)
    listed = [{"id": "first", "name": "First"}, {"id": track, "name": "Other"}]
    tracks_path(old_project.root).write_text(
        json.dumps({"current": track, "tracks": listed})
    )
    with pytest.raises(UserError, match=r"tracks.json is broken"):
        active_folder()


def test_a_track_folder_that_is_a_link_is_refused(old_project, tmp_path):
    tracks.new_track(old_project.root, "Grand", copy=False, chat_running=False)
    (old_project.state / "tracks").mkdir()
    os.symlink(tmp_path, old_project.state / "tracks/grand")
    with pytest.raises(UserError, match="is a link"):
        active_folder()


def test_export_and_import_keep_the_tracks(pmag, old_project, tmp_path):
    pmag("track", "new", "Grand", "--copy")
    before = files(old_project)
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    tracks_path(old_project.root).unlink()
    (old_project.state / "tracks/grand/brief.json").unlink()
    result = pmag("import", zip_path, "--project")
    assert result.exit_code == 0, result.stderr
    after = files(old_project)
    assert after.pop("tracks.json") and before.pop("tracks.json")
    assert after == before
    assert saved_tracks(old_project.root).open_ids() == ["first", "grand"]


def test_importing_adds_the_tracks_a_folder_does_not_have(pmag, old_project, tmp_path):
    pmag("track", "new", "Couple")
    set_brief(active_folder(), {"mood": "close"})
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    tracks_path(old_project.root).unlink()
    shutil.rmtree(old_project.state / "tracks")
    pmag("track", "new", "Other")
    for flags in (["--dry-run"], [], ["--replace"]):
        assert pmag("import", zip_path, "--project", *flags).exit_code == 0
        wanted = ["first", "other"] + ([] if flags == ["--dry-run"] else ["couple"])
        kept = saved_tracks(old_project.root)
        assert (kept.open_ids(), kept.current) == (wanted, "other")
    assert brief(Folder(old_project.root, "couple")).mood == "close"


def test_claude_stops_when_the_user_removes_its_track(pmag, old_project, monkeypatch):
    pmag("track", "new", "Grand")
    chat_is_running(monkeypatch)
    assert pmag("track", "remove", "grand").exit_code == 0
    assert active_folder().track == "first"
    as_claude(monkeypatch)
    assert "removed the track you were on" in pmag("brief").stderr
    assert "removed the track you were on" in pmag("brief").stderr
    assert pmag("track", "list").exit_code == 0
    pmag("track", "switch", "first")
    assert active_folder().track == "first"


def test_an_id_finds_its_track_before_a_name_does(pmag, old_project):
    for _ in range(2):
        pmag("track", "new", "Grand")
        pmag("track", "remove", "Grand")
    assert "give its id" in pmag("track", "restore", "Grand").stderr
    assert answered(pmag, "track", "restore", "grand")["track"]["id"] == "grand"
    pmag("track", "rename", "first", "Couple")
    assert "has that name" in pmag("track", "new", "First").stderr


@pytest.mark.parametrize("empty", [False, True])
def test_an_imported_list_never_hides_a_project_that_was_there(
    pmag, old_project, tmp_path, empty
):
    pmag("track", "new", "Couple")
    pmag("track", "remove", "first")
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    if empty:
        shutil.rmtree(old_project.state)
    tracks_path(old_project.root).unlink(missing_ok=True)
    assert pmag("import", zip_path, "--project").exit_code == 0
    kept = saved_tracks(old_project.root)
    wanted = ("couple", ["couple"]) if empty else ("first", ["first", "couple"])
    assert (kept.current, kept.open_ids()) == wanted


def test_a_restored_id_never_equals_the_name_of_another_track(pmag, old_project):
    pmag("track", "new", "Grand")
    pmag("track", "remove", "grand")
    pmag("track", "new", "Grand")
    assert "rename that one" in pmag("track", "restore", "grand", "--as", "Old").stderr
    pmag("track", "rename", "Grand", "Bigger")
    assert pmag("track", "restore", "grand", "--as", "Old").exit_code == 0


@pytest.mark.parametrize("names", [["Work trip"], ["Work", "Work"]])
def test_an_export_holds_a_track_whose_name_looks_like_scratch(
    pmag, old_project, tmp_path, names
):
    for name in names[:-1]:
        pmag("track", "new", name)
        pmag("track", "remove", name)
    assert pmag("track", "new", names[-1]).exit_code == 0
    set_brief(active_folder(), {"mood": "wild"})
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    shutil.rmtree(old_project.state)
    assert pmag("import", zip_path, "--project").exit_code == 0
    assert brief(active_folder()).mood == "wild"


@pytest.mark.parametrize("others", [[], ["Grand"]])
def test_a_lost_list_gets_the_first_tracks_name_back(
    pmag, old_project, tmp_path, others
):
    pmag("track", "rename", "first", "Couple story")
    for name in others:
        pmag("track", "new", name)
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    tracks_path(old_project.root).unlink()
    assert pmag("import", zip_path, "--project").exit_code == 0
    kept = saved_tracks(old_project.root)
    assert [track.name for track in kept.tracks] == ["Couple story", *others]


def test_a_removed_first_track_never_takes_the_name_of_an_open_one(
    pmag, old_project, tmp_path
):
    pmag("track", "rename", "first", "Couple story")
    pmag("track", "new", "Grand")
    pmag("track", "remove", "first")
    pmag("track", "new", "Couple story")
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    tracks_path(old_project.root).unlink()
    assert pmag("import", zip_path, "--project").exit_code == 0
    names = [track.name for track in saved_tracks(old_project.root).tracks]
    assert names == ["First track", "Grand", "Couple story"]


def test_a_zip_with_a_track_name_that_could_fool_the_terminal_is_refused(
    pmag, old_project, tmp_path
):
    pmag("track", "new", "Grand")
    kept = saved_tracks(old_project.root)
    kept.named("grand").name = "Gr\x1b[2Jand"
    kept.save(tracks_path(old_project.root))
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    tracks_path(old_project.root).unlink()
    result = pmag("import", zip_path, "--project")
    assert "list of tracks is broken" in result.stderr


def test_an_imported_track_never_shares_a_name(pmag, old_project, tmp_path):
    pmag("track", "new", "Grand")
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    tracks_path(old_project.root).unlink()
    pmag("track", "rename", "first", "Grand")
    assert pmag("import", zip_path, "--project").exit_code == 0
    names = [track.name for track in saved_tracks(old_project.root).tracks]
    assert names == ["Grand", "Grand (2)"]
    assert "the id of another" in pmag("track", "remove", "grand").stderr
    for name, found in [("Grand", "first"), ("Grand (2)", "grand")]:
        assert answered(pmag, "track", "switch", name)["current"]["id"] == found


def test_an_import_reports_no_list_that_it_did_not_write(pmag, old_project, tmp_path):
    pmag("track", "rename", "first", "Couple")
    pmag("track", "rename", "Couple", "First track")
    zip_path = tmp_path / "kept.zip"
    assert pmag("export", zip_path, "--project").exit_code == 0
    tracks_path(old_project.root).unlink()
    assert answered(pmag, "import", zip_path, "--project")["added"] == []


def test_tracks_with_swapped_names_and_ids_can_still_be_restored(pmag, old_project):
    pmag("track", "new", "2024")
    pmag("track", "new", "2025")
    pmag("track", "remove", "2024")
    pmag("track", "rename", "2025", "2024")
    pmag("track", "remove", "2024")
    pmag("track", "restore", "2024", "--as", "2025")
    pmag("track", "remove", "2025")
    for name in ("2024", "2025"):
        assert answered(pmag, "track", "restore", name)["track"]["name"] == name
        pmag("track", "remove", name)
