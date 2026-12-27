import json
import shutil
import subprocess
from contextlib import contextmanager

import pytest
from helpers import CLICKS, cut, make_trip, pmag
from typer.testing import CliRunner

from pocketmagpie import keys, techniques
from pocketmagpie.assemble import load_revision, revision_path
from pocketmagpie.cli import app
from pocketmagpie.effects import Use
from pocketmagpie.presets import presets
from pocketmagpie.scan import library
from pocketmagpie.sound import Placed
from pocketmagpie.state import FolderSettings, UserError, open_folder
from pocketmagpie.tools import find_tool
from pocketmagpie.transitions import Then

SMALL = {
    "draft": {"long_edge": 512},
    "formats": {"reels_vertical": {"long_edge": 256, "max_upscale": 1.58}},
}
FADE = {"way": "out", "colour": "black", "ease": "linear", "amount": 1.0}
BEATS = ([0.5, 1, 1.5, 2, 2.5], [0.5])
DOUBLE_SPEED = ([0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.25, 2.5], [0.5])


def fade(start, end):
    return Use(effect="fade", **{"from": start}, to=end, settings=FADE)


@pytest.fixture(autouse=True)
def software_draft(monkeypatch):
    monkeypatch.setattr("pocketmagpie.presets.HARDWARE", False)
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: BEATS)


@pytest.fixture(scope="module")
def edited(shared_template, tmp_path_factory):
    def build(root):
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
            make_trip(root, 192)
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            patch.setattr("pocketmagpie.song.find_beats", lambda samples: BEATS)
            folder = open_folder(root)
            FolderSettings(presets=SMALL).save(folder.state / "folder.json")
            cut(folder, {"look": {"preset": None}, "length": 2.1})
            pmag("proxies")
            pmag("song", CLICKS)
            pmag("sounds", "make", "tick", "--name", "tick")
            laid = load_revision(folder)
            laid.effects = [fade(0, 0.3), fade(1.0, 2.1), fade(1.5, 2.1)]
            laid.sounds = [
                Placed(sound="tick", at=0.25),
                Placed(sound="tick", at=1.5, typing_of="c001"),
            ]
            laid.clips[1].then = Then(transition="mix", length=0.2)
            laid.save(revision_path(folder, laid))
            pmag("render")

    return shared_template("techniques", build)


@pytest.fixture
def folder(edited, tmp_path):
    found = open_folder(shutil.copytree(edited, tmp_path / "Trip"))
    pmag("sounds", "make", "tick", "--name", "tick")
    return found


def run(*args, actor="claude"):
    return CliRunner(env={"PMAG_ACTOR": actor}).invoke(app, [*map(str, args)])


def probe(path):
    command = [find_tool("ffprobe"), "-v", "error", "-show_streams", "-show_format"]
    out = subprocess.run(
        [*command, "-of", "json", path], check=True, capture_output=True
    )
    return json.loads(out.stdout)


def test_saving_shots_keeps_their_edit_from_zero_without_clips_and_an_example(folder):
    made = pmag("technique", "save", "slow_mix", "--shots", "2-3", "--about", "a mix")
    assert made["length"] == 1.6
    assert made["shots"] == 2
    assert made["seconds_per_beat"] == 0.5
    [second, third] = made["fragment"]["clips"]
    assert (second["clip"], second["in"], second["until"]) == ("?1", 0, 1.0)
    assert second["then"]["transition"] == "mix"
    assert (third["clip"], third["until"]) == ("?2", 1.6)
    assert made["holes"] == ["?1: shot 1", "?2: shot 2"]
    effects = made["fragment"]["effects"]
    assert [(e["from"], e["to"]) for e in effects] == [(0.5, 1.6), (1.0, 1.6)]
    assert made["fragment"]["sounds"] == [{"sound": "tick", "at": 1.0}]
    assert made["left_out"] == []
    probed = probe(techniques.folder() / "slow_mix.mp4")
    video = next(s for s in probed["streams"] if s["codec_type"] == "video")
    assert max(video["width"], video["height"]) == techniques.EXAMPLE_LONG_EDGE
    assert float(probed["format"]["duration"]) == pytest.approx(1.6, abs=0.1)
    assert "tags" not in probed["format"] or "location" not in probed["format"]["tags"]
    assert (techniques.folder() / "slow_mix.jpg").stat().st_size > 0
    shown = pmag("technique", "show", "slow_mix")
    assert shown["fragment"] == made["fragment"]
    assert shown["sheet"].endswith("slow_mix.jpg")
    assert [each["name"] for each in pmag("technique")["techniques"]] == ["slow_mix"]


