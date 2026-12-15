"""The `pmag` command."""

import json
import socket
from http.client import HTTPException
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Annotated, Any

import typer
from typer.core import TyperGroup

from pocketmagpie import pipeline
from pocketmagpie.scan import scan as run_scan
from pocketmagpie.state import UserError, active_folder, open_folder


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
    for name, step in result.steps.items():
        typer.echo(
            f"  {name}: {step.status}" + (f" ({step.reason})" * bool(step.reason))
        )
    typer.echo(f"Next: {result.next}" if result.next else "Everything is up to date.")


@app.command()
def scan(as_json: Json = False) -> None:
    """Index the files in the folder, and find the ones that moved."""
    result = run_scan(active_folder())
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


@models.command()
def fetch() -> None:
    """Download the model weights once, so that everything else works offline."""
    # Imported here because loading torch would slow down every other command.
    from pocketmagpie.models import beat_model

    socket.setdefaulttimeout(60)  # Otherwise a silent server would hang this forever.
    try:
        beat_model()
    except (OSError, RuntimeError, ValueError, HTTPException) as error:
        typer.echo(
            f"The beat model could not be downloaded ({error}). Fix: check "
            "the internet connection, disk space and folder permissions, "
            "then: uv run pmag models fetch",
            err=True,
        )
        raise typer.Exit(1) from None
    typer.echo("The model weights are ready.")
