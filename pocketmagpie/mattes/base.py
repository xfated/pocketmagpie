from collections.abc import Iterable
from typing import Any

from pocketmagpie.toolkit import Registry
from pocketmagpie.transitions.base import Window

MATTES = Registry("matte")
matte = MATTES.register
find = MATTES.find


def check(name: str, settings: dict[str, Any]) -> dict[str, Any]:
    return find(name).settings.model_validate(settings).model_dump(mode="json")


def grey_frames(on: Window, lum: str) -> str:
    black = f"color=c=black:s={on.width}x{on.height}:r={on.fps:.6f}"
    return f"{black},format=gray,trim=end_frame={on.frames},geq=lum='{lum}'"


def progress(on: Window) -> str:
    return f"N/{on.frames - 1}" if on.frames > 1 else "1"


def used_versions(names: Iterable[str]) -> dict[str, str]:
    return {f"mattes/{name}": str(find(name).version) for name in names}