def test_what_starts_before_or_runs_after_the_shots_is_left_out_and_listed(folder):
    last = pmag("technique", "save", "last", "--shots", "3")
    assert [e["from"] for e in last["fragment"]["effects"]] == [0]
    assert last["left_out"] == ["effect 2 fade: it starts before the technique"]
    middle = pmag("technique", "save", "middle", "--shots", "2")
    assert "effects" not in middle["fragment"]
    assert middle["left_out"] == ["effect 2 fade: it runs on after the technique"]
    pmag("technique", "save", "first", "--shots", "1")
    placed = pmag("technique", "place", "first", "--at", "1")
    assert [(e["from"], e["to"]) for e in placed["fragment"]["effects"]] == [(1, 1.3)]


def test_a_taken_name_or_shots_outside_the_edit_are_refused(folder):
    pmag("technique", "save", "once", "--shots", "1")
    assert run("technique", "save", "once", "--shots", "2").exit_code == 1
    assert run("technique", "save", "other", "--shots", "3-4").exit_code == 1
    assert run("technique", "save", "Bad-Name", "--shots", "1").exit_code == 1
    assert run("technique", "place", "once", "--at", "nan").exit_code == 1


def test_placing_moves_it_to_a_beat_stretches_it_to_the_song_and_fills_clips(
    folder, monkeypatch
):
    pmag("technique", "save", "slow_mix", "--shots", "2-3")
    placed = pmag("technique", "place", "slow_mix", "--at", "1b", "--clips", "c001")
    assert placed["stretch"] == 1
    [second, third] = placed["fragment"]["clips"]
    assert (second["clip"], second["until"], third["clip"]) == ("c001", 2.0, "?2")
    assert placed["holes"] == ["?2: shot 2"]
    assert placed["fragment"]["sounds"][0]["at"] == 2.0
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: DOUBLE_SPEED)
    pmag("song", CLICKS)
    faster = pmag("technique", "place", "slow_mix", "--at", "2")
    assert faster["stretch"] == 0.5
    assert [c["until"] for c in faster["fragment"]["clips"]] == [2.5, 2.8]
    assert faster["fragment"]["clips"][0]["then"]["length"] == 0.1
    kept = pmag("technique", "place", "slow_mix", "--at", "2", "--no-stretch")
    assert [c["until"] for c in kept["fragment"]["clips"]] == [3.0, 3.6]


def test_placing_stretches_how_far_a_sound_reaches_and_fades(folder, monkeypatch):
    laid = load_revision(folder)
    edges = {
        "sound_before": 0.2,
        "sound_after": 0.4,
        "sound_fade_in": 0.1,
        "sound_fade_out": 0.3,
    }
    laid.clips[1] = laid.clips[1].model_copy(update={"sound": 0, **edges})
    laid.save(revision_path(folder, laid))
    pmag("technique", "save", "j_cut", "--shots", "2")
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: DOUBLE_SPEED)
    pmag("song", CLICKS)
    [shot] = pmag("technique", "place", "j_cut", "--at", "2")["fragment"]["clips"]
    assert {name: shot[name] for name in edges} == {
        "sound_before": 0.1,
        "sound_after": 0.2,
        "sound_fade_in": 0.05,
        "sound_fade_out": 0.15,
    }


