"""The steps from a folder of clips to a reel, in order."""

from pocketmagpie.scan import scan_step
from pocketmagpie.state import Folder, State, StepStatus


class Status(State):
    folder: str
    steps: dict[str, StepStatus]
    next: str | None


def status(folder: Folder) -> Status:
    scan = scan_step(folder).status(needs={})
    command = None if scan.status == "ready" else "pmag scan"
    return Status(folder=str(folder.root), steps={"scan": scan}, next=command)
