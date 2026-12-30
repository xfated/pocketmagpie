import hashlib
import json
import socket
import subprocess
import sys
import threading
import tomllib
import urllib.request
from importlib.metadata import entry_points
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pocketmagpie import captions, eyes, models, sam, song_stems, subjects, text_engine
from pocketmagpie.cli import app
from pocketmagpie.sound import voice_check, yamnet
from pocketmagpie.state import Folder, active_folder, activities

ROOT = Path(__file__).parents[1]


@pytest.mark.parametrize("command", ["pmag", "pocketmagpie"])
def test_both_commands_print_the_package_version(command):
    expected = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"][
        "version"
    ]
    installed = entry_points(group="console_scripts")[command].load()
    result = CliRunner().invoke(installed, ["--version"])
    assert result.stdout.strip() == expected


@pytest.fixture
def offline(tmp_path, monkeypatch):
    """An empty weights folder, and a proxy that refuses every download."""
    monkeypatch.setenv("TORCH_HOME", str(tmp_path))
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:9")
    # urllib reads the proxy once, when the first download of this process opens.
    monkeypatch.setattr(urllib.request, "_opener", None)
    monkeypatch.setenv("no_proxy", "")
    monkeypatch.setattr(eyes, "pinned", lambda: False)
    monkeypatch.setattr(captions, "fetch_model", lambda settings: None)
    monkeypatch.setattr(sam, "fetch_model", lambda: None)
    monkeypatch.setattr(song_stems, "fetch_deepfilter", lambda: None)
    monkeypatch.setattr(yamnet, "fetch_model", lambda: None)
    monkeypatch.setattr(voice_check, "fetch_model", lambda: None)
    monkeypatch.setattr(subjects, "fetch_model", lambda: None)
    monkeypatch.setattr(eyes, "fetch_llama_model", lambda settings: None)
    monkeypatch.setattr(text_engine, "fetch", lambda: None)
    return tmp_path


def test_a_failed_fetch_gives_the_cause_and_a_fix(offline):
    result = CliRunner().invoke(app, ["models", "fetch"])
    assert result.exit_code == 1
    assert "Connection refused" in result.stderr
    assert "uv run pmag models fetch" in result.stderr


def test_fetch_replaces_changed_weights_and_refuses_a_changed_download(
    offline, monkeypatch
):
    genuine, changed = offline / "genuine", offline / "changed"
    genuine.write_bytes(b"genuine")
    changed.write_bytes(b"changed")
    sha256 = hashlib.sha256(b"genuine").hexdigest()
    monkeypatch.setattr(models, "BEAT_MODEL_SHA256", sha256)
    weights = offline / "hub/checkpoints/beat_this-final0.ckpt"
    weights.parent.mkdir(parents=True)
    weights.write_bytes(b"changed")

    def fetch(source):
        monkeypatch.setattr(models, "BEAT_MODEL_URL", source.as_uri())
        return CliRunner().invoke(app, ["models", "fetch"])

    assert "Fix:" in fetch(changed).stderr
    assert not weights.exists()
    assert fetch(genuine).exit_code == 0
    assert weights.read_bytes() == b"genuine"
    genuine.unlink()
    assert fetch(genuine).exit_code == 0  # Nothing to download.


def test_fetch_explains_a_broken_reply(offline, monkeypatch):
    with socket.create_server(("127.0.0.1", 0)) as server:
        url = f"http://127.0.0.1:{server.getsockname()[1]}"
        monkeypatch.setattr(models, "BEAT_MODEL_URL", url)
        reply = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n9\r\ncut"

        def answer():
            with server.accept()[0] as connection:
                connection.recv(4096)
                connection.sendall(reply)

        threading.Thread(target=answer).start()
        assert "Fix:" in CliRunner().invoke(app, ["models", "fetch"]).stderr
        assert socket.getdefaulttimeout() == 60


def test_fetch_keeps_weights_that_it_cannot_read(offline):
    weights = offline / "hub/checkpoints/beat_this-final0.ckpt"
    weights.parent.mkdir(parents=True)
    weights.touch(mode=0o000)
    assert CliRunner().invoke(app, ["models", "fetch"]).exit_code == 1
    assert weights.exists()


def test_starting_pmag_does_not_load_torch():
    code = "import sys, pocketmagpie.cli; sys.exit('torch' in sys.modules)"
    subprocess.run([sys.executable, "-c", code], check=True)


def test_a_missing_tool_is_recorded_and_marked_as_built(tmp_path, monkeypatch):
    def pmag(*args):
        return CliRunner().invoke(app, args)

    # Without an open folder.
    assert (
        pmag("request-tool", "Slide a title in", "--why", "The opening").exit_code == 0
    )
    pmag("request-tool", "Blur the back", "--why", "The ending")
    assert "1 to 1,000 characters" in pmag("request-tool", " ", "--why", "x").stderr
    assert pmag("tool-requests", "--built", "3").exit_code == 1
    assert pmag("tool-requests", "--built", "1").exit_code == 0
    found = json.loads(pmag("tool-requests", "--json").stdout)["requests"]
    # The open ones first.
    assert [(each["id"], each["what"], each["built"] is None) for each in found] == [
        (2, "Blur the back", True),
        (1, "Slide a title in", False),
    ]


