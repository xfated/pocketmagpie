import itertools
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from helpers import script

from pocketmagpie import tools
from pocketmagpie.state import UserError
from pocketmagpie.tools import (
    Stalled,
    ToolError,
    ffmpeg_filters,
    ffmpeg_reads_options_from_files,
    find_tool,
    node_version,
    printed_by,
    remote_addresses,
    run_program,
    run_tool,
    stop,
    stream_values,
)

CLIP = Path(__file__).parent / "synthetic/landscape.mp4"
COPY = ("-i", CLIP, "-c", "copy")


def test_the_filters_of_ffmpeg_can_be_listed():
    assert " scale " in ffmpeg_filters()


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


def test_what_a_video_says_is_read_when_it_also_has_side_data(tmp_path):
    turned = ["-display_rotation", "90", "-i", CLIP, "-an", "-c", "copy"]
    movie = tmp_path / "turned.mp4"
    subprocess.run(["ffmpeg", "-v", "error", *turned, movie], check=True)

    width, height, seconds = stream_values(movie, "width", "height", "duration")

    assert (int(width), int(height)) == (320, 180)
    assert float(seconds) > 0


def test_a_failed_or_slow_run_leaves_nothing_behind(tmp_path):
    for args, reason, limit in (
        (("-i", tmp_path / "gone.mp4"), "No such file", 60),
        (("-re", *COPY), "stopped after 0 s", 0.2),
    ):
        with pytest.raises(ToolError, match=reason):
            output = tmp_path / "a.mp4"
            run_tool("ffmpeg", *args, output=output, folder=tmp_path, timeout=limit)
    assert not list(tmp_path.iterdir())


def ffmpeg_that_aborts(folder, monkeypatch, times):
    runs = folder / "runs"
    fake = folder / "ffmpeg"
    script(
        fake,
        f"""echo x >> "{runs}"
for last; do :; done
[ -f "$last" ] && exit 1
[ "$last" = pipe:1 ] && last=/dev/stdout
echo half > "$last"
[ $(wc -l < "{runs}") -le {times} ] && kill -ABRT $$
echo whole > "$last"
""",
    )
    monkeypatch.setattr(tools, "find_tool", lambda name: str(fake))
    return runs


@pytest.mark.parametrize("saved", [True, False])
def test_an_ffmpeg_that_aborts_is_run_once_more(tmp_path, monkeypatch, saved):
    folder = tmp_path / "drafts"
    folder.mkdir()
    ffmpeg_that_aborts(tmp_path, monkeypatch, times=1)
    output = folder / "a.mp4" if saved else None
    printed = run_tool("ffmpeg", output=output, folder=folder)
    assert (output.read_bytes() if output else printed).endswith(b"whole\n")


def test_the_second_run_finds_no_file_that_the_first_one_wrote(tmp_path, monkeypatch):
    ffmpeg_that_aborts(tmp_path, monkeypatch, times=1)
    beside = tmp_path / "pictures.rgb"
    beside.write_bytes(b"half")
    run_tool("ffmpeg", also_writes=beside)
    assert not beside.exists()


def test_an_ffmpeg_that_aborts_twice_fails(tmp_path, monkeypatch):
    runs = ffmpeg_that_aborts(tmp_path, monkeypatch, times=9)
    with pytest.raises(ToolError, match="ffmpeg failed"):
        run_tool("ffmpeg")
    assert len(runs.read_text().split()) == 2


def ffmpeg_that_waits_then_saves_its_input(tmp_path, monkeypatch, cpu_readings):
    fake = tmp_path / "ffmpeg"
    fake.write_text(f"""#!{sys.executable}
import pathlib, sys, time
time.sleep(1)
pathlib.Path(sys.argv[-1]).write_bytes(sys.stdin.buffer.read())
""")
    fake.chmod(0o755)
    monkeypatch.setattr("pocketmagpie.tools.find_tool", lambda name: str(fake))
    monkeypatch.setattr(tools, "_cpu_seconds", lambda pid: next(cpu_readings))
    folder = tmp_path / "out"
    folder.mkdir()
    return folder


