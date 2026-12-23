import re
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import (
    BeforeValidator,
    Field,
    SerializerFunctionWrapHandler,
    ValidationError,
    model_serializer,
)

from pocketmagpie.colour import Grade
from pocketmagpie.framing import Behind, Mode
from pocketmagpie.state import (
    CLEANABLE,
    FIRST_TRACK,
    NAME_PATTERN,
    Folder,
    Seconds,
    State,
    UserError,
    ask_user_to,
    empty_place,
    locked,
    merge_settings,
    note_change,
    refuse_claude,
    saved_tracks,
    storage,
)


class SongSettings(State):
    start: float = Field(default=0.0, ge=0)
    delay: Seconds = Field(
        default=0.0,
        ge=0,
        description="Seconds of silence in the reel before the song comes in.",
    )
    fade_out: Seconds = Field(default=1.5, ge=0)
    downbeat_offset: int = Field(default=0, ge=-16, le=16)
    steps_per_beat: int = Field(
        default=4,
        ge=1,
        le=8,
        description="How many equal steps a beat is split into for beat names and "
        "the on-beat check: 4 is 16th notes in 4/4, 3 is triplets or swing.",
    )

    @property
    def reel_start(self) -> float:
        return self.start - self.delay

    @model_serializer(mode="wrap")
    def _leave_out_no_delay(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        shown: dict[str, Any] = handler(self)
        if not self.delay:
            shown.pop("delay", None)
        return shown


Pace = Annotated[str, Field(pattern="^(1 beat|[23] beats|1 bar|[2-8] bars)$")]


class Pacing(State):
    low: Pace = "2 bars"
    mid: Pace = "1 bar"
    high: Pace = "2 beats"
    max_seconds: float = Field(default=5, ge=1)


class Look(State):
    preset: Annotated[str, Field(pattern=NAME_PATTERN)] | None = "muted_film"
    strength: float = Field(default=0.6, ge=0, le=1)


BEHIND_BLUR = 0.05
LEFT_OUT_AT_THEIR_DEFAULT = (
    "behind",
    "behind_blur",
    "fit_scale",
    "fit_round",
    "fit_soft",
)


class Framing(State):
    default_mode: Mode = "fill"
    behind: Behind = Field(
        default="black",
        description=(
            "What shows around a fitted shot unless its crop says otherwise: black, "
            "blur (a blurred, filled copy of the shot) or a colour such as #1a1a1a."
        ),
    )
    behind_blur: float = Field(
        default=BEHIND_BLUR,
        gt=0,
        le=0.5,
        description=(
            "How strongly the blur behind a fitted shot is blurred, as a share of the "
            "short edge of the frame. Judge it on the draft."
        ),
    )
    fit_scale: float = Field(
        default=1.0,
        ge=0.05,
        le=1,
        description=(
            "The size of a fitted shot, as a part of the largest that fits the "
            "frame. Under 1, what is behind shows all round it."
        ),
    )
    fit_round: float = Field(
        default=0.0,
        ge=0,
        le=1,
        description=(
            "The corner radius of a fitted shot, as a part of half the shorter side "
            "of its picture."
        ),
    )
    fit_soft: float = Field(
        default=0.0,
        ge=0,
        le=0.05,
        description=(
            "The width of a soft edge of a fitted shot, part of the height of the "
            "frame. It fades inwards."
        ),
    )
    follow: bool = Field(
        default=False,
        description=(
            "Whether the crop of a shot or an inset moves with the subject, second "
            "by second. How it looks has not been judged by eye: judge the draft."
        ),
    )
    follow_smoothing: Seconds = Field(
        default=2.0,
        ge=0,
        le=10,
        description=(
            "Seconds of the reel over which the subject's position is averaged "
            "when the crop follows it: 0 follows each second as it is, 2 averages a "
            "window of two seconds centred on each moment. On five real clips, 2 at "
            "least halved the speed of the crop's faster moves and rarely lost the "
            "point it aims at."
        ),
    )
    follow_speed: float = Field(
        default=0.25,
        ge=0.01,
        le=2,
        description=(
            "The fastest the crop moves when it follows the subject, as a part of "
            "the picture's width (or height) per second of the reel, whatever the "
            "speed of the shot. On real clips the crop never reached 0.25 at the "
            "default smoothing."
        ),
    )

    @model_serializer(mode="wrap")
    def _leave_out_a_surround_that_is_not_chosen(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        shown: dict[str, Any] = handler(self)
        return {
            name: value
            for name, value in shown.items()
            if name not in LEFT_OUT_AT_THEIR_DEFAULT
            or value != Framing.model_fields[name].default
        }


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


ClipName = Annotated[str, Field(pattern="^c[0-9]+$")]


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
    exclude_clips: list[ClipName] = Field(
        default_factory=list,
        description="Clips left out of the automatic cut, shot lists, contact sheets, "
        "fits and the watch queue.",
    )
    ratings: Annotated[dict[str, Stars], BeforeValidator(_without_cleared)] = Field(
        default_factory=dict
    )
    min_rating: Stars = 1
    look: Look = Look()
    grade: Grade = Grade()
    formats: list[str] | None = Field(default=None, min_length=1)
    framing: Framing = Framing()
    colour_match: float = Field(default=0.5, ge=0, le=1)


PROJECT = "project"


def project_folder(folder: Folder) -> Path:
    return folder.own / PROJECT


def analysis_folder(folder: Folder) -> Path:
    return folder.state / PROJECT


def video_stamps(folder: Folder) -> Path:
    return analysis_folder(folder) / "stamps"


@contextmanager
def every_track_held(folder: Folder) -> Iterator[None]:
    with ExitStack() as held:
        for known in saved_tracks(folder.root).tracks:
            each = Folder(folder.root, known.id)
            if each.own.is_dir():
                held.enter_context(locked(project_folder(each) / "stamps/edit.lock"))
        held.enter_context(locked(video_stamps(folder) / "video.lock"))
        yield


def clean(folder: Folder, places: Sequence[str], dry_run: bool) -> dict[str, int]:
    chosen = [place for place in CLEANABLE if not places or place in places]
    if dry_run:
        sizes = storage(folder)
        return {place: sizes[place] for place in chosen}
    refuse_claude(f"Only the user cleans up. Fix: {ask_user_to('clean')}.")
    with every_track_held(folder):
        return {place: empty_place(folder, place) for place in chosen}


RENDER_CACHES = ("segments", "effects", "grades", "filters", "steady", "zones")


def empty_what_a_render_reuses(folder: Folder, *, proxies: bool) -> None:
    with every_track_held(folder):
        for inside in RENDER_CACHES:
            empty_place(folder, "cache", inside)
        if proxies:
            empty_place(folder, "proxies")


def slug(text: str, limit: int, fallback: str) -> str:
    ascii_text = (
        unicodedata.normalize("NFKD", text).encode("ascii", "ignore")
    ).decode()
    plain = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower())
    return plain.strip("-")[:limit].strip("-") or fallback


def project_name(folder: Folder) -> str:
    return slug(folder.root.name, 40, PROJECT)


def video_prefix(folder: Folder) -> str:
    # A slug never holds two hyphens in a row, so `--` can only start a track.
    name = project_name(folder)
    return name if folder.track == FIRST_TRACK else f"{name}--{folder.track}"


VIDEO_OF_A_TRACK = re.compile(
    r"--(?P<track>[a-z0-9]+(?:-[a-z0-9]+)*)-[a-z0-9_]+-r[0-9]+[a-z]?"
    r"(?:-draft)?-[0-9a-f]{8}(?:[.]mp4)?$"
)


def track_of_video(folder: Folder, name: str) -> str:
    found = VIDEO_OF_A_TRACK.search(name)
    known = {track.id for track in saved_tracks(folder.root).tracks}
    return found["track"] if found and found["track"] in known else FIRST_TRACK


def project_settings(folder: Folder) -> ProjectSettings:
    path = project_folder(folder) / "project.json"
    return ProjectSettings.load(path) if path.exists() else ProjectSettings()


def parse_settings(values: dict[str, Any]) -> ProjectSettings:
    try:
        return ProjectSettings.model_validate(values)
    except ValidationError as error:
        first = error.errors()[0]
        name = ".".join(map(str, first["loc"]))
        said = first["msg"].removeprefix("Value error, ")
        fix = (
            "" if "Fix:" in said else ". Fix: see pmag set, or the vibes in config.json"
        )
        raise UserError(f"The setting {name} is wrong: {said}{fix}") from None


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
