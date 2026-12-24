import json
import os
import shutil
import zipfile
from errno import EROFS
from fcntl import LOCK_EX, LOCK_SH
from pathlib import Path

import pytest

from pocketmagpie import backup, layout, state
from pocketmagpie.layout import bring_over, name_in_new_layout
from pocketmagpie.pipeline import _cause
from pocketmagpie.state import (
    Activity,
    Busy,
    Folder,
    Stamp,
    UserError,
    locked,
    saved_workflows,
)

STAMP = {
    "ran_at": "2026-12-01T10:00:00Z",
    "actor": "claude",
    "inputs": {"revision": "b2:1"},
    "result": "ok",
}
DRAFT = "trip-reel-r1-draft-0123abcd.mp4"
GRAND_DRAFT = "trip--grand-reel-r1-draft-0123abcd.mp4"
SONG = {"role": "song", "path": ".pocketmagpie/tracks/grand/project/audio/song.flac"}
SHOWN = {"role": "draft", "path": f".pocketmagpie/renders/{GRAND_DRAFT}", "shots": 3}
OLD = {
    "library.json": "{}",
    "tags.json": "tags",
    "notes.json": "notes",
    "brief.json": "brief",
    "picks.json": "picks",
    "talk.json": "talk",
    "tracks.json": json.dumps(
        {
            "current": "grand",
            "claude": "first",
            "tracks": [
                {"id": "first", "name": "First track"},
                {"id": "grand", "name": "Grand"},
            ],
        }
    ),
    "stamps/scan.json": json.dumps(
        STAMP | {"step": "scan", "outputs": ["library.json"]}
    ),
    "stamps/brief.lock": "",
    "proxies/f_1-a.mp4": "small",
    "cache/captions/a.json": "heard",
    "cache/watch/deep/b.json": "seen",
    "cache/segments/s.mp4": "drawn",
    f"renders/{DRAFT}": "draft",
    f"renders/{GRAND_DRAFT}": "grand draft",
    "recipes/grand.json": json.dumps({"inputs": [SONG, SHOWN], "about": "Zoë"}),
    "recipes/broken.json": "{",
    "project/stamps/broken.json": "{",
    "project/shots.json": "shots",
    "project/stamps/analyse.json": json.dumps(
        STAMP | {"step": "analyse", "outputs": ["shots.json"]}
    ),
    "project/stamps/draft.json": json.dumps(
        STAMP | {"step": "draft", "outputs": [f"../renders/{DRAFT}"]}
    ),
    "project/edits/head.json": "head",
    "tracks/grand/brief.json": "grand brief",
    "tracks/grand/project/audio/song.flac": "grand song",
    "tracks/grand/project/stamps/draft.json": json.dumps(
        STAMP | {"step": "draft", "outputs": [f"../../../renders/{GRAND_DRAFT}"]}
    ),
    "tracks/grand/project/stamps/final.json": json.dumps(
        STAMP | {"step": "final", "outputs": ["../../../../Exports/x.mp4"]}
    ),
}
FIRST, GRAND = "workflows/first", "workflows/grand"
NOW = {
    "analysis/library.json",
    "analysis/tags.json",
    "analysis/shots.json",
    "analysis/stamps/scan.json",
    "analysis/stamps/analyse.json",
    "analysis/proxies/f_1-a.mp4",
    "analysis/captions/a.json",
    "analysis/watch/deep/b.json",
    "cache/segments/s.mp4",
    "notes.json",
    "recipes/grand.json",
    "recipes/broken.json",
    "workflows.json",
    f"{FIRST}/artifacts/brief.json",
    f"{FIRST}/artifacts/picks.json",
    f"{FIRST}/artifacts/talk.json",
    f"{FIRST}/artifacts/edits/head.json",
    f"{FIRST}/artifacts/stamps/broken.json",
    f"{FIRST}/artifacts/stamps/draft.json",
    f"{FIRST}/output/{DRAFT}",
    f"{GRAND}/artifacts/brief.json",
    f"{GRAND}/artifacts/audio/song.flac",
    f"{GRAND}/artifacts/stamps/draft.json",
    f"{GRAND}/artifacts/stamps/final.json",
    f"{GRAND}/output/{GRAND_DRAFT}",
}


def put(place, content):
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text(content)


@pytest.fixture
def trip(tmp_path):
    root = tmp_path / "Trip"
    for name, content in OLD.items():
        put(root / ".pocketmagpie" / name, content)
    put(root / "clip.mov", "original")
    put(root / "Exports/x.mp4", "final")
    return root


def files(root):
    place = root / ".pocketmagpie"
    return {
        path.relative_to(place).as_posix()
        for path in place.rglob("*")
        if path.is_file() and path.suffix not in (".lock", ".wait")
    }


