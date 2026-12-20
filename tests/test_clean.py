import json
import os
import threading

import pytest

from pocketmagpie import state
from pocketmagpie.project import project_folder
from pocketmagpie.state import Busy, Folder, UserError, empty_place, locked, storage

PLACES = ("proxies", "cache", "renders")


@pytest.fixture
def trip(pmag, tmp_path):
    root = tmp_path / "Trip"
    root.mkdir()
    pmag("open", root)
    return root


def fill(root, sizes):
    for name, size in sizes.items():
        place = root / ".pocketmagpie" / name
        (place / "deep").mkdir(parents=True)
        (place / "a.bin").write_bytes(b"x" * size)
        (place / "deep/b.bin").write_bytes(b"y" * size)


def test_clean_empties_the_three_places_and_never_touches_originals_or_exports(
    pmag, trip, tmp_path
):
    original = trip / "clip.mov"
    original.write_bytes(b"original")
    outside = tmp_path / "Outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    (trip / "Exports").mkdir()
    (trip / "Exports/x.mp4").write_bytes(b"export")
    fill(trip, {"proxies": 100, "cache": 10, "renders": 1})
    (trip / ".pocketmagpie/cache/to_original").symlink_to(original)
    (trip / ".pocketmagpie/cache/to_folder").symlink_to(outside)
    before = [(p, p.stat().st_mtime_ns) for p in (original, outside / "keep.txt")]

    result = pmag("clean", "--json")

    assert result.exit_code == 0
    assert json.loads(result.stdout) == {
        "freed": {"proxies": 200, "cache": 20, "renders": 2},
        "exports": 6,
    }
    for name in PLACES:
        assert list((trip / ".pocketmagpie" / name).iterdir()) == []
    assert [(p, p.stat().st_mtime_ns) for p, _ in before] == before
    assert original.read_bytes() == b"original"
    assert (outside / "keep.txt").read_text() == "keep"
    assert (trip / "Exports/x.mp4").read_bytes() == b"export"


def test_the_plain_output_says_what_was_freed_and_what_to_run_next(pmag, trip):
    fill(trip, {"proxies": 1_000_000, "cache": 500, "renders": 0})
    plain = pmag("clean").stdout
    assert "Freed 2.0 MB: proxies 2.0 MB, cache 1.0 kB, renders 0 B." in plain
    assert "Exports holds 0 B and is never cleaned." in plain
    assert "Run pmag proxies before the next step." in plain
    assert "pmag proxies" not in pmag("clean", "cache").stdout


def test_a_dry_run_is_the_storage_summary_and_deletes_nothing(pmag, trip):
    fill(trip, {"proxies": 100, "cache": 10, "renders": 1})
    (trip / "Exports").mkdir()
    (trip / "Exports/x.mp4").write_bytes(b"export")
    result = pmag("clean", "--dry-run", "--json")
    sizes = storage(Folder(trip))
    assert json.loads(result.stdout) == {
        "would_free": {name: sizes[name] for name in PLACES},
        "exports": sizes["Exports"],
    }
    assert sizes["proxies"] == 200
    assert (trip / ".pocketmagpie/proxies/a.bin").exists()
    assert "It would free" in pmag("clean", "--dry-run").stdout


def test_only_the_chosen_places_are_cleaned(pmag, trip):
    fill(trip, {"proxies": 5, "cache": 5, "renders": 5})
    result = pmag("clean", "cache", "--json")
    assert json.loads(result.stdout)["freed"] == {"cache": 10}
    assert (trip / ".pocketmagpie/proxies/a.bin").exists()
    assert not (trip / ".pocketmagpie/cache/a.bin").exists()


def test_a_place_that_is_a_link_is_refused(pmag, trip, tmp_path):
    elsewhere = tmp_path / "Elsewhere"
    elsewhere.mkdir()
    (elsewhere / "f.txt").write_text("keep")
    (trip / ".pocketmagpie").mkdir(exist_ok=True)
    (trip / ".pocketmagpie/renders").symlink_to(elsewhere)
    result = pmag("clean", "renders")
    assert result.exit_code == 1
    assert "is a link" in result.stderr
    assert (elsewhere / "f.txt").read_text() == "keep"


