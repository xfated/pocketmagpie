"""The `pmag` command."""

import json
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Annotated, Any

import typer
from typer.core import TyperGroup

from pocketmagpie import outings as grouping
from pocketmagpie import pipeline
from pocketmagpie.analyse import Shot, load_shots
from pocketmagpie.analyse import analyse as find_shots
from pocketmagpie.assemble import assemble as cut_reel
from pocketmagpie.proxies import make_proxies
from pocketmagpie.render import Rendered
from pocketmagpie.render import render as render_reel
from pocketmagpie.sheets import contact_sheet as make_sheet
from pocketmagpie.song import add_song, analyse_song
from pocketmagpie.state import StepStatus, UserError, active_folder, open_folder
from pocketmagpie.tools import open_in_chrome


class Commands(TyperGroup):
    """Prints a problem that the user can fix as one line instead of a traceback."""

    def invoke(self, ctx: Any) -> Any:
        try:
            return super().invoke(ctx)
        except (UserError, OSError) as error:
            typer.echo(error, err=True)
            raise typer.Exit(1) from None


app = typer.Typer(cls=Commands, no_args_is_help=True)
models = typer.Typer(no_args_is_help=True, help="Manage the model weights.")
app.add_typer(models, name="models")
outings = typer.Typer(invoke_without_command=True)
app.add_typer(outings, name="outings")


def _print_version(show: bool) -> None:
    if show:
        typer.echo(package_version("pocketmagpie"))
        raise typer.Exit


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_print_version,
            is_eager=True,
            help="Print the version and exit.",
        ),
    ] = False,
) -> None:
    """Turn camera footage and a song into finished reels."""


Json = Annotated[bool, typer.Option("--json", help="Print a short JSON result.")]


@app.command("open")
def open_(path: Path, as_json: Json = False) -> None:
    """Choose the folder of videos to work on."""
    _print_folder(open_folder(path).root, as_json)


@app.command()
def active(as_json: Json = False) -> None:
    """Print the folder you are working on."""
    _print_folder(active_folder().root, as_json)


def _print_folder(root: Path, as_json: bool) -> None:
    typer.echo(json.dumps({"active_folder": str(root)}) if as_json else root)


@app.command()
def status(as_json: Json = False) -> None:
    """Show the state of each step, and the next command to run."""
    result = pipeline.status(active_folder())
    if as_json:
        typer.echo(result.model_dump_json())
        return
    typer.echo(result.folder)
    _print_steps(result.steps, "  ")
    for outing, steps in result.outings.items():
        typer.echo(f"  {outing}")
        _print_steps(steps, "    ")
    typer.echo(f"Next: {result.next}" if result.next else "Everything is up to date.")


def _print_steps(steps: dict[str, StepStatus], indent: str) -> None:
    for name, step in steps.items():
        reason = f" ({step.reason})" if step.reason else ""
        typer.echo(f"{indent}{name}: {step.status}{reason}")


@app.command()
def scan(as_json: Json = False) -> None:
    """Index the files in the folder, and find the ones that moved."""
    result = pipeline.scan(active_folder())
    if as_json:
        typer.echo(result.model_dump_json())
        return
    typer.echo(
        f"{result.videos} videos, {result.photos} photos and {result.audio} audio files"
        f" ({result.new} new, {result.missing} missing, {result.slow_motion} slow motion)"
    )
    for path in result.duplicates:
        typer.echo(f"  duplicate, ignored: {path}")
    for path, reason in result.unreadable.items():
        typer.echo(f"  can't be read, skipped: {path} ({reason})")


@outings.callback()
def show_outings(
    context: typer.Context,
    gap: Annotated[
        float | None, typer.Option(help="Hours without files that start a new outing.")
    ] = None,
    regroup: Annotated[
        bool, typer.Option("--regroup", help="Show a new grouping from the start.")
    ] = False,
    yes: Annotated[bool, typer.Option("--yes", help="Save the new grouping.")] = False,
    as_json: Json = False,
) -> None:
    """Group the files into outings, or change the groups."""
    if context.invoked_subcommand:
        return
    folder = active_folder()
    if regroup:
        _print_outings(grouping.regroup(folder, gap, save=yes), as_json)
        if not yes and not as_json:
            typer.echo("Not saved. To save it, add --yes.")
    else:
        _print_outings(grouping.update_outings(folder, gap), as_json)


