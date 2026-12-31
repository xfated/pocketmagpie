import json
import re
from typing import NamedTuple

from pocketmagpie import reference_parts, techniques
from pocketmagpie.chat import KIT
from pocketmagpie.plans import first_plan
from pocketmagpie.state import Folder

EFFECTS_SKILL = ".claude/skills/effects"

EARLIER_NAMES = f"{EFFECTS_SKILL}/earlier-names.json"
WHOLE_EFFECT = ""

Row = dict[str, str]
Variant = str


class EarlierName(NamedTuple):
    now: str
    variant: Variant


def recipes() -> dict[str, str]:
    listed = (KIT / EFFECTS_SKILL / "SKILL.md").read_text().split("\n## Recipes\n")[1]
    return dict(re.findall(r"^- \*\*(.+?)\*\*: (.+)$", listed, re.MULTILINE))


def earlier_names() -> dict[str, EarlierName]:
    written = json.loads((KIT / EARLIER_NAMES).read_text())
    return {name: EarlierName(*meant) for name, meant in written.items()}


def plan_seed(folder: Folder) -> str:
    return f"{folder.workflow}\n{first_plan(folder).text}"


def slug(name: str) -> str:
    return re.sub("[^a-z0-9]+", "-", name.lower()).strip("-")


def recipe_row(name: str, about: str) -> Row:
    return {
        "name": name,
        "about": about,
        "recipe": f"{EFFECTS_SKILL}/recipes/{slug(name)}.md",
    }


def saved_rows() -> list[Row]:
    saved = [
        {
            "name": each.name,
            "about": each.about,
            "show": f"pmag technique show {each.name} --json",
        }
        for each in techniques.every()
    ]
    kept = [
        {"name": part.name, "about": part.about, "show": "pmag reference parts --json"}
        for part, _ in reference_parts.every()
    ]
    return saved + kept