@pytest.mark.parametrize(
    "text",
    ["two\nlines", "tab\there", "bell\x07", "at 51.50722, -0.12758", "N 51 30"],
)
@pytest.mark.parametrize("field", ["what", "why"])
def test_tool_request_text_is_checked_like_a_note(field, text):
    arguments = {"what": "Slide a title in", "why": "The opening"} | {field: text}
    result = CliRunner().invoke(
        app, ["request-tool", arguments["what"], "--why", arguments["why"]]
    )
    assert result.exit_code == 1
    assert not (Path.home() / ".pocketmagpie/tool_requests.json").exists()


def test_a_tool_request_records_who_asked_and_shows_it(monkeypatch):
    CliRunner().invoke(app, ["request-tool", "Blur it", "--why", "The ending"])
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    CliRunner().invoke(app, ["request-tool", "Slide it", "--why", "The opening"])
    listed = json.loads(CliRunner().invoke(app, ["tool-requests", "--json"]).stdout)
    assert {each["what"]: each["actor"] for each in listed["requests"]} == {
        "Blur it": "you-terminal",
        "Slide it": "claude",
    }
    assert "by claude" in CliRunner().invoke(app, ["tool-requests"]).stdout


def test_an_old_tool_request_without_an_actor_is_from_unknown(tmp_path):
    config = tmp_path / "home/.pocketmagpie"
    config.mkdir(parents=True)
    old = {"id": 1, "at": "2026-01-01T00:00:00+00:00", "what": "Blur", "why": "Soft"}
    (config / "tool_requests.json").write_text(json.dumps({"requests": [old]}))
    listed = json.loads(CliRunner().invoke(app, ["tool-requests", "--json"]).stdout)
    assert listed["requests"][0]["actor"] == "unknown"


def test_claude_can_not_choose_a_folder_or_mark_a_tool_built(tmp_path, monkeypatch):
    def pmag(*args):
        return CliRunner().invoke(app, args)

    pmag("request-tool", "Slide a title in", "--why", "The opening")
    config = tmp_path / "home/.pocketmagpie"
    before = sorted(config.rglob("*")), (config / "tool_requests.json").read_bytes()
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    for args in (["open", str(tmp_path)], ["tool-requests", "--built", "1"]):
        result = pmag(*args)
        assert result.exit_code == 1
        assert "Fix:" in result.stderr
    after = sorted(config.rglob("*")), (config / "tool_requests.json").read_bytes()
    assert after == before


def test_completion_is_not_offered():
    assert "--install-completion" not in CliRunner().invoke(app, ["--help"]).stdout


def test_a_word_that_is_not_a_command_says_so_and_how_to_go_on(pmag):
    result = pmag("zzzz")
    assert result.exit_code == 1
    assert "'zzzz' isn't a pmag command. Fix: pmag --help" in result.stderr
    assert "notes" not in result.stderr
    assert "Usage:" not in result.stderr


def test_a_folder_that_is_not_a_command_is_offered_to_open(pmag, tmp_path):
    result = pmag(tmp_path)
    assert f"Fix: pmag open {tmp_path}" in result.stderr
    assert "notes" not in result.stderr


def test_a_word_close_to_a_command_gets_the_suggestion(pmag):
    assert "Did you mean 'status'?" in pmag("statuss").stderr


def test_a_word_that_is_not_an_option_says_so(pmag):
    result = pmag("--bogus")
    assert result.exit_code == 1
    assert "'--bogus' isn't a pmag option. Fix: pmag --help" in result.stderr


@pytest.mark.parametrize(
    ("args", "sentence"),
    [
        (["open"], "Missing argument 'path'"),
        (["edit", "trim"], "Missing argument 'clip'"),
        (["frames", "c1", "--count", "x"], "valid integer"),
        (["edit", "undo", "extra"], "unexpected extra argument"),
    ],
)
def test_wrong_input_is_one_line_with_a_fix(pmag, args, sentence):
    result = pmag(*args)
    assert result.exit_code == 1
    assert sentence in result.stderr
    assert f"Fix: pmag {' '.join(args[:1])}" in result.stderr
    assert len(result.stderr.strip().splitlines()) == 1


def test_a_word_that_is_not_a_command_is_still_not_logged(pmag, tmp_path):
    pmag("open", tmp_path)
    pmag("secretword", "moresecret")
    lines = (tmp_path / ".pocketmagpie/activity.jsonl").read_text()
    assert "secretword" not in lines
    assert "moresecret" not in lines
    assert "<text>" in lines


@pytest.mark.parametrize(
    ("args", "said"),
    [
        (["moments", "add", "c1"], "That isn't `moments [list]`"),
        (["secretword", "notes"], "'secretword' isn't a pmag command."),
        (["edit", "swap", "notes"], "Invalid value for 'clip'"),
    ],
)
def test_a_group_usage_is_given_only_when_that_group_was_typed(pmag, args, said):
    assert said in pmag(*args).stderr