def test_a_run_that_keeps_working_may_take_longer_than_the_limit(tmp_path, monkeypatch):
    readings = itertools.count(0.01, 0.01)
    folder = ffmpeg_that_waits_then_saves_its_input(tmp_path, monkeypatch, readings)
    output = folder / "a.mp4"
    joined = [tmp_path / "shot.mp4"]
    run_tool(
        "ffmpeg",
        join=joined,
        output=output,
        folder=folder,
        timeout=0.2,
        while_working=True,
    )
    assert output.read_text() == f"file 'file:{joined[0]}'\n"


def test_a_run_that_stops_working_is_stopped_and_leaves_nothing(tmp_path, monkeypatch):
    readings = itertools.count(5, 0.001)
    folder = ffmpeg_that_waits_then_saves_its_input(tmp_path, monkeypatch, readings)
    message = "did no work for 0 s. Fix: quit other heavy apps"
    with pytest.raises(Stalled, match=message):
        output = folder / "a.mp4"
        run_tool(
            "ffmpeg", output=output, folder=folder, timeout=0.2, while_working=True
        )
    assert not list(folder.iterdir())


def test_a_run_that_ends_while_its_processor_time_is_read_keeps_its_output(
    tmp_path, monkeypatch
):
    def ended_meanwhile():
        time.sleep(1.5)
        yield 0

    folder = ffmpeg_that_waits_then_saves_its_input(
        tmp_path, monkeypatch, ended_meanwhile()
    )
    output = folder / "a.mp4"
    run_tool("ffmpeg", output=output, folder=folder, timeout=0.5, while_working=True)
    assert output.exists()


def test_a_process_that_is_gone_used_no_processor_time():
    gone = subprocess.Popen(["/bin/sh", "-c", "exit"])
    gone.wait()
    assert tools._cpu_seconds(gone.pid) == 0


def test_the_processor_time_of_a_process_can_be_read():
    read = tools._cpu_seconds(os.getpid())
    assert read == pytest.approx(time.process_time(), abs=1.5)


@pytest.mark.parametrize(
    ("printed", "seconds"),
    [(b"   0:01.23\n", 1.23), (b"00:01:02\n", 62), (b"75:01.50\n", 4501.5)],
)
def test_processor_time_is_read_as_macos_and_linux_print_it(
    monkeypatch, printed, seconds
):
    monkeypatch.setattr(tools, "_run", lambda *args: printed)
    assert tools._cpu_seconds(1) == pytest.approx(seconds)


def test_the_processor_time_of_a_program_and_all_it_started_is_read(monkeypatch):
    asked = []

    def run(name, command, timeout):
        asked.append(command[-1])
        return b"    7  0:01.23\n    8 00:01:02\n"

    monkeypatch.setattr(tools, "_run", run)
    monkeypatch.setattr(tools, "_below", lambda root: {8: "node", 9: "gone"})
    assert tools._tree_cpu_seconds(7) == {7: pytest.approx(1.23), 8: 62}
    assert asked == ["7,8,9"]


def draw_while_working(tmp_path, monkeypatch, text, timeout):
    monkeypatch.setattr(tools, "LOOK_EVERY_SECONDS", 0.01)
    monkeypatch.setattr(tools, "_remote", lambda root, exempt: [])
    run_program(
        [script(tmp_path / "p", text)],
        env={},
        cwd=tmp_path,
        timeout=timeout,
        what="text layer",
        failure="could not be drawn",
        while_working=True,
    )


def test_a_program_that_keeps_working_may_take_longer_than_the_limit(
    tmp_path, monkeypatch
):
    worked = itertools.count(1)
    monkeypatch.setattr(tools, "_tree_cpu_seconds", lambda root: {root: next(worked)})
    draw_while_working(tmp_path, monkeypatch, "/bin/sleep 1", timeout=0.2)
    assert next(worked) > 2


