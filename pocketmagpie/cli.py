"""The `pmag` command."""

import socket
from http.client import HTTPException
from importlib.metadata import version as package_version
from typing import Annotated

import typer

app = typer.Typer(no_args_is_help=True)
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
