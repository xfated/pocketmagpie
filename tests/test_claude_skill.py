import json
import re
from pathlib import Path

import pytest
from test_docs import unknown

from pocketmagpie import cli

NAME = "pmag-grade-folder"


@pytest.fixture(autouse=True)
def no_claude_config_dir(monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("PMAG_ACTOR", raising=False)


def skill_file() -> Path:
    return Path.home() / ".claude/skills" / NAME / "SKILL.md"


def answer(result):
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


def test_docs_prints_a_kit_skill_whole(pmag):
    skill = cli.KIT / ".claude/skills/color-grader"
    whole = (skill / "SKILL.md").read_text()
    assert pmag("docs", "--skill", "color-grader").stdout.rstrip() == whole.rstrip()
    page = answer(pmag("docs", "--skill", "color-grader/masks", "--json"))["text"]
    assert page == (skill / "masks.md").read_text()


@pytest.mark.parametrize(
    "args",
    [
        ["nope"],
        ["../skills/color-grader"],
        ["color-grader/nope"],
        ["color-grader/../taste/SKILL"],
    ],
)
def test_docs_refuses_a_skill_the_kit_does_not_have(pmag, args):
    refused = pmag("docs", "--skill", *args)
    assert refused.exit_code == 1
    assert "Fix:" in refused.stderr
    assert "color-grader" in refused.stderr


def test_docs_does_not_take_a_skill_with_for_editor(pmag):
    assert "Fix:" in pmag("docs", "--skill", "color-grader", "--for-editor").stderr


def test_add_twice_then_remove(pmag):
    assert answer(pmag("claude-skill", "--json"))["changed"] is True
    written = skill_file().read_bytes()
    assert answer(pmag("claude-skill", "--json"))["changed"] is False
    assert skill_file().read_bytes() == written
    assert answer(pmag("claude-skill", "--remove", "--json"))["changed"] is True
    assert not skill_file().parent.exists()
    assert answer(pmag("claude-skill", "--remove", "--json"))["changed"] is False


def test_a_dry_run_changes_nothing(pmag):
    assert "Would add" in pmag("claude-skill", "--dry-run").stdout
    assert not (Path.home() / ".claude").exists()
    pmag("claude-skill")
    assert "Would remove" in pmag("claude-skill", "--remove", "--dry-run").stdout
    assert skill_file().is_file()


def test_an_older_or_edited_copy_of_its_own_is_replaced_and_said_first(pmag):
    pmag("claude-skill")
    ours = skill_file().read_bytes()
    skill_file().write_bytes(ours + b"mine\n")
    assert "Would update" in pmag("claude-skill", "--dry-run").stdout
    assert skill_file().read_bytes() == ours + b"mine\n"
    pmag("claude-skill")
    assert skill_file().read_bytes() == ours


def test_a_link_that_leads_nowhere_in_place_of_the_skills_folder_is_named(pmag):
    skills = skill_file().parent.parent
    skills.parent.mkdir(parents=True)
    skills.symlink_to("not-there")
    for args in ([], ["--dry-run"], ["--remove"]):
        refused = pmag("claude-skill", *args)
        assert refused.exit_code == 1 and "~/.claude/skills isn't" in refused.stderr
    assert skills.is_symlink()


def test_remove_keeps_a_folder_that_holds_other_files(pmag):
    pmag("claude-skill")
    other = skill_file().with_name("notes.txt")
    other.write_text("mine")
    pmag("claude-skill", "--remove")
    assert not skill_file().exists() and other.read_text() == "mine"


def test_claude_config_dir_is_respected(pmag, tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "elsewhere"))
    pmag("claude-skill")
    assert (tmp_path / "elsewhere/skills" / NAME / "SKILL.md").is_file()
    assert not (Path.home() / ".claude").exists()


def a_persons_file(tmp_path):
    skill_file().parent.mkdir(parents=True)
    skill_file().write_text(f"---\nname: {NAME}\n---\nmine\n")
    return skill_file()


def a_persons_folder(tmp_path):
    skill_file().parent.mkdir(parents=True)
    other = skill_file().with_name("notes.txt")
    other.write_text("mine")
    return other


def a_file_instead_of_the_folder(tmp_path):
    skill_file().parent.parent.mkdir(parents=True)
    skill_file().parent.write_text("mine")
    return skill_file().parent


def a_linked_file(tmp_path):
    target = tmp_path / "target.md"
    target.write_text(cli.claude_skill.TEXT.read_text())
    skill_file().parent.mkdir(parents=True)
    skill_file().symlink_to(target)
    return target


def a_linked_folder(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    (target / "SKILL.md").write_text(cli.claude_skill.TEXT.read_text())
    skill_file().parent.parent.mkdir(parents=True)
    skill_file().parent.symlink_to(target)
    return target / "SKILL.md"


@pytest.mark.parametrize(
    "make",
    [
        a_persons_file,
        a_persons_folder,
        a_file_instead_of_the_folder,
        a_linked_file,
        a_linked_folder,
    ],
)
@pytest.mark.parametrize("args", [[], ["--dry-run"], ["--remove"]])
def test_what_is_not_its_own_stays_untouched(pmag, tmp_path, make, args):
    kept = make(tmp_path)
    before = kept.read_bytes()
    refused = pmag("claude-skill", *args)
    assert refused.exit_code == 1
    assert "Fix:" in refused.stderr
    assert kept.read_bytes() == before
    assert skill_file().is_symlink() == (make is a_linked_file)
    assert skill_file().parent.is_symlink() == (make is a_linked_folder)


def test_only_a_person_adds_it(pmag, monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    refused = pmag("claude-skill")
    assert "run pmag claude-skill in their own terminal" in refused.stderr
    assert not (Path.home() / ".claude").exists()


def test_the_added_skill_has_frontmatter_claude_code_reads(pmag):
    pmag("claude-skill")
    _, head, body = skill_file().read_text().split("---\n", 2)
    fields = dict(line.split(": ", 1) for line in head.splitlines())
    assert fields.keys() == {"name", "description", "metadata"}
    assert fields["name"] == NAME
    assert 0 < len(fields["description"]) < 1024
    assert not re.search(r"[<>]|: ", fields["description"])
    assert "in the folder that is open" in fields["description"]
    assert body.strip()


def test_every_command_the_skill_names_exists():
    known = set(re.findall(r"^### pmag (.+)$", cli.command_reference(), re.MULTILINE))
    text = cli.claude_skill.TEXT.read_text()
    assert "color-grader/folder" in text
    assert not unknown(text, known)
