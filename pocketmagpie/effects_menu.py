import json
import random
import re
from collections.abc import Iterable, Sequence
from typing import Literal

from pocketmagpie import reference_parts, techniques
from pocketmagpie.chat import KIT
from pocketmagpie.plans import first_plan
from pocketmagpie.state import Folder, UserError
from pocketmagpie.taste import newest_tastes

SUBJECTS = (
    "person",
    "animal",
    "thing",
    "landmark",
    "sky",
    "water",
    "light",
    "opening",
    "lines",
    "wide",
)
LEAST_OFFERED = 19
LEAST_OTHERS = 3
EFFECTS_SKILL = ".claude/skills/effects"

Suits = list[str] | Literal["any"]
Row = dict[str, str]


def recipes() -> dict[str, str]:
    listed = (KIT / EFFECTS_SKILL / "SKILL.md").read_text().split("\n## Recipes\n")[1]
    return dict(re.findall(r"^- \*\*(.+?)\*\*: (.+)$", listed, re.MULTILINE))


def showpieces() -> dict[str, Suits]:
    listed = (KIT / EFFECTS_SKILL / "menu-subjects.json").read_text()
    found: dict[str, Suits] = json.loads(listed)
    return found


def _checked_subjects(given: Sequence[str]) -> set[str]:
    subjects = {word.strip() for each in given for word in each.split(",")}
    if not subjects <= set(SUBJECTS):
        raise UserError(
            f"--in takes {', '.join(SUBJECTS)}. Fix: name one or more, with commas"
        )
    return subjects


def _named_in_taste(kinds: list[str], names: Iterable[str]) -> set[str]:
    longest_first = "|".join(map(re.escape, sorted(names, key=len, reverse=True)))
    whole_name = re.compile(rf"(?<!\w)(?:{longest_first})(?!\w)")
    return {
        name for note in newest_tastes(kinds) for name in whole_name.findall(note.text)
    }


def liked(names: Iterable[str]) -> set[str]:
    return _named_in_taste(["like", "habit"], names)


def disliked(names: Iterable[str]) -> set[str]:
    return _named_in_taste(["dislike"], names)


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


def menu(folder: Folder, given: Sequence[str]) -> dict[str, list[Row]]:
    subjects = _checked_subjects(given)
    seed = plan_seed(folder)
    known = recipes()
    loved_names = liked(known)
    unwanted = disliked(known)
    loved = [
        recipe_row(name, about) for name, about in known.items() if name in loved_names
    ]
    loved += saved_rows()
    suitable = [
        name
        for name, suits in showpieces().items()
        if name not in loved_names | unwanted
        and (suits == "any" or subjects & set(suits))
    ]
    wanted = max(LEAST_OFFERED - len(loved), LEAST_OTHERS)
    picked = random.Random(seed).sample(suitable, min(wanted, len(suitable)))
    return {
        "loved": loved,
        "others": [recipe_row(each, known[each]) for each in picked],
    }
