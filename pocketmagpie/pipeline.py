"""The steps from a folder of clips to a reel, in order."""

from pocketmagpie.analyse import analyse_step
from pocketmagpie.assemble import assemble_step
from pocketmagpie.outings import load_outings, outings_step, update_outings
from pocketmagpie.proxies import proxies_step
from pocketmagpie.render import render_step
from pocketmagpie.scan import ScanResult, scan_step
from pocketmagpie.scan import scan as scan_files
from pocketmagpie.song import song_step
from pocketmagpie.state import Folder, State, StepStatus


class Status(State):
    folder: str
    steps: dict[str, StepStatus]
    outings: dict[str, dict[str, StepStatus]]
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
    commands = {f"pmag {name}": step for name, step in steps.items()}
    outings = {}
    if (folder.state / "outings.json").exists():
        for outing in load_outings(folder).outings:
            needs = {"outings": steps["outings"]}
            made = proxies_step(folder, outing).status(needs)
            needs = {
                "analyse": analyse_step(folder, outing).status({"proxies": made}),
                "song": song_step(folder, outing).status(needs={}),
            }
            cut = assemble_step(folder, outing).status(needs)
            outings[outing.id] = {"proxies": made, **needs, "assemble": cut}
            for name in ("draft", "final"):
                video = render_step(folder, outing, final=name == "final")
                outings[outing.id][name] = video.status({"assemble": cut})
            for name, step in outings[outing.id].items():
                new_song = name == "song" and step.status == "missing"
                file = " <file>" if new_song else ""
                if name == "draft":
                    commands[f"pmag render {outing.id}"] = step
                elif name != "final":  # Only made when you ask for it.
                    commands[f"pmag {name} {outing.id}{file}"] = step
    waiting = (name for name, step in commands.items() if step.status != "ready")
    return Status(
        folder=str(folder.root),
        steps=steps,
        outings=outings,
        next=next(waiting, None),
    )
