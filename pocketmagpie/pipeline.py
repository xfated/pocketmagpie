"""The steps from a folder of clips to a reel, in order."""

from pocketmagpie.state import Folder, State, Step, StepStatus, fingerprint


class Status(State):
    folder: str
    steps: dict[str, StepStatus]
    next: str | None


def scan_step(folder: Folder) -> Step:
    def inputs() -> dict[str, str]:
        files = []
        for path in folder.media():
            facts = path.stat()
            name = str(path.relative_to(folder.root))
            files.append([name, facts.st_size, facts.st_mtime_ns])
        return {"files": fingerprint(files)}

    return Step("scan", folder, folder.state / "stamps", inputs)


def status(folder: Folder) -> Status:
    scan = scan_step(folder).status(needs={})
    command = None if scan.status == "ready" else "pmag scan"
    return Status(folder=str(folder.root), steps={"scan": scan}, next=command)
