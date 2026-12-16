"""Sizes and quality of everything that is rendered, and the encoders that make it."""

import json
import re
import sys
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, ValidationError

from pocketmagpie.state import (
    Folder,
    FolderSettings,
    State,
    UserError,
    config,
    config_lock,
    config_path,
    folder_settings,
    locked,
    merge_settings,
    replace_file,
)

# Use the video chip. Most tests turn it off, because it takes long to start.
HARDWARE = sys.platform == "darwin"


class Proxy(State):
    long_edge: int = Field(ge=16, le=8192)
    max_fps: float = Field(gt=0, le=240)
    bitrate_mbps: float = Field(gt=0)


class Draft(State):
    long_edge: int = Field(ge=16, le=8192)
    bitrate_mbps: float = Field(gt=0)


class Format(State):
    aspect: str = Field(pattern="^[1-9][0-9]?:[1-9][0-9]?$")
    long_edge: int = Field(ge=16, le=8192)
    fps: float = Field(ge=10, le=240)
    bitrate_mbps: float = Field(gt=0)
    max_upscale: float = Field(ge=1)


class Audio(State):
    bitrate_kbps: int = Field(ge=32)
    loudness_lufs: float = Field(ge=-40, le=-5)


class Defaults(State):
    formats: list[str] = Field(min_length=1)
    fps: float = Field(ge=10, le=240)  # Cuts are placed on frames of this rate.


class Presets(State):
    """`presets.json`"""

    proxy: Proxy
    draft: Draft
    # The names are part of file names.
    formats: dict[Annotated[str, Field(pattern="^[a-z0-9_]{1,40}$")], Format]
    audio: Audio
    defaults: Defaults


def _built_in(name: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(
        files("pocketmagpie").joinpath(f"{name}.json").read_bytes()
    )
    return found


def vibes() -> dict[str, dict[str, Any]]:
    """The outing settings that each vibe fills in."""
    return merge_settings(_built_in("vibes"), config().vibes)


def save_vibe(name: str, settings: dict[str, Any]) -> None:
    """Keep what vibes fill in of these settings, as a vibe for every folder."""
    if not re.fullmatch("[a-z0-9_]{1,40}", name):
        raise UserError(
            f"{name!r} can't be the name of a vibe. Fix: use a-z, 0-9 and _ only"
        )
    filled: dict[str, Any] = {}
    for vibe in _built_in("vibes").values():
        filled = merge_settings(filled, vibe)
    with locked(config_lock()):
        saved = config()
        saved.vibes[name] = _pick(filled, settings)
        _save_with_backup(saved, config_path())


def _pick(wanted: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """The values of the same settings."""
    return {
        key: _pick(old, values[key]) if isinstance(old, dict) else values[key]
        for key, old in wanted.items()
    }


def _save_with_backup(new: State, path: Path) -> None:
    if path.exists():
        if type(new).load(path) == new:
            return  # Or the backup would be the same too.
        replace_file(path.with_suffix(".bak.json"), path.read_bytes())
    new.save(path)


def change_folder(
    folder: Folder, changes: dict[str, Any], save: bool = True
) -> FolderSettings:
    """Change these settings of the folder, and keep the others. None clears one."""
    path = folder.state / "folder.json"
    with locked(folder.state / "stamps/folder.lock"):
        merged = merge_settings(folder_settings(folder).model_dump(), changes)
        try:
            new = FolderSettings.model_validate(_without_none(merged))
        except ValidationError as error:
            first = error.errors()[0]
            name = ".".join(map(str, first["loc"]))
            raise UserError(f"The setting {name} is wrong: {first['msg']}") from None
        # As numbers, not as the texts that were typed.
        used = presets(folder, new)
        new.presets = _pick(new.presets, used.model_dump())
        check_formats(used, used.defaults.formats)
        if save:
            _save_with_backup(new, path)
        return new


def _without_none(values: dict[str, Any]) -> dict[str, Any]:
    return {
        key: _without_none(value) if isinstance(value, dict) else value
        for key, value in values.items()
        if value is not None
    }


def with_vibe(changes: dict[str, Any]) -> dict[str, Any]:
    """Add the settings of the vibe in these changes. The changes win."""
    vibe = changes.get("vibe")
    if vibe is None:
        return changes
    known = vibes()
    if not isinstance(vibe, str) or vibe not in known:
        raise UserError(f"No vibe {vibe!r}. Choose from: {', '.join(known)}")
    return merge_settings(known[vibe], changes)


def presets(folder: Folder, settings: FolderSettings | None = None) -> Presets:
    """The built-in presets, changed by `config.json` and then by `folder.json`."""
    merged = _built_in("presets")
    for changes in (config().presets, (settings or folder_settings(folder)).presets):
        merged = merge_settings(merged, changes)
    try:
        return Presets.model_validate(merged)
    except ValidationError as error:
        first = error.errors()[0]
        place = ".".join(map(str, first["loc"]))
        raise UserError(
            f"The preset {place} is wrong: {first['msg']}. Fix: correct `presets` in "
            "folder.json or ~/.pocketmagpie/config.json."
        ) from None


def check_formats(used: Presets, names: list[str]) -> None:
    for name in names:
        if name not in used.formats:
            raise UserError(
                f"There is no format {name!r}. Choose from: {', '.join(used.formats)}"
            )


def fit(width: int, height: int, long_edge: int) -> tuple[int, int]:
    """The size in even numbers with this long edge, or smaller if the source is."""
    scale = min(1, long_edge / max(width, height))
    return max(2, round(width * scale / 2) * 2), max(2, round(height * scale / 2) * 2)


def h264(bitrate_mbps: float, keyframe_every: int) -> list[str]:
    """Encoder options."""
    encoder = "h264_videotoolbox" if HARDWARE else "libx264"
    return ["-c:v", encoder, "-b:v", f"{bitrate_mbps}M", "-g", str(keyframe_every)]


def decoder() -> list[str]:
    """Decoder options, which go before `-i`."""
    return ["-hwaccel", "auto"] if HARDWARE else []
