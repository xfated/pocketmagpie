"""The `pmag` command."""

from typing import Annotated

import typer

from pocketmagpie import __version__

app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)


def _print_version(show: bool) -> None:
    if show:
        typer.echo(__version__)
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