def test_a_placed_technique_builds(folder):
    pmag("technique", "save", "slow_mix", "--shots", "2-3")
    placed = pmag(
        "technique", "place", "slow_mix", "--at", "0.5", "--clips", "c002,c001"
    )
    lengths = {file.id: file.video.duration for file in library(folder).files}
    shots = {"shots": [], "lengths": lengths}
    (folder.analysis / "shots.json").write_text(json.dumps(shots))
    plan = pmag("build")
    second, third = placed["fragment"]["clips"]
    plan["clips"] = [plan["clips"][0], second, third | {"in": 1.0}]
    plan["effects"] = placed["fragment"]["effects"]
    plan["sounds"] = placed["fragment"]["sounds"]
    built = pmag("build", json.dumps(plan))
    assert built["cuts"] == [0.5, 1.5, 2.1]


def test_removing_a_technique_deletes_its_files_and_leaves_a_link_s_target(
    folder, tmp_path
):
    pmag("technique", "save", "once", "--shots", "1")
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(b"kept")
    (techniques.folder() / "once.jpg").unlink()
    (techniques.folder() / "once.jpg").symlink_to(outside)
    assert run("technique", "remove", "once").exit_code == 0
    assert list(techniques.folder().iterdir()) == []
    assert outside.read_bytes() == b"kept"
    assert run("technique", "remove", "once").exit_code == 1


def keep_technique(name, *suffixes):
    kept = techniques.folder()
    kept.mkdir(parents=True, exist_ok=True)
    techniques.Technique(
        name=name,
        about="cells land",
        length=1.5,
        shots=1,
        holes=[],
        fragment={"clips": []},
        by="claude",
        at="2026-01-01T00:00:00+00:00",
    ).save(kept / f"{name}.json")
    for suffix in suffixes:
        (kept / f"{name}{suffix}").write_bytes(suffix.encode())


def test_renaming_moves_the_example_and_the_sheet_and_the_name_inside(tmp_path):
    keep_technique("grid", ".mp4", ".jpg")
    assert run("technique", "rename", "grid", "cells").exit_code == 0
    assert sorted(path.name for path in techniques.folder().iterdir()) == [
        "cells.jpg",
        "cells.json",
        "cells.mp4",
    ]
    assert techniques.find("cells").name == "cells"
    assert (techniques.folder() / "cells.mp4").read_bytes() == b".mp4"


def test_renaming_refuses_a_missing_name_a_bad_name_a_taken_name_and_a_linked_folder(
    tmp_path,
):
    keep_technique("grid")
    keep_technique("cells")
    for old, new, said in [
        ("nothing", "other", "no technique called nothing"),
        ("grid", "Not Allowed", "is not allowed"),
        ("grid", "cells", "already used"),
    ]:
        result = run("technique", "rename", old, new)
        assert result.exit_code == 1 and said in result.stderr
    assert techniques.names() == ["cells", "grid"]
    moved = tmp_path / "moved"
    techniques.folder().rename(moved)
    techniques.folder().symlink_to(moved)
    result = run("technique", "rename", "grid", "other")
    assert result.exit_code == 1 and "is a link" in result.stderr
    assert sorted(path.name for path in moved.iterdir()) == ["cells.json", "grid.json"]


def test_renaming_drops_a_linked_example_without_following_it(tmp_path):
    keep_technique("grid")
    outside = tmp_path / "private.mp4"
    outside.write_bytes(b"private")
    (techniques.folder() / "grid.mp4").symlink_to(outside)
    assert run("technique", "rename", "grid", "cells").exit_code == 0
    assert outside.read_bytes() == b"private"
    assert techniques.shown("cells").example is None
    assert not (techniques.folder() / "grid.mp4").is_symlink()


def test_a_rename_that_stops_half_way_leaves_the_technique_under_its_old_name(
    monkeypatch,
):
    keep_technique("grid", ".mp4", ".jpg")

    def stop(self, path):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(techniques.Technique, "save", stop)
        with pytest.raises(OSError):
            techniques.rename("grid", "cells")
    assert techniques.find("grid").name == "grid"
    assert (techniques.folder() / "grid.mp4").read_bytes() == b".mp4"
    assert (techniques.folder() / "grid.jpg").read_bytes() == b".jpg"
    assert run("technique", "rename", "grid", "cells").exit_code == 0
    assert (techniques.folder() / "cells.mp4").read_bytes() == b".mp4"


