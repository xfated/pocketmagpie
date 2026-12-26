import re
from datetime import datetime
from pathlib import Path

import numpy as np
from pydantic import AwareDatetime, Field

from pocketmagpie.notes import checked_text
from pocketmagpie.state import (
    CutoutNotReady,
    Folder,
    State,
    UserError,
    actor,
    locked,
)

TEXT_LENGTH = 500
ID = re.compile(r"[0-9a-f]{24}")


class CutoutCheck(State):
    good: bool
    subject: str
    seen: str
    actor: str
    at: AwareDatetime


class CutoutChecks(State):
    checks: dict[str, CutoutCheck] = Field(default_factory=dict)


def masks_folder(folder: Folder) -> Path:
    return folder.state / "cache/masks"


def _checks(folder: Folder) -> CutoutChecks:
    path = folder.state / "cutout-checks.json"
    return CutoutChecks.load(path) if path.exists() else CutoutChecks()


def check_of(folder: Folder, cutout: str) -> CutoutCheck | None:
    checks = _checks(folder).checks
    return checks.get(cutout) or checks.get(_longer_one(folder, cutout))


def _longer_one(folder: Folder, cutout: str) -> str:
    path = masks_folder(folder) / f"{cutout}.npz"
    if not path.is_file():
        return ""
    with np.load(path) as saved:
        return str(saved["part_of"]) if "part_of" in saved else ""


def judged_good(folder: Folder) -> list[str]:
    return [cutout for cutout, check in _checks(folder).checks.items() if check.good]


def some_judged_good_is_gone(folder: Folder) -> bool:
    masks = masks_folder(folder)
    return not all((masks / f"{each}.npz").exists() for each in judged_good(folder))


def check_command(cutout: str) -> str:
    return f'pmag check-cutout {cutout} good|bad --subject "..." --seen "..."'


def _is_saved(folder: Folder, cutout: str) -> bool:
    path = masks_folder(folder) / f"{cutout}.npz"
    if not ID.fullmatch(cutout) or not path.is_file():
        return False
    with np.load(path) as saved:
        return "no_subject" not in saved


def set_check(
    folder: Folder, cutout: str, good: bool, subject: str, seen: str
) -> CutoutCheck:
    if not _is_saved(folder, cutout):
        raise UserError(
            "That isn't a saved cut-out. Fix: give the id that pmag cutouts printed."
        )
    made = CutoutCheck(
        good=good,
        subject=checked_text(subject, TEXT_LENGTH, "The subject", minimum=1),
        seen=checked_text(seen, TEXT_LENGTH, "What is seen", minimum=1),
        actor=actor(),
        at=datetime.now().astimezone(),
    )
    with locked(folder.state / "stamps/cutout-checks.lock"):
        checks = _checks(folder)
        checks.checks[cutout] = made
        checks.save(folder.state / "cutout-checks.json")
    return made


def require_good(
    folder: Folder, cutout: str, named: str, command: str, afterwards: str
) -> None:
    check = check_of(folder, cutout)
    if check is None:
        raise CutoutNotReady(
            f"{named} has a cut-out nobody has checked. Fix: run {command}, look at "
            f"its sheet, then {check_command(cutout)}, then {afterwards}"
        )
    if not check.good:
        raise CutoutNotReady(
            f"The cut-out of {named} was judged bad: {check.seen}. Fix: make a better "
            "one (another point, --also, --without, --guess largest, off a Mac --every-frame for "
            "people who come in later, or --of people or "
            "things instead; or another moment of the clip), put the same choice in the "
            "piece or in object-keys, and check it, or leave it out."
        )
