import json
import os
import stat
import sys
from pathlib import Path

import pytest

from pocketmagpie import chat
from pocketmagpie.state import config_path, open_folder
from scripts import measure_tokens

RESULT = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "duration_ms": 1200,
    "num_turns": 3,
    "total_cost_usd": 0.25,
    "usage": {
        "input_tokens": 10,
        "cache_creation_input_tokens": 200,
        "cache_read_input_tokens": 3000,
        "output_tokens": 40,
    },
    "modelUsage": {"claude-test": {}},
    "permission_denials": [],
}
FAKE = """#!{python}
import json, os, sys
if sys.argv[1:] == ["--version"]:
    print("9.9.9 (Claude Code)")
    raise SystemExit
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd(), "actor": os.environ.get("PMAG_ACTOR")}}) + "\\n")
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
    monkeypatch.setattr(measure_tokens, "prepare", lambda folder: None)
    return lambda: (
        [json.loads(line) for line in log.read_text().splitlines()]
        if log.exists()
        else []
    )


def test_scenario_command_keeps_the_chat_flags_and_ends_with_the_text():
    command = measure_tokens.scenario_command("Hello", 0.5, None)

    assert command[: len(chat.COMMAND) - 2] == chat.COMMAND[:-2]
    assert ["-p", "--output-format", "json"] == command[
        command.index("-p") : command.index("-p") + 3
    ]
    assert command[command.index("--max-budget-usd") + 1] == "0.5"
    assert "--no-session-persistence" in command
    assert "--model" not in command
    assert command[-2:] == ["--", "Hello"]
    assert "--model" in measure_tokens.scenario_command("Hello", 0.5, "haiku")


def test_run_measures_both_scenarios_in_the_kit_and_restores_the_folder(
    fake_claude, tmp_path, capsys
):
    mine = tmp_path / "mine"
    mine.mkdir()
    open_folder(mine)
    before = config_path().read_bytes()

    measure_tokens.main(["0.5", "--yes"])

    calls = fake_claude()
    assert len(calls) == 2
    assert all(call["cwd"] == str(chat.installed_kit().resolve()) for call in calls)
    assert all(call["actor"] == "claude" for call in calls)
    assert calls[0]["argv"][-1] == measure_tokens.SCENARIOS["brief"]
    assert calls[1]["argv"][-1] == measure_tokens.SCENARIOS["study"]
    assert "--max-budget-usd" in calls[0]["argv"]
    saved = sorted((Path.home() / ".pocketmagpie/measurements").glob("tokens-*.json"))
    assert len(saved) == 1
    summary = json.loads(saved[0].read_text())
    assert [row["scenario"] for row in summary["rows"]] == ["brief", "study"]
    assert summary["rows"][0]["cache_read_input_tokens"] == 3000
    assert summary["claude_version"] == "9.9.9 (Claude Code)"
    assert "brief" in capsys.readouterr().out
    assert config_path().read_bytes() == before


def test_a_permission_denial_is_flagged(fake_claude, monkeypatch, capsys):
    denied = RESULT | {"permission_denials": [{"tool_name": "Bash"}]}
    monkeypatch.setenv("FAKE_RESULT", json.dumps(denied))

    measure_tokens.main(["0.5", "--yes"])

    assert "DENIED" in capsys.readouterr().out


def test_a_failing_claude_still_restores_the_folder(fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_FAIL", "1")
    assert not config_path().exists()

    with pytest.raises(SystemExit):
        measure_tokens.main(["0.5", "--yes"])

    assert not config_path().exists()


def test_refuses_in_ci_and_without_a_cap(fake_claude, monkeypatch):
    monkeypatch.setenv("CI", "1")
    with pytest.raises(SystemExit):
        measure_tokens.main(["0.5", "--yes"])
    assert fake_claude() == []
    monkeypatch.delenv("CI")
    with pytest.raises(SystemExit) as usage:
        measure_tokens.main(["--yes"])
    assert usage.value.code == 2