def test_a_stray_clip_of_the_new_name_is_not_adopted():
    keep_technique("grid")
    (techniques.folder() / "cells.mp4").write_bytes(b"stray")
    assert run("technique", "rename", "grid", "cells").exit_code == 0
    assert techniques.shown("cells").example is None


def test_a_technique_removed_while_a_rename_waits_for_the_lock_is_not_brought_back(
    monkeypatch,
):
    keep_technique("grid", ".mp4")
    real = techniques.locked

    @contextmanager
    def removed_first(path):
        for each in techniques.folder().glob("grid.*"):
            each.unlink()
        with real(path):
            yield

    monkeypatch.setattr(techniques, "locked", removed_first)
    with pytest.raises(UserError, match="no technique called grid"):
        techniques.rename("grid", "cells")
    assert list(techniques.folder().iterdir()) == []


def test_a_technique_moves_the_reel_times_inside_a_matte_but_not_its_pace():
    def inset(start, matte, settings):
        return {"from": start, "matte": {"matte": matte, "settings": settings}}

    pieces = [{"at": [0.5, 0.5], "lands": 5.5}]
    fragment = [
        inset(5, "string", {"x": [{"at": 5.5, "value": 0.2}]}),
        inset(5, "subject", {"pieces": pieces}),
        inset(5, "wipe", {"from": 0.2, "to": 0.8}),
    ]
    moved = keys.moved_in_time(fragment, lambda time: time - 5)
    assert moved == [
        inset(0, "string", {"x": [{"at": 0.5, "value": 0.2}]}),
        inset(0, "subject", {"pieces": [pieces[0] | {"lands": 0.5}]}),
        inset(0, "wipe", {"from": 0.2, "to": 0.8}),
    ]


def test_a_technique_drops_a_held_camera_because_its_moment_is_of_the_old_clip():
    held, smoothed = {"hold": 12.4}, {"smoothing": 1, "edges": "zoom"}
    kept = [
        techniques._without_clip({"clip": "c001", "in": 11, "steady": each}, "?1")
        for each in (held, smoothed)
    ]
    assert kept == [
        {"clip": "?1", "in": 0},
        {"clip": "?1", "in": 0, "steady": smoothed},
    ]


@pytest.mark.parametrize(
    "frames_off, is_on_the_shot", [(-0.000003, True), (0.4, True), (0.6, False)]
)
def test_what_starts_within_half_a_frame_before_the_shots_is_on_them(
    folder, frames_off, is_on_the_shot
):
    frame = 1 / presets(folder).defaults.fps
    laid = load_revision(folder)
    laid.effects = [fade(1.5 - frames_off * frame, 2.1)]
    laid.save(revision_path(folder, laid))

    made = pmag("technique", "save", "last", "--shots", "3")

    kept = [(e["from"], e["to"]) for e in made["fragment"].get("effects", [])]
    if is_on_the_shot:
        assert kept == [(0, 0.6)]
        assert made["left_out"] == []
    else:
        assert kept == []
        assert made["left_out"] == ["effect 1 fade: it starts before the technique"]


@pytest.mark.parametrize("fps", [25, 60])
@pytest.mark.parametrize("off", [-0.000001, 0.000001, -0.004, 0.004])
def test_what_is_on_an_edge_of_the_shots_to_within_half_a_frame_is_on_it(fps, off):
    collage = {"from": 1 + off, "to": 2 + off, "cells": []}
    plan = {
        "clips": [{"clip": "c001", "until": 1}, {"clip": "c002", "until": 2}],
        "collages": [collage],
        "sounds": [{"sound": "tick", "at": 1 + off}, {"sound": "tick", "at": 2 + off}],
    }

    cut_out = techniques._cut_out(plan, 2, 2, fps)

    [kept] = cut_out.fragment["collages"]
    assert (kept["from"], kept["to"]) == (0, 1)
    assert [each["at"] for each in cut_out.fragment["sounds"]] == [max(0, off)]
    assert cut_out.left_out == []