def made_by(stamp):
    outputs = Stamp.load(stamp).outputs
    return [(stamp.parent.parent / output).resolve() for output in outputs]


def test_an_older_project_is_moved_when_it_is_opened(trip):
    folder = Folder(trip)
    assert files(trip) == NOW
    assert not {"project", "tracks", "renders", "proxies"} & {
        path.name for path in folder.state.iterdir()
    }
    assert (folder.output / DRAFT).read_text() == "draft"
    grand = Folder(trip, "grand")
    assert (grand.artifacts / "brief.json").read_text() == "grand brief"
    assert (trip / "clip.mov").read_text() == "original"
    assert (trip / "Exports/x.mp4").read_text() == "final"


def test_what_steps_made_is_still_found_after_the_move(trip):
    folder, grand = Folder(trip), Folder(trip, "grand")
    assert made_by(folder.analysis / "stamps/scan.json") == [
        folder.analysis / "library.json"
    ]
    assert made_by(folder.analysis / "stamps/analyse.json") == [
        folder.analysis / "shots.json"
    ]
    assert made_by(folder.artifacts / "stamps/draft.json") == [folder.output / DRAFT]
    assert made_by(grand.artifacts / "stamps/final.json") == [trip / "Exports/x.mp4"]
    assert made_by(grand.artifacts / "stamps/draft.json") == [
        grand.output / GRAND_DRAFT
    ]
    recipe = json.loads((folder.state / "recipes/grand.json").read_text())
    song, shown = recipe["inputs"]
    assert (trip / song["path"]).read_text() == "grand song"
    assert (trip / shown["path"]).read_text() == "grand draft"
    assert (recipe["about"], shown["shots"]) == ("Zoë", 3)


def test_the_tracks_become_workflows_and_keep_their_names(trip):
    kept = saved_workflows(Folder(trip).root)
    assert (kept.current, kept.claude) == ("grand", "first")
    assert [each.name for each in kept.open()] == ["First workflow", "Grand"]


@pytest.mark.parametrize("moves", [1, 4, 7, 10, 13])
def test_a_move_that_was_cut_off_goes_on(trip, monkeypatch, moves):
    rename, moved = os.rename, []

    def stop_after_a_few(old, new, **places):
        if len(moved) == moves:
            raise KeyboardInterrupt
        moved.append(new)
        return rename(old, new, **places)

    monkeypatch.setattr("pathlib.os.rename", stop_after_a_few)
    with pytest.raises(KeyboardInterrupt):
        Folder(trip)
    monkeypatch.undo()
    assert files(trip) != NOW
    Folder(trip)
    assert files(trip) == NOW


def test_a_cut_off_move_of_a_project_with_only_its_clips_goes_on(tmp_path, monkeypatch):
    state = tmp_path / ".pocketmagpie"
    for name in ["library.json", "stamps/scan.json"]:
        put(state / name, OLD[name])

    def stop(path, content):
        raise KeyboardInterrupt

    monkeypatch.setattr(layout, "_write", stop)
    with pytest.raises(KeyboardInterrupt):
        Folder(tmp_path)
    monkeypatch.undo()
    folder = Folder(tmp_path)
    assert made_by(folder.analysis / "stamps/scan.json") == [
        folder.analysis / "library.json"
    ]


def test_a_file_of_an_older_pmag_never_replaces_a_newer_one(trip):
    folder = Folder(trip)
    put(folder.state / "library.json", "older")
    stamp = json.dumps(STAMP | {"step": "older", "outputs": []})
    put(folder.state / "project/stamps/draft.json", stamp)
    Folder(trip)
    assert Stamp.load(folder.artifacts / "stamps/draft.json").step == "draft"
    assert (folder.analysis / "library.json").read_text() == "{}"
    put(folder.state / "library.json", "older again")
    Folder(trip)
    aside = folder.state / "older-pmag"
    assert (aside / "library.json").read_text() == "older"
    assert (aside / "library-2.json").read_text() == "older again"
    assert files(trip) == NOW | {
        "older-pmag/library.json",
        "older-pmag/library-2.json",
        "older-pmag/project/stamps/draft.json",
    }


@pytest.mark.parametrize(
    ("name", "kind"),
    [("video.lock", LOCK_EX), ("vet.lock", LOCK_SH), ("question-1.wait", LOCK_SH)],
)
def test_nothing_moves_while_an_older_pmag_works(trip, name, kind):
    running = trip / ".pocketmagpie/project/stamps" / name
    put(running, "")
    before = files(trip)
    with (
        locked(running, kind=kind),
        pytest.raises(Busy, match="still working on it"),
    ):
        Folder(trip)
    assert files(trip) == before
    Folder(trip)
    assert files(trip) == NOW


