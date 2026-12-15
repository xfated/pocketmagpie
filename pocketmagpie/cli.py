"""The `pmag` command."""

from importlib.metadata import version as package_version
from pathlib import Path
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
    import torch
    from beat_this.inference import load_checkpoint

    try:
        load_checkpoint("final0")
    except ValueError as error:
        cause: object = error.__context__
        if not isinstance(cause, OSError):
            # A dropped connection leaves a broken file, which would fail every retry.
            weights = Path(torch.hub.get_dir(), "checkpoints/beat_this-final0.ckpt")
            weights.unlink(missing_ok=True)
            cause = "the file was incomplete"
        typer.echo(
            f"The beat model could not be downloaded ({cause}). Fix: check "
            "the internet connection and disk space, then: uv run pmag models fetch",
            err=True,
        )
        raise typer.Exit(1) from None
    typer.echo("The model weights are ready.")