def test_a_program_that_does_no_work_is_stopped_with_what_it_started(
    tmp_path, monkeypatch
):
    text = "/bin/sleep 30 &\necho $! > child\nwait"
    message = "The text layer was stopped: it did no work for 2 s. Fix: quit other"
    with pytest.raises(Stalled, match=message):
        draw_while_working(tmp_path, monkeypatch, text, timeout=2)
    assert_gone(int((tmp_path / "child").read_text()))


def stalled_at(monkeypatch, readings):
    clock = itertools.count(0, 10)
    monkeypatch.setattr(tools.time, "monotonic", lambda: next(clock))
    left = iter(readings)
    monkeypatch.setattr(tools, "_tree_cpu_seconds", lambda root: next(left))
    work = tools._TreeWork(1, 100)
    return [10 * n for n in range(1, len(readings) + 1) if work.has_stalled()]


def test_a_program_is_stuck_when_all_it_started_did_too_little_for_the_limit(
    monkeypatch,
):
    quiet = [{1: 5 + 0.2 * n} for n in range(12)]
    assert stalled_at(monkeypatch, quiet) == [120]


def test_work_counts_when_the_process_that_did_it_has_ended(monkeypatch):
    drawing = [{1: 0, 2: 5 * n} for n in range(9)]
    closing = [{1: 0}] * 8
    assert stalled_at(monkeypatch, [*drawing, *closing]) == []


def test_a_process_whose_time_reads_lower_takes_no_work_off(monkeypatch):
    readings = [{1: 4 * n, 2: 0 if n else 100} for n in range(15)]
    assert stalled_at(monkeypatch, readings) == []


def test_a_failed_reading_does_not_make_old_work_count_again(monkeypatch):
    readings = [{} if n == 8 else {1: 50} for n in range(12)]
    assert stalled_at(monkeypatch, readings) == [120]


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


def test_connections_to_other_machines_are_found():
    listed = """p1
n192.168.1.18:61649->104.16.8.34:443
n127.0.0.1:61433->127.0.0.1:61431
n[::1]:5000->[::1]:6000
n*:5353
n[2001:db8::1]:50000->[2a00:1450::2]:443"""
    assert remote_addresses(listed) == ["104.16.8.34", "2a00:1450::2"]
    assert remote_addresses("n127.0.0.1:1->127.0.0.1:2") == []


