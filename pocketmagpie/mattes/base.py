from collections.abc import Iterable
from typing import Any

from pocketmagpie.toolkit import Registry
from pocketmagpie.transitions.base import Window

MATTES = Registry("matte")
matte = MATTES.register
find = MATTES.find


# Settings added after tiles shipped stay out of saved edits at their defaults, so
# edits saved before them keep the same stored settings (tests/contracts/test_tiles.py).
UNSAVED_DEFAULTS: dict[str, Any] = {"reverse": False, "sequence": [], "together": 1}


def check(name: str, settings: dict[str, Any]) -> dict[str, Any]:
    found = find(name)
    valid = found.settings.model_validate(settings).model_dump(mode="json")
    if settled := found.extra.get("settled"):
        settled(valid)
    return {
        key: value
        for key, value in valid.items()
        if key not in UNSAVED_DEFAULTS or UNSAVED_DEFAULTS[key] != value
    }


def grey_frames(on: Window, lum: str) -> str:
    black = f"color=c=black:s={on.width}x{on.height}:r={on.fps:.6f}"
    return f"{black},format=gray,trim=end_frame={on.frames},geq=lum='{lum}'"


def progress(on: Window) -> str:
    return f"N/{on.frames - 1}" if on.frames > 1 else "1"


def used_versions(names: Iterable[str]) -> dict[str, str]:
    return {f"mattes/{name}": str(find(name).version) for name in names}
