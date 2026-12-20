import json
import os
import stat
import sys
from pathlib import Path

import pytest

from pocketmagpie import chat
from pocketmagpie.state import config, open_folder
from scripts import measure_tokens

RESULT = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "duration_ms": 1200,
    "num_turns": 3,
    "total_cost_usd": 0.25,
    "usage": {"input_tokens": 1},
    "modelUsage": {
        "claude-test": {
            "inputTokens": 10,
            "cacheCreationInputTokens": 200,
            "cacheReadInputTokens": 3000,
            "outputTokens": 40,
        },
        "claude-sub": {"inputTokens": 5},
    },
    "permission_denials": [],
}
FAKE = """#!{python}
import json, os, sys
if sys.argv[1:] == ["--version"]:
    print("9.9.9 (Claude Code)")
    raise SystemExit
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd(), "actor": os.environ.get("PMAG_ACTOR")}}) + "\\n")
for name in (os.environ["FAKE_SHEET"], "foreign.png"):
    open(os.path.join(os.getcwd(), "sheets", name), "w").close()
if os.environ.get("FAKE_FAIL"):
    raise SystemExit(1)
print(os.environ["FAKE_RESULT"])
"""


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    bin_folder = tmp_path / "bin"
    bin_folder.mkdir()
    claude = bin_folder / "claude"
    claude.write_text(FAKE.format(python=sys.executable))
    claude.chmod(claude.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("PATH", f"{bin_folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("FAKE_RESULT", json.dumps(RESULT))
    monkeypatch.delenv("CI", raising=False)

    def open_and_name_sheet(folder):
        monkeypatch.setenv(
            "FAKE_SHEET", chat.sheet_prefix(open_folder(folder)) + "made.png"
        )

    monkeypatch.setattr(measure_tokens, "prepare", open_and_name_sheet)
    return lambda: (
        [json.loads(line) for line in log.read_text().splitlines()]
        if log.exists()
        else []
    )


def test_scenario_command_keeps_the_chat_flags_and_ends_with_the_text():
    command = measure_tokens.scenario_command("Hello", 0.5, None)

    assert command[: len(chat.COMMAND) - 2] == chat.COMMAND[:-2]
    assert command[-2:] == ["--", "Hello"]
    assert "-p" in command
    assert "--no-session-persistence" in command
    assert command[command.index("--output-format") + 1] == "json"
    assert command[command.index("--max-budget-usd") + 1] == "0.5"
    assert "--model" not in command
    assert "--model" in measure_tokens.scenario_command("Hello", 0.5, "haiku")


def test_run_measures_both_scenarios_in_the_kit_and_leaves_nothing_behind(
    fake_claude, tmp_path, capsys
):
    mine = tmp_path / "mine"
    mine.mkdir()
    open_folder(mine)
    chat.install_kit()
    sheet = chat.installed_kit() / chat.SHEETS / "mine.png"
    sheet.touch()

    measure_tokens.main(["0.5", "--yes"])

    calls = fake_claude()
    assert len(calls) == 2
    assert all(call["cwd"] == str(chat.installed_kit().resolve()) for call in calls)
    assert all(call["actor"] == "claude" for call in calls)
    assert calls[0]["argv"][-1] == measure_tokens.SCENARIOS["brief"]
    assert calls[1]["argv"][-1] == measure_tokens.SCENARIOS["study"]
    saved = sorted((Path.home() / ".pocketmagpie/measurements").glob("tokens-*.json"))
    assert len(saved) == 1
    summary = json.loads(saved[0].read_text())
    assert [row["scenario"] for row in summary["rows"]] == ["brief", "study"]
    assert summary["rows"][0]["modelUsage"] == RESULT["modelUsage"]
    assert summary["claude_version"] == "9.9.9 (Claude Code)"
    out = capsys.readouterr().out
    assert "brief" in out
    assert "3255" in out
    assert config().active_folder == mine.resolve()
    assert config().recent_folders == [mine.resolve()]
    assert sorted(path.name for path in sheet.parent.iterdir()) == [
        "foreign.png",
        "mine.png",
    ]


def test_ten_recent_folders_all_survive_a_run(fake_claude, tmp_path):
    folders = []
    for number in range(10):
        folder = tmp_path / f"f{number}"
        folder.mkdir()
        open_folder(folder)
        folders.append(folder.resolve())
    expected = config().recent_folders

    measure_tokens.main(["0.5", "--yes"])

    assert config().recent_folders == expected
    assert config().active_folder == folders[-1]


def test_a_folder_opened_during_the_run_stays_active(
    fake_claude, monkeypatch, tmp_path
):
    other = tmp_path / "other"
    other.mkdir()

    def open_then_switch(folder):
        open_folder(folder)
        open_folder(other)

    monkeypatch.setattr(measure_tokens, "prepare", open_then_switch)

    measure_tokens.main(["0.5", "--yes"])

    assert config().active_folder == other.resolve()


def test_a_permission_denial_is_flagged(fake_claude, monkeypatch, capsys):
    denied = RESULT | {"permission_denials": [{"tool_name": "Bash"}]}
    monkeypatch.setenv("FAKE_RESULT", json.dumps(denied))

    measure_tokens.main(["0.5", "--yes"])

    assert "DENIED" in capsys.readouterr().out


def test_a_failure_during_the_run_still_restores_the_folder(fake_claude, monkeypatch):
    def fail_after_opening(folder):
        open_folder(folder)
        raise SystemExit("setup failed")

    monkeypatch.setattr(measure_tokens, "prepare", fail_after_opening)
    assert config().active_folder is None

    with pytest.raises(SystemExit):
        measure_tokens.main(["0.5", "--yes"])

    assert config().active_folder is None
    assert config().recent_folders == []


def test_a_failed_brief_is_saved_and_study_is_skipped(fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_FAIL", "1")

    measure_tokens.main(["0.5", "--yes"])

    assert len(fake_claude()) == 1
    saved = next((Path.home() / ".pocketmagpie/measurements").glob("tokens-*.json"))
    brief, study = json.loads(saved.read_text())["rows"]
    assert "no JSON" in brief["error"]
    assert "skipped" in study["error"]


def test_a_budget_stop_error_is_one_line_and_skips_study(fake_claude, monkeypatch):
    stopped = RESULT | {
        "is_error": True,
        "subtype": "error_max_budget_usd",
        "result": "Reached the budget\nof $0.50\n",
    }
    monkeypatch.setenv("FAKE_RESULT", json.dumps(stopped))

    measure_tokens.main(["0.5", "--yes"])

    saved = next((Path.home() / ".pocketmagpie/measurements").glob("tokens-*.json"))
    brief, study = json.loads(saved.read_text())["rows"]
    assert brief["error"] == "Reached the budget of $0.50"
    assert "stopped at the budget" in study["error"]
    assert len(fake_claude()) == 1


def test_refuses_in_ci(fake_claude, monkeypatch):
    monkeypatch.setenv("CI", "1")

    with pytest.raises(SystemExit):
        measure_tokens.main(["0.5", "--yes"])

    assert fake_claude() == []


def test_refuses_without_a_terminal_unless_told_to(fake_claude):
    with pytest.raises(SystemExit, match="Not a terminal"):
        measure_tokens.main(["0.5"])

    assert fake_claude() == []


def test_setup_that_scans_fewer_clips_than_copied_stops_plainly(tmp_path, monkeypatch):
    def pmag(args, cwd):
        if args[0] == "scan":
            return json.dumps(
                {"videos": 0, "unreadable": {"/tmp/a.mp4": "no video stream"}}
            )
        return json.dumps({"ready": 0})

    monkeypatch.setattr(measure_tokens, "pmag", pmag)

    with pytest.raises(SystemExit, match="Setup skipped clips.*no video stream"):
        measure_tokens.prepare(tmp_path)


def test_a_failing_setup_command_shows_its_own_message(tmp_path):
    with pytest.raises(SystemExit, match="No folder is open"):
        measure_tokens.pmag(["scan", "--json"], tmp_path)
