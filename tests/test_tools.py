import shutil
import socket
import subprocess
import threading
from pathlib import Path

import pytest

from pocketmagpie.tools import ToolError, find_tool, run_tool, stop

CLIP = Path(__file__).parent / "synthetic/landscape.mp4"
COPY = ("-i", CLIP, "-c", "copy")


def test_internet_addresses_are_refused_without_connecting():
    with socket.create_server(("127.0.0.1", 0)) as server:
        url = f"http://127.0.0.1:{server.getsockname()[1]}/clip.mp4"
        for name, args in (("ffprobe", [url]), ("ffmpeg", ["-i", url, "-f", "null"])):
            with pytest.raises(ToolError, match="Invalid argument"):
                run_tool(name, *args, timeout=5)
        server.settimeout(0)
        with pytest.raises(BlockingIOError):
            server.accept()


def test_a_playlist_named_like_a_clip_cannot_read_other_files(tmp_path):
    shutil.copy(CLIP, tmp_path / "private.mp4")
    playlist = tmp_path / "clip.mp4"
    playlist.write_text("ffconcat version 1.0\nfile private.mp4\n")
    with pytest.raises(ToolError):
        run_tool("ffprobe", playlist)


def test_an_existing_output_is_replaced_and_never_written_into(tmp_path):
    original = tmp_path / "original.mp4"
    original.write_bytes(b"precious")
    folder = tmp_path / "proxies"
    folder.mkdir()
    # ffmpeg would read the percent sign as a place for a frame number.
    output = folder / "100%d.mp4"
    output.hardlink_to(original)
    run_tool("ffmpeg", *COPY, output=output, folder=folder)
    assert original.read_bytes() == b"precious"
    assert output.stat().st_size > 1000
    assert list(folder.iterdir()) == [output]


def test_locations_do_not_reach_the_output(tmp_path):
    subtitles = tmp_path / "gps.srt"
    subtitles.write_text("1\n00:00:00,000 --> 00:00:01,000\nGPS(12.3456)\n")
    source = tmp_path / "source.mkv"
    tags = ["-metadata", "location=12.3456", "-metadata:s:v", "place=12.3456"]
    command = [find_tool("ffmpeg"), "-v", "error", "-i", CLIP, "-i", subtitles]
    subprocess.run([*command, "-c:v", "copy", *tags, source], check=True)
    assert source.read_bytes().count(b"12.3456") == 3
    copy = ("-i", source, "-c:v", "copy")
    output = tmp_path / "out.mkv"
    run_tool("ffmpeg", *copy, output=output, folder=tmp_path)
    assert b"12.3456" not in output.read_bytes()
    assert b"12.3456" not in run_tool("ffmpeg", *copy, "-f", "matroska")


def test_output_outside_the_folder_or_through_a_link_is_refused(tmp_path):
    root = tmp_path.resolve()
    (root / "originals").mkdir()
    (root / "proxies").mkdir()
    (root / "proxies/link").symlink_to(root / "originals")
    (root / "proxies/link.mp4").symlink_to(root / "originals/a.mp4")
    for name in (
        "originals/a.mp4",
        "proxies/../originals/a.mp4",
        "proxies/link/a.mp4",
        "proxies/link.mp4",
    ):
        with pytest.raises(ValueError, match="not inside"):
            run_tool("ffmpeg", *COPY, output=root / name, folder=root / "proxies")
    assert not list((root / "originals").iterdir())


def test_a_video_without_frames_is_a_failure(tmp_path):
    after_the_end = ("-ss", "99", "-i", CLIP, "-an", "-c:v", "libx264")
    with pytest.raises(ToolError):
        run_tool("ffmpeg", *after_the_end, output=tmp_path / "x.mp4", folder=tmp_path)
    assert not list(tmp_path.iterdir())


def test_a_failed_or_slow_run_leaves_nothing_behind(tmp_path):
    for args, reason, limit in (
        (("-i", tmp_path / "gone.mp4"), "No such file", 60),
        (("-re", *COPY), "stopped after 0 s", 0.2),
    ):
        with pytest.raises(ToolError, match=reason):
            output = tmp_path / "a.mp4"
            run_tool("ffmpeg", *args, output=output, folder=tmp_path, timeout=limit)
    assert not list(tmp_path.iterdir())


def test_a_tool_that_starts_slowly_gets_the_whole_list(tmp_path, monkeypatch):
    slow = tmp_path / "ffmpeg"
    slow.write_text("#!/bin/sh\n/bin/sleep 0.3\nexec /usr/bin/wc -c\n")
    slow.chmod(0o755)
    monkeypatch.setattr("pocketmagpie.tools.find_tool", lambda name: str(slow))
    paths = [Path("/") / ("d" * 88)] * 1000
    assert int(run_tool("ffmpeg", join=paths, timeout=5)) == 102_000


def test_a_run_can_be_stopped(tmp_path):
    event = threading.Event()
    token = stop.set(event)
    threading.Timer(0.3, event.set).start()
    try:
        with pytest.raises(KeyboardInterrupt):
            output = tmp_path / "out.mp4"
            run_tool("ffmpeg", "-re", *COPY, output=output, folder=tmp_path, timeout=5)
    finally:
        stop.reset(token)
    assert list(tmp_path.iterdir()) == []


def test_file_names_cannot_be_options():
    with pytest.raises(ValueError, match="not an absolute path"):
        run_tool("exiftool", Path("-delete_original.mp4"))


def test_exiftool_runs_no_code_from_the_current_folder(tmp_path, monkeypatch):
    (tmp_path / ".ExifTool_config").write_text("open(F, '>', 'ran'); 1;")
    monkeypatch.chdir(tmp_path)
    run_tool("exiftool", "-ver")
    assert not (tmp_path / "ran").exists()


def test_tools_see_no_secrets_and_run_with_nothing_set(monkeypatch, tmp_path):
    tool = tmp_path / "exiftool"
    tool.write_text("#!/bin/sh\n/usr/bin/env")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("SECRET", "yes")
    assert b"SECRET" not in run_tool("exiftool")


def test_joined_videos_can_have_any_name_but_list_no_others(tmp_path):
    clip = Path(__file__).parent / "synthetic/landscape.mp4"
    folder = tmp_path / "it's"
    folder.mkdir()
    ours = Path(shutil.copy(clip, folder / "a.mp4"))
    once = run_tool("ffmpeg", "-i", ours, "-c:v", "rawvideo", "-f", "rawvideo")
    raw = [
        "-map",
        "0:v",
        "-fps_mode",
        "passthrough",
        "-c:v",
        "rawvideo",
        "-f",
        "rawvideo",
    ]
    assert len(run_tool("ffmpeg", *raw, join=[ours, ours])) == 2 * len(once)

    with pytest.raises(ToolError, match="line break"):
        run_tool("ffmpeg", *raw, join=[Path(f"{ours}\nfile {clip}")])
    (folder / "list.m3u8").write_text(f"#EXTM3U\n#EXTINF:1,\n{ours}\n")
    with pytest.raises(ToolError, match="Invalid data"):
        run_tool("ffmpeg", *raw, join=[folder / "list.m3u8"])
