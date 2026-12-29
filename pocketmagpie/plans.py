from pathlib import Path

from pocketmagpie.notes import checked_text, require_agreed_story
from pocketmagpie.state import Folder, State, UserError, locked, replace_file

LONGEST_PLAN = 40_000


class Plan(State):
    id: int
    text: str


def _folder(folder: Folder) -> Path:
    return folder.artifacts / "plans"


def _path(folder: Folder, number: int) -> Path:
    return _folder(folder) / f"plan-{number}.md"


def _numbers(folder: Folder) -> list[int]:
    found = _folder(folder).glob("plan-*.md")
    return sorted(int(path.stem.removeprefix("plan-")) for path in found)


def save_plan(folder: Folder, text: str) -> Plan:
    require_agreed_story(folder)
    text = checked_text(text, LONGEST_PLAN, "A plan", minimum=1, lines=True)
    with locked(folder.artifacts / "stamps/plans.lock"):
        number = max(_numbers(folder), default=0) + 1
        replace_file(_path(folder, number), text.encode())
    return Plan(id=number, text=text)


def load_plan(folder: Folder, number: int | None = None) -> Plan:
    numbers = _numbers(folder)
    number = max(numbers, default=1) if number is None else number
    require_plan(folder, number)
    return Plan(id=number, text=_path(folder, number).read_text())


def first_plan(folder: Folder) -> Plan:
    numbers = _numbers(folder)
    if not numbers:
        raise UserError("No plan is saved yet. Fix: pmag plan save")
    return load_plan(folder, numbers[0])


def plan_titles(folder: Folder) -> list[tuple[int, str]]:
    return [
        (number, _path(folder, number).read_text().splitlines()[0].lstrip("# "))
        for number in _numbers(folder)
    ]


def require_plan(folder: Folder, number: int) -> None:
    numbers = _numbers(folder)
    if number not in numbers:
        raise UserError(
            f"There is no plan {number}. Fix: one of {', '.join(map(str, numbers)) or 'pmag plan save'}"
        )
