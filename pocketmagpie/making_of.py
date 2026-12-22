import math
from itertools import accumulate, pairwise
from typing import TYPE_CHECKING, Annotated, Any

from pydantic import BeforeValidator, Field, ValidationError

from pocketmagpie.effects import Use, check
from pocketmagpie.effects.path import LineColour, LineWidth, Opacity
from pocketmagpie.song import LONGEST_TIME_SECONDS, read_length
from pocketmagpie.state import Seconds, State, frame_at
from pocketmagpie.zones import Zone

if TYPE_CHECKING:
    from pocketmagpie.assemble import Clip, Revision
    from pocketmagpie.edit import Part

VERSION = 1
LABEL_STYLE = {
    "font": "Helvetica",
    "size": 0.035,
    "colour": "white",
    "plate": "black",
    "plate_opacity": 0.5,
    "y": 0.88,
}

LabelWords = Annotated[str, Field(min_length=1, max_length=500, pattern=r"\S")]


class Outlines(State):
    line: LineWidth = 0.0022
    colour: LineColour = "white"
    opacity: Opacity = 1
    lead: float = Field(
        default=0.2,
        ge=0,
        le=LONGEST_TIME_SECONDS,
        description="Seconds an outline shows before its zone lands, `every` at most.",
    )


class Labels(State):
    original: LabelWords = "Original"
    graded: LabelWords = "Whole picture graded"
    numbered: bool = Field(
        default=True, description="'Mask 1: <zone name>', else the zone's name alone."
    )
    style: dict[str, Any] = Field(
        default_factory=dict,
        description="Settings of the text effect over the defaults, without words.",
    )


class MakingOf(State):
    start: Annotated[
        float, Field(ge=0, le=LONGEST_TIME_SECONDS), BeforeValidator(read_length)
    ] = Field(
        default=0.7,
        description="The second of the shot when the clip's grade lands, or beats "
        "such as '2 beats'. 0: graded from the first frame.",
    )
    every: Annotated[
        float, Field(gt=0, le=LONGEST_TIME_SECONDS), BeforeValidator(read_length)
    ] = Field(
        default=0.7,
        description="Seconds from the grade to the first zone and between zones, or "
        "beats.",
    )
    steps: bool = Field(
        default=False, description="The grade and the zones come in one at a time."
    )
    fade: float = Field(
        default=0.15,
        ge=0,
        le=LONGEST_TIME_SECONDS,
        description="Seconds each step takes to come in.",
    )
    outlines: Outlines | None = None
    labels: Labels | None = None


def label_settings(labels: Labels, words: str) -> dict[str, Any]:
    return {**LABEL_STYLE, **labels.style, "words": words}


def shot_frame_count(starts: Seconds, length: Seconds, fps: float) -> int:
    return frame_at(starts + length, fps) - frame_at(starts, fps)


def landing_frames(
    made: MakingOf, steps_after_grade: int, starts: Seconds, fps: float
) -> list[int]:
    first = frame_at(starts, fps)
    return [
        frame_at(starts + made.start + step * made.every, fps) - first
        for step in range(steps_after_grade + 1)
    ]


def refusal(
    shot: "Clip | Part", starts: Seconds, length: Seconds, fps: float
) -> str | None:
    if shot.making_of is None:
        return None
    return _shows_nothing(shot, shot.making_of) or _lands_late(
        shot.making_of, len(shot.zones), starts, length, fps
    )


def _shows_nothing(shot: "Clip | Part", made: MakingOf) -> str | None:
    if not (made.steps or made.outlines or made.labels):
        return "it shows nothing. Fix: set steps, outlines or labels"
    if not shot.zones and shot.grade.is_neutral:
        return "there is no grade and no zone to show. Fix: give the clip one first"
    if made.outlines:
        outlined = any(zone.windowed for zone in shot.zones)
        if not outlined and not made.steps and not made.labels:
            return "no zone has an outline. Fix: give one a shape or an object"
        if outlined and (shot.moves or shot.steady):
            return (
                "outlines don't follow a shot with moves or steady. Fix: take the "
                "outlines, moves or steady off with pmag build"
            )
    return _wrong_style(made.labels) if made.labels else None


def _lands_late(
    made: MakingOf, zones: int, starts: Seconds, length: Seconds, fps: float
) -> str | None:
    fade_frames = round(made.fade * fps) if made.steps else 0
    last_frame = shot_frame_count(starts, length, fps) - 1 - fade_frames
    if landing_frames(made, zones, starts, fps)[-1] <= last_frame:
        return None
    fix = _earlier(made, zones, last_frame / fps)
    return (
        f"the last step isn't in before the shot ends, {length:.2f} s long. Fix: {fix}"
    )


