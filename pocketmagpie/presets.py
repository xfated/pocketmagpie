import json
import re
import sys
from enum import StrEnum
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import Field, ValidationError, field_validator, model_validator

from pocketmagpie.framing import Mode
from pocketmagpie.state import (
    Folder,
    FolderSettings,
    Seconds,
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

# The video chip is slow to start, so most tests turn it off.
HARDWARE = sys.platform == "darwin"


class Proxy(State):
    long_edge: int = Field(ge=16, le=8192)
    max_fps: float = Field(gt=0, le=240)
    bitrate_mbps: float = Field(gt=0)


class Photo(State):
    long_edge: int = Field(ge=16, le=8192)
    crf: int = Field(ge=0, le=51)


class Draft(State):
    long_edge: int = Field(ge=16, le=8192)
    bitrate_mbps: float = Field(gt=0)


def _unset(value: object) -> bool:
    return value is None


Omitted = Field(default=None, exclude_if=_unset)

FORMAT_NAME = "^[a-z0-9_]{1,40}$"
MAX_EDGE = 8192
MIN_EDGE = 16
SIZE_FIX = (
    "Fix: write WIDTHxHEIGHT with even numbers from 16 to 8192, such as 1080x1350"
)
LONG_EDGE_FIX = "Fix: write a number from 16 to 8192 such as 1350, or source"


class Format(State):
    size: Annotated[
        str | None,
        Omitted,
        Field(
            description="Exact WIDTHxHEIGHT, such as 1350x1080. Instead of aspect and long_edge."
        ),
    ]
    aspect: Annotated[str | None, Omitted, Field(pattern="^[1-9][0-9]?:[1-9][0-9]?$")]
    long_edge: Annotated[
        Annotated[int, Field(ge=MIN_EDGE, le=MAX_EDGE)] | Literal["source"] | None,
        Omitted,
        Field(
            description="The long side in pixels, or source: as large as the clips allow."
        ),
    ]
    mode: Annotated[
        Mode | None,
        Omitted,
        Field(description="Overrides the framing of the project for this format."),
    ]
    fps: float = Field(ge=10, le=240)
    bitrate_mbps: float = Field(gt=0)
    max_upscale: float = Field(ge=1)

    @field_validator("size")
    @classmethod
    def _an_even_size(cls, value: str | None) -> str | None:
        if value is None:
            return value
        found = re.fullmatch("([0-9]{2,4})x([0-9]{2,4})", value)
        if not found or any(
            int(edge) % 2 or not MIN_EDGE <= int(edge) <= MAX_EDGE
            for edge in found.groups()
        ):
            raise ValueError(f"size {value!r} is not allowed. {SIZE_FIX}")
        return value

    @field_validator("long_edge", mode="before")
    @classmethod
    def _a_whole_number_or_source(cls, value: object) -> object:
        whole_text = isinstance(value, str) and value.isdigit()
        if whole_text or isinstance(value, float) and value.is_integer():
            value = int(value)  # type: ignore[call-overload]
        in_range = isinstance(value, int) and MIN_EDGE <= value <= MAX_EDGE
        if in_range or value is None or value == "source":
            return value
        raise ValueError(f"long_edge {value!r} is not allowed. {LONG_EDGE_FIX}")

    @model_validator(mode="after")
    def _a_size_or_an_aspect_with_long_edge(self) -> Self:
        if self.size is None and (self.aspect is None or self.long_edge is None):
            raise ValueError(
                "a format needs size, or aspect and long_edge. Fix: add size such as "
                "1080x1350, or both aspect such as 4:5 and long_edge such as 1350 or source"
            )
        return self

    def exact(self) -> tuple[int, int] | None:
        if self.size is None:
            return None
        width, height = self.size.split("x")
        return int(width), int(height)

    def shape(self) -> tuple[int, int]:
        exact = self.exact()
        if exact:
            return exact
        across, down = str(self.aspect).split(":")
        return int(across), int(down)


class Audio(State):
    bitrate_kbps: int = Field(ge=32)
    loudness_lufs: float = Field(ge=-40, le=-5)


class GradedCopy(State):
    bits_per_pixel: float = Field(
        gt=0, le=2, description="For each pixel of each frame of a video copy."
    )
    jpeg_quality: int = Field(ge=1, le=100)


class Defaults(State):
    formats: list[str] = Field(min_length=1)
    fps: float = Field(ge=10, le=240)


class CardLook(StrEnum):
    MAGPIE = "magpie"
    SOFT = "soft"


class CardBackground(StrEnum):
    AUTO = "auto"
    WHITE = "white"
    BLACK = "black"


class Signoff(State):
    end_card: bool
    seconds: Seconds = Field(ge=1.2, le=5)
    look: CardLook
    background: CardBackground


class HiddenMagpie(State):
    hidden_in_videos: bool


class Presets(State):
    proxy: Proxy
    photo: Photo
    draft: Draft
    # The names are part of file names.
    formats: dict[Annotated[str, Field(pattern=FORMAT_NAME)], Format]
    audio: Audio
    defaults: Defaults
    graded_copy: GradedCopy = Field(alias="copy")
    signoff: Signoff
    magpie: HiddenMagpie


# Saved drafts hold a fingerprint of the presets. These formats came later, so they count
# only in a video that uses them: otherwise every draft saved before would look out of date.
FORMATS_NEWER_THAN_SAVED_DRAFTS = frozenset(
    {"portrait_3x4", "portrait_2x3", "landscape_3x2", "landscape_4x3", "cinema_21x9"}
)


def unrendered_parts(
    found: Presets, chosen_formats: list[str] | None
) -> dict[str, Any]:
    used = chosen_formats or found.defaults.formats
    parts: dict[str, Any] = {
        "magpie": True,
        "formats": FORMATS_NEWER_THAN_SAVED_DRAFTS.difference(used),
    }
    if not found.signoff.end_card:
        parts["signoff"] = True
    return parts


def _built_in(name: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(
        files("pocketmagpie").joinpath(f"{name}.json").read_bytes()
    )
    return found


COLOUR_MATCH_OF_OLDER_VIBES = 0.5


def built_in_vibes() -> dict[str, dict[str, Any]]:
    return _built_in("vibes")


def vibes() -> dict[str, dict[str, Any]]:
    saved = {
        name: {"colour_match": COLOUR_MATCH_OF_OLDER_VIBES} | vibe
        for name, vibe in config().vibes.items()
    }
    return merge_settings(built_in_vibes(), saved)


def save_vibe(name: str, settings: dict[str, Any]) -> None:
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
    return {
        key: _pick(old, values[key]) if isinstance(old, dict) else values[key]
        for key, old in wanted.items()
    }


def _save_with_backup(new: State, path: Path) -> None:
    if path.exists():
        if type(new).load(path) == new:
            return
        replace_file(path.with_suffix(".bak.json"), path.read_bytes())
    new.save(path)


def change_folder(
    folder: Folder, changes: dict[str, Any], save: bool = True
) -> FolderSettings:
    path = folder.state / "folder.json"
    with locked(folder.state / "stamps/folder.lock"):
        merged = merge_settings(folder_settings(folder).model_dump(), changes)
        try:
            new = FolderSettings.model_validate(_without_none(merged))
        except ValidationError as error:
            first = error.errors()[0]
            name = ".".join(map(str, first["loc"]))
            message = first["msg"].removeprefix("Value error, ")
            raise UserError(
                f"The setting {name} is wrong: {message}. Fix: change {name} to a valid value"
            ) from None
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


def signoff_answered(folder: Folder) -> bool:
    kept = (config().presets, folder_settings(folder).presets)
    return any("end_card" in each.get("signoff", {}) for each in kept)


def change_presets(
    folder: Folder,
    part: str,
    changes: dict[str, Any],
    *,
    every_video: bool,
    save: bool,
) -> Presets:
    if not changes:
        return presets(folder)
    wanted = {part: changes}
    if not every_video:
        changed = change_folder(folder, {"presets": wanted}, save=save)
        return presets(folder, changed)
    with locked(config_lock()):
        saved = config()
        saved.presets = merge_settings(saved.presets, wanted)
        every = merge_settings(_built_in("presets"), saved.presets)
        _checked(every)
        used = _checked(merge_settings(every, folder_settings(folder).presets))
        if save:
            _save_with_backup(saved, config_path())
    return used


def with_vibe(changes: dict[str, Any]) -> dict[str, Any]:
    vibe = changes.get("vibe")
    if vibe is None:
        return changes
    known = vibes()
    if not isinstance(vibe, str) or vibe not in known:
        raise UserError(f"No vibe {vibe!r}. Choose from: {', '.join(known)}")
    return merge_settings(known[vibe], changes)


def presets(folder: Folder, settings: FolderSettings | None = None) -> Presets:
    merged = _built_in("presets")
    for changes in (config().presets, (settings or folder_settings(folder)).presets):
        merged = merge_settings(merged, changes)
    return _checked(merged)


def _checked(merged: dict[str, Any]) -> Presets:
    try:
        return Presets.model_validate(merged)
    except ValidationError as error:
        first = error.errors()[0]
        place = ".".join(map(str, first["loc"]))
        message = first["msg"].removeprefix("Value error, ")
        if "Fix:" not in message:
            message += (
                ". Fix: correct `presets` in folder.json or ~/.pocketmagpie/config.json"
            )
        raise UserError(f"The preset {place} is wrong: {message}") from None


def check_formats(used: Presets, names: list[str]) -> None:
    for name in names:
        if name not in used.formats:
            raise UserError(
                f"There is no format {name!r}. Choose from: {', '.join(used.formats)}"
            )


def fit(width: int, height: int, long_edge: int) -> tuple[int, int]:
    scale = min(1, long_edge / max(width, height))
    return max(2, round(width * scale / 2) * 2), max(2, round(height * scale / 2) * 2)


def h264(bitrate_mbps: float, keyframe_every: int) -> list[str]:
    encoder = "h264_videotoolbox" if HARDWARE else "libx264"
    return ["-c:v", encoder, "-b:v", f"{bitrate_mbps}M", "-g", str(keyframe_every)]


# On six real iPhone clips, against the bitrate alone with x264's default preset: 50 to 60%
# less processor time, and at most 0.3 dB PSNR below. At 16, a calm clip lost 0.9 dB.
def as_sharp_in_less_time(bitrate_mbps: float) -> list[str]:
    if HARDWARE:
        return []
    most = 1.2 * bitrate_mbps
    limits = ["-maxrate", f"{most}M", "-bufsize", f"{2 * most}M"]
    return ["-preset", "veryfast", "-crf", "14", *limits]


# A fresh encoder spends more than the bitrate at first. On a real 4K clip with film grain,
# in 720p drafts at 6 Mbit/s with x264, fine detail stepped up 22% where a new part began and
# stayed up for 6 frames, which showed as a flicker. With these limits and the join on a
# keyframe of the whole shot it stepped 6%, as at the whole shot's own keyframes. The Mac's
# hardware encoder was not measured.
def without_a_sharp_start(bitrate_mbps: float) -> list[str]:
    if HARDWARE:
        return []
    return ["-maxrate", f"{bitrate_mbps}M", "-bufsize", f"{bitrate_mbps}M"]


def decoder() -> list[str]:
    return ["-hwaccel", "auto"] if HARDWARE else []