def test_a_mistake_naming_a_group_is_not_logged_with_what_was_typed(pmag, tmp_path):
    pmag("open", tmp_path)
    pmag("edit", "swap", "1", "notes", "--secretword")
    lines = (tmp_path / ".pocketmagpie/activity.jsonl").read_text()
    assert "secretword" not in lines


@pytest.fixture
def opened(pmag, tmp_path):
    (tmp_path / "Trip").mkdir()
    pmag("open", tmp_path / "Trip")


@pytest.mark.parametrize(
    ("command", "said"),
    [
        (["sounds"], "No sounds yet. Fix: pmag sounds add <file>"),
        (["songs"], "No songs yet. Fix: pmag song <file>"),
        (["pictures"], "No pictures yet. Fix: pmag pictures add <file>"),
        (["moments"], "No moments yet. Fix: pmag moments add"),
        (["pitch"], "No pitches yet. Fix: pmag pitch add"),
    ],
)
def test_an_empty_list_says_so_and_how_to_fill_it(pmag, opened, command, said):
    assert said in pmag(*command).stdout


def test_set_and_set_folder_say_what_they_changed(pmag, opened):
    assert "Changed length=20." in pmag("set", "length=20").stdout
    assert "Would change length=30." in pmag("set", "length=30", "--dry-run").stdout
    assert (
        "Changed colour_profiles.cam=dlog."
        in pmag("set-folder", "colour_profiles.cam=dlog").stdout
    )
    assert "Changed" not in pmag("set").stdout


def test_a_wrong_command_in_a_group_names_the_group(pmag, opened):
    assert (
        "No such command 'bogus'. Fix: pmag luts --help" in pmag("luts", "bogus").stderr
    )


def test_the_word_after_two_dashes_is_the_one_named(pmag):
    assert "'zzzz' isn't a pmag command" in pmag("--", "zzzz").stderr


def test_nothing_after_two_dashes_is_not_the_current_folder(pmag):
    result = pmag("--")
    assert "Fix: pmag --help" in result.stderr
    assert "open" not in result.stderr


def test_a_name_too_long_for_the_disk_is_not_a_folder(pmag):
    assert "Fix: pmag --help" in pmag("a" * 5000).stderr


def test_a_command_that_could_not_be_used_is_logged_without_what_was_typed(
    pmag, opened
):
    pmag("secretword")
    pmag("edit", "undo", "extra")
    pmag("notes", "secretword")
    done = [each.result for each in activities(active_folder())][-3:]
    assert all(line != "ok" for line in done)
    assert not any("secretword" in line for line in done)


@pytest.mark.parametrize(
    ("args", "code", "refusal"),
    [
        (["approve", "r1"], 4, "Claude can't answer requests"),
        (["open", "."], 1, "type /open <path> in the pmag pane beside the chat"),
        (["app"], 1, "Claude can't start the app"),
        (["chat"], 1, "Claude can't start another editor session"),
        (["claude-skill"], 1, "Claude can't change your Claude Code skills"),
        (["tool-requests", "--built", "1"], 1, "A builder marks a tool as built"),
        (["send-request", "1"], 1, "Only a person sends a tool request"),
    ],
)
def test_every_command_only_a_person_may_run_refuses_actor_claude(
    args, code, refusal, tmp_path, monkeypatch
):
    monkeypatch.setattr("pocketmagpie.cli.announced_folder", lambda: Folder(tmp_path))
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    result = CliRunner().invoke(app, args)
    assert result.exit_code == code
    assert refusal in result.stderr


def test_an_unknown_actor_is_refused_not_trusted(monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude ")
    result = CliRunner().invoke(app, ["tool-requests"])
    assert result.exit_code == 1
    assert "PMAG_ACTOR" in result.stderr


@pytest.mark.parametrize(
    ("command", "said"),
    [
        (
            ["analyse"],
            "No shots found. Fix: pmag scan, pmag proxies, then pmag analyse",
        ),
        (["notes"], "No clips yet. Fix: pmag scan"),
        (
            ["taste"],
            "No taste notes yet. Fix: pmag taste add <text> --kind like --topic pacing",
        ),
    ],
)
def test_an_empty_analyse_notes_or_taste_says_so(pmag, opened, command, said):
    assert said in pmag(*command).stdout


@pytest.mark.parametrize(
    "command", [["notes", "set", "c9", "hi"], ["motion", "c9"], ["scenes", "c9"]]
)
def test_a_clip_that_is_not_there_in_an_empty_folder_says_to_scan(
    pmag, opened, command
):
    assert "Fix: pmag scan" in pmag(*command).stderr


def test_no_clips_is_said_before_every_clip_has_a_note(pmag, opened):
    assert "No clips yet. Fix: pmag scan" in pmag("notes", "--missing").stdout


@pytest.mark.parametrize("args", [[], ["edit"], ["models"]])
def test_a_group_without_a_command_shows_its_help_and_nothing_else(pmag, opened, args):
    result = pmag(*args)
    assert result.exit_code == 2
    assert "Usage:" in result.stdout
    assert result.stderr == ""
    assert all(each.result == "ok" for each in activities(active_folder()))
