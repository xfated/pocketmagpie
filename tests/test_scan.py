import json
import os
import shutil
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
import pytest
from helpers import ffmpeg, rotated_jpeg
from typer.testing import CliRunner

from pocketmagpie import scan as scanning
from pocketmagpie.cli import app
from pocketmagpie.scan import File, library, original, scan
from pocketmagpie.state import UserError, open_folder
from pocketmagpie.tools import run_tool

CLIPS = Path(__file__).parent / "synthetic"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def files(folder):
    return {file.path: file for file in library(folder).files}


def add(folder, clip, name=None):
    shutil.copy(CLIPS / clip, folder.root / (name or clip))


def convert(folder, clip, name, *options):
    output = folder.root / name
    source = ("-i", CLIPS / clip, "-c", "copy")
    run_tool("ffmpeg", *source, *options, output=output, folder=folder.root)


def test_scan_records_how_each_clip_was_shot(folder):
    add(folder, "portrait_hlg.mov")
    add(folder, "slow_motion.mp4")
    tag = "com.apple.quicktime."
    tags = [f"{tag}make=Apple", f"{tag}model=iPhone 17 Pro"]
    tags += [f"{tag}creationdate=2027-03-04T10:00:00-0800"]
    tags = [part for tag in tags for part in ("-metadata", tag)]
    keep = ("-movflags", "use_metadata_tags")
    convert(folder, "variable_rate.mp4", "dated.mov", *keep, *tags)
    convert(folder, "late_start.mp4", "late.MTS")
    convert(folder, "wide.mp4", "wide.mkv", "-aspect", "4:1")
    convert(folder, "landscape.mp4", "sound.mp4", "-vn")
    add(folder, "clicks.flac")
    cv2.imwrite(str(folder.root / "photo.jpg"), np.zeros((8, 8, 3)))
    result = scan(folder)
    assert (result.videos, result.audio, result.photos) == (5, 2, 1)
    assert (result.new, result.slow_motion) == (8, 1)
    found = files(folder)
    phone = found["portrait_hlg.mov"].video
    assert (phone.width, phone.height, phone.rotation) == (180, 320, -90)
    assert (phone.bit_depth, phone.transfer) == (10, "arib-std-b67")
    assert (phone.primaries, phone.matrix) == ("bt2020", "bt2020nc")
    assert (phone.start, phone.duration) == (0, 2)
    wide = found["wide.mkv"].video
    assert (wide.width, wide.height, wide.bit_depth) == (544, 136, 8)
    assert wide.duration == 1
    assert found["late.MTS"].video.start == pytest.approx(0.5, abs=0.03)
    dated = found["dated.mov"]
    assert dated.camera == "apple-iphone-17-pro"
    assert (dated.video.fps, dated.video.nominal_fps) == (27, 30)
    assert dated.taken.isoformat() == "2027-03-04T10:00:00-08:00"
    assert dated.wall_time_from_file
    assert (found["sound.mp4"].video, found["sound.mp4"].camera) == (None, None)
    clips = {file.clip: path for path, file in found.items() if file.clip}
    assert len(clips) == 6
    assert (clips["c001"], clips["c006"]) == ("dated.mov", "wide.mkv")
    assert found["photo.jpg"].video.width == 8


def test_a_video_with_only_a_utc_time_does_not_say_the_time_where_it_was_filmed(folder):
    tags = ("-metadata", "creation_time=2027-03-04T10:00:00Z")
    convert(folder, "landscape.mp4", "utc.mp4", *tags)
    scan(folder)
    found = files(folder)["utc.mp4"]
    assert found.taken and not found.wall_time_from_file


def test_photos_become_clips_with_their_upright_size(folder):
    rotated_jpeg(folder.root / "turned.jpg")
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "color=red:s=40x20",
        "-frames:v",
        "1",
        folder.root / "flat.png",
    )
    add(folder, "landscape.mp4")
    assert scan(folder).unreadable == {}
    found = files(folder)
    turned, flat = found["turned.jpg"], found["flat.png"]
    assert (turned.video.width, turned.video.height) == (16, 32)
    assert (flat.video.width, flat.video.height) == (40, 20)
    assert (turned.video.rotation, turned.video.fps, turned.video.duration) == (0, 1, 1)
    assert {turned.clip, flat.clip, found["landscape.mp4"].clip} == {
        "c001",
        "c002",
        "c003",
    }


