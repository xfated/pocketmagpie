"""The steps from a folder of clips to a reel, in order."""

from pathlib import Path

from pocketmagpie.analyse import analyse, analyse_step
from pocketmagpie.assemble import assemble, assemble_step
from pocketmagpie.outings import (
    load_outings,
    outing_folder,
    outing_settings,
    outings_step,
    update_outings,
)
from pocketmagpie.proxies import make_proxies, proxies_step
from pocketmagpie.render import Rendered, check_formats, render, render_step
from pocketmagpie.scan import ScanResult, scan_step
from pocketmagpie.scan import scan as scan_files
from pocketmagpie.song import add_song, analyse_song, song_step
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


def make_reel(
    folder: Folder,
    name: str,
    *,
    song: Path | None,
    length: float | None,
    formats: list[str] | None,
) -> Rendered:
    """Run every step, up to a draft. Steps whose inputs are the same do nothing."""
    check_formats(folder, formats)
    scanned = scan_files(folder)
    outing = update_outings(folder).find(name)
    if song:
        add_song(folder, outing, song)
    settings = outing_settings(folder, outing)
    settings.length = length or settings.length
    settings.formats = formats or settings.formats
    settings.save(outing_folder(folder, outing) / "outing.json")
    if song_step(folder, outing).status(needs={}).status != "ready":
        analyse_song(folder, outing)
    proxies = make_proxies(folder, outing)
    analyse(folder, outing)
    assemble(folder, outing)
    draft = render(folder, outing, final=False)
    unread = [
        f"{path} can't be read: {why}" for path, why in scanned.unreadable.items()
    ]
    warnings = unread + proxies.warnings + draft.warnings
    return Rendered(files=draft.files, warnings=warnings)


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