def _earlier(made: MakingOf, zones: int, last: Seconds) -> str:
    if last < 0:
        return "set a shorter fade, or make the shot longer"
    if not zones:
        return f"set start to at most {_floored(last):g}"
    if longest := _floored(max(0, last - made.start) / zones):
        return f"set every to at most {longest:g}, or start earlier"
    return "start earlier with a shorter every, or make the shot longer"


def _floored(seconds: Seconds) -> Seconds:
    return math.floor(seconds * 100) / 100


def _wrong_style(labels: Labels) -> str | None:
    fix = "Fix: give settings of the text effect in labels.style"
    if "words" in labels.style:
        return (
            "labels.style can't have words. Fix: use original, graded and the names "
            "of the zones"
        )
    try:
        check("text", label_settings(labels, labels.original))
    except ValidationError as error:
        wrong = "; ".join(
            f"labels.style: {'.'.join(map(str, each['loc']))}: {each['msg']}"
            for each in error.errors()
        )
        return f"{wrong}. {fix}"
    except ValueError as error:
        return f"labels.style: {error}. {fix}"
    return None


def _amount(frame: int, landed: int, fade_frames: int) -> float:
    if frame < landed:
        return 0
    return min(1, (frame - landed + 1) / (fade_frames + 1))


def amounts(
    made: MakingOf | None,
    zone_count: int,
    starts: Seconds,
    length: Seconds,
    fps: float,
    span: tuple[int, int],
    reverse: bool,
) -> list[list[float]] | None:
    if not made or not made.steps:
        return None
    total = shot_frame_count(starts, length, fps)
    first, frames = span
    slots = [min(max(first + slot, 0), total - 1) for slot in range(max(1, frames))]
    if reverse:
        slots.reverse()
    fade = round(made.fade * fps)
    return [
        [1 if landed == 0 else _amount(frame, landed, fade) for frame in slots]
        for landed in landing_frames(made, zone_count, starts, fps)
    ]


def _use(
    effect: str, frames: tuple[int, int], fps: float, settings: dict[str, Any]
) -> Use:
    from_, to = (round(frame / fps, 6) for frame in frames)
    return Use.model_validate(
        {"effect": effect, "from": from_, "to": to, "settings": settings}
    )


def _outlines(
    outlines: Outlines, every: Seconds, zones: list[Zone], landed: list[int], fps: float
) -> list[tuple[int, int, str, dict[str, Any]]]:
    lead = round(min(outlines.lead, every) * fps)
    shows = [max(0, frame - lead) for frame in landed]
    line = outlines.model_dump(exclude={"lead"})
    return [
        (from_, to, "trace", {"around": {"zone": number}, **line})
        for number, (zone, (from_, to)) in enumerate(
            zip(zones, pairwise(shows[1:]), strict=True), 1
        )
        if zone.windowed
    ]


def _labels(
    labels: Labels, zones: list[Zone], landed: list[int], steps: bool
) -> list[tuple[int, int, str, dict[str, Any]]]:
    masks = []
    for number, zone in enumerate(zones, 1):
        name = zone.name.strip()
        numbered = f"Mask {number}: {name}" if labels.numbered else name
        masks.append(numbered if name else f"Mask {number}")
    if steps:
        words, shows = [labels.original, labels.graded, *masks], [0, *landed]
    else:
        words, shows = [labels.graded, *masks], [0, *landed[1:]]
    return [
        (from_, to, "text", label_settings(labels, each))
        for each, (from_, to) in zip(words, pairwise(shows), strict=True)
    ]


def uses(
    made: MakingOf,
    zones: list[Zone],
    starts: Seconds,
    length: Seconds,
    fps: float,
) -> list[Use]:
    first = frame_at(starts, fps)
    end = shot_frame_count(starts, length, fps)
    landed_and_last_gone = landing_frames(made, len(zones) + 1, starts, fps)
    found = []
    if made.outlines:
        found += _outlines(made.outlines, made.every, zones, landed_and_last_gone, fps)
    if made.labels:
        found += _labels(made.labels, zones, landed_and_last_gone, made.steps)
    return [
        _use(effect, (first + from_, first + min(to, end)), fps, settings)
        for from_, to, effect, settings in found
        if from_ < min(to, end)
    ]


def drawn_effects(cut: "Revision", fps: float) -> list[Use]:
    starts = accumulate((clip.length for clip in cut.clips), initial=0.0)
    made = [
        use
        for clip, start in zip(cut.clips, starts, strict=False)
        if clip.making_of
        for use in uses(clip.making_of, clip.zones, start, clip.length, fps)
    ]
    return [*cut.effects, *made]


def draws_text(cut: "Revision") -> bool:
    if any(use.effect == "text" for use in cut.effects):
        return True
    return any(clip.making_of and clip.making_of.labels for clip in cut.clips)
