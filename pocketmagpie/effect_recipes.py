import re

from pocketmagpie import reference_parts, techniques
from pocketmagpie.chat import KIT
from pocketmagpie.plans import first_plan
from pocketmagpie.state import Folder

EFFECTS_SKILL = ".claude/skills/effects"

Row = dict[str, str]


def recipes() -> dict[str, str]:
    listed = (KIT / EFFECTS_SKILL / "SKILL.md").read_text().split("\n## Recipes\n")[1]
    return dict(re.findall(r"^- \*\*(.+?)\*\*: (.+)$", listed, re.MULTILINE))


def plan_seed(folder: Folder) -> str:
    return f"{folder.workflow}\n{first_plan(folder).text}"


def recipe_row(name: str, about: str) -> Row:
    file = re.sub("[^a-z0-9]+", "-", name.lower()).strip("-")
    return {
        "name": name,
        "about": about,
        "recipe": f"{EFFECTS_SKILL}/recipes/{file}.md",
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