@outings.command()
def rename(outing: str, label: str, as_json: Json = False) -> None:
    """Change the label and the id of an outing."""
    grouping.rename(active_folder(), outing, label)
    _print_outings(grouping.load_outings(active_folder()), as_json)


@outings.command()
def merge(outing: str, others: list[str], as_json: Json = False) -> None:
    """Put the files of other outings into this one."""
    grouping.merge(active_folder(), outing, others)
    _print_outings(grouping.load_outings(active_folder()), as_json)


@outings.command()
def split(outing: str, clip: str, as_json: Json = False) -> None:
    """Start a new outing at this clip."""
    grouping.split(active_folder(), outing, clip)
    _print_outings(grouping.load_outings(active_folder()), as_json)


@outings.command()
def move(clip: str, outing: str, as_json: Json = False) -> None:
    """Move one file to another outing, or to "ungrouped"."""
    grouping.move(active_folder(), clip, outing)
    _print_outings(grouping.load_outings(active_folder()), as_json)


def _print_outings(found: grouping.Outings, as_json: bool) -> None:
    rows = [
        {"id": o.id, "label": o.label, "date": str(o.date), "files": len(o.files)}
        for o in found.outings
    ]
    if as_json:
        typer.echo(json.dumps({"outings": rows, "ungrouped": len(found.ungrouped)}))
        return
    for row in rows:
        typer.echo("{id}  {date}  {files} files  {label}".format(**row).rstrip())
    typer.echo(f"{len(found.ungrouped)} ungrouped files")


def _fail(problems: list[str]) -> None:
    if problems:
        raise UserError("\n".join(problems))


@app.command()
def proxies(
    outing: Annotated[str | None, typer.Argument(help="All, if left out.")] = None,
    as_json: Json = False,
) -> None:
    """Make a small copy of each clip, which the other steps work with."""
    folder = active_folder()
    found = grouping.load_outings(folder)
    results, problems = {}, []
    for chosen in [found.find(outing)] if outing else found.outings:
        try:
            results[chosen.id] = make_proxies(folder, chosen)
        except UserError as error:  # Still do the other outings.
            problems.append(f"{chosen.id}: {error}")
    if as_json:
        typer.echo(json.dumps({id: r.model_dump() for id, r in results.items()}))
        return _fail(problems)
    for name, result in results.items():
        typer.echo(f"{name}  {result.ready} proxies ({result.made} new)")
        for warning in result.warnings:
            typer.echo(f"  {warning}")
    _fail(problems)


@app.command()
def analyse(outing: str, as_json: Json = False) -> None:
    """Find the best moments of each clip."""
    folder = active_folder()
    chosen = grouping.load_outings(folder).find(outing)
    _print_shots(find_shots(folder, chosen).shots[:20], as_json)


@app.command()
def shots(
    outing: str,
    top: Annotated[int, typer.Option(min=1, help="How many to show.")] = 20,
    as_json: Json = False,
) -> None:
    """List the best moments that were found."""
    folder = active_folder()
    chosen = grouping.load_outings(folder).find(outing)
    _print_shots(load_shots(folder, chosen).shots[:top], as_json)


def _print_shots(shots: list[Shot], as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps([shot.model_dump() for shot in shots]))
        return
    for shot in shots:
        scores = " ".join(f"{k} {v:.2f}" for k, v in shot.scores.model_dump().items())
        typer.echo(
            f"{shot.id}  {shot.in_:g}-{shot.out:g} s  {shot.total:.2f}  ({scores})"
        )