def test_a_held_layout_lock_stops_a_move_and_a_second_move_changes_nothing(
    trip, monkeypatch
):
    monkeypatch.setattr(state, "PATIENCE", 0)
    lock = trip / ".pocketmagpie/stamps/layout.lock"
    descriptor = state._flock(lock)
    try:
        with pytest.raises(Busy):
            Folder(trip)
    finally:
        os.close(descriptor)
    Folder(trip)
    bring_over(trip / ".pocketmagpie")
    assert files(trip) == NOW


@pytest.mark.parametrize(
    "link", ["proxies", "analysis/watch", "workflows/grand", "older-pmag"]
)
def test_nothing_moves_through_a_link(trip, tmp_path, link):
    place = trip / ".pocketmagpie" / link
    shutil.rmtree(place, ignore_errors=True)
    place.parent.mkdir(exist_ok=True)
    (tmp_path / "Elsewhere").mkdir()
    place.symlink_to(tmp_path / "Elsewhere")
    before = files(trip)
    with pytest.raises(UserError, match=f"{place.name} is a link"):
        Folder(trip)
    assert files(trip) == before
    assert not list((tmp_path / "Elsewhere").iterdir())


def test_a_list_of_tracks_that_is_broken_is_named_and_loses_no_draft(trip):
    listed = trip / ".pocketmagpie/tracks.json"
    good = listed.read_text()
    listed.write_text("{bad")
    with pytest.raises(UserError, match="bring the workflows back from a pmag export"):
        Folder(trip)
    listed.unlink()
    Folder(trip)
    listed.write_text(good)
    Folder(trip)
    assert files(trip) == NOW


def test_a_folder_that_cant_be_written_to_says_so(trip, monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError(EROFS, "Read-only file system")

    monkeypatch.setattr(layout, "locked", refuse)
    with pytest.raises(UserError, match="must be moved to the new layout"):
        Folder(trip)


def test_a_recipe_that_is_no_file_stops_nothing(trip):
    os.mkfifo(trip / ".pocketmagpie/recipes/pipe.json")
    Folder(trip)
    assert files(trip) == NOW


def test_the_log_from_before_the_move_still_says_what_changed(trip):
    line = Activity(
        at="2026-12-02T10:00:00Z",
        seconds=1,
        actor="claude",
        command="song x",
        changed={"project/beats.json": "2026-12-02T10:00:00Z"},
        result="ok",
    )
    since = Stamp.model_validate(STAMP | {"step": "a", "outputs": []}).ran_at
    own = f"{FIRST}/artifacts"
    assert _cause([line], "beats.json", since, own).command == "song x"


def test_names_of_the_new_layout_stay(trip):
    for name in [*NOW, "folder.json", "references/a.mp4", "project"]:
        assert name_in_new_layout(name, {"first", "grand"}) == name


def test_an_older_export_is_imported_into_the_new_layout(pmag, trip, tmp_path):
    zip_path = tmp_path / "older.zip"
    write_older_zip(zip_path)
    root = tmp_path / "Other/Trip"
    root.mkdir(parents=True)
    pmag("open", root)
    result = pmag("import", zip_path, "--project")
    assert result.exit_code == 0, result.stderr
    assert NOW <= files(root)
    assert saved_workflows(root).open_ids() == ["first", "grand"]
    assert not (Folder(root).state / "folder.json").exists()


def write_older_zip(path):
    sources = {
        f"project/{name}": text.encode()
        for name, text in OLD.items()
        if not name.endswith(".lock")
    }
    backup.write_zip(path, sources, True, "trip")
    with zipfile.ZipFile(path) as made:
        members = {info.filename: made.read(info) for info in made.infolist()}
    manifest = json.loads(members[backup.MANIFEST_NAME])
    members[backup.MANIFEST_NAME] = json.dumps(manifest | {"format": 1}).encode()
    with zipfile.ZipFile(path, "w") as older:
        for name, content in members.items():
            older.writestr(name, content)


def test_a_companion_file_that_macos_moves_along_does_not_stop_the_move(
    trip, monkeypatch
):
    place = trip / ".pocketmagpie"
    put(place / "proxies/._f_1-a.mp4", "attributes")
    put(place / "tracks/grand/._brief.json", "attributes")
    rename, unlink = Path.rename, Path.unlink

    def companion(path):
        return path.with_name(f"._{path.name}")

    def rename_both(path, target):
        if companion(path).exists():
            rename(companion(path), companion(Path(target)))
        return rename(path, target)

    def unlink_both(path, missing_ok=False):
        if not path.name.startswith("._"):
            unlink(companion(path), missing_ok=True)
        unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "rename", rename_both)
    monkeypatch.setattr(Path, "unlink", unlink_both)
    bring_over(place)
    assert {name for name in files(trip) if "/._" not in name} == NOW
