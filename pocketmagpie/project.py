import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BeforeValidator, Field, ValidationError

from pocketmagpie.scan import library
from pocketmagpie.state import (
    NAME_PATTERN,
    Folder,
    Seconds,
    Stamp,
    State,
    UserError,
    locked,
    merge_settings,
    note_change,
    refuse_devices,
)


class SongSettings(State):
    start: float = Field(default=0.0, ge=0)
    fade_out: Seconds = Field(default=1.5, ge=0)
    downbeat_offset: int = Field(default=0, ge=-16, le=16)


Pace = Annotated[str, Field(pattern="^(1 beat|[23] beats|1 bar|[2-8] bars)$")]


class Pacing(State):
    low: Pace = "2 bars"
    mid: Pace = "1 bar"
    high: Pace = "2 beats"
    max_seconds: float = Field(default=5, ge=1)


class Look(State):
    preset: Annotated[str, Field(pattern=NAME_PATTERN)] | None = "muted_film"
    strength: float = Field(default=0.6, ge=0, le=1)


class Framing(State):
    default_mode: Literal["fill", "fit"] = "fill"


Weight = Annotated[float, Field(ge=0, le=1)]


class Weights(State):
    quality: Weight = 0.6
    energy: Weight = 0.4
    variety: Weight = 0.3
    rating: Weight = 0.3


Hero = Annotated[str, Field(pattern="^[^@ ]+(@(low|mid|high|end))?$")]
Stars = Annotated[int, Field(ge=1, le=5)]


def _without_cleared(ratings: Any) -> Any:
    ratings = {} if ratings is None else ratings
    if not isinstance(ratings, dict):
        return ratings
    return {shot: stars for shot, stars in ratings.items() if stars is not None}


class ProjectSettings(State):
    vibe: str | None = None
    song: SongSettings = SongSettings()
    length: Seconds = Field(default=30.0, ge=1)
    pacing: Pacing = Pacing()
    slowmo_in: list[Literal["low", "mid", "high"]] = Field(default=["low", "mid"])
    weights: Weights = Weights()
    hero_shots: list[Hero] = Field(default_factory=list)
    must_include: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)
    ratings: Annotated[dict[str, Stars], BeforeValidator(_without_cleared)] = Field(
        default_factory=dict
    )
    min_rating: Stars = 1
    look: Look = Look()
    formats: list[str] | None = Field(default=None, min_length=1)
    framing: Framing = Framing()
    colour_match: float = Field(default=0.5, ge=0, le=1)


PROJECT = "project"
OLD_ID = re.compile(r"[a-z0-9][a-z0-9-]*")


def project_folder(folder: Folder) -> Path:
    place = folder.state / PROJECT
    if not place.exists() and (folder.state / "outings.json").exists():
        _carry_over_newest_outing(folder)
    return place


def project_name(folder: Folder) -> str:
    plain = re.sub(
        r"[^a-z0-9]+", "-", folder.root.name.lower().encode("ascii", "ignore").decode()
    )
    return plain.strip("-")[:40].strip("-") or PROJECT


def project_settings(folder: Folder) -> ProjectSettings:
    path = project_folder(folder) / "project.json"
    return ProjectSettings.load(path) if path.exists() else ProjectSettings()


def parse_settings(values: dict[str, Any]) -> ProjectSettings:
    try:
        return ProjectSettings.model_validate(values)
    except ValidationError as error:
        first = error.errors()[0]
        name = ".".join(map(str, first["loc"]))
        raise UserError(
            f"The setting {name} is wrong: {first['msg']}. Fix: see pmag set, or the "
            "vibes in config.json"
        ) from None


def change_settings(
    folder: Folder, changes: dict[str, Any], save: bool = True
) -> ProjectSettings:
    place = project_folder(folder)
    with locked(place / "stamps/edit.lock"):
        old = project_settings(folder)
        new = parse_settings(merge_settings(old.model_dump(), changes))
        if not save:
            return new
        new.save(place / "project.json")
        for name in ProjectSettings.model_fields:
            if getattr(new, name) != getattr(old, name):
                note_change(place / f"settings.{name}")
        return new


def _old_outings(folder: Folder) -> list[dict[str, Any]]:
    path = folder.state / "outings.json"
    refuse_devices(path)
    try:
        listed: list[dict[str, Any]] = json.loads(path.read_bytes())["outings"]
        if all(OLD_ID.fullmatch(each["id"]) for each in listed):
            return listed
    except (OSError, ValueError, KeyError, TypeError):
        pass
    raise UserError(
        f"{path} can't be read. Fix: move it away to start the project again."
    )


def older_outings(folder: Folder) -> int:
    path = folder.state / "outings.json"
    return max(0, len(_old_outings(folder)) - 1) if path.exists() else 0


def old_outing_warnings(folder: Folder) -> list[str]:
    try:
        left = older_outings(folder)
    except UserError:
        return []
    if not left:
        return []
    return [
        (
            f"{left} older outings were not carried over to the project. They are "
            "still in .pocketmagpie/outings, and are never changed. Fix: move that "
            "folder and outings.json away to stop this message"
        )
    ]


def _carry_over_newest_outing(folder: Folder) -> None:
    state = folder.state
    with locked(state / "stamps/project.lock"):
        if (state / PROJECT).exists():
            return
        listed = _old_outings(folder)
        if not listed:
            return
        taken = {file.id: file.taken for file in library(folder).files if file.taken}
        never = datetime.min.replace(tzinfo=UTC)

        def newest(outing: dict[str, Any]) -> datetime:
            times = (taken.get(entry["id"], never) for entry in outing["files"])
            return max(times, default=never)

        source = state / "outings" / max(reversed(listed), key=newest)["id"]
        if source.is_dir():
            _copy_state(source, state / PROJECT)


def _copy_state(source: Path, target: Path) -> None:
    staged = target.with_name(f"{target.name}.copying")
    shutil.rmtree(staged, ignore_errors=True)
    shutil.copytree(
        source,
        staged,
        ignore=lambda folder, names: [
            name for name in names if (Path(folder) / name).is_symlink()
        ],
    )
    if (staged / "outing.json").exists():
        (staged / "outing.json").rename(staged / "project.json")
    for path in (staged / "stamps").glob("*.json"):
        stamp = Stamp.load(path)
        stamp.outputs = [
            name.removeprefix("../") if name.startswith("../../") else name
            for name in stamp.outputs
        ]
        stamp.save(path)
    staged.rename(target)