def test_a_photo_saved_without_facts_by_an_older_scan_is_read_again(folder):
    rotated_jpeg(folder.root / "turned.jpg")
    scan(folder)
    saved = library(folder)
    saved.files[0].video = None
    saved.files[0].clip = None
    saved.save(folder.analysis / "library.json")
    (folder.root / "new.mp4").write_bytes(b"")
    scan(folder)
    [photo] = [file for file in library(folder).files if file.kind == "photo"]
    assert (photo.video.width, photo.clip) == (16, "c001")


def test_a_dng_stays_a_photo_file_without_a_clip_and_is_not_unreadable(folder):
    ffmpeg(
        "-f", "lavfi", "-i", "color=red:s=16x8", "-frames:v", "1", folder.root / "r.tif"
    )
    (folder.root / "r.tif").rename(folder.root / "raw.dng")
    assert scan(folder).unreadable == {}
    scan(folder)
    [raw] = library(folder).files
    assert (raw.kind, raw.video, raw.clip) == ("photo", None, None)


def test_an_animated_webp_is_unreadable_and_does_not_stop_the_scan(folder):
    animation = ["-f", "lavfi", "-i", "testsrc=s=64x48:d=0.5:r=4"]
    ffmpeg(*animation, "-c:v", "libwebp_anim", folder.root / "moving.webp")
    assert "moving.webp" in scan(folder).unreadable


def test_file_id_depends_on_the_size_and_three_places(tmp_path, monkeypatch):
    monkeypatch.setattr(scanning, "MB", 2)

    def file_id(data):
        (tmp_path / "a").write_bytes(data)
        return scanning._file_id(tmp_path / "a")

    assert file_id(b"aa--mmbb") == file_id(b"aa++mmbb")
    different = (b"aa--mmbb", b"aa-mmbb", b"aA--mmbb", b"aa--mMbb", b"aa--mmBb", b"")
    assert len({file_id(data) for data in different}) == 6


@pytest.mark.parametrize(
    ("facts", "is_photo", "expected"),
    [
        (
            {"CreationDate": "2025:10:21 14:03:57-07:00"},
            False,
            "2025-10-21 14:03:57-07:00",
        ),
        ({"CreateDate": "2025:10:21 21:03:57"}, False, "2025-10-21 21:03:57+00:00"),
        ({"CreateDate": "2025:10:21 14:03:57"}, True, "2025-10-21 14:03:57"),
        (
            {
                "DateTimeOriginal": "2025:10:21 14:03:57",
                "OffsetTimeOriginal": "-07:00",
            },
            True,
            "2025-10-21 14:03:57-07:00",
        ),
        ({"CreationDate": "2010:07:01 12:00:00-05:00 DST"}, False, "2010-07-01 17:00Z"),
        ({"CreateDate": "0001:01:01 00:00:01"}, True, None),
        ({"CreateDate": "0000:00:00 00:00:00"}, False, None),
        ({}, False, None),
    ],
)
def test_capture_time(facts, is_photo, expected):
    taken = scanning._taken(facts, is_photo)
    # A photo's time is in the time zone of this Mac.
    assert taken == (expected and datetime.fromisoformat(expected).astimezone())


def test_ids_survive_moves_and_files_that_go_away(folder, monkeypatch):
    add(folder, "wide.mp4", "b.mp4")
    add(folder, "landscape.mp4", "c.mp4")
    scan(folder)
    before = files(folder)
    (folder.root / "sub").mkdir()
    (folder.root / "b.mp4").rename(folder.root / "sub/new.mp4")
    (folder.root / "c.mp4").unlink()
    add(folder, "slow_motion.mp4", "a.mp4")
    reads = []
    read = scanning._read
    monkeypatch.setattr(
        scanning, "_read", lambda *args: reads.append(args[-1]) or read(*args)
    )
    result = scan(folder)
    after = files(folder)
    assert reads == ["a.mp4"]
    assert (result.new, result.missing, result.videos) == (1, 1, 2)
    assert after["sub/new.mp4"].id == before["b.mp4"].id
    assert after["sub/new.mp4"].clip == "c001"
    assert (after["c.mp4"].clip, after["c.mp4"].missing) == ("c002", True)
    assert after["a.mp4"].clip == "c003"