def test_the_engine_is_stopped_when_it_fails_connects_or_takes_too_long(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(tools, "LOOK_EVERY_SECONDS", 0.01)
    monkeypatch.setattr(tools, "_below", lambda root: {})
    calls = []
    remote = []
    monkeypatch.setattr(
        tools, "_remote", lambda root, exempt: calls.append(root) or remote
    )

    def run(text, timeout=30):
        program = [script(tmp_path / "p", text)]
        run_program(
            program,
            env={},
            cwd=tmp_path,
            timeout=timeout,
            what="text layer",
            failure="could not be drawn",
        )

    run("exit 0")
    with pytest.raises(UserError, match="could not be drawn: boom"):
        run("echo boom >&2; pwd > where; exit 3")
    with pytest.raises(UserError, match=r"drawn: b{400}$"):
        run("printf a; head -c 400 /dev/zero | tr '\\0' b; exit 3")
    assert (tmp_path / "where").read_text().strip() == str(tmp_path.resolve())
    with pytest.raises(UserError, match="more than 0 s"):
        run("sleep 30", timeout=0.2)
    remote.append("8.8.8.8")
    with pytest.raises(UserError, match="connection to 8.8.8.8, so it was stopped"):
        run("sleep 30")
    assert calls[0] > 0


def test_a_failure_does_not_show_the_path_of_the_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_below", lambda root: {})
    monkeypatch.setattr(tools, "_remote", lambda root, exempt: [])
    work = tmp_path / "Trip/.pocketmagpie/analysis/watch/work-1"
    work.mkdir(parents=True)
    program = [script(tmp_path / "p", 'echo "no such file: $PWD/request.json"; exit 2')]
    with pytest.raises(UserError) as caught:
        run_program(
            program,
            env={},
            cwd=work,
            timeout=30,
            what="video model",
            failure="could not watch",
        )
    message = str(caught.value)
    assert "<folder>/.pocketmagpie/analysis/watch/work-1/request.json" in message
    assert str(tmp_path.resolve()) not in message
    assert str(tmp_path) not in message


def test_a_stopped_program_is_named_in_the_message(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "LOOK_EVERY_SECONDS", 0.01)
    monkeypatch.setattr(tools, "_below", lambda root: {})
    remote = ["8.8.8.8"]
    asked = []
    monkeypatch.setattr(
        tools, "_remote", lambda root, exempt: asked.append(exempt) or remote
    )
    program = [script(tmp_path / "p", "sleep 30")]

    def run(**more):
        run_program(
            program,
            env={},
            cwd=tmp_path,
            timeout=0.3,
            what="video model",
            failure="could not watch",
            **more,
        )

    with pytest.raises(UserError, match="The video model opened a connection"):
        run(exempt_launcher="npm exec ")
    assert asked == ["npm exec "]
    with pytest.raises(UserError, match="The video model took more than 0 s"):
        run(online=True)
    script(tmp_path / "p", "echo boom; exit 2")
    with pytest.raises(UserError, match="The video model could not watch: boom"):
        run(online=True)


def test_a_program_and_all_below_it_are_watched_but_an_exempt_launcher(monkeypatch):
    table = " 1 0 init\n 7 1 node a\n 8 7 npm exec x y\n 9 8 chrome\n 5 4 other\n"
    listing = []

    def run(name, command, timeout, **kwargs):
        assert timeout == tools.LOOK_UP_SECONDS
        if name == "ps":
            assert command[0] == "/bin/ps"
            return table.encode()
        listing.append(command[-1])
        return b"p9\nn1.1.1.1:5->8.8.8.8:443\n"

    monkeypatch.setattr(tools, "_run", run)
    assert tools._below(7) == {8: "npm exec x y", 9: "chrome"}
    assert tools._remote(7, "npm exec ") == ["8.8.8.8"]
    assert tools._remote(7) == ["8.8.8.8"]
    assert tools._remote(5) == ["8.8.8.8"]
    assert listing == ["7,9", "7,8,9", "5"]


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("darwin", "/opt/homebrew/opt/node@24/bin"),
        ("linux", "/home/linuxbrew/.linuxbrew/opt/node@24/bin"),
    ],
)
def test_homebrew_formulas_are_where_the_platform_puts_them(
    monkeypatch, platform, expected
):
    monkeypatch.setattr(sys, "platform", platform)
    assert tools.homebrew_bin("node@24") == expected


@pytest.mark.parametrize(
    ("platform", "on_path", "expected"),
    [
        ("darwin", "/elsewhere/lsof", "/usr/sbin/lsof"),
        ("linux", "/elsewhere/lsof", "/elsewhere/lsof"),
        ("linux", None, "/usr/bin/lsof"),
    ],
)
def test_lsof_is_found_where_the_platform_puts_it(
    monkeypatch, platform, on_path, expected
):
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(tools.shutil, "which", lambda name: on_path)
    assert tools.lsof_path() == expected


@pytest.mark.parametrize(
    "listed, seen",
    [
        ("echo p9; echo 'n1.1.1.1:5->8.8.8.8:443'; exit 1", ["8.8.8.8"]),
        ("exit 2", []),
    ],
)
def test_connections_are_read_when_lsof_ends_with_1_but_not_after_an_error(
    tmp_path, monkeypatch, listed, seen
):
    monkeypatch.setattr(tools, "LSOF", script(tmp_path / "lsof", listed))
    monkeypatch.setattr(tools, "_below", lambda root: {})
    assert tools._remote(7) == seen


