"""The steps from a folder of clips to a reel, in order."""

from pocketmagpie.outings import outings_step, update_outings
from pocketmagpie.scan import ScanResult, scan_step
from pocketmagpie.scan import scan as scan_files
from pocketmagpie.state import Folder, State, StepStatus


class Status(State):
    folder: str
    steps: dict[str, StepStatus]
    next: str | None


def scan(folder: Folder) -> ScanResult:
    """Index the files, and keep the outings up to date with them."""
    result = scan_files(folder)
    if (folder.state / "outings.json").exists():
        update_outings(folder)
    return result


def status(folder: Folder) -> Status:
    steps = {"scan": scan_step(folder).status(needs={})}
    steps["outings"] = outings_step(folder).status(needs={"scan": steps["scan"]})
    waiting = (name for name, step in steps.items() if step.status != "ready")
    command = next((f"pmag {name}" for name in waiting), None)
    return Status(folder=str(folder.root), steps=steps, next=command)