def test_exact_duplicates_are_one_file(folder):
    for name in ("a.mp4", "b.mp4", "c.mp4"):
        add(folder, "wide.mp4", name)
    assert scan(folder).duplicates == ["b.mp4", "c.mp4"]
    assert files(folder)["a.mp4"].copies == ["b.mp4", "c.mp4"]
    (folder.root / "a.mp4").unlink()
    assert scan(folder).duplicates == ["c.mp4"]


def test_files_with_impossible_facts_dont_stop_a_scan(folder, monkeypatch):
    add(folder, "wide.mp4")
    facts = {"width": 64, "height": 64, "duration": "2"}
    facts |= {"avg_frame_rate": "30/1", "r_frame_rate": "30/1"}
    wrong = [
        *({"width": None}, {"width": 0}, {"height": 0}, {"avg_frame_rate": "0/1"}),
        *({"sample_aspect_ratio": "1:0"}, {"duration": "0"}, {"duration": "86401"}),
    ]
    for change in wrong:
        answers = {
            "ffprobe": {"streams": [facts | change], "format": {}},
            "exiftool": [{"DateTimeOriginal": "x", "OffsetTimeOriginal": 8}],
        }
        answer = lambda tool, *args: json.dumps(answers[tool])  # noqa: B023
        monkeypatch.setattr(scanning, "run_tool", answer)
        assert "is missing or wrong" in scan(folder).unreadable["wide.mp4"], change
    (folder.root / "odd.jpg").write_bytes(b"photo")
    assert "odd.jpg" in scan(folder).unreadable


@pytest.mark.parametrize(
    ("name", "value"),
    [("id", "../x"), ("clip", "x"), ("taken", "2027-01-01T00:00:00")],
)
def test_a_damaged_library_is_refused(folder, name, value):
    file = {"id": "f_a", "path": "a.mp4", "copies": [], "kind": "video", name: value}
    folder.analysis.mkdir(parents=True)
    (folder.analysis / "library.json").write_text(json.dumps({"files": [file]}))
    with pytest.raises(UserError, match=f"broken at files.0.{name}"):
        scan(folder)


@pytest.mark.parametrize("where", ["absolute", "dots", "linked folder"])
def test_a_path_outside_the_folder_is_not_read(folder, tmp_path, where):
    outside = tmp_path / "Outside"
    outside.mkdir()
    target = outside / "wide.mp4"
    shutil.copy(CLIPS / "wide.mp4", target)
    (folder.root / "link").symlink_to(outside, target_is_directory=True)
    path = {
        "absolute": str(target),
        "dots": os.path.relpath(target, folder.root),
        "linked folder": "link/wide.mp4",
    }[where]
    file = File(id=scanning._file_id(target), path=path, copies=[], kind="video")
    assert (folder.root / path).is_file()
    with pytest.raises(UserError, match="outside the folder"):
        original(folder, file)


def test_an_unreadable_file_is_reported_and_tried_again(folder):
    (folder.root / "bad.mp4").write_bytes(b"half a file")
    (folder.root / "locked.mp4").touch(mode=0o000)
    add(folder, "wide.mp4")
    result = CliRunner().invoke(app, ["scan", "--json"])
    shown = json.loads(result.stdout)
    assert (shown["videos"], shown["new"]) == (1, 1)
    assert "Invalid data" in shown["unreadable"]["bad.mp4"]
    assert shown["unreadable"]["locked.mp4"] == "Permission denied"
    add(folder, "landscape.mp4", "bad.mp4")
    assert "2 videos" in CliRunner().invoke(app, ["scan"]).stdout
    status = CliRunner().invoke(app, ["status", "--json"]).stdout
    assert json.loads(status)["steps"]["scan"]["status"] == "ready"
