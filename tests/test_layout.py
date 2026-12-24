import json
import os
import shutil
import zipfile
from fcntl import LOCK_SH

import pytest

from pocketmagpie import state
from pocketmagpie.layout import bring_over, new_name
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
    "recipes/grand.json": json.dumps({"inputs": [SONG]}),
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
    "workflows.json",
    f"{FIRST}/artifacts/brief.json",
    f"{FIRST}/artifacts/picks.json",
    f"{FIRST}/artifacts/talk.json",
    f"{FIRST}/artifacts/edits/head.json",
    f"{FIRST}/artifacts/stamps/draft.json",
    f"{FIRST}/output/{DRAFT}",
    f"{GRAND}/artifacts/brief.json",
    f"{GRAND}/artifacts/audio/song.flac",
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
        if path.is_file() and path.suffix != ".lock"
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
    recipe = json.loads((folder.state / "recipes/grand.json").read_text())
    assert (trip / recipe["inputs"][0]["path"]).read_text() == "grand song"


def test_the_tracks_become_workflows_and_keep_their_names(trip):
    kept = saved_workflows(Folder(trip).root)
    assert (kept.current, kept.claude) == ("grand", "first")
    assert [each.name for each in kept.open()] == ["First workflow", "Grand"]


def test_a_move_that_was_cut_off_goes_on(trip, monkeypatch):
    rename, moved = os.rename, []

    def stop_after_a_few(old, new, **places):
        if len(moved) == 7:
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


def test_a_file_of_an_older_pmag_never_replaces_a_newer_one(trip):
    folder = Folder(trip)
    put(folder.state / "library.json", "older")
    Folder(trip)
    assert (folder.analysis / "library.json").read_text() == "{}"
    assert (folder.state / "older-pmag/library.json").read_text() == "older"
    assert files(trip) == NOW | {"older-pmag/library.json"}


@pytest.mark.parametrize("kind", [LOCK_SH, None])
def test_nothing_moves_while_an_older_pmag_works(trip, kind):
    before = files(trip)
    running = trip / ".pocketmagpie/project/stamps/video.lock"
    with (
        locked(running, **({"kind": kind} if kind else {})),
        pytest.raises(Busy, match="older PocketMagpie"),
    ):
        Folder(trip)
    assert files(trip) == before
    Folder(trip)
    assert files(trip) == NOW


def test_two_commands_that_open_it_at_once_move_it_once(trip, monkeypatch):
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


def test_a_link_in_the_older_layout_is_refused(trip, tmp_path):
    shutil.rmtree(trip / ".pocketmagpie/proxies")
    (tmp_path / "Elsewhere").mkdir()
    (trip / ".pocketmagpie/proxies").symlink_to(tmp_path / "Elsewhere")
    with pytest.raises(UserError, match="proxies is a link"):
        Folder(trip)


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
        assert new_name(name, {"first", "grand"}) == name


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
    assert (Folder(root).state / "folder.json").exists() is False


def write_older_zip(path):
    from pocketmagpie import backup

    sources = {f"project/{name}": text.encode() for name, text in OLD.items()}
    sources = {name: text for name, text in sources.items() if ".lock" not in name}
    backup.write_zip(path, sources, True, "trip")
    with zipfile.ZipFile(path) as made:
        members = {info.filename: made.read(info) for info in made.infolist()}
    manifest = json.loads(members[backup.MANIFEST_NAME])
    members[backup.MANIFEST_NAME] = json.dumps(manifest | {"format": 1}).encode()
    with zipfile.ZipFile(path, "w") as older:
        for name, content in members.items():
            older.writestr(name, content)
