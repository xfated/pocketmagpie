"""Sizes and quality of everything that is rendered, and the encoders that make it."""

import json
import sys
from importlib.resources import files
from typing import Annotated, Any

from pydantic import Field, ValidationError

from pocketmagpie.state import (
    Folder,
    State,
    UserError,
    config,
    folder_settings,
    merge_settings,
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


def vibes() -> dict[str, dict[str, Any]]:
    """The outing settings that each vibe fills in."""
    built_in = json.loads(files("pocketmagpie").joinpath("vibes.json").read_bytes())
    return merge_settings(built_in, config().vibes)


def with_vibe(changes: dict[str, Any]) -> dict[str, Any]:
    """Add the settings of the vibe in these changes. The changes win."""
    vibe = changes.get("vibe")
    if vibe is None:
        return changes
    known = vibes()
    if not isinstance(vibe, str) or vibe not in known:
        raise UserError(f"No vibe {vibe!r}. Choose from: {', '.join(known)}")
    return merge_settings(known[vibe], changes)


def presets(folder: Folder) -> Presets:
    """The built-in presets, changed by `config.json` and then by `folder.json`."""
    merged = json.loads(files("pocketmagpie").joinpath("presets.json").read_bytes())
    for changes in (config().presets, folder_settings(folder).presets):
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
