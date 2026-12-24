import json
import os
import threading
import time

import pytest

from pocketmagpie import state
from pocketmagpie.state import (
    Busy,
    Folder,
    UserError,
    empty_folder,
    empty_place,
    locked,
)


@pytest.fixture
def trip(pmag, tmp_path):
    root = tmp_path / "Trip"
    root.mkdir()
    pmag("open", root)
    return root


PLACES = {
    "proxies": "analysis/proxies",
    "cache": "cache",
    "renders": "workflows/first/output",
}


def fill(root, sizes):
    for name, size in sizes.items():
        place = root / ".pocketmagpie" / PLACES[name]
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
    kept = (original, outside / "keep.txt")
    snapshot = {p: p.stat().st_mtime_ns for p in kept}

    result = pmag("clean", "--json")

    assert result.exit_code == 0
    assert json.loads(result.stdout) == {
        "freed": {"proxies": 200, "cache": 20, "renders": 2},
        "exports": 6,
    }
    for place in PLACES.values():
        assert list((trip / ".pocketmagpie" / place).iterdir()) == []
    assert {p: p.stat().st_mtime_ns for p in kept} == snapshot
    assert original.read_bytes() == b"original"
    assert (outside / "keep.txt").read_text() == "keep"
    assert (trip / "Exports/x.mp4").read_bytes() == b"export"


def test_the_plain_output_says_what_was_freed_and_what_to_run_next(pmag, trip):
    fill(trip, {"proxies": 1_000_000, "cache": 500, "renders": 0})
    plain = pmag("clean").stdout
    assert "Freed 2.0 MB: proxies 2.0 MB, cache 1.0 kB, renders 0 B." in plain
    assert "Exports holds 0 B and is never cleaned." in plain
    assert "Run pmag proxies before the next step." in plain


def test_cleaning_one_place_leaves_the_others(pmag, trip):
    fill(trip, {"proxies": 5, "cache": 5, "renders": 5})
    result = pmag("clean", "cache")
    assert "pmag proxies" not in result.stdout
    assert (trip / ".pocketmagpie/analysis/proxies/a.bin").exists()
    assert not (trip / ".pocketmagpie/cache/a.bin").exists()


def test_a_dry_run_is_the_storage_summary_and_deletes_nothing(pmag, trip):
    fill(trip, {"proxies": 100, "cache": 10, "renders": 1})
    (trip / "Exports").mkdir()
    (trip / "Exports/x.mp4").write_bytes(b"export")
    result = pmag("clean", "--dry-run", "--json")
    assert json.loads(result.stdout) == {
        "would_free": {"proxies": 200, "cache": 20, "renders": 2},
        "exports": 6,
    }
    assert (trip / ".pocketmagpie/analysis/proxies/a.bin").exists()
    assert "It would free" in pmag("clean", "--dry-run").stdout


def test_a_place_that_is_a_link_is_refused(pmag, trip, tmp_path):
    elsewhere = tmp_path / "Elsewhere"
    elsewhere.mkdir()
    (elsewhere / "f.txt").write_text("keep")
    (trip / ".pocketmagpie/workflows/first").mkdir(parents=True)
    (trip / ".pocketmagpie/workflows/first/output").symlink_to(elsewhere)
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
    assert "type /clean in the pmag pane beside the chat" in result.stderr
    assert (trip / ".pocketmagpie/analysis/proxies/a.bin").exists()


def test_a_clean_waits_for_a_running_step(pmag, trip, monkeypatch):
    fill(trip, {"proxies": 5})
    monkeypatch.setattr(state, "PATIENCE", 0.1)
    held, release = threading.Event(), threading.Event()

    def hold():
        with locked(Folder(trip).artifacts / "stamps/video.lock"):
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
    assert (trip / ".pocketmagpie/analysis/proxies/a.bin").exists()


def test_a_place_outside_the_three_is_refused(tmp_path):
    (tmp_path / ".pocketmagpie/stamps").mkdir(parents=True)
    with pytest.raises(UserError):
        empty_place(Folder(tmp_path), "stamps")
    assert (tmp_path / ".pocketmagpie/stamps").exists()


def test_a_missing_place_frees_nothing(tmp_path):
    assert empty_place(Folder(tmp_path), "cache") == 0
    assert not os.path.lexists(tmp_path / ".pocketmagpie/cache")


def test_a_clean_keeps_fresh_scratch_and_removes_old_scratch(pmag, trip):
    fill(trip, {"proxies": 5, "cache": 5, "renders": 5})
    state_folder = trip / ".pocketmagpie"
    fresh = [
        state_folder / "analysis/captions/work-abc",
        state_folder / "workflows/first/output/.partial-xyz",
    ]
    old = [
        state_folder / "analysis/captions/deep/work-def",
        state_folder / "analysis/proxies/.partial-clip",
    ]
    for folder in [*fresh, *old]:
        folder.mkdir(parents=True)
        (folder / "half.bin").write_bytes(b"z" * 3)
    partial_file = state_folder / "analysis/captions/.partial-x"
    partial_file.write_bytes(b"half")
    two_days_ago = time.time() - 2 * 24 * 3600
    for folder in old:
        os.utime(folder, (two_days_ago, two_days_ago))

    pmag("clean")

    assert all((folder / "half.bin").read_bytes() == b"zzz" for folder in fresh)
    assert partial_file.read_bytes() == b"half"
    assert not any(folder.exists() for folder in old)
    assert not (state_folder / "cache/a.bin").exists()
    assert not (state_folder / "cache/deep").exists()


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


def test_a_folder_inside_a_place_is_emptied_and_the_rest_of_the_place_is_kept(tmp_path):
    cache = tmp_path / ".pocketmagpie/cache"
    (cache / "segments").mkdir(parents=True)
    (cache / "segments/a.bin").write_bytes(b"xx")
    (cache / "features").mkdir()
    (cache / "features/b.bin").write_bytes(b"y")
    assert empty_folder(Folder(tmp_path), cache / "segments") == 2
    assert not (cache / "segments/a.bin").exists()
    assert (cache / "features/b.bin").exists()


def test_a_folder_inside_a_place_that_is_a_link_is_refused(tmp_path):
    cache = tmp_path / ".pocketmagpie/cache"
    cache.mkdir(parents=True)
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere/keep.bin").write_bytes(b"x")
    (cache / "segments").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(UserError, match="is a link"):
        empty_folder(Folder(tmp_path), cache / "segments")
    assert (tmp_path / "elsewhere/keep.bin").exists()