@app.command()
def song(
    outing: str,
    file: Annotated[
        Path | None, typer.Argument(help="An audio file, or a video with sound.")
    ] = None,
    downbeat_offset: Annotated[
        int | None,
        typer.Option(min=-16, max=16, help="Beats to move the start of every bar by."),
    ] = None,
    as_json: Json = False,
) -> None:
    """Copy a song into the outing, and find its beats and bars."""
    folder = active_folder()
    chosen = grouping.load_outings(folder).find(outing)
    if file:
        add_song(folder, chosen, file)
    if downbeat_offset is not None:
        settings = grouping.outing_settings(folder, chosen)
        settings.song.downbeat_offset = downbeat_offset
        settings.save(grouping.outing_folder(folder, chosen) / "outing.json")
    found = analyse_song(folder, chosen)
    bands = " ".join(bar.band for bar in found.bars)
    if as_json:
        counts = {"beats": len(found.beats), "bars": len(found.bars)}
        typer.echo(json.dumps({"duration": found.duration, **counts, "bands": bands}))
        return
    typer.echo(f"{found.duration:.1f} s, {len(found.beats)} beats, bars: {bands}")


@app.command()
def assemble(outing: str, as_json: Json = False) -> None:
    """Cut the reel: choose a shot for each part of the song."""
    folder = active_folder()
    cut = cut_reel(folder, grouping.load_outings(folder).find(outing))
    length = sum(clip.out - clip.in_ for clip in cut.clips)
    if as_json:
        counts = {"revision": cut.revision, "clips": len(cut.clips)}
        typer.echo(json.dumps({**counts, "length": round(length, 3)}))
        return
    for clip in cut.clips:
        times = f"{clip.in_:.2f}-{clip.out:.2f} s"
        typer.echo(f"{clip.slot:3}  {clip.shot}  {times}  {clip.why}")
    typer.echo(f"Revision {cut.revision}: {len(cut.clips)} clips, {length:.1f} s.")


@app.command("app")
def app_(
    port: Annotated[int, typer.Option(min=1024, max=65535)] = 4747,
    as_json: Json = False,
) -> None:
    """Start the app and open it in Chrome. It runs until you press Ctrl+C."""
    # Imported here because it would slow down every other command.
    from pocketmagpie import server

    listener = server.listen(port)
    url = f"http://{server.address(listener)}"
    typer.echo(json.dumps({"url": url}) if as_json else f"PocketMagpie is at {url}")
    open_in_chrome(url)
    server.create(listener).run(sockets=[listener])


@app.command()
def render(
    outing: str,
    final: Annotated[
        bool, typer.Option("--final/--draft", help="Full quality, into Exports.")
    ] = False,
    as_json: Json = False,
) -> None:
    """Make the video of the reel: a quick draft, or the final one."""
    folder = active_folder()
    chosen = grouping.load_outings(folder).find(outing)
    _print_videos(render_reel(folder, chosen, final=final), as_json)


def _print_videos(result: Rendered, as_json: bool) -> None:
    if as_json:
        typer.echo(result.model_dump_json())
        return
    for line in [*result.warnings, *result.files]:
        typer.echo(line)


@app.command()
def make_reel(
    outing: Annotated[
        str, typer.Argument(help="Can be left out when there is only one.")
    ] = "",
    song: Annotated[
        Path | None, typer.Option(help="An audio file, or a video with sound.")
    ] = None,
    length: Annotated[
        float | None, typer.Option(min=1, max=3600, help="Seconds.")
    ] = None,
    formats: Annotated[
        str | None, typer.Option(help="Names from the presets, with commas between.")
    ] = None,
    as_json: Json = False,
) -> None:
    """Run every step from the clips and a song to a draft."""
    result = pipeline.make_reel(
        active_folder(),
        outing,
        song=song,
        length=length,
        formats=formats.replace(",", " ").split() if formats else None,
    )
    _print_videos(result, as_json)


@app.command()
def contact_sheet(
    outing: str,
    top: Annotated[int, typer.Option(min=1, max=80, help="How many shots.")] = 20,
    draft: Annotated[
        bool, typer.Option("--draft", help="The shots of the current draft instead.")
    ] = False,
    as_json: Json = False,
) -> None:
    """Make one picture with a numbered thumbnail of each shot."""
    folder = active_folder()
    chosen = grouping.load_outings(folder).find(outing)
    path = make_sheet(folder, chosen, top=top, draft=draft)
    typer.echo(json.dumps({"file": str(path)}) if as_json else path)


@models.command()
def fetch() -> None:
    """Download the model weights once, so that everything else works offline."""
    # Imported here because loading torch would slow down every other command.
    from pocketmagpie.models import beat_model

    beat_model()
    typer.echo("The model weights are ready.")
