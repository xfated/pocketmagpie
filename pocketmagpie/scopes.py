from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from contextvars import Context, copy_context
from statistics import median
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray

from pocketmagpie import sheets
from pocketmagpie.analyse import analysed, load_shots
from pocketmagpie.assemble import Clip, Revision, begin, footage_span, load_revision
from pocketmagpie.colour import (
    DISPLAY_GAMMA,
    LUMA,
    Balance,
    Tone,
    measure_tone,
    middle,
    near_greys,
    neutralising_balance,
)
from pocketmagpie.compose import inner_size
from pocketmagpie.cutouts import Point
from pocketmagpie.edit import clip_and_file
from pocketmagpie.machine_budget import processors_of_this_machine
from pocketmagpie.presets import fit, presets
from pocketmagpie.project import Framing
from pocketmagpie.proxies import clips, kept_clips
from pocketmagpie.render import PlannedSize, planned_sizes
from pocketmagpie.scan import File
from pocketmagpie.state import Folder, Seconds, State, UserError
from pocketmagpie.zones import Filmed, missing_cut_outs

FRAMES_PER_SHOT = 3
LONG_EDGE = 320
CRUSHED_LIGHT = 0.02
CLIPPED_LEVEL = 0.98
TOO_DARK_TO_BALANCE = 0.05
SHADES_OF_GREY_NORM = 6
PATCH_RADIUS_PART_OF_HEIGHT = 0.02
WHOLE = 0.0, 0.0, 1.0, 1.0

Values = NDArray[np.float64]


class Scope(State):
    light: float
    black: float
    white: float
    crushed: float
    blown: float
    saturation: float
    red: float | None
    blue: float | None


class Balances(State):
    greys: Balance | None
    average: Balance | None


class PointBalance(Balance):
    rgb: tuple[float, float, float]


class ClipScopes(State):
    clip: int | str
    footage: str
    times: list[Seconds]
    shot: Scope
    graded: Scope | None
    warning: str | None = None
    balance: Balances
    point: PointBalance | None = None


class ProjectTones(State):
    typical: Tone
    clips: dict[str, Tone]


class Scopes(State):
    clips: list[ClipScopes]
    project: ProjectTones | None


class Spot(NamedTuple):
    at: Point
    time: Seconds | None


class Camera(NamedTuple):
    folder: Folder
    cut: Revision
    planned: PlannedSize
    file: File
    clip: Clip

    def pictures(self, times: list[Seconds]) -> list[Values]:
        assert self.file.video
        size = fit(self.file.video.width, self.file.video.height, LONG_EDGE)
        wide, high = inner_size(self.file, WHOLE, size)
        return [
            sheets.clip_frame(
                self.folder,
                self.cut,
                self.planned,
                self.clip,
                self.file,
                (wide, high),
                time,
            )[..., ::-1]
            / 255
            for time in times
        ]


def scopes(folder: Folder, number: int | None, spot: Spot | None) -> Scopes:
    cut = load_revision(folder)
    if number is None and spot:
        raise UserError("--at is a point in one clip. Fix: add --clip <number>")
    numbers = range(1, len(cut.clips) + 1) if number is None else [number]
    files = {file.id: file for file in clips(folder)}
    whole = size_of_whole_pictures(folder)
    bare = without_framing(cut)

    def measured(context: Context, each: int) -> ClipScopes:
        return context.run(clip_scopes, folder, bare, whole, files, each, each, spot)

    contexts = [copy_context() for _ in numbers]
    with ThreadPoolExecutor(processors_of_this_machine()) as threads:
        measured_clips = list(threads.map(measured, contexts, numbers))
    return Scopes(clips=measured_clips, project=project_tones(folder))


def size_of_whole_pictures(folder: Folder) -> PlannedSize:
    [planned, *_] = planned_sizes(folder, final=False)
    return planned.model_copy(update={"mode": "fit"})


def without_framing(cut: Revision) -> Revision:
    settings = cut.settings.model_copy(update={"framing": Framing()})
    return cut.model_copy(update={"settings": settings})


def project_tones(folder: Folder) -> ProjectTones | None:
    if not analysed(folder):
        return None
    measured = load_shots(folder).tones
    found = {
        str(file.clip): tone
        for file in kept_clips(folder)
        if (tone := middle(measured.get(file.id, [])))
    }
    typical = middle(found.values())
    if not typical:
        return None
    return ProjectTones(
        typical=_rounded(typical),
        clips={name: _rounded(tone) for name, tone in found.items()},
    )


def _rounded(tone: Tone) -> Tone:
    values = tone.model_dump(exclude_none=True)
    return Tone(**{name: round(value, 3) for name, value in values.items()})


