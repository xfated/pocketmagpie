import json
import re

import pytest

from pocketmagpie import effects, transitions
from pocketmagpie.cli import ROOT
from pocketmagpie.edit import Added, Heard, Part, Plan
from pocketmagpie.pitches import PitchDraft
from pocketmagpie.song import Beats

SKILLS = ROOT / "editor/.claude/skills"
BEAT_SECONDS = 0.5
FRONT_MATTER = re.compile(r"\A---\nname: (\S+)\ndescription: (.+)\n---\n")


def skill_folders() -> list[str]:
    return sorted(path.parent.name for path in SKILLS.glob("*/SKILL.md"))


@pytest.mark.parametrize("folder", skill_folders())
def test_each_skill_is_named_for_its_folder_and_says_when_to_use_it(folder):
    found = FRONT_MATTER.match((SKILLS / folder / "SKILL.md").read_text())
    assert found, f"{folder}/SKILL.md needs front matter with name and description"
    assert found[1] == folder
    assert "Use " in found[2]


def test_the_driver_names_every_other_skill():
    driver = (SKILLS / "pmag-driver/SKILL.md").read_text()
    others = [name for name in skill_folders() if name != "pmag-driver"]
    assert [name for name in others if f"| {name} |" not in driver] == []


def test_the_example_edit_is_one_that_build_reads():
    text = (SKILLS / "build-edit/SKILL.md").read_text()
    example = json.loads(re.search(r"```json\n(.+?)```", text, re.DOTALL)[1])
    beats = Beats([BEAT_SECONDS * number for number in range(40)], fps=30)
    Plan.model_validate(example)
    for clip in example["clips"]:
        then = Part.model_validate(clip, context=beats).then
        transitions.check(then.transition, then.settings)
    for use in example["effects"]:
        effects.check(use["effect"], Added.model_validate(use, context=beats).settings)
    for use in example["sounds"]:
        Heard.model_validate(use, context=beats)


def test_the_example_pitch_is_one_that_pitch_add_reads():
    text = (SKILLS / "pitch/SKILL.md").read_text()
    [block] = re.findall(r"```json\n(.+?)\n```", text, re.DOTALL)
    pitch = PitchDraft.model_validate_json(block)
    for shot in pitch.storyboard:
        assert all(
            tool in effects.EFFECTS or tool in transitions.TRANSITIONS
            for tool in shot.tools
        )
