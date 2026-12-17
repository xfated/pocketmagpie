import json
import re

import pytest
from pydantic import BaseModel

from pocketmagpie.cli import ROOT
from pocketmagpie.edit import Added, Heard, Part, Plan

SKILLS = ROOT / "editor/.claude/skills"
FRONT_MATTER = re.compile(r"\A---\nname: (\S+)\ndescription: (.+)\n---\n")


def skill_folders() -> list[str]:
    return sorted(path.parent.name for path in SKILLS.glob("*/SKILL.md"))


def accepted(model: type[BaseModel]) -> set[str]:
    return {field.alias or name for name, field in model.model_fields.items()}


@pytest.mark.parametrize("folder", skill_folders())
def test_each_skill_is_named_for_its_folder_and_says_when_to_use_it(folder):
    found = FRONT_MATTER.match((SKILLS / folder / "SKILL.md").read_text())
    assert found, f"{folder}/SKILL.md needs front matter with name and description"
    assert found[1] == folder
    assert "Use " in found[2]


def test_the_driver_names_every_other_skill():
    driver = (SKILLS / "pmag-driver/SKILL.md").read_text()
    others = [name for name in skill_folders() if name != "pmag-driver"]
    assert others
    assert [name for name in others if f"| {name} |" not in driver] == []


def test_the_example_edit_uses_only_keys_that_build_reads():
    text = (SKILLS / "build-edit/SKILL.md").read_text()
    example = json.loads(re.search(r"```json\n(.+?)```", text, re.DOTALL)[1])
    assert set(example) <= accepted(Plan)
    for each, model in (("clips", Part), ("effects", Added), ("sounds", Heard)):
        assert example[each]
        for item in example[each]:
            assert set(item) <= accepted(model), each
    then_keys = accepted(Part.model_fields["then"].annotation)
    for clip in example["clips"]:
        assert set(clip.get("then", {})) <= then_keys