def clip_scopes(
    folder: Folder,
    cut: Revision,
    planned: PlannedSize,
    files: dict[str, File],
    number: int,
    label: int | str,
    spot: Spot | None,
    *,
    frames: int = FRAMES_PER_SHOT,
    measure_graded: bool = True,
) -> ClipScopes:
    clip, file = clip_and_file(cut.clips, files, number)
    assert file.video and file.clip
    before, after = _cameras(folder, cut, planned, clip, file)
    point = _point(before, spot) if spot else None
    start = begin(clip.in_, file.video)
    times = sheets.times_across(clip, start, frames)
    shot = before.pictures(times)
    fps = presets(folder).formats[planned.format].fps
    refusals = missing_cut_outs(Filmed.of(folder, file, clip), clip.zones, fps)
    return ClipScopes(
        clip=label,
        footage=file.clip,
        times=times,
        shot=scope(shot),
        graded=scope(after.pictures(times))
        if measure_graded and not refusals
        else None,
        warning="\n".join(refusals) or None,
        balance=_balances(shot),
        point=point,
    )


def clip_point(
    folder: Folder,
    cut: Revision,
    planned: PlannedSize,
    files: dict[str, File],
    number: int,
    spot: Spot,
) -> PointBalance:
    clip, file = clip_and_file(cut.clips, files, number)
    before, _ = _cameras(folder, cut, planned, clip, file)
    return _point(before, spot)


def _cameras(
    folder: Folder, cut: Revision, planned: PlannedSize, clip: Clip, file: File
) -> tuple[Camera, Camera]:
    uncropped = without_crop(clip)
    before = Camera(
        folder=folder,
        cut=sheets.ungraded_reel(cut),
        planned=planned,
        file=file,
        clip=sheets.ungraded(uncropped),
    )
    return before, before._replace(cut=cut, clip=uncropped)


def without_crop(clip: Clip) -> Clip:
    return clip.model_copy(update={"crops": {}, "subject": None})


def scope(pictures: list[Values]) -> Scope:
    tone = middle(_tone(picture) for picture in pictures)
    assert tone
    crushed = [(picture @ LUMA < CRUSHED_LIGHT).mean() for picture in pictures]
    blown = [(picture.max(axis=-1) > CLIPPED_LEVEL).mean() for picture in pictures]
    chroma = [np.ptp(picture, axis=-1).mean() for picture in pictures]
    return Scope(
        light=tone.light,
        black=tone.black,
        white=tone.white,
        crushed=_middle_of(crushed),
        blown=_middle_of(blown),
        saturation=_middle_of(chroma),
        red=tone.red,
        blue=tone.blue,
    )


def _tone(picture: Values) -> Tone:
    return measure_tone(np.asarray(np.round(picture * 255), np.uint8))


def _middle_of(values: Sequence[np.floating]) -> float:
    return round(float(median(float(value) for value in values)), 3)


def _balances(pictures: list[Values]) -> Balances:
    pixels = np.concatenate([picture.reshape(-1, 3) for picture in pictures])
    greys = near_greys(pixels)
    unclipped = pixels[pixels.max(axis=-1) <= CLIPPED_LEVEL]
    return Balances(
        greys=None if greys is None else neutralising_balance(_typical_tint(greys)),
        average=neutralising_balance(_shades_of_grey(unclipped))
        if len(unclipped)
        else None,
    )


def _typical_tint(greys: Values) -> Values:
    return np.asarray(np.median(greys / greys[:, 1:2], axis=0))


def _shades_of_grey(rgb: Values) -> Values:
    light = rgb**DISPLAY_GAMMA
    found = np.mean(light**SHADES_OF_GREY_NORM, axis=0) ** (1 / SHADES_OF_GREY_NORM)
    return np.asarray(found ** (1 / DISPLAY_GAMMA))


def _point(camera: Camera, spot: Spot) -> PointBalance:
    time = _time_of(camera, spot.time)
    [picture] = camera.pictures([time])
    rgb = np.median(_patch(picture, spot.at).reshape(-1, 3), axis=0)
    where = f"{spot.at[0]:g},{spot.at[1]:g} at {time:g} s"
    elsewhere = "Fix: give --at on something grey that is neither, or another --time"
    if rgb.max() > CLIPPED_LEVEL:
        raise UserError(f"The picture is clipped at {where}. {elsewhere}")
    if rgb @ LUMA < TOO_DARK_TO_BALANCE:
        raise UserError(f"The picture is nearly black at {where}. {elsewhere}")
    found = neutralising_balance(rgb)
    red, green, blue = (round(float(value), 3) for value in rgb)
    return PointBalance(**found.model_dump(), rgb=(red, green, blue))


def _time_of(camera: Camera, given: Seconds | None) -> Seconds:
    if given is None:
        return round(sum(footage_span(camera.clip)) / 2, 3)
    assert camera.file.video
    last = 0 if camera.file.kind == "photo" else camera.file.video.duration
    if not 0 <= given <= last:
        raise UserError(
            f"--time {given:g} is not in the clip. Fix: give the second of the clip, "
            f"from 0 to {last:.2f}"
        )
    return given


def _patch(picture: Values, at: Point) -> Values:
    height, width = picture.shape[:2]
    radius = max(1, round(height * PATCH_RADIUS_PART_OF_HEIGHT))
    x, y = round(at[0] * (width - 1)), round(at[1] * (height - 1))
    return picture[
        max(0, y - radius) : y + radius + 1, max(0, x - radius) : x + radius + 1
    ]
