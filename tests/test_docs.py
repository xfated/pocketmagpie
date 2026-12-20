import json
import re

from typer.testing import CliRunner

from pocketmagpie import cli, effects
from pocketmagpie.cli import REFERENCE, ROOT, app

FIX = "Fix: run `pmag docs --for-editor` and commit the result."
NAMED = re.compile(r"\bpmag(?: -\S+)* ([a-z][a-z-]*)( [a-z][a-z-]*)?")


def unknown(text: str, known: set[str]) -> list[str]:
    """The `pmag` commands in text that the CLI doesn't have. A word after a group
    counts as its subcommand, unless a backtick or a placeholder follows it."""
    groups = {each.split()[0] for each in known if " " in each}
    wrong = []
    for first, more in NAMED.findall(text):
        named = f"{first}{more}" if first in groups and more else first
        if named not in known:
            wrong.append(named)
    return wrong


def test_the_committed_reference_is_what_the_cli_generates_now():
    assert REFERENCE.read_text() == cli.command_reference(), FIX


def test_the_reference_leaves_out_hidden_options():
    assert "--pane" not in cli.command_reference()


def test_the_reference_names_every_effect_and_no_engine():
    text = cli.command_reference()
    for name, found in effects.EFFECTS.items():
        assert f"### {name}" in text and found.description in text
    assert not re.search(r"hyperframes|puppeteer", text, re.IGNORECASE)


def test_editor_files_only_name_commands_that_exist():
    known = set(re.findall(r"^### pmag (.+)$", cli.command_reference(), re.MULTILINE))
    assert unknown("pmag notes bogus and pmag edit frobnicate\n`pmag nope`", known) == [
        "notes bogus",
        "edit frobnicate",
        "nope",
    ]
    assert not unknown(
        "`pmag edit` and pmag edit trim <number>, `pmag -* approve *`", known
    )
    for path in (ROOT / "editor").rglob("*"):
        if path.suffix in (".md", ".json"):
            assert not unknown(path.read_text(), known), f"{path.name}. {FIX}"


def test_docs_for_editor_writes_the_file_and_json_says_where(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "REFERENCE", tmp_path / "editor/a/commands.md")
    result = CliRunner().invoke(app, ["docs", "--for-editor", "--json"])
    assert json.loads(result.stdout) == {"path": "editor/a/commands.md"}
    assert (tmp_path / "editor/a/commands.md").read_text() == cli.command_reference()
    result = CliRunner().invoke(app, ["docs", "--json"])
    assert json.loads(result.stdout)["text"].startswith("# Command reference")
