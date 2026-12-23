import hashlib
import json
import subprocess
import sys
from itertools import pairwise
from pathlib import Path

import cv2
import pytest
from typer.testing import CliRunner

from pocketmagpie import cli, eyes, localmodel, watch
from pocketmagpie.eyes import Job, LlamaWatcher, LocalWatcher
from pocketmagpie.localmodel import ModelList
from pocketmagpie.state import Config, UserError, WatchSettings, config_path
from pocketmagpie.tools import run_program


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.mark.parametrize(
    ("platform", "saved", "watcher"),
    [
        ("darwin", None, LocalWatcher),
        ("linux", None, LlamaWatcher),
        ("linux", "local", LlamaWatcher),
        ("win32", None, LocalWatcher),
    ],
)
def test_the_default_watcher_is_llama_cpp_on_linux_only(
    monkeypatch, platform, saved, watcher
):
    monkeypatch.setattr(sys, "platform", platform)
    if saved:
        Config(watcher=saved).save(config_path())
    assert type(eyes.chosen_watcher()) is watcher


def cache_sources(platform, monkeypatch):
    monkeypatch.setattr(sys, "platform", platform)
    settings = WatchSettings()
    return watch._cache_sources(eyes.chosen_watcher(), settings, watch.CLIP_VIEWING)


def test_a_mac_names_its_notes_from_the_mlx_model_alone(monkeypatch):
    found = cache_sources("darwin", monkeypatch)
    listed = json.loads(eyes.MODEL_LIST.read_text())["files"]
    expected = watch.short_fingerprint(
        [
            *("local", eyes.ENGINE_VERSION, eyes.DEFAULT_MODEL.name),
            watch.fingerprint(sorted(listed.items())),
            *(WatchSettings().fps, WatchSettings().long_edge),
            *(WatchSettings().max_seconds, watch.CLIP_VIEWING.version),
        ]
    )
    assert found == (expected,)


def test_off_a_mac_the_notes_written_on_a_mac_still_count(monkeypatch, tmp_path):
    mac = cache_sources("darwin", monkeypatch)
    own, counted = cache_sources("linux", monkeypatch)
    assert (counted,) == mac and own != counted
    folder = type("Folder", (), {"state": tmp_path})()
    part = type("Part", (), {"key": "k", "start": 0, "end": 1})()
    paths = (own, counted)
    assert watch._cache_path(folder, part, paths).name.endswith(f"{own}.json")
    (tmp_path / "cache/watch").mkdir(parents=True)
    (tmp_path / f"cache/watch/k-0.000-1.000-{counted}.json").touch()
    assert watch._cache_path(folder, part, paths).name.endswith(f"{counted}.json")


def small_video(folder, seconds):
    video = folder / "part.mp4"
    source = f"testsrc=s=64x96:r=2:d={seconds}"
    command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source]
    subprocess.run([*command, "-pix_fmt", "yuv420p", str(video)], check=True)
    return video


def test_llama_cpp_is_shown_each_frame_with_its_time(monkeypatch, tmp_path):
    monkeypatch.setattr(eyes, "find_tool", lambda name: f"/bin/{name}")
    scratch = tmp_path / "a, b"
    scratch.mkdir()
    seen = {}

    def program(command, **options):
        seen.update(command=command, options=options)
        given = dict(pairwise(command))
        seen["pictures"] = [
            cv2.imread(str(options["cwd"] / name)).shape
            for name in given["--image"].split(",")
        ]
        seen["schema"] = json.loads(Path(given["--json-schema-file"]).read_text())
        options["printed_to"].write_text('{"a": 1}\n\n')

    job = Job(small_video(tmp_path, 1.5), 2, "Say.", 600, schema={"type": "object"})

    [text] = LlamaWatcher(tmp_path / "model", program).watch([job], scratch)

    assert text == '{"a": 1}'
    command, given = seen["command"], dict(pairwise(seen["command"]))
    assert command[0] == "/bin/llama-mtmd-cli"
    assert given["-p"] == (
        "<0.0 seconds><__media__><0.5 seconds><__media__><1.0 seconds><__media__>\nSay."
    )
    assert (given["-n"], given["--temp"], given["-c"]) == ("600", "0", "8192")
    assert command[-1] == "--no-warmup"
    assert seen["pictures"] == [(96, 64, 3)] * 3
    assert seen["schema"] == {"type": "object"}
    assert seen["options"]["timeout"] == eyes.LLAMA_SECONDS_PER_JOB
    assert seen["options"]["env"] == localmodel.environment(offline=True)
    assert seen["options"]["guard"]


def test_llama_cpp_says_what_is_missing(monkeypatch, tmp_path):
    watcher = LlamaWatcher(tmp_path)
    monkeypatch.setattr(eyes, "find_tool", lambda name: None)
    with pytest.raises(UserError, match="brew install llama.cpp"):
        watcher.check_ready()
    monkeypatch.setattr(eyes, "find_tool", lambda name: "/bin/it")
    with pytest.raises(UserError, match="pmag models fetch watch"):
        watcher.check_ready()


def pinned_files(monkeypatch, **files):
    hashes = {name: hashlib.sha256(body).hexdigest() for name, body in files.items()}
    listed = ModelList(repo="owner/model", revision="abc", files=hashes)
    monkeypatch.setattr(eyes, "llama_model_list", lambda: listed)


def test_the_gguf_files_are_fetched_at_the_pinned_revision_and_checked(
    monkeypatch, tmp_path
):
    pinned_files(monkeypatch, good=b"good", bad=b"wanted")
    asked = []

    def download(url, target):
        asked.append(url)
        target.write_bytes(b"good")

    monkeypatch.setattr(eyes, "download", download)
    folder = tmp_path / "model"

    with pytest.raises(UserError, match="bad is not the pinned file"):
        eyes.fetch_llama_model(Config(watch_model=folder))

    assert asked == [
        f"https://huggingface.co/owner/model/resolve/abc/{name}"
        for name in ("good", "bad")
    ]
    assert [each.name for each in folder.iterdir()] == ["good"]


def test_on_linux_fetch_watch_gets_the_gguf_model(monkeypatch):
    fetched = []
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(eyes, "fetch_llama_model", fetched.append)
    result = CliRunner().invoke(cli.app, ["models", "fetch", "watch"])
    assert result.exit_code == 0, result.stderr
    assert len(fetched) == 1


def test_what_a_program_prints_can_be_kept_apart_from_its_log(tmp_path):
    reply = tmp_path / "reply.txt"
    run_program(
        ["/bin/sh", "-c", "echo said; echo logged >&2"],
        env={},
        cwd=tmp_path,
        timeout=20,
        what="program",
        failure="failed",
        printed_to=reply,
    )
    assert reply.read_text() == "said\n"
    assert (tmp_path / "log.txt").read_text() == "logged\n"