def test_what_the_engine_started_is_stopped_with_it(monkeypatch):
    main = subprocess.Popen(["sleep", "30"])
    other = subprocess.Popen(["sleep", "30"])
    below = {other.pid: "sleep 30"}
    monkeypatch.setattr(tools, "_below", lambda root: below if root == main.pid else {})
    tools._stop(main)
    assert (main.returncode, other.wait(5)) == (-9, -9)


def test_the_engine_is_still_stopped_when_the_process_list_cannot_be_read(
    monkeypatch,
):
    main = subprocess.Popen(["sleep", "30"])

    def failing(root):
        raise ToolError("ps failed")

    monkeypatch.setattr(tools, "_below", failing)
    tools._stop(main)
    assert main.returncode == -9


def test_the_version_of_node_is_read(tmp_path, monkeypatch):
    node = script(tmp_path / "node", "echo v22.19.3")
    assert node_version(node) == (22, 19)
    seen = []

    def run(*args, **options):
        seen.append((args, options))
        return b"v1.2.3"

    monkeypatch.setattr(tools, "_run", run)
    assert node_version(node) == (1, 2)
    assert seen == [(("node", [node, "--version"]), {"timeout": 30})]


def test_printed_by_gives_what_a_program_prints_and_nothing_when_it_fails():
    assert printed_by(sys.executable, "-c", "print('hi')") == "hi\n"
    assert printed_by(sys.executable, "-c", "print('hi'); raise SystemExit(1)") is None
    assert printed_by("/nonexistent/program") is None


@pytest.mark.parametrize(
    ("printed", "shown"),
    [
        (b"", "ffmpeg failed: no reason"),
        (b"Bad input\n", "ffmpeg failed: Bad input"),
        (
            b"[vost#0:0 @ 0x5561a0] Cause\nmore\nError opening output files",
            "ffmpeg failed: Cause; Error opening output files",
        ),
    ],
)
def test_a_failed_tool_shows_its_first_and_last_line(printed, shown):
    assert str(tools._failed("ffmpeg", printed)) == shown


def test_a_program_and_what_it_started_are_stopped_on_the_event(tmp_path):
    program = script(tmp_path / "p", "sleep 30 &\necho $! > child\nwait")
    stopped = threading.Event()
    token = stop.set(stopped)
    threading.Timer(0.5, stopped.set).start()
    try:
        with pytest.raises(KeyboardInterrupt):
            run_program(
                [program],
                env={},
                cwd=tmp_path,
                timeout=10,
                what="text layer",
                failure="could not be drawn",
                online=True,
            )
    finally:
        stop.reset(token)
    assert_gone(int((tmp_path / "child").read_text()))


def assert_gone(pid):
    end = time.monotonic() + 5
    with pytest.raises(ProcessLookupError):
        while time.monotonic() < end:
            os.kill(pid, 0)
            time.sleep(0.05)


def test_an_ignored_hangup_stays_ignored():
    before = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        with tools.exiting_on_hangup():
            assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
            assert callable(signal.getsignal(signal.SIGTERM))
    finally:
        signal.signal(signal.SIGHUP, before)


def test_a_tool_is_killed_when_the_command_ends_just_after_it_started(monkeypatch):
    def start(thread):
        raise SystemExit(143)

    monkeypatch.setattr(threading.Thread, "start", start)
    token = stop.set(threading.Event())
    began = time.monotonic()
    try:
        with pytest.raises(SystemExit):
            tools._run("sleep", ["/bin/sleep", "5"], 10)
    finally:
        stop.reset(token)
    assert time.monotonic() - began < 4


