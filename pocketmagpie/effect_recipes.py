import re
from collections.abc import Iterable

from pocketmagpie import reference_parts, techniques
from pocketmagpie.chat import KIT
from pocketmagpie.plans import first_plan
from pocketmagpie.state import Folder
from pocketmagpie.taste import Taste, newest_tastes

EFFECTS_SKILL = ".claude/skills/effects"

Row = dict[str, str]


def recipes() -> dict[str, str]:
    listed = (KIT / EFFECTS_SKILL / "SKILL.md").read_text().split("\n## Recipes\n")[1]
    return dict(re.findall(r"^- \*\*(.+?)\*\*: (.+)$", listed, re.MULTILINE))


def _named_in_taste(notes: Iterable[Taste], names: Iterable[str]) -> set[str]:
    longest_first = "|".join(map(re.escape, sorted(names, key=len, reverse=True)))
    whole_name = re.compile(rf"(?<!\w)(?:{longest_first})(?!\w)")
    return {name for note in notes for name in whole_name.findall(note.text)}


def liked(names: Iterable[str]) -> set[str]:
    return _named_in_taste(newest_tastes(["like", "habit"]), names)


def disliked(names: Iterable[str]) -> set[str]:
    for_every_video = (
        note for note in newest_tastes(["dislike"]) if not note.video_types
    )
    return _named_in_taste(for_every_video, names)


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