def test_claude_can_see_the_sizes_but_not_clean(pmag, trip, monkeypatch):
    fill(trip, {"proxies": 5})
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    assert pmag("clean", "--dry-run").exit_code == 0
    result = pmag("clean")
    assert result.exit_code == 1
    assert "Only the user cleans up" in result.stderr
    assert (trip / ".pocketmagpie/proxies/a.bin").exists()


def test_a_clean_waits_for_a_running_step(pmag, trip, monkeypatch):
    fill(trip, {"proxies": 5})
    monkeypatch.setattr(state, "PATIENCE", 0.1)
    held, release = threading.Event(), threading.Event()

    def hold():
        with locked(project_folder(Folder(trip)) / "stamps/video.lock"):
            held.set()
            release.wait(5)

    thread = threading.Thread(target=hold)
    thread.start()
    held.wait(5)
    try:
        result = pmag("clean")
    finally:
        release.set()
        thread.join()
    assert result.exit_code == Busy.code
    assert (trip / ".pocketmagpie/proxies/a.bin").exists()


def test_a_place_outside_the_three_is_refused(tmp_path):
    (tmp_path / ".pocketmagpie/stamps").mkdir(parents=True)
    with pytest.raises(UserError):
        empty_place(Folder(tmp_path), "stamps")
    assert (tmp_path / ".pocketmagpie/stamps").exists()


def test_a_missing_place_frees_nothing(tmp_path):
    assert empty_place(Folder(tmp_path), "cache") == 0
    assert not os.path.lexists(tmp_path / ".pocketmagpie/cache")


def test_a_clean_leaves_the_scratch_folders_of_running_commands_alone(pmag, trip):
    fill(trip, {"proxies": 5, "cache": 5, "renders": 5})
    state_folder = trip / ".pocketmagpie"
    scratch = [
        state_folder / "cache/captions/work-abc",
        state_folder / "cache/captions/deep/work-def/inner",
        state_folder / "renders/.partial-xyz",
        state_folder / "proxies/.partial-clip",
    ]
    for folder in scratch:
        folder.mkdir(parents=True)
        (folder / "half.bin").write_bytes(b"z" * 3)

    result = pmag("clean", "--json")

    assert json.loads(result.stdout)["freed"] == {
        "proxies": 10,
        "cache": 10,
        "renders": 10,
    }
    assert all((folder / "half.bin").read_bytes() == b"zzz" for folder in scratch)
    assert not (state_folder / "cache/a.bin").exists()
    assert not (state_folder / "cache/deep").exists()


def test_a_clean_leaves_a_partial_file_of_a_writer_alone(pmag, trip):
    captions = trip / ".pocketmagpie/cache/captions"
    captions.mkdir(parents=True)
    (captions / ".partial-x").write_bytes(b"half")
    (captions / "done.json").write_bytes(b"done")

    pmag("clean")

    assert (captions / ".partial-x").read_bytes() == b"half"
    assert not (captions / "done.json").exists()


def test_a_file_that_vanishes_during_a_clean_counts_as_gone(tmp_path, monkeypatch):
    cache = tmp_path / ".pocketmagpie/cache"
    cache.mkdir(parents=True)
    (cache / "a.bin").write_bytes(b"x")
    (cache / "b.bin").write_bytes(b"yy")
    real = os.stat

    def stat_after_removing(name, **kwargs):
        if name == "a.bin" and (cache / "a.bin").exists():
            (cache / "a.bin").unlink()
        return real(name, **kwargs)

    monkeypatch.setattr(os, "stat", stat_after_removing)

    assert empty_place(Folder(tmp_path), "cache") == 2


def test_storage_leaves_out_scratch_like_a_clean(tmp_path):
    cache = tmp_path / ".pocketmagpie/cache"
    (cache / "work-a").mkdir(parents=True)
    (cache / "work-a/x.bin").write_bytes(b"xxx")
    (cache / ".partial-b").write_bytes(b"yy")
    (cache / "c.bin").write_bytes(b"z")

    assert storage(Folder(tmp_path))["cache"] == 1