@pytest.mark.parametrize(
    ("first_line", "reads_from_files"),
    [
        ("ffmpeg version 6.1.1-3ubuntu5 Copyright (c) 2000-2023", False),
        ("ffmpeg version 7.0.2 Copyright (c) 2000-2024", True),
        ("ffmpeg version n8.0.1 Copyright (c) 2000-2025", True),
        ("ffmpeg version 9.1 Copyright (c) 2000-2026", True),
        ("ffmpeg version N-118000-gabcdef Copyright (c) 2000-2025", True),
        (None, True),
    ],
)
def test_the_version_of_ffmpeg_chooses_how_it_reads_options_from_files(
    first_line, reads_from_files, tmp_path, monkeypatch
):
    printed = first_line and f"{first_line}\nbuilt with gcc 6.1\n"
    monkeypatch.setattr(tools, "_ffmpeg", lambda: str(tmp_path / "ffmpeg"))
    monkeypatch.setattr(tools, "printed_by", lambda *args: printed)
    assert ffmpeg_reads_options_from_files() is reads_from_files


def test_each_ffmpeg_is_asked_for_its_version_once(tmp_path, monkeypatch):
    asked = []

    def version(program, *args):
        asked.append(program)
        return f"ffmpeg version {6 if program.endswith('old') else 8}.0"

    monkeypatch.setattr(tools, "printed_by", version)
    answers = []
    for name in ("old", "old", "new"):
        monkeypatch.setattr(tools, "_ffmpeg", lambda name=name: str(tmp_path / name))
        answers.append(ffmpeg_reads_options_from_files())
    assert answers == [False, False, True]
    assert asked == [str(tmp_path / "old"), str(tmp_path / "new")]


def test_decoded_frames_are_the_ones_that_were_encoded(tmp_path):
    sent = [bytes([n, 2 * n, 3 * n, 200 + n]) * 12 for n in range(3)]
    made = tmp_path.resolve() / "layer.mkv"
    tools.encode_frames(sent, (4, 3), 30, made, "rgba")
    assert list(tools.decode_rgba_frames(made, (4, 3))) == sent


def test_decoding_a_file_that_is_no_video_fails_with_the_reason(tmp_path):
    broken = tmp_path.resolve() / "layer.mkv"
    broken.write_bytes(b"not a video")
    with pytest.raises(tools.ToolError, match="ffmpeg failed"):
        list(tools.decode_rgba_frames(broken, (4, 3)))


def test_decoding_frames_leaves_standard_input_alone(tmp_path):
    made = tmp_path / "made.mkv"
    tools.encode_frames([bytes(64 * 64 * 4)] * 60, (64, 64), 30, made, "rgba")
    typed = tmp_path / "typed.txt"
    typed.write_text("y\n" * 100)
    kept = os.dup(0)
    with typed.open("rb") as given:
        os.dup2(given.fileno(), 0)
        try:
            list(tools.decode_rgba_frames(made, (64, 64)))
            read = os.lseek(0, 0, os.SEEK_CUR)
        finally:
            os.dup2(kept, 0)
            os.close(kept)
    assert read == 0


def test_copying_gives_pbcopy_utf8_text_and_says_when_it_fails(tmp_path, monkeypatch):
    fake = tmp_path / "pbcopy"
    got = tmp_path / "got"
    fake.write_text(f'#!/bin/sh\ncat > "{got}"\necho "$LC_ALL" >> "{got}"\n')
    fake.chmod(0o755)
    monkeypatch.setattr(tools, "find_tool", lambda name: str(fake))
    monkeypatch.setenv("LC_ALL", "C")
    tools.copy_to_mac_clipboard("Zürich …")
    assert got.read_bytes() == "Zürich …en_US.UTF-8\n".encode()
    fake.write_text("#!/bin/sh\nexit 1\n")
    with pytest.raises(UserError, match="Couldn't copy"):
        tools.copy_to_mac_clipboard("lost")
