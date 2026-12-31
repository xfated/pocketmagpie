import json
import math
import re
import shlex
from collections.abc import Callable, Iterable, Mapping, Sequence
from functools import partial
from itertools import accumulate, combinations, pairwise
from pathlib import Path
from statistics import median
from typing import Annotated, Any, Literal, NamedTuple, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    Field,
    ValidationError,
    field_validator,
)

from pocketmagpie import (
    collage,
    effects,
    insets,
    making_of,
    mattes,
    moves,
    song_stems,
    timing,
    transitions,
)
from pocketmagpie.analyse import Shot, footage_length, load_shots
from pocketmagpie.assemble import (
    BY_HAND_COMMAND,
    LETTERS,
    SHORTEST_SECONDS,
    SOUND_EDGES,
    TOLERANCE,
    Clip,
    Head,
    Revision,
    add_revision,
    assemble_step,
    centre,
    changes_by_hand,
    follow_from,
    footage_span,
    framed_parts,
    last_revision,
    load_revision,
    move_head,
    note_edit,
    output_fps,
    parts_shown,
    reel_starts,
    refuse_unread_change,
    revision_numbers,
    revision_path,
    same_cut,
    slowest,
    sound_reach,
)
from pocketmagpie.colour import Grade, look_path
from pocketmagpie.effects import magpie
from pocketmagpie.effects.base import UNION_TAGS, Blend, Colour, MadeBy, Mask
from pocketmagpie.effects.blur import AMOUNT as BLUR_AMOUNT
from pocketmagpie.effects.halftone import Print
from pocketmagpie.flicker import RemoveFlicker
from pocketmagpie.framing import Crop, Mode, fits_whole, view
from pocketmagpie.keys import Key, Keyed, check_key_order
from pocketmagpie.making_of import MakingOf
from pocketmagpie.moments import moment_sources
from pocketmagpie.notes import require_agreed_story, waiting_fields
from pocketmagpie.picks import PickGaps, pick_gaps
from pocketmagpie.pipeline import set_settings
from pocketmagpie.presets import Format, Presets, check_formats, presets
from pocketmagpie.project import (
    ProjectSettings,
    SongSettings,
    change_settings,
    project_settings,
)
from pocketmagpie.proxies import clips, left_out_problem
from pocketmagpie.proxies import kept_clips as videos
from pocketmagpie.render import LONGEST_TRIAL_SECONDS, oversized_cells, soft_zooms
from pocketmagpie.scan import File, library
from pocketmagpie.song import (
    LONGEST_SECONDS,
    LONGEST_TIME_SECONDS,
    Bar,
    Beats,
    ExactTime,
    Song,
    Time,
    analyse_song,
    analysis_path,
    load_song,
    read_length,
    song_step,
)
from pocketmagpie.songs import known_beats
from pocketmagpie.sound import (
    LOUDEST_DECIBELS,
    QUIETEST_DECIBELS,
    Decibels,
    Placed,
    VoicesKept,
    clip_voices,
)
from pocketmagpie.sound.levels import Mix
from pocketmagpie.sound.library import sounds
from pocketmagpie.state import (
    ROUNDED_TIME_SECONDS,
    Folder,
    Seconds,
    State,
    UserError,
    actor,
    and_joined,
    frame_at,
    locked,
)
from pocketmagpie.steady import HELD, SMOOTHED, Held, Steadying
from pocketmagpie.windows import (
    SHORTEST_WINDOW_FRAMES,
    Joined,
    behind_problems,
    in_shot_problems,
    last_shot_problem,
    object_problems,
)
from pocketmagpie.windows import plan as plan_windows
from pocketmagpie.zones import ZONES, Zone, Zones, late_problem

Level = Annotated[
    Decibels, Field(ge=QUIETEST_DECIBELS, le=LOUDEST_DECIBELS, strict=True)
]
Cleaning = Annotated[Decibels, Field(ge=1, le=40, strict=True)]
LowCut = Annotated[float, Field(ge=40, le=300, strict=True)]

VOICES_NEEDS: dict[VoicesKept, tuple[str, str]] = {
    "out": (
        "the models that split songs, about 1 GB",
        f"ask the user, then run: {song_stems.FETCH_COMMAND}",
    ),
    "only": (
        "the model that keeps a voice, about 9 MB",
        song_stems.DEEPFILTER_FETCH_COMMAND,
    ),
}

SLOWEST_SPEED = 0.01
FASTEST_SPEED = 100


MarkedByHand = Annotated[
    bool,
    Field(
        strict=True,
        description="true: the user changed it by hand, with pmag by-hand. Give it back "
        "as printed. Build never adds it.",
    ),
]
Length = Annotated[
    float, Field(gt=0, le=LONGEST_TIME_SECONDS), BeforeValidator(read_length)
]


class Given(transitions.Then):
    length: Length | None = None


class Moving(moves.Use):
    settings: dict[str, Any] = Field(default_factory=dict)

    @field_validator("move")
    @classmethod
    def _known(cls, name: str) -> str:
        try:
            moves.find(name)
        except UserError as error:
            raise ValueError(str(error)) from None
        return name


class Part(State):
    clip: str
    in_: Annotated[float, Field(ge=0, strict=True)] | Literal["follow"] = Field(
        alias="in"
    )
    until: Time
    speed: Annotated[
        Annotated[float, Field(strict=True, gt=0)] | list[Key],
        Keyed(SLOWEST_SPEED, FASTEST_SPEED, plain_too=False),
    ] = 1
    soft: Annotated[
        float | list[Key],
        BLUR_AMOUNT,
        Field(
            description="How far out of focus the shot's own picture is, as a part of "
            "the frame's height. What is drawn over the shot stays sharp."
        ),
    ] = 0
    freeze: bool = Field(default=False, strict=True)
    reverse: bool = Field(default=False, strict=True)
    why: str = ""
    crops: dict[str, Crop] = Field(default_factory=dict)
    grade: Grade = Field(default_factory=Grade)
    zones: Zones = Field(
        default_factory=list,
        description="Grades for parts of the shot, as in pmag edit zones.",
    )
    making_of: MakingOf | None = Field(
        default=None,
        description="Shows the grade being built, as in pmag edit making-of.",
    )
    sound: Level | None = Field(
        default=None,
        description="The level in dB of the shot's own sound. Left out: no sound.",
    )
    clean: Cleaning | None = Field(
        default=None,
        description="The dB of noise taken out of the shot's own sound. Left out: none.",
    )
    low_cut: LowCut | None = Field(
        default=None,
        description="Cut the shot's own sound below this many Hz, for wind and rumble.",
    )
    voices: VoicesKept | None = Field(
        default=None,
        description="out: voices are taken out of the shot's own sound. only: only a "
        "close voice is kept. Left out: the sound stays as filmed.",
    )
    sound_before: Length | None = Field(
        default=None,
        description="How long the shot's own sound starts before its picture (a J "
        "cut), in seconds or beats. Left out: none.",
    )
    sound_after: Length | None = Field(
        default=None,
        description="How long the shot's own sound carries on after its picture (an "
        "L cut), in seconds or beats. Left out: none.",
    )
    sound_fade_in: Length | None = Field(
        default=None,
        description="Fade in of the shot's own sound where it is first heard, in "
        "seconds or beats. Left out: none.",
    )
    sound_fade_out: Length | None = Field(
        default=None,
        description="Fade out of the shot's own sound where it is last heard, in "
        "seconds or beats. Left out: none.",
    )
    steady: Steadying | None = Field(
        default=None,
        description="Smooths out the shake of a handheld shot, or holds the camera "
        "still. Left out: the shot is shown as it was filmed. The first render measures the shot once.",
    )
    remove_flicker: RemoveFlicker = "auto"
    then: Given = Field(default_factory=Given)
    moves: list[Moving] = Field(default_factory=list)
    by_hand: MarkedByHand = False


class Laid(State):
    clip: str
    in_: Annotated[float, Field(ge=0, strict=True)] | Literal["follow"] = Field(
        alias="in"
    )
    from_: Time = Field(alias="from")
    to: Time
    box: insets.InsetBox
    speed: Annotated[
        Annotated[float, Field(strict=True, gt=0)] | list[Key],
        Keyed(SLOWEST_SPEED, FASTEST_SPEED, plain_too=False),
    ] = 1
    freeze: bool = Field(default=False, strict=True)
    reverse: bool = Field(default=False, strict=True)
    crops: dict[str, Crop] = Field(default_factory=dict)
    moves: list[Moving] = Field(default_factory=list)
    sound: Level | None = Field(
        default=None,
        description="The level in dB of the inset's own sound. Left out: no sound.",
    )
    clean: Cleaning | None = Field(
        default=None,
        description="The dB of noise taken out of the inset's own sound. Left out: none.",
    )
    low_cut: LowCut | None = Field(
        default=None,
        description="Cut the inset's own sound below this many Hz, for wind and rumble.",
    )
    voices: VoicesKept | None = Field(
        default=None,
        description="out: voices are taken out of the inset's own sound. only: only a "
        "close voice is kept. Left out: the sound stays as filmed.",
    )
    steady: Steadying | None = Field(
        default=None,
        description="Smooths out the shake of a handheld inset, or holds the camera "
        "still. Left out: the inset is shown as it was filmed. The first render measures it once.",
    )
    remove_flicker: RemoveFlicker = "auto"
    matte: Mask | None = Field(
        default=None,
        description="{matte, settings, invert, soft, cells}: the inset shows only where "
        "a matte from `pmag transitions` is white, drawn in the inset's box over the "
        "inset's own time, so a wipe matte wipes it on and a shape matte makes an iris. "
        "invert shows it where the matte is black, soft blurs the matte's edge (a part "
        "of the box's height), and cells ({columns, rows, share, hold}) rounds it to "
        "the cells of a grid over the box. Left out: the whole box is shown.",
    )
    within: Mask | None = Field(
        default=None,
        description="{matte, settings, invert, soft, cells}: a second matte that also "
        "limits the inset, so it shows only where both mattes are white, as for a cell "
        "of a grid whose lines bend: a string upright as matte and a string level as "
        "within. Needs matte. subject can only be matte. tones can be within when matte "
        "is not tones too, such as to take the sky between its leaves from a tree that "
        "subject cuts out.",
    )
    matte_over: insets.MatteOver = Field(
        default="box",
        description="box: matte and within are drawn in the inset's box. frame: they "
        "are drawn at the frame's size, so every place and size of theirs is a part "
        "of the frame, and the inset shows the part that lies under its box. So the "
        "cells of a grid whose lines bend share one line's keys and fit with no gap. "
        "outline then follows the matte and not the box. Needs matte. x and y of the "
        "box can be keys, and the box can reach outside the frame: the matte stays "
        "put on the frame while the box slides under it. The box can't have keyed "
        "scale or rotation, a rotation or motion_blur. Not with window, or a matte "
        "made from the inset's own clip.",
    )
    window: bool = Field(
        default=False,
        strict=True,
        description="true: the clip is framed for the whole frame as a shot is, in the "
        "format's mode, and the inset shows only the part that lies under its box, in "
        "the same place, so a box of the same clip as the shot is a cut-out of it. The "
        "window follows its subject as a shot does, but does not copy the shot's `moves`. "
        "Over the bars of a fit format it is black. The box can't move or "
        "scale by keys and must lie inside the frame. Left out: the whole clip fits in "
        "the box.",
    )
    blend: Blend = Field(
        default="normal",
        description="How the inset's picture joins what is under it, within its box, "
        "matte and opacity, by the names of an effect's blend. screen keeps the light "
        "of a clip filmed on black, multiply the dark of one on white.",
    )
    fill: Colour | None = Field(
        default=None,
        description="black, white or #rrggbb: the inset shows this flat colour in place "
        "of its picture, with the same box, matte and opacity, so a matte gives a "
        "silhouette and opacity keys make it flicker. Left out: the picture is shown.",
    )
    flash: insets.Flash | None = Field(
        default=None,
        description="{colour, seconds}: the inset starts as a flat colour (white) for "
        "this long (0.04 s, at most 1) and then shows as itself; {} takes both "
        "defaults. With a subject or boxes matte each piece flashes from when it lands, "
        "and with cells the whole inset does at each landing. Drawn over fill. "
        "Refused with an inverted subject matte, unless it has cells.",
    )
    shadow: insets.Shadow | None = Field(
        default=None,
        description="{size, opacity, colour, x, y}: a soft shadow under the inset, in "
        "the shape its matte or paint leaves, that moves, scales, turns and fades with "
        "it, its x and y turning too. "
        "size (the blur, 0.03), x (0) and y (0.012) are parts of the frame's height at "
        "scale 1, opacity 0.5, colour black; {} takes the defaults. A light colour with y 0 "
        "glows. Not with a blend other than normal, or with window and no matte. "
        "ground: {x, y, fade} lays the shape on the ground from its lowest point in each "
        "frame, in place of x and y: where its top falls, in heights of the shape, right "
        "(0.4) and down (-0.15, away from the camera; above 0 towards it), and the part "
        "of the opacity gone there (0.6). size is then the blur at the far end, a tenth "
        "of it at the feet. Not with paint.",
    )
    paint: insets.Paint | None = Field(
        default=None,
        description="{kind, tier, subject, canvas, line, sketch, brush, loose, relief, "
        "hold, seed}: the inset's picture is drawn by hand over the inset's time, the "
        "subject first and the background last, over the shot or on a plain canvas; {} "
        "takes the defaults. Needs freeze, or a photo. Not with matte, fill, flash or "
        "moves.",
    )
    outline: insets.Outline | None = Field(
        default=None,
        description="{width, colour, torn}: a line along the edge of the inset's matte, over "
        "its picture and under later insets. width is a part of the frame's height at "
        "the box's largest scale (0.0015, at most 0.02), colour white; {} takes both. None where the matte "
        "meets the edge of the box. torn (0) above 0 makes it the edge of torn paper, the "
        "higher the more ragged: the whole line then lies outside the matte, as on a "
        "paper cut-out. A width of 0.008 reads as paper. Needs a matte without soft.",
    )
    grade: Grade = Field(
        default_factory=Grade,
        description="As on a clip, for the inset's own picture; the reel's grade comes "
        "after it. An inset does not take the grade or zones of a shot of the same clip "
        "by itself: give it its own.",
    )
    zones: Zones = Field(
        default_factory=list,
        description="As on a clip, in pmag edit zones: grades for parts of the inset's "
        "own picture, after its grade and before the reel's. A shape or a key over time "
        "is in the seconds of the inset's clip. Not with fill.",
    )
    print: Print | None = Field(
        default=None,
        description="{size, angle, ink, paper, grey, contrast, detail}: the inset's "
        "picture is printed as dots, like newsprint, after its grade. size is from one "
        "dot to the next, a part of the frame's height (0.006), angle the turn of the "
        "rows (45), ink and paper the two colours, grey how much of the smooth picture "
        "stays under the dots (0.4, so faces keep their shape), contrast how far lights "
        "and darks are pushed away from the tones round them (0.6), detail how much fine "
        "detail is brought up (0.4, so fur reads); {} takes the defaults. Not with "
        "paint or fill.",
    )
    in_shot: bool = Field(
        default=False,
        strict=True,
        description="true: the inset is part of the picture of the shot that it is over "
        "for the longest, under the insets that are not, so a transition moves, zooms or "
        "tears it together with that shot. It must stay inside the time "
        "that shot is seen, transitions included. Left out: it stays where it is, over "
        "the transition.",
    )
    made_by: MadeBy | None = Field(
        default=None,
        description="join or pop: pmag edit join and edit pop write it on the insets "
        "they add, and with --replace take out only insets that carry it. Keep it on "
        "an inset that you change. It does not change the picture. Left out: made by "
        "hand.",
    )
    out: float | None = Field(
        default=None,
        ge=0,
        description="Printed by build to show where the inset ends in its clip. "
        "Build works it out and ignores what is given.",
    )


class Heard(Placed):
    at: ExactTime

    @classmethod
    def from_placed(cls, use: Placed) -> Self:
        return cls(**dict(use))

    def to_placed(self) -> Placed:
        return Placed(**{name: getattr(self, name) for name in Placed.model_fields})


class Added(State):
    effect: str
    from_: Time | None = Field(default=None, alias="from")
    to: Time | None = None
    settings: dict[str, Any] = Field(default_factory=dict)
    made_by: MadeBy | None = Field(
        default=None,
        description="join or pop: pmag edit join and edit pop write it on the grid "
        "lines they add, and with --replace take out only lines that carry it. Keep it "
        "on an effect that you change.",
    )
    by_hand: MarkedByHand = False

    @field_validator("effect")
    @classmethod
    def _known(cls, name: str) -> str:
        try:
            effects.find(name)
        except UserError as error:
            raise ValueError(str(error)) from None
        return name


class Plan(State):
    song_start: float | None = Field(default=None, ge=0, strict=True)
    song_delay: float | None = Field(default=None, ge=0, strict=True)
    clips: list[Any] | None = Field(default=None, min_length=1)
    effects: list[Any] | None = None
    insets: list[Any] | None = None
    collages: list[Any] | None = None
    sounds: list[Any] | None = None
    mix: dict[str, Any] | None = None


class CellFacts(State):
    collage: int
    cell: int
    clip: str
    column: int | None
    row: int | None
    lands: Seconds
    until: Seconds | None = Field(default=None, exclude_if=lambda until: until is None)
    boxes: dict[str, dict[str, float]]


class OpensFacts(State):
    collage: int
    clip: str
    in_: float = Field(alias="in")


class Built(State):
    alternative: str
    revision: int | None
    clips: int
    length: float
    effects: int
    insets: int = 0
    collages: int = 0
    cells: list[CellFacts] = Field(default_factory=list)
    opens: list[OpensFacts] = Field(default_factory=list)
    sounds: int
    cuts: list[Seconds]
    bars: list[int]
    warnings: list[str] = Field(default_factory=list)
    picks: PickGaps
    brief_waiting: list[str] = Field(default=[], exclude_if=lambda found: not found)


def show(
    folder: Folder, *, as_seconds: bool = False, cut: Revision | None = None
) -> dict[str, Any]:
    cut = cut or load_revision(folder)
    names = {file.id: file.clip for file in library(folder).files}
    fps = presets(folder).defaults.fps
    beats = None if as_seconds else Beats.of(load_song(folder), cut.settings.song, fps)
    spans = reel_spans(cut, fps)
    total = reel_length(cut)
    parts = []
    for clip, (began, until) in zip(cut.clips, spans, strict=True):
        if clip.file not in names:
            raise UserError(f"The file of clip {clip.slot} is gone. Fix: pmag assemble")
        parts.append(
            Part.model_validate(
                {
                    "clip": names[clip.file],
                    "in": clip.in_,
                    "until": until,
                    "speed": timing.shifted(clip.speed, began),
                    "soft": timing.shifted(clip.soft, began),
                    "freeze": clip.freeze,
                    "reverse": clip.reverse,
                    "why": clip.why,
                    "crops": clip.crops,
                    "grade": clip.grade,
                    "zones": clip.zones,
                    "making_of": clip.making_of,
                    "sound": clip.sound,
                    "moves": [_shown(use, began, fps) for use in clip.moves],
                    "clean": clip.clean,
                    "low_cut": clip.low_cut,
                    "voices": clip.voices,
                    "steady": clip.steady,
                    "remove_flicker": clip.remove_flicker,
                    "by_hand": clip.by_hand,
                    **{name: getattr(clip, name) for name in SOUND_EDGES},
                }
            )
        )
    given = [
        part.model_dump(exclude_defaults=True, context=beats)
        | {"then": printed_then(clip.then)}
        for part, clip in zip(parts, cut.clips, strict=True)
    ]
    added = [
        printed_effect(use, min(use.to, round(total, 6)), beats)
        for use in cut.effects
        if starts_before_the_end(use.from_, total, fps)
    ]
    laid = [
        _printed_inset(inset, names, total, fps, beats)
        for inset in cut.insets
        if starts_before_the_end(inset.from_, total, fps)
    ]
    heard = [printed_sound(use, beats) for use in cut.sounds]
    gathered = [_printed_collage(each, names, beats) for each in cut.collages]
    plan = Plan(
        song_start=cut.settings.song.start,
        song_delay=cut.settings.song.delay,
        clips=given,
        effects=added or None,
        insets=laid or None,
        collages=gathered or None,
        sounds=heard or None,
        mix=cut.mix.model_dump(exclude_defaults=True, context=beats) or None,
    )
    return plan.model_dump(exclude_none=True)


def starts_before_the_end(start: float, total: float, fps: float) -> bool:
    return frame_at(start, fps) < frame_at(total, fps)


def printed_effect(use: effects.Use, to: float, beats: Beats | None) -> dict[str, Any]:
    defaults = effects.find(use.effect).settings.model_validate(use.settings)
    facts: dict[str, Any] = {"effect": use.effect}
    if use.from_:
        facts["from"] = use.from_
    facts["to"] = to
    facts["settings"] = defaults.model_dump(mode="json", exclude_defaults=True)
    facts["made_by"] = use.made_by
    facts["by_hand"] = use.by_hand
    return Added.model_validate(facts).model_dump(exclude_defaults=True, context=beats)


def printed_sound(use: Placed, beats: Beats | None) -> dict[str, Any]:
    return Heard.from_placed(use).model_dump(exclude_defaults=True, context=beats)


class ReelParts(NamedTuple):
    length: Seconds
    effects: list[effects.Use]
    sounds: list[Placed]
    mix: Mix
    thens: dict[int, transitions.Then]
    moves: dict[tuple[int, int], list[dict[str, Any]]]
    softs: dict[tuple[int, int], Any]


def reel_length(cut: Revision) -> Seconds:
    return sum((clip.length for clip in cut.clips), 0.0)


def reel_spans(cut: Revision, fps: float) -> list[tuple[float, float]]:
    return [
        (round(frame_at(start, fps) / fps, 6), round(start + clip.length, 6))
        for clip, start in reel_starts(cut.clips)
    ]


def frames_of(spans: list[tuple[float, float]], fps: float) -> list[tuple[int, int]]:
    return [(frame_at(began, fps), frame_at(until, fps)) for began, until in spans]


def reel_time_parts(cut: Revision, fps: float) -> ReelParts:
    spans = reel_spans(cut, fps)
    frames = frames_of(spans, fps)
    plain = transitions.Then()
    return ReelParts(
        length=reel_length(cut),
        effects=cut.effects,
        sounds=[use.model_copy(update={"typing_of": None}) for use in cut.sounds],
        mix=cut.mix,
        thens={
            until: clip.then
            for clip, (_, until) in zip(cut.clips[:-1], frames, strict=False)
            if clip.then != plain
        },
        moves={
            frame: [_shown(use, began, fps) for use in clip.moves]
            for clip, frame, (began, _) in zip(cut.clips, frames, spans, strict=True)
            if clip.moves
        },
        softs={
            frame: _reel_keys(clip.soft, began)
            for clip, frame, (began, _) in zip(cut.clips, frames, spans, strict=True)
            if clip.soft
        },
    )


def _reel_keys(amount: float | list[Key], began: Seconds) -> Any:
    moved = timing.shifted(amount, began)
    if not isinstance(moved, list):
        return moved
    return [key.model_dump(exclude_defaults=True) for key in moved]


def _printed_collage(
    shown: collage.Collage, names: dict[str, str | None], beats: Beats | None
) -> dict[str, Any]:
    given = collage.Gathered.model_validate(
        {
            "from": shown.from_,
            "to": shown.to,
            "columns": shown.columns,
            "rows": shown.rows,
            "area": shown.area,
            "gap": shown.gap,
            "background": shown.background,
            "highlight": shown.highlight and shown.highlight.model_dump(),
            "opens": shown.opens and shown.opens.model_dump(by_alias=True),
            "scale": shown.scale,
            "grows": shown.grows,
            "around": shown.around,
            "behind": shown.behind,
            "cells": [
                {
                    "clip": names[cell.file] or cell.shot,
                    "in": cell.in_,
                    "column": cell.column,
                    "row": cell.row,
                    "across": cell.across,
                    "down": cell.down,
                    "box": cell.box,
                    "lands": cell.lands,
                    "until": cell.until,
                    "border": cell.border,
                    "flash": cell.flash,
                    "speed": cell.speed,
                    "freeze": cell.freeze,
                    "crops": cell.crops,
                    "picked": cell.picked,
                    "round": cell.round,
                    "soft": cell.soft,
                    "object": cell.object,
                    "turn": cell.turn,
                }
                for cell in shown.cells
            ],
        }
    )
    return given.model_dump(exclude_defaults=True, context=beats)


def _printed_inset(
    inset: insets.Inset,
    names: dict[str, str | None],
    total: float,
    fps: float,
    beats: Beats | None,
) -> dict[str, Any]:
    to = min(inset.to, round(total, 6))
    out = inset.in_ + insets.footage(inset.speed, to - inset.from_, freeze=inset.freeze)
    facts = {
        "clip": names[inset.file],
        "in": inset.in_,
        "from": inset.from_,
        "to": to,
        "box": inset.box,
        "speed": timing.shifted(inset.speed, inset.from_),
        "freeze": inset.freeze,
        "reverse": inset.reverse,
        "sound": inset.sound,
        "clean": inset.clean,
        "low_cut": inset.low_cut,
        "voices": inset.voices,
        "steady": inset.steady,
        "remove_flicker": inset.remove_flicker,
        "matte": inset.matte,
        "within": inset.within,
        "matte_over": inset.matte_over,
        "window": inset.window,
        "blend": inset.blend,
        "fill": inset.fill,
        "flash": inset.flash,
        "shadow": inset.shadow,
        "paint": inset.paint,
        "outline": inset.outline,
        "grade": inset.grade,
        "zones": inset.zones,
        "print": inset.print,
        "in_shot": inset.in_shot,
        "made_by": inset.made_by,
        "crops": inset.crops,
        "moves": [_shown(use, inset.from_, fps) for use in inset.moves],
        "out": round(out, 6),
    }
    return Laid.model_validate(facts).model_dump(exclude_defaults=True, context=beats)


def _shown(use: moves.Use, began: float, fps: float) -> dict[str, Any]:
    found = moves.find(use.move).settings.model_validate(use.settings)
    settings = moves.shifted(
        found.model_dump(mode="json", exclude_defaults=True), began, fps
    )
    return {"move": use.move, "settings": settings}


def printed_then(then: transitions.Then) -> dict[str, Any]:
    shown: dict[str, Any] = {"transition": then.transition}
    if then.length is not None:
        shown["length"] = then.length
    if transitions.needs_overlap(then.transition):
        shown["align"] = then.align
    found = transitions.find(then.transition).settings.model_validate(then.settings)
    if settings := found.model_dump(mode="json", exclude_defaults=True):
        shown["settings"] = settings
    return shown


class Checked(NamedTuple):
    plan: Plan
    heard: SongSettings
    clips: list[Clip]
    cuts: list[float]
    added: list[effects.Use] | None
    kept_effects: list[effects.Use]
    laid: list[insets.Inset] | None
    gathered: list[collage.Collage] | None
    kept: list[collage.Collage]
    placed: list[Placed] | None
    mixed: Mix | None
    warnings: list[str]


def _checked(
    folder: Folder,
    text: str,
    settings: ProjectSettings,
    song: Song,
    old: Revision | None,
) -> Checked:
    fps = presets(folder).defaults.fps
    plan, heard, beats = _plan(text, settings.song, song, fps)
    problems: list[str] = []
    if plan.clips is not None:
        clips, cuts = _clips(folder, settings, plan, beats, problems)
    elif old:
        clips = old.clips
        cuts = [round(t, 6) for t in accumulate(clip.length for clip in clips)]
    else:
        raise UserError("There is no edit yet. Fix: give the clips too")
    length = cuts[-1] if cuts else 0
    end = length if not problems else LONGEST_TIME_SECONDS
    added = None if plan.effects is None else _effects(plan, end, beats, problems)
    kept_effects = added if added is not None else old.effects if old else []
    laid = (
        None
        if plan.insets is None
        else _insets(folder, settings, plan, beats, end, problems)
    )
    gathered = (
        None
        if plan.collages is None
        else _collages(folder, settings, plan, beats, end, problems)
    )
    placed = None if plan.sounds is None else _sounds(plan, beats, problems)
    mixed = None if plan.mix is None else _mix(plan, beats, problems)
    if plan.clips is not None and not problems:
        problems += _unjoinable(folder, settings, clips, cuts)
        problems += _out_of_reach(folder, settings, clips, cuts)
    kept = gathered if gathered is not None else old.collages if old else []
    if not problems:
        problems += oversized_cells(folder, clips, kept, settings)
    warnings: list[str] = []
    if not problems and (plan.clips is not None or laid is not None):
        kept_insets = laid if laid is not None else old.insets if old else []
        problems += _outside_their_shots(folder, settings, clips, kept_insets)
    if not problems:
        by_effects = _astray(folder, settings, clips, cuts, kept_effects)
        by_collages = _behind_astray(folder, settings, clips, cuts, kept)
        (warnings if added is None else problems).extend(by_effects)
        (warnings if gathered is None else problems).extend(by_collages)
    if problems:
        raise UserError("; ".join(problems))
    if length < 1:
        raise UserError("The reel would be shorter than a second.")
    if _outlasts_song(folder, clips, heard.reel_start, song):
        silence = f", {heard.delay:g} s of it before the song," if heard.delay else ""
        raise UserError(
            f"The reel is {length:.2f} s{silence} from {heard.start:g} s, but the "
            f"song ends at {song.duration:.2f} s. Fix: make it shorter, or start "
            "earlier"
        )
    return Checked(
        plan,
        heard,
        clips,
        cuts,
        added,
        kept_effects,
        laid,
        gathered,
        kept,
        placed,
        mixed,
        warnings,
    )


def build(folder: Folder, text: str, dry_run: bool, command: str = "build") -> Built:
    step = assemble_step(folder)
    with locked(step.lock):
        refuse_unread_change(folder)
        if song_step(folder).status(needs={}).status != "ready":
            analyse_song(folder, partial(known_beats, folder))
        song = load_song(folder)
        settings = project_settings(folder)
        old = last_revision(folder)
        (
            plan,
            heard,
            clips,
            cuts,
            added,
            kept_effects,
            laid,
            gathered,
            kept,
            placed,
            mixed,
            warnings,
        ) = _checked(folder, text, settings, song, old)
        if command != BY_HAND_COMMAND:
            clips, kept_effects = _without_new_marks(old, clips, kept_effects)
            if added:
                added = kept_effects
        length = cuts[-1]
        counted = Beats.counted(song, heard.start)
        bars = [
            number
            for number, beat in enumerate(counted)
            if beat in song.downbeats and beat - heard.reel_start < length
        ]
        kept_insets = laid if laid is not None else old.insets if old else []
        built = Built(
            brief_waiting=waiting_fields(folder),
            picks=pick_gaps(folder, parts_shown(clips, kept_insets, kept)),
            alternative=old.alternative if old else "a",
            revision=None,
            clips=len(clips),
            length=length,
            effects=len(kept_effects),
            insets=len(kept_insets),
            sounds=len(placed if placed is not None else old.sounds if old else []),
            cuts=cuts,
            bars=bars,
            warnings=[
                *warnings,
                *moves_past_the_picture(folder, clips, cuts),
                *(
                    each.text
                    for each in soft_zooms(
                        folder,
                        clips,
                        kept_insets,
                        kept,
                        settings,
                    )
                ),
                *_lost_settings(old.clips if old else [], clips, dry_run),
                *(
                    _undone_by_hand(folder, old, clips, kept_effects, dry_run)
                    if old
                    else []
                ),
                *magpie.build_warnings(added or [], presets(folder)),
            ],
            collages=len(kept),
            cells=_cell_facts(folder, kept),
            opens=_opens_facts(kept),
        )
        if dry_run:
            return built
        if command != BY_HAND_COMMAND:
            require_agreed_story(folder)
        changes: dict[str, Any] = {"song": {"start": heard.start, "delay": heard.delay}}
        if plan.clips is not None:
            changes["length"] = length
        change_settings(folder, changes)

        def work() -> tuple[Revision, list[Path]]:
            new = add_revision(
                folder,
                old,
                command,
                clips,
                effects=added,
                sounds=placed,
                mix=mixed,
                insets=laid,
                collages=gathered,
            )
            head = step.stamps.parent / "edits/head.json"
            return new, [head, revision_path(folder, new)]

        try:
            new = step.run(work)
        except BaseException:
            settings.save(folder.artifacts / "project.json")
            raise
        update = {"alternative": new.alternative, "revision": new.revision}
        return built.model_copy(update=update)


STAND_IN_BEAT_SECONDS = 0.5
STAND_IN_BEATS_PER_BAR = 4


def _stand_in_song() -> Song:
    beats = [
        number * STAND_IN_BEAT_SECONDS
        for number in range(int(LONGEST_SECONDS / STAND_IN_BEAT_SECONDS))
    ]
    return Song(
        duration=LONGEST_SECONDS,
        beats=beats,
        downbeats=beats[::STAND_IN_BEATS_PER_BAR],
        bars=[Bar(start=0, end=LONGEST_SECONDS, energy=0, band="mid")],
    )


def trial(folder: Folder, given: dict[str, Any], format_: str) -> Revision:
    settings = project_settings(folder).model_copy(update={"formats": [format_]})
    heard_song = analysis_path(folder).exists()
    song = load_song(folder) if heard_song else _stand_in_song()
    if not heard_song:
        settings = settings.model_copy(update={"song": SongSettings()})
    checked = _checked(folder, json.dumps(given), settings, song, None)
    length = checked.cuts[-1]
    if length > LONGEST_TRIAL_SECONDS + ROUNDED_TIME_SECONDS:
        raise UserError(
            f"A picture of an edit is at most {LONGEST_TRIAL_SECONDS} s, and this is "
            f"{length:.2f} s. Fix: make the edit shorter"
        )
    settings = settings.model_copy(update={"song": checked.heard, "length": length})
    clips, laid, gathered = framed_parts(
        folder, settings, checked.clips, checked.laid or [], checked.gathered or []
    )
    return Revision(
        alternative="a",
        revision=1,
        parent=None,
        command="ask",
        settings=settings,
        clips=clips,
        effects=[use for use in checked.kept_effects if use.effect != magpie.NAME],
        insets=laid,
        collages=gathered,
        sounds=checked.placed or [],
        mix=checked.mixed or Mix(),
    )


def _plan(
    text: str, settings: SongSettings, song: Song, fps: float
) -> tuple[Plan, SongSettings, Beats]:
    try:
        given = json.loads(text)
        if not isinstance(given, dict):
            raise TypeError
        plan = Plan.model_validate(given)
        named = {"start": plan.song_start, "delay": plan.song_delay}
        heard = settings.model_copy(
            update={name: value for name, value in named.items() if value is not None}
        )
        return plan, heard, Beats.of(song, heard, fps)
    except ValidationError as error:
        raise UserError(
            "; ".join(wrong_fields(error, []))
            + ". Fix: change those fields of the edit"
        ) from None
    except (ValueError, TypeError):
        raise UserError(
            "The edit isn't JSON that build can read. Fix: give one JSON object with a "
            '"clips" list'
        ) from None


def wrong_fields(error: ValidationError, place: list[Any]) -> list[str]:
    found = []
    for each in error.errors():
        where = ": ".join(
            str(part)
            for part in [*place, *each["loc"]]
            if part not in UNION_TAGS | {SMOOTHED, HELD}
        )
        found.append(f"{where}: {each['msg'].removeprefix('Value error, ')}")
    return found


def _effects(
    plan: Plan, length: float, beats: Beats, problems: list[str]
) -> list[effects.Use]:
    found = []
    for number, given in enumerate(plan.effects or [], 1):
        label = f"effect {number}"
        try:
            each = Added.model_validate(given, context=beats)
        except ValidationError as error:
            problems += wrong_fields(error, [label])
            continue
        first = 0 if each.from_ is None else frame_at(each.from_, beats.fps)
        last = frame_at(length if each.to is None else each.to, beats.fps)
        if not 0 <= first < last:
            problems.append(f"{label}: {each.effect}: to must be after from")
        elif last > frame_at(length, beats.fps):
            problems.append(f"{label}: {each.effect}: the reel ends at {length:.2f} s")
        else:
            times = {
                "from": round(first / beats.fps, 6),
                "to": round(last / beats.fps, 6),
            }
            try:
                settings = effects.check(
                    each.effect,
                    each.settings,
                    beats=beats,
                    within=(times["from"], times["to"], beats.fps),
                )
            except ValidationError as error:
                problems += wrong_fields(error, [label, each.effect])
                continue
            except (ValueError, UserError) as error:
                problems.append(f"{label}: {each.effect}: {error}")
                continue
            found.append(
                effects.Use(
                    effect=each.effect,
                    settings=settings,
                    made_by=each.made_by,
                    by_hand=each.by_hand,
                    **times,
                )
            )
    return found


def _insets(
    folder: Folder,
    settings: ProjectSettings,
    plan: Plan,
    beats: Beats,
    length: float,
    problems: list[str],
) -> list[insets.Inset]:
    where = _Where(
        folder,
        {file.clip: file for file in videos(folder) if file.clip},
        load_shots(folder).lengths,
        output_fps(folder, settings),
        presets(folder),
        beats,
        length,
    )
    found: list[insets.Inset] = []
    for number, given in enumerate(plan.insets or [], 1):
        label = f"Inset {number}"
        try:
            each = Laid.model_validate(given, context=beats)
        except ValidationError as error:
            problems += wrong_fields(error, [label])
            continue
        if made := _inset(each, label, where, found, problems):
            found.append(made)
    if not problems:
        problems += mattes.edit_problems(found, beats.fps)
    if not problems and (crowded := insets.crowded(found, beats.fps)):
        problems.append(crowded)
    return found


def _collages(
    folder: Folder,
    settings: ProjectSettings,
    plan: Plan,
    beats: Beats,
    length: float,
    problems: list[str],
) -> list[collage.Collage]:
    files = {file.clip: file for file in videos(folder) if file.clip}
    footage = collage.Footage(
        files,
        load_shots(folder).lengths,
        beats.fps,
        length,
        lambda clip: _not_a_clip(folder, clip, files),
    )
    found: list[collage.Collage] = []
    for number, given in enumerate(plan.collages or [], 1):
        label = f"Collage {number}"
        try:
            each = collage.Gathered.model_validate(given, context=beats)
        except ValidationError as error:
            problems += wrong_fields(error, [label])
            continue
        made, wrong = collage.gathered(each, footage)
        problems += [f"{label}: {text}" for text in wrong]
        if made:
            problems += _crowded_by_gaps(folder, settings, made, label)
            problems += _opens_into_bars(folder, settings, made, label)
            found.append(made)
    return found


def _crowded_by_gaps(
    folder: Folder, settings: ProjectSettings, made: collage.Collage, label: str
) -> list[str]:
    return [
        f"{label}: in {name} the gaps leave no room for the cells. Fix: a smaller "
        "gap, fewer columns or rows, or a bigger area"
        for name, shape in _format_shapes(folder, settings).items()
        if not collage.gaps_leave_room(made, shape)
    ]


def _opens_into_bars(
    folder: Folder, settings: ProjectSettings, made: collage.Collage, label: str
) -> list[str]:
    if not made.opens:
        return []
    cell = made.cells[made.opens.cell - 1]
    styles = presets(folder).formats
    return [
        f"{label}: in {name} the clip fits the frame, and a cell can only open into "
        "one that fills it. Fix: use a format or crop that fills, or leave out opens"
        for name in _format_shapes(folder, settings)
        if fits_whole(
            cell.crops.get(name),
            styles[name].mode or settings.framing.default_mode,
        )
    ]


def _opens_facts(found: list[collage.Collage]) -> list[OpensFacts]:
    return [
        OpensFacts.model_validate(
            {
                "collage": number,
                "clip": each.cells[each.opens.cell - 1].shot,
                "in": each.cells[each.opens.cell - 1].out,
            }
        )
        for number, each in enumerate(found, 1)
        if each.opens
    ]


def _format_shapes(
    folder: Folder, settings: ProjectSettings
) -> dict[str, tuple[float, float]]:
    styles = presets(folder).formats
    names = settings.formats or presets(folder).defaults.formats
    return {name: styles[name].shape() for name in names if name in styles}


def _cell_facts(folder: Folder, found: list[collage.Collage]) -> list[CellFacts]:
    shapes = _format_shapes(folder, project_settings(folder))
    return [
        CellFacts(
            collage=number,
            cell=place,
            clip=cell.shot,
            column=cell.column,
            row=cell.row,
            lands=cell.lands,
            until=cell.until,
            boxes={
                name: collage.cell_share(each, cell, shape)
                for name, shape in shapes.items()
            },
        )
        for number, each in enumerate(found, 1)
        for place, cell in enumerate(each.cells, 1)
    ]


def _not_a_clip(folder: Folder, clip: str, files: Iterable[str | None]) -> str:
    return left_out_problem(folder, clip) or (
        f"{clip} isn't one of {', '.join(map(str, files))}"
    )


class _Where(NamedTuple):
    folder: Folder
    files: dict[str, File]
    lengths: dict[str, Seconds]
    output_fps: float
    formats: Presets
    beats: Beats
    reel_seconds: float


def _freeze_with_reverse(label: str) -> str:
    return f"{label}: freeze and reverse can't be used together"


def _steady_problem(given: Part | Laid, label: str) -> str | None:
    if given.steady is None:
        return None
    if given.freeze or given.reverse:
        return (
            f"{label}: steady is not allowed with freeze or reverse. "
            "Fix: leave out steady"
        )
    return None


PHOTO_UNSET = ("sound", "clean", "low_cut", "voices", "steady", *SOUND_EDGES)


def _hold_problem(
    steadying: Steadying | None, clip: str, end: Seconds, fps: float
) -> str | None:
    if not isinstance(steadying, Held) or steadying.hold <= end - 1 / fps + 1e-4:
        return None
    return (
        f"{clip} ends at {end:.2f} s, so hold can be at most "
        f"{int((end - 1 / fps) * 100) / 100:.2f}"
    )


def _photo_problem(given: Part | Laid, label: str, file: File) -> str | None:
    if file.kind != "photo":
        return None
    used = {
        "speed": given.speed != 1,
        "reverse": given.reverse,
        **{name: getattr(given, name, None) is not None for name in PHOTO_UNSET},
        "in follow": given.in_ == "follow",
    }
    name = next((name for name, on in used.items() if on), None)
    if name is None:
        return None
    return (
        f"{label}: {name} is not allowed, because {given.clip} is a photo, "
        f"which is a still picture without sound. Fix: leave out {name}"
    )


def _held[Shown: BaseModel](shown: Shown, file: File) -> Shown:
    if file.kind != "photo":
        return shown
    return shown.model_copy(update={"freeze": True, "in_": 0.0})


def _refused(each: Laid, label: str) -> str | None:
    if each.sound is not None and isinstance(each.speed, list):
        return (
            f"{label}: sound is not allowed with keyed speed, because how it "
            "should sound when the speed changes is not measured yet. Fix: "
            "leave out sound"
        )
    if problem := _needs_sound(each, label) or _voices_model_problem(each, label):
        return problem
    if each.freeze and each.reverse:
        return _freeze_with_reverse(label)
    if each.freeze and each.speed != 1:
        return f"{label}: speed is not allowed with freeze. Fix: leave out speed"
    return _steady_problem(each, label)


def _unseen_flash(each: Laid) -> str | None:
    matte = each.matte
    if not (each.flash and matte and matte.invert):
        return None
    if matte.cells and mattes.cut_from_the_inset(matte.matte):
        return None
    if not mattes.landing_finder(matte.matte):
        return None
    return (
        f"the flash would never show, because invert hides what the {matte.matte} "
        "matte cuts out. Fix: leave out flash, or invert"
    )


def _within_problem(each: Laid) -> str | None:
    if not each.within:
        return None
    if not each.matte:
        return (
            "within needs a matte, which it limits. "
            "Fix: give it as matte, or leave out within"
        )
    if mattes.cut_from_the_inset(each.within.matte):
        return (
            f"the {each.within.matte} matte is made from the inset's own clip, so it "
            "can only be matte. Fix: swap matte and within"
        )
    if mattes.made_from_the_picture(each.within.matte) and mattes.made_from_the_picture(
        each.matte.matte
    ):
        return (
            "matte and within can't both be made from the inset's picture. "
            "Fix: give every range in one tones matte, and leave out within"
        )
    return None


def _on_one_line(points: Sequence[tuple[float, float]]) -> bool:
    (x, y), *others = points
    return all(
        abs((a - x) * (d - y) - (b - y) * (c - x)) < 1e-6
        for (a, b), (c, d) in combinations(others, 2)
    )


def _paint_problem(each: Laid, paint: insets.Paint) -> str | None:
    if not each.freeze:
        return (
            "paint needs a picture that holds still. "
            'Fix: set "freeze": true to paint the frame at in'
        )
    for name in ("matte", "fill", "flash", "moves", "print"):
        if getattr(each, name):
            return f"{name} is not allowed with paint. Fix: leave out {name}, or paint"
    if paint.sketch and paint.kind != "oil":
        return (
            f"sketch is only for oil, and {paint.kind} has its own lines. "
            "Fix: leave out sketch"
        )
    if paint.subject and _on_one_line(paint.subject):
        return (
            "the subject's points are all on one line. "
            "Fix: put points on every side of the subject, or leave out subject"
        )
    if paint.hold >= each.to - each.from_:
        return (
            "the finished picture would be held for the inset's whole time. "
            "Fix: a shorter hold, or a longer inset"
        )
    return None


def _shadow_problem(each: Laid) -> str | None:
    if not each.shadow:
        return None
    if each.window and not each.matte:
        return (
            "shadow is not allowed with window without a matte, because such a window "
            "is a part of the frame and doesn't lie over it. Fix: leave out shadow or "
            "window, or give it a matte"
        )
    if each.blend != "normal":
        return (
            f"shadow is not allowed with blend {each.blend}. Fix: leave out shadow, "
            "or blend normal"
        )
    if each.shadow.ground:
        return _ground_problem(each, each.shadow)
    return None


def _ground_problem(each: Laid, shadow: insets.Shadow) -> str | None:
    if each.paint:
        return (
            "a shadow on the ground is not allowed with paint, whose shape appears "
            "stroke by stroke. Fix: leave out ground or paint"
        )
    if each.matte and mattes.made_from_the_picture(each.matte.matte):
        return (
            f"a shadow on the ground is not allowed with the {each.matte.matte} matte, "
            "which has no feet to start at. Fix: leave out ground, or use a subject matte"
        )
    if each.within and mattes.made_from_the_picture(each.within.matte):
        return (
            f"a shadow on the ground is not allowed within the {each.within.matte} "
            "matte. Fix: leave out ground or within"
        )
    if shadow.model_fields_set & {"x", "y"}:
        return (
            "a shadow on the ground starts at the feet, so its own x and y have no "
            "use. Fix: leave them out, and give ground an x and y"
        )
    return None


def _outline_problem(each: Laid) -> str | None:
    if not each.outline:
        return None
    if not each.matte:
        return (
            "outline draws the edge of the matte, and this inset has none. "
            "Fix: give a matte, or leave out outline"
        )
    if each.matte.soft or (each.within and each.within.soft):
        return (
            "outline is not allowed with a soft matte, which has no edge to draw. "
            "Fix: leave out soft, or outline"
        )
    return None


def _print_problem(each: Laid) -> str | None:
    if each.print and each.fill:
        return "print is not allowed with fill. Fix: leave out print, or fill"
    return None


def _matte_over_problem(each: Laid) -> str | None:
    if each.matte_over == "box":
        return None
    if not each.matte:
        return (
            "matte_over frame needs a matte, which it draws over the frame. "
            "Fix: give a matte, or leave out matte_over"
        )
    if each.window:
        return (
            "matte_over is not allowed with window, where places in the box and in "
            "the frame agree only for a box as large as the frame. "
            "Fix: leave out window"
        )
    for mask in filter(None, (each.matte, each.within)):
        if mattes.made_from_own_clip(mask.matte):
            return (
                f"the {mask.matte} matte is made from the inset's own clip, so it "
                "lies where the picture does. Fix: leave out matte_over"
            )
    if isinstance(each.box.scale, list):
        return (
            "keys of scale are not allowed with matte_over frame, because only x and "
            "y can move under the matte. Fix: give scale as one number, or leave out "
            "matte_over"
        )
    for name in ("rotation", "motion_blur"):
        if getattr(each.box, name):
            return (
                f"{name} is not allowed with matte_over frame, because it would "
                f"move the matte with the picture. Fix: leave out {name}, or "
                "matte_over"
            )
    return None


def _soft_problem(each: Laid) -> str | None:
    fixed = "window" if each.window else "matte_over frame"
    if each.box.soft and (each.window or each.matte_over == "frame"):
        return (
            f"soft in the box is not allowed with {fixed}, whose picture and edge "
            f"can't blur together. Fix: leave out soft, or {fixed}"
        )
    return None


def _window_problem(each: Laid) -> str | None:
    box = each.box
    for name in ("rotation", "motion_blur"):
        if getattr(box, name):
            return (
                f"{name} is not allowed with window, because the picture there is "
                f"fixed to the frame. Fix: leave out {name}, or window"
            )
    for name in ("x", "y", "scale"):
        if isinstance(getattr(box, name), list):
            return (
                f"{name} is not allowed with window, because a window stays in place. "
                f"Fix: give {name} as one number, or leave out window"
            )
    left, top, right, bottom = box.still_edges()
    if (
        min(left, top) < -insets.ROUNDING_NOISE
        or max(right, bottom) > 1 + insets.ROUNDING_NOISE
    ):
        return (
            "the box reaches outside the frame, and a window shows only what is "
            "under it. Fix: move or shrink the box to lie inside the frame, or "
            "leave out window"
        )
    return None


def _zones_problem(each: Laid, duration: float, photo: bool) -> str | None:
    if each.zones and each.fill:
        return (
            "fill shows a flat colour, so zones would grade nothing that is seen. "
            "Fix: leave out zones or fill"
        )
    return late_problem(each.zones, duration, photo)


def _inset(
    each: Laid,
    label: str,
    where: _Where,
    found: list[insets.Inset],
    problems: list[str],
) -> insets.Inset | None:
    def refuse(text: str) -> insets.Inset | None:
        problems.append(f"{label}: {text}")
        return None

    fps = where.beats.fps
    file = where.files.get(each.clip)
    unknown = [name for name in each.crops if name not in where.formats.formats]
    first, last = frame_at(each.from_, fps), frame_at(each.to, fps)
    if not file or not file.video:
        return refuse(_not_a_clip(where.folder, each.clip, where.files))
    if unknown:
        return refuse(f"there is no format {unknown[0]!r}")
    if problem := _photo_problem(each, label, file) or _refused(each, label):
        problems.append(problem)
        return None
    if (
        each.matte
        and file.kind == "photo"
        and mattes.cut_from_the_inset(each.matte.matte)
    ):
        return refuse(
            f"the {each.matte.matte} matte cuts objects out of {each.clip}, which "
            "is a photo. Fix: use a video clip, or another matte"
        )
    if problem := _unseen_flash(each):
        return refuse(problem)
    if problem := (
        _within_problem(each)
        or _matte_over_problem(each)
        or _shadow_problem(each)
        or _outline_problem(each)
        or _print_problem(each)
        or _soft_problem(each)
        or _zones_problem(each, file.video.duration, file.kind == "photo")
    ):
        return refuse(problem)
    each = _held(each, file)
    if each.window and (problem := _window_problem(each)):
        return refuse(problem)
    if not 0 <= first < last:
        return refuse("to must be after from")
    if each.paint and (problem := _paint_problem(each, each.paint)):
        return refuse(problem)
    if last > frame_at(where.reel_seconds, fps):
        return refuse(f"the reel ends at {where.reel_seconds:.2f} s")
    start_time, end_time = round(first / fps, 6), round(last / fps, 6)
    each = _keys_moved_onto_edges(each, ("speed",), start_time, end_time, fps)
    if problem := (
        _key_outside("speed", each.speed, "inset", start_time, end_time)
        or _keys_out_of_order("speed", each.speed)
    ):
        return refuse(problem)
    if isinstance(each.in_, str):
        same = [before for before in found if before.shot == each.clip]
        if not same:
            return refuse(
                f"in follow needs an inset before it in the same clip, {each.clip}"
            )
        start = follow_from(same[-1])
    else:
        start = each.in_
    span = round(end_time - start_time, 6)
    speed = timing.shifted(each.speed, -start_time)
    out = round(start + insets.footage(speed, span, freeze=each.freeze), 6)
    end = footage_length(where.lengths, file)
    limit = slowest(file.video, where.output_fps)
    lowest = _lowest_speed(limit, backwards=each.reverse)
    if timing.slowest(speed) < lowest / TOLERANCE:
        return refuse(f"the slowest speed of {each.clip} is {lowest:.3g}")
    if each.freeze and start > end - 1 / where.output_fps - 1e-4:
        return refuse(f"{each.clip} has no frame at {start:.2f} s to hold")
    if problem := _hold_problem(each.steady, each.clip, end, where.output_fps):
        return refuse(problem)
    if out > end + 1e-4:
        room = timing.reel_time(speed, max(0, end - start))
        most = int((start_time + room) * fps) / fps
        return refuse(
            f"{each.clip} ends at {end:.2f} s, so to can be at most "
            f"{most:.2f} ({out - end:.2f} s of footage is missing)"
        )
    moved = _moves(each.moves, label, (start_time, end_time), where.beats, problems)
    made = insets.Inset.model_validate(
        {
            "shot": each.clip,
            "file": file.id,
            "in": start,
            "out": out,
            "from": start_time,
            "to": end_time,
            "box": each.box,
            "speed": speed,
            "freeze": each.freeze,
            "reverse": each.reverse,
            "sound": each.sound,
            "clean": each.clean,
            "low_cut": each.low_cut,
            "voices": each.voices,
            "steady": each.steady,
            "remove_flicker": each.remove_flicker,
            "matte": each.matte,
            "within": each.within,
            "matte_over": each.matte_over,
            "window": each.window,
            "blend": each.blend,
            "fill": each.fill,
            "flash": each.flash,
            "shadow": each.shadow,
            "paint": each.paint,
            "outline": each.outline,
            "grade": each.grade,
            "zones": each.zones,
            "print": each.print,
            "in_shot": each.in_shot,
            "made_by": each.made_by,
            "crops": each.crops,
        }
    )
    try:
        made.check_keys(fps)
    except ValueError as error:
        return refuse(f"box: {error}")
    if moved is None:
        return None
    ready = made.model_copy(update={"moves": moved})
    if ready.matte and (problem := mattes.inset_problem(ready, fps)):
        return refuse(problem)
    return ready


def _sounds(plan: Plan, beats: Beats, problems: list[str]) -> list[Placed]:
    found = []
    for number, given in enumerate(plan.sounds or [], 1):
        label = f"sound {number}"
        try:
            each = Heard.model_validate(given, context=beats)
            sounds.check(each.sound)
            found.append(each.to_placed())
        except ValidationError as error:
            problems += wrong_fields(error, [label])
        except UserError as error:
            problems.append(f"{label}: {error}")
    return found


def _drawn_shape(
    style: Format, file: File, clip: Clip, name: str, mode: Mode
) -> tuple[float, float]:
    assert file.video
    across, down = style.shape()
    _, _, wide, high = view(
        file.video, across / down, clip.subject, clip.crops.get(name), mode
    )
    return file.video.width * wide, file.video.height * high


def moves_past_the_picture(
    folder: Folder, clips: list[Clip], cuts: list[float]
) -> list[str]:
    found = presets(folder)
    settings = project_settings(folder)
    names = settings.formats or found.defaults.formats
    fps = output_fps(folder, settings)
    files = {file.id: file for file in videos(folder)}
    warnings = []
    for (number, clip), began in zip(enumerate(clips, 1), (0.0, *cuts), strict=False):
        if not clip.moves or clip.file not in files:
            continue
        frames = frame_at(began + clip.length, fps) - frame_at(began, fps)
        for name in (name for name in names if name in found.formats):
            style = found.formats[name]
            mode = style.mode or settings.framing.default_mode
            shape = _drawn_shape(style, files[clip.file], clip, name, mode)
            spans = moves.edges(clip.moves, shape, fps, frames)
            if not spans:
                continue
            (first, _), (_, last) = spans[0], spans[-1]
            times = f" {len(spans)} times" if len(spans) > 1 else ""
            warnings.append(
                f"Shot {number}: a move shows past the edge of the picture in "
                f"{name}{times} from {began + first:.2f} to {began + last:.2f} s. Fix: "
                "zoom in more there"
            )
    return warnings


KEPT_ONLY_IF_GIVEN = (
    "grade",
    "zones",
    "making_of",
    "soft",
    "crops",
    "steady",
    "remove_flicker",
    "clean",
    "low_cut",
    "voices",
    *SOUND_EDGES,
)


def _lost_settings(old: list[Clip], new: list[Clip], dry_run: bool) -> list[str]:
    numbers: list[int] = []
    lost: set[str] = set()
    for number, clip in enumerate(new, 1):
        earlier = _nearest_earlier(old, clip, number)
        if earlier is None:
            continue
        names = {
            name
            for name in KEPT_ONLY_IF_GIVEN
            if not _is_default(earlier, name) and _is_default(clip, name)
        }
        if names:
            numbers.append(number)
            lost |= names
    if not numbers:
        return []
    named = and_joined([name for name in KEPT_ONLY_IF_GIVEN if name in lost])
    shots = (
        f"Shot {numbers[0]} loses its"
        if len(numbers) == 1
        else f"Shots {and_joined(numbers)} lose their"
    )
    given = "it" if len(lost) == 1 else "them"
    before = "" if dry_run else "`pmag edit undo`, then "
    fix = f"Fix, if this isn't meant: {before}`pmag build` prints the edit that has {given}."
    return [f"{shots} {named}. {fix}"]


def _without_new_marks(
    old: Revision | None, clips: list[Clip], uses: list[effects.Use]
) -> tuple[list[Clip], list[effects.Use]]:
    chosen = [clip for clip in old.clips if clip.by_hand] if old else []
    written = {_words_by_hand(use) for use in old.effects} if old else set()
    unmarked = {"by_hand": False}
    return (
        [
            clip
            if any(_show_the_same_footage(each, clip) for each in chosen)
            else clip.model_copy(update=unmarked)
            for clip in clips
        ],
        [
            use if _words_by_hand(use) in written else use.model_copy(update=unmarked)
            for use in uses
        ],
    )


def _words_by_hand(use: effects.Use) -> str | None:
    return use.settings["words"] if use.by_hand else None


def words_in(uses: Iterable[effects.Use]) -> set[str]:
    return {use.settings["words"] for use in uses if use.effect == "text"}


def _undone_by_hand(
    folder: Folder,
    old: Revision,
    clips: list[Clip],
    uses: list[effects.Use],
    dry_run: bool,
) -> list[str]:
    fix = "Fix, if they didn't ask for this: "
    give_back = "give it back as pmag build prints it" if dry_run else "pmag edit undo"
    leave_out = "leave it out" if dry_run else "pmag edit undo"
    new_words = words_in(uses) - words_in(old.effects)
    taken_away = {
        words
        for before, after in (changes_by_hand(folder, old) if new_words else ())
        for words in words_in(before.effects) - words_in(after.effects)
    }
    return [
        *(f"{lost}. {fix}{give_back}" for lost in _lost_by_hand(old, clips, uses)),
        *(
            f"The user took away {json.dumps(words, ensure_ascii=False)} by hand, and "
            f"this edit brings it back. {fix}{leave_out}"
            for words in sorted(new_words & taken_away)
        ),
    ]


def _lost_by_hand(
    old: Revision, clips: list[Clip], uses: list[effects.Use]
) -> list[str]:
    lost = []
    for number, chosen in enumerate(old.clips, 1):
        same = [clip for clip in clips if _show_the_same_footage(chosen, clip)]
        if chosen.by_hand and not any(clip.by_hand for clip in same):
            change = "leaves out its by_hand" if same else "no longer shows it"
            lost.append(
                f"Shot {number} was chosen by the user by hand, and this edit {change}"
            )
    kept = {_words_by_hand(use) for use in uses}
    lost += [
        f"The user wrote {json.dumps(words, ensure_ascii=False)} by hand, and this "
        "edit no longer has it with its by_hand"
        for words in dict.fromkeys(map(_words_by_hand, old.effects))
        if words is not None and words not in kept
    ]
    return lost


def _nearest_earlier(old: list[Clip], clip: Clip, number: int) -> Clip | None:
    start, end = footage_span(clip)

    def distance(placed: tuple[int, Clip]) -> tuple[float, int]:
        place, earlier = placed
        other_start, other_end = footage_span(earlier)
        apart = abs(start - other_start) + abs(end - other_end)
        return round(apart, 3), abs(place - number)

    overlapping = [
        (place, earlier)
        for place, earlier in enumerate(old, 1)
        if _show_the_same_footage(earlier, clip)
    ]
    return min(overlapping, key=distance)[1] if overlapping else None


def _show_the_same_footage(first: Clip, second: Clip) -> bool:
    if first.file != second.file:
        return False
    (start, end), (other_start, other_end) = footage_span(first), footage_span(second)
    if start == end or other_start == other_end:
        return max(start, other_start) <= min(end, other_end)
    return min(end, other_end) - max(start, other_start) > ROUNDED_TIME_SECONDS


def _is_default(clip: Clip, name: str) -> bool:
    default = Clip.model_fields[name].get_default(call_default_factory=True)
    return bool(getattr(clip, name) == default)


def _mix(plan: Plan, beats: Beats, problems: list[str]) -> Mix | None:
    try:
        return Mix.model_validate(plan.mix, context=beats)
    except ValidationError as error:
        problems += wrong_fields(error, ["mix"])
        return None


class Joins(NamedTuple):
    counts: list[int]
    windows: dict[int, Joined]
    refused: list[str]
    fps: float


def _joins(
    folder: Folder, settings: ProjectSettings, clips: list[Clip], cuts: list[float]
) -> Joins:
    fps = output_fps(folder, settings)
    edges = [frame_at(cut, fps) for cut in (0.0, *cuts)]
    counts = [b - a for a, b in pairwise(edges)]
    windows, refused = plan_windows(clips, counts, fps, load_shots(folder).lengths)
    return Joins(counts, windows, refused, fps)


def _outside_their_shots(
    folder: Folder,
    settings: ProjectSettings,
    clips: list[Clip],
    kept_insets: list[insets.Inset],
) -> list[str]:
    if not any(inset.in_shot for inset in kept_insets):
        return []
    lengths = load_shots(folder).lengths
    if any(clip.file not in lengths for clip in clips):
        return []
    cuts = [starts + clip.length for clip, starts in reel_starts(clips)]
    joins = _joins(folder, settings, clips, cuts)
    return in_shot_problems(kept_insets, clips, joins.counts, joins.windows, joins.fps)


def _astray(
    folder: Folder,
    settings: ProjectSettings,
    clips: list[Clip],
    cuts: list[float],
    uses: list[effects.Use],
) -> list[str]:
    if not any(use.settings.get("object") for use in uses):
        return []
    joins = _joins(folder, settings, clips, cuts)
    return object_problems(uses, joins.counts, joins.windows, joins.fps)


def _behind_astray(
    folder: Folder,
    settings: ProjectSettings,
    clips: list[Clip],
    cuts: list[float],
    collages: list[collage.Collage],
) -> list[str]:
    if not any(each.behind for each in collages):
        return []
    joins = _joins(folder, settings, clips, cuts)
    return behind_problems(collages, joins.counts, joins.windows, joins.fps)


def _unjoinable(
    folder: Folder, settings: ProjectSettings, clips: list[Clip], cuts: list[float]
) -> list[str]:
    refused = _joins(folder, settings, clips, cuts).refused
    last = last_shot_problem(clips[-1]) if clips else None
    return [*refused, *([last] if last else [])]


def _out_of_reach(
    folder: Folder, settings: ProjectSettings, clips: list[Clip], cuts: list[float]
) -> list[str]:
    lengths = load_shots(folder).lengths
    frame = 1 / output_fps(folder, settings)
    found = []
    spans = pairwise([0.0, *cuts])
    for number, (clip, span) in enumerate(zip(clips, spans, strict=True), 1):
        reach = sound_reach(clip, lengths[clip.file], span, cuts[-1])
        for name, reel_edge in (("sound_before", "starts"), ("sound_after", "ends")):
            footage, reel = reach[name]
            most = min(footage, reel)
            wanted = getattr(clip, name) or 0
            if wanted > min(footage, reel + frame) + ROUNDED_TIME_SECONDS:
                why = (
                    "the clip has no more footage"
                    if footage < reel
                    else f"the reel {reel_edge}"
                )
                found.append(
                    f"Shot {number}: {name} can be at most "
                    f"{math.floor(most * 100 + 1e-6) / 100:.2f} s, because {why} "
                    f"there. Fix: a shorter {name}, or leave it out"
                )
    return found


def _then(
    given: Given, label: str, fps: float, problems: list[str]
) -> transitions.Then | None:
    name = given.transition
    try:
        settings = transitions.check(name, given.settings)
    except UserError as error:
        problems.append(f"{label}: {error}")
        return None
    except ValidationError as error:
        problems += wrong_fields(error, [label, name])
        return None
    overlapping = transitions.needs_overlap(name)
    length = given.length or transitions.default_length(name)
    if name == transitions.CUT and given.length is not None:
        problems.append(f"{label}: cut has no length")
    elif length is not None and round(length * fps) < SHORTEST_WINDOW_FRAMES:
        problems.append(f"{label}: length must be at least 2 frames")
    elif not overlapping and given.align != "centre":
        problems.append(f"{label}: align is only for transitions that need both shots")
    else:
        return transitions.Then(
            **{**dict(given), "settings": settings, "length": length}
        )
    return None


def _with_moment(
    each: Any,
    sources: dict[str, tuple[str, Seconds, Seconds]],
    label: str,
    problems: list[str],
    last: Seconds,
    fps: float,
) -> Any:
    if not isinstance(each, dict) or "moment" not in each:
        return each
    rest = {key: value for key, value in each.items() if key != "moment"}
    if "clip" in rest or "in" in rest:
        problems.append(f"{label}: give moment, or clip and in, not both")
        return None
    id = each["moment"]
    if not isinstance(id, str) or id not in sources:
        what = (
            f"moment {id}"
            if isinstance(id, str) and re.fullmatch(r"m\d+", id)
            else "such moment"
        )
        problems.append(f"{label}: there is no {what}. Fix: pmag moments list")
        return None
    clip, start, end = sources[id]
    placed = {**rest, "clip": clip, "in": start}
    speed = rest.get("speed", 1)
    if "until" in rest:
        return placed
    if isinstance(speed, list):
        problems.append(f"{label}: a moment shot with a keyed speed needs until")
        return None
    if isinstance(speed, int | float) and not isinstance(speed, bool) and speed > 0:
        placed["until"] = _moment_end(last, fps, timing.reel_time(speed, end - start))
    return placed


def _moment_end(last: Seconds, fps: float, length: Seconds) -> Seconds:
    frames = frame_at(last, fps) + math.floor(length * fps + 1e-6)
    return round(frames / fps, 6)


def _clips(
    folder: Folder,
    settings: ProjectSettings,
    plan: Plan,
    beats: Beats,
    problems: list[str],
) -> tuple[list[Clip], list[float]]:
    fps = beats.fps
    files = {file.clip: file for file in videos(folder)}
    lengths = load_shots(folder).lengths
    output = output_fps(folder, settings)
    formats = presets(folder)
    clips: list[Clip] = []
    cuts: list[float] = []
    last = 0.0
    earlier: tuple[str, float] | None = None
    sources = (
        moment_sources(folder)
        if any(isinstance(each, dict) and "moment" in each for each in plan.clips or [])
        else {}
    )
    for number, each in enumerate(plan.clips or [], 1):
        label = f"Shot {number}"
        before, earlier = earlier, None
        each = _with_moment(each, sources, label, problems, last, fps)
        if each is None:
            continue
        try:
            part = Part.model_validate(each, context=beats)
        except ValidationError as error:
            problems += wrong_fields(error, [label])
            continue
        cut = round(frame_at(part.until, fps) / fps, 6)
        length = cut - last
        then = _then(part.then, label, output, problems)
        moved = _moves(part.moves, label, (last, cut), beats, problems)
        file = files.get(part.clip)
        follow = before[1] if before else 0.0
        unknown = [name for name in part.crops if name not in formats.formats]
        if not file or not file.video:
            problems.append(f"{label}: {_not_a_clip(folder, part.clip, files)}")
        elif unknown:
            problems.append(f"{label}: there is no format {unknown[0]!r}")
        elif late := late_problem(
            part.zones, file.video.duration, file.kind == "photo"
        ):
            problems.append(f"{label}: {late}")
        elif then is None or moved is None:
            pass
        elif length < 1 / fps - 1e-6:
            problems.append(f"{label}: until must be after {last:.2f} s")
        elif refused := making_of.refusal(part, last, length, fps):
            problems.append(f"{label}: making_of: {refused}")
        elif problem := _photo_problem(part, label, file) or _part_problem(
            (
                part := _keys_moved_onto_edges(
                    _held(part, file), ("speed", "soft"), last, cut, fps
                )
            ),
            label,
            last,
            cut,
            before,
        ):
            problems.append(problem)
        else:
            start = part.in_ if isinstance(part.in_, float) else follow
            speed = timing.shifted(part.speed, -last)
            end = footage_length(lengths, file)
            out = round(start + timing.clip_time(speed, length), 6)
            limit = slowest(file.video, output)
            lowest = _lowest_speed(limit, backwards=part.reverse)
            if timing.slowest(speed) < lowest / TOLERANCE:
                problems.append(
                    f"{label}: the slowest speed of {part.clip} is {lowest:.3g}"
                )
            elif problem := _hold_problem(part.steady, part.clip, end, fps):
                problems.append(f"{label}: {problem}")
            elif part.freeze and start > end - 1 / fps + 1e-4:
                problems.append(
                    f"{label}: {part.clip} ends at {end:.2f} s, so a frozen shot's in "
                    f"can be at most {end - 1 / fps:.2f}"
                )
            elif out > end + 1e-4 and not part.freeze:
                room = timing.reel_time(speed, max(0, end - start))
                most = int((last + room) * fps) / fps
                problems.append(
                    f"{label}: {part.clip} ends at {end:.2f} s, so until can be at most "
                    f"{most:.2f} ({out - end:.2f} s of footage is missing)"
                )
            else:
                times: dict[str, Any] = {
                    "in": start,
                    "out": out if part.freeze else min(out, end),
                }
                clips.append(
                    Clip(
                        slot=number,
                        shot=part.clip,
                        file=file.id,
                        **times,
                        speed=speed,
                        soft=timing.shifted(part.soft, -last),
                        freeze=part.freeze,
                        reverse=part.reverse,
                        why=part.why,
                        pinned=True,
                        crops=part.crops,
                        grade=part.grade,
                        zones=part.zones,
                        making_of=part.making_of,
                        sound=part.sound,
                        clean=part.clean,
                        low_cut=part.low_cut,
                        voices=part.voices,
                        **{name: getattr(part, name) for name in SOUND_EDGES},
                        steady=part.steady,
                        remove_flicker=part.remove_flicker,
                        then=then,
                        moves=moved,
                        by_hand=part.by_hand,
                    )
                )
                ended = follow_from(clips[-1])
                earlier = (part.clip, ended)
        cuts.append(cut)
        last = max(last, cut)
    return clips, cuts


def _moves(
    uses: list[Moving],
    label: str,
    span: tuple[Seconds, Seconds],
    beats: Beats,
    problems: list[str],
) -> list[moves.Use] | None:
    found = []
    for number, each in enumerate(uses, 1):
        place = f"{label}: move {number}"
        try:
            settings = moves.check(
                each.move, each.settings, beats=beats, within=(*span, beats.fps)
            )
            on_frames = moves.shifted(settings, -span[0], beats.fps)
            moves.find(each.move).settings.model_validate(on_frames)
        except ValidationError as error:
            problems += wrong_fields(error, [place, each.move])
            return None
        except ValueError as error:
            problems.append(f"{place}: {each.move}: {error}")
            return None
        found.append(moves.Use(move=each.move, settings=on_frames))
    return found


def _needs_sound(given: Part | Laid, label: str) -> str | None:
    for name in ("clean", "low_cut", "voices", *SOUND_EDGES):
        if getattr(given, name, None) is not None and given.sound is None:
            return f"{label}: {name} needs sound. Fix: set sound, or leave out {name}"
    return None


def _voices_model_problem(given: Part | Laid, label: str) -> str | None:
    if given.voices is None:
        return None
    needed, fix = VOICES_NEEDS[given.voices]
    if song_stems.weights()[clip_voices.MODELS[given.voices]].is_file():
        return None
    return f"{label}: voices {given.voices} needs {needed}. Fix: {fix}"


def _moved_onto_edge(at: Seconds, start: Seconds, end: Seconds, fps: float) -> Seconds:
    nearest = min(max(at, start), end)
    return nearest if frame_at(nearest, fps) == frame_at(at, fps) else at


def _keys_moved_onto_edges[Given: (Part, Laid)](
    given: Given,
    names: tuple[str, ...],
    start: Seconds,
    end: Seconds,
    fps: float,
) -> Given:
    moved = {
        name: [
            key.model_copy(update={"at": _moved_onto_edge(key.at, start, end, fps)})
            for key in amount
        ]
        for name in names
        if isinstance(amount := getattr(given, name), list)
    }
    return given.model_copy(update=moved)


def _key_outside(
    name: str, amount: float | list[Key], span: str, start: Seconds, end: Seconds
) -> str | None:
    for number, key in enumerate(amount if isinstance(amount, list) else [], 1):
        if not start - 1e-6 <= key.at <= end + 1e-6:
            return (
                f"{name} key {number} (at {key.at:g}) is outside the {span}, "
                f"{start:g} to {end:g}"
            )
    return None


def _keys_out_of_order(name: str, amount: float | list[Key]) -> str | None:
    if isinstance(amount, list):
        try:
            check_key_order(amount)
        except ValueError as error:
            return f"{name} {error}"
    return None


def _part_problem(
    part: Part,
    label: str,
    start: Seconds,
    end: Seconds,
    before: tuple[str, float] | None,
) -> str | None:
    if problem := _steady_problem(part, label):
        return problem
    if part.freeze:
        if part.reverse:
            return _freeze_with_reverse(label)
        if "speed" in part.model_fields_set:
            return f"{label}: speed is not allowed with freeze. Fix: leave out speed"
        if part.sound is not None:
            return (
                f"{label}: sound is not allowed with freeze, because a frozen shot is "
                "silent. Fix: leave out sound"
            )
    for name, amount in (("speed", part.speed), ("soft", part.soft)):
        if problem := _key_outside(name, amount, "shot", start, end):
            return f"{label}: {problem}. Fix: give it a time in the shot"
        if problem := _keys_out_of_order(name, amount):
            return f"{label}: {problem}"
    if isinstance(part.speed, list) and part.sound is not None:
        return (
            f"{label}: sound is not allowed with keyed speed, because how it "
            "should sound when the speed changes is not measured yet. Fix: "
            "leave out sound"
        )
    if problem := _needs_sound(part, label) or _voices_model_problem(part, label):
        return problem
    if part.in_ != "follow":
        return None
    if before is None:
        return f"{label}: in follow needs a shot before it, in the same clip"
    if before[0] != part.clip:
        return (
            f"{label}: in follow is only for a shot after a shot of the same clip, "
            f"but the shot before is of {before[0]}, not {part.clip}"
        )
    return None


def _edit(
    folder: Folder,
    command: str,
    change: Callable[[list[Clip]], list[Clip]],
) -> Revision:
    return revise(folder, command, lambda old: {"clips": change([*old.clips])})


def revise(
    folder: Folder,
    command: str,
    change: Callable[[Revision], dict[str, Any]],
) -> Revision:
    require_agreed_story(folder)
    with locked(assemble_step(folder).lock):
        refuse_unread_change(folder)
        old = load_revision(folder)
        if not same_cut(old.settings, project_settings(folder)):
            raise UserError(
                "Settings that need other clips changed since this cut. "
                "Fix: pmag assemble"
            )
        changed = {"clips": [*old.clips], **change(old)}
        fps = presets(folder).defaults.fps
        _refuse_unshowable_making_of(old.clips, changed["clips"], fps)
        outside = partial(_outside_their_shots, folder, project_settings(folder))
        problems = outside(changed["clips"], changed.get("insets", old.insets))
        if len(problems) > len(outside(old.clips, old.insets)):
            raise UserError("; ".join(problems))
        return add_revision(folder, old, command, **changed)


def _refuse_unshowable_making_of(
    before: list[Clip], clips: list[Clip], fps: float
) -> None:
    for number, (clip, starts) in enumerate(reel_starts(clips), 1):
        if clip in before:
            continue
        if refused := making_of.refusal(clip, starts, clip.length, fps):
            raise UserError(
                f"Clip {number}: making-of: {refused}, or take it off with "
                f"pmag edit making-of {number} null"
            )


def clip_numbered(clips: list[Clip], number: int) -> Clip:
    if not 1 <= number <= len(clips):
        raise UserError(
            f"There is no clip {number}. Choose from: 1 to {len(clips)}. Fix: give one "
            "of those"
        )
    return clips[number - 1]


def inset_numbered(found: list[insets.Inset], number: int) -> insets.Inset:
    if not 1 <= number <= len(found):
        raise UserError(
            f"There is no inset {number}: the cut has {len(found)}. Fix: give the "
            "number of one of its insets, as pmag build lists them"
        )
    return found[number - 1]


def clip_and_file(
    clips: list[Clip], files: Mapping[str, File], number: int
) -> tuple[Clip, File]:
    clip = clip_numbered(clips, number)
    if clip.file not in files:
        raise UserError(f"The file of clip {number} is gone. Fix: pmag assemble")
    return clip, files[clip.file]


def _lowest_speed(without_made_pictures: float, *, backwards: bool) -> float:
    return without_made_pictures if backwards else SLOWEST_SPEED


def _plain_speed(clip: Clip, number: int) -> float:
    if isinstance(clip.speed, list):
        raise UserError(
            f"Clip {number} has keyed speed, which this command can't change. "
            "Fix: change the shot with pmag build"
        )
    return clip.speed


def _cannot_change(number: int, way: str) -> UserError:
    return UserError(
        f"Clip {number} is {way}, which this command can't change. "
        "Fix: change the shot with pmag build"
    )


def _not_frozen(clip: Clip, number: int) -> None:
    if clip.freeze:
        raise _cannot_change(number, "frozen")


def _forward(clip: Clip, number: int) -> None:
    _not_frozen(clip, number)
    if clip.reverse:
        raise _cannot_change(number, "reversed")


def _left_out_shot(folder: Folder, shots: list[Shot], id: str) -> str | None:
    names = {file.id: file.clip for file in clips(folder)}
    owner = next((names.get(each.file) for each in shots if each.id == id), None)
    return left_out_problem(folder, owner)


def swap(folder: Folder, number: int, shot: str) -> Revision:
    def change(clips: list[Clip]) -> list[Clip]:
        old, found = clip_numbered(clips, number), load_shots(folder)
        here = {file.id: file for file in videos(folder)}
        shots = [each for each in found.shots if each.file in here]
        new = next((each for each in shots if each.id == shot), None)
        if not new:
            raise UserError(
                _left_out_shot(folder, found.shots, shot)
                or f"There is no shot {shot!r}. Fix: pmag shots"
            )
        length = old.length
        file = here[new.file]
        photo = file.kind == "photo"
        room = found.lengths[file.id] - length
        if room < 0 and not photo:
            raise UserError(
                f"{shot} is from a clip that is shorter than {length:.2f} s. Fix: trim "
                f"clip {number} first, or choose another shot"
            )
        start = 0.0 if photo else round(centre(new, length, room), 6)
        facts = {
            "shot": new.id,
            "file": new.file,
            "in_": start,
            "pinned": True,
            "speed": 1,
            "freeze": False,
            "reverse": False,
            "crops": {},
            "grade": Grade(),
            "zones": [],
            "making_of": None,
            "steady": None,
            "remove_flicker": "auto",
            "by_hand": False,
        }
        facts |= {"out": round(start + length, 6), "why": "your choice"}
        if photo:
            facts |= dict.fromkeys((*PHOTO_UNSET, "subject"))
            facts["track"] = []
        clips[number - 1] = _held(old.model_copy(update=facts), file)
        return clips

    return _edit(folder, f"edit swap {number} {shot}", change)


def move(folder: Folder, number: int, to: int) -> Revision:
    def change(clips: list[Clip]) -> list[Clip]:
        clip_numbered(clips, to)
        clips.remove(clip := clip_numbered(clips, number))
        clips.insert(to - 1, clip)
        return clips

    return _edit(folder, f"edit move {number} --to {to}", change)


def trim(folder: Folder, number: int, start: str | None, end: str | None) -> Revision:
    song, fps = load_song(folder), presets(folder).defaults.fps

    def seconds(amount: str) -> float:
        match = re.fullmatch(r"([+-]?[0-9]+(?:\.[0-9]+)?)(s|beats?)?", amount)
        if not match:
            raise UserError(f"{amount!r} is not a time. Fix: write +0.5 or -1beat")
        if match[2] in (None, "s"):
            return float(match[1])
        if len(song.beats) < 2:
            raise UserError("The song has only one beat. Fix: use seconds, like +0.5s")
        return float(match[1]) * median(b - a for a, b in pairwise(song.beats))

    def change(clips: list[Clip]) -> list[Clip]:
        old = clip_numbered(clips, number)
        _forward(old, number)
        rate = _plain_speed(old, number)
        keyed = {"moves": moves.keyed(old.moves), "soft": isinstance(old.soft, list)}
        if named := [name for name, has_keys in keyed.items() if has_keys]:
            raise UserError(
                f"Clip {number} has keyed {named[0]}, which a trim would leave outside "
                "the shot. Fix: change the shot with pmag build"
            )
        in_ = old.in_ + (seconds(start) if start else 0) * rate
        out = old.out + (seconds(end) if end else 0) * rate
        length = round((out - in_) / rate * fps) / fps
        if end:
            out = in_ + length * rate
        else:
            in_ = out - length * rate
        limit = load_shots(folder).lengths.get(old.file, 0)
        if in_ < -1e-6 or out > limit + 1e-6 or length < SHORTEST_SECONDS:
            raise UserError(
                f"Clip {number} would be {in_:.2f}-{out:.2f} s of a file of "
                f"{limit:.2f} s. Fix: trim less"
            )
        new = {"in_": round(max(0, in_), 6), "out": round(out, 6), "pinned": True}
        clips[number - 1] = old.model_copy(update=new)
        reel_start = project_settings(folder).song.reel_start
        longer = length > old.length + 1e-3
        if longer and _outlasts_song(folder, clips, reel_start):
            raise UserError("The reel would be longer than the song. Fix: trim less")
        return clips

    options = [f" --in {start}" if start else "", f" --out {end}" if end else ""]
    return _edit(folder, f"edit trim {number}{''.join(options)}", change)


def speed(folder: Folder, number: int, value: float) -> Revision:
    def change(clips: list[Clip]) -> list[Clip]:
        old = clip_numbered(clips, number)
        _plain_speed(old, number)
        _not_frozen(old, number)
        files = {file.id: file.video for file in videos(folder)}
        if not (video := files.get(old.file)):
            raise UserError(f"The file of clip {number} is gone. Fix: pmag assemble")
        fps = output_fps(folder, project_settings(folder))
        limit = slowest(video, fps)
        lowest = _lowest_speed(limit, backwards=old.reverse)
        if not value >= lowest / TOLERANCE:
            raise UserError(
                f"The slowest speed of clip {number} is {lowest:.3g}. Fix: choose "
                f"{lowest:.3g} or more"
            )
        shown = old.length * value
        end = load_shots(folder).lengths[old.file]
        if shown > end + 1e-4:
            raise UserError(
                f"Clip {number} would need {shown:.2f} s of footage, which its file "
                "doesn't have. Fix: choose a lower speed, or trim it first"
            )
        start = round(max(0, min((old.in_ + old.out - shown) / 2, end - shown)), 6)
        out = round(min(start + shown, end), 6)
        new = {"in_": start, "out": out, "speed": value}
        clips[number - 1] = old.model_copy(update={**new, "pinned": True})
        return clips

    return _edit(folder, f"edit speed {number} {value:g}", change)


NO_CHOICE = "null"


def _cropped(old: Crop, new: dict[str, Any]) -> Crop:
    base = old.model_dump()
    if new.get("mode") == "fit":
        base |= {"x": None, "y": None, "zoom": 1}
    try:
        return Crop.model_validate(base | new)
    except ValidationError as error:
        said = "; ".join(
            each["msg"].removeprefix("Value error, ") for each in error.errors()
        )
        raise UserError(f"This crop is not possible: {said}") from error


def _said(value: float | str) -> str:
    return f"{value:g}" if isinstance(value, float) else shlex.quote(value)


def _refuse_behind_on_a_clip_that_fills(
    folder: Folder, format: str, made: Crop, number: int
) -> None:
    style = presets(folder).formats[format]
    if not fits_whole(
        made, style.mode or project_settings(folder).framing.default_mode
    ):
        raise UserError(
            f"Clip {number} fills {format}, so nothing shows behind it. "
            "Fix: add --mode fit"
        )


def crop(
    folder: Folder,
    number: int,
    format: str,
    x: float | None,
    y: float | None,
    zoom: float | None,
    mode: str | None = None,
    behind: str | None = None,
) -> Revision:
    check_formats(presets(folder), [format])
    given = {"x": x, "y": y, "zoom": zoom, "mode": mode, "behind": behind}
    new = {
        name: None if value == NO_CHOICE else value
        for name, value in given.items()
        if value is not None
    }

    def change(clips: list[Clip]) -> list[Clip]:
        old = clip_numbered(clips, number)
        crops = {**old.crops}
        crop = crops.pop(format, Crop())
        if new:
            crops[format] = made = _cropped(crop, new)
            if new.get("behind"):
                _refuse_behind_on_a_clip_that_fills(folder, format, made, number)
        clips[number - 1] = old.model_copy(update={"crops": crops, "pinned": True})
        return clips

    options = "".join(
        f" --{name} {_said(value)}"
        for name, value in given.items()
        if value is not None
    )
    command = f"edit crop {number} --format {format}{options}"
    return _edit(folder, command, change)


def grade(
    folder: Folder, number: int | None, given: dict[str, float], reset: bool
) -> Revision:
    if not given and not reset:
        options = ", ".join(f"--{name}" for name in Grade.model_fields)
        raise UserError(f"Say what to change. Fix: use --reset or one of {options}")

    def changed(old: Grade) -> Grade:
        values = ({} if reset else old.model_dump()) | given
        try:
            return Grade.model_validate(values)
        except ValidationError as error:
            first = error.errors()[0]
            raise UserError(
                f"The setting {first['loc'][0]} is wrong: {first['msg']}. Fix: see "
                "pmag edit grade --help"
            ) from None

    options = "".join(f" --{name} {value:g}" for name, value in given.items())
    command = f"edit grade{f' --clip {number}' if number is not None else ''}"
    command += f"{' --reset' if reset else ''}{options}"
    if number is None:
        new = changed(project_settings(folder).grade)
        return _set(folder, {"grade": new.model_dump()}, command)

    def change(clips: list[Clip]) -> list[Clip]:
        old = clip_numbered(clips, number)
        clips[number - 1] = old.model_copy(
            update={"grade": changed(old.grade), "pinned": True}
        )
        return clips

    return _edit(folder, command, change)


def zones(folder: Folder, number: int, text: str) -> Revision:
    found = _parsed_zones(text)

    def change(clips: list[Clip]) -> list[Clip]:
        files = {file.id: file for file in videos(folder)}
        old, file = clip_and_file(clips, files, number)
        assert file.video
        if late := late_problem(found, file.video.duration, file.kind == "photo"):
            raise UserError(f"Clip {number}: {late}")
        clips[number - 1] = old.model_copy(update={"zones": found, "pinned": True})
        return clips

    given = ZONES.dump_json(found, exclude_defaults=True).decode()
    return _edit(folder, f"edit zones {number} {shlex.quote(given)}", change)


def set_making_of(folder: Folder, number: int, text: str) -> Revision:
    song, fps = load_song(folder), presets(folder).defaults.fps

    def change(clips: list[Clip]) -> list[Clip]:
        old = clip_numbered(clips, number)
        beats = Beats.of(song, load_revision(folder).settings.song, fps)
        made = _parsed_making_of(text, beats)
        clips[number - 1] = old.model_copy(update={"making_of": made, "pinned": True})
        return clips

    return _edit(folder, f"edit making-of {number} {shlex.quote(text)}", change)


def _parsed_making_of(text: str, beats: Beats) -> MakingOf | None:
    fix = "Fix: give a JSON object or null, see pmag edit making-of --help"
    try:
        given = json.loads(text)
    except ValueError:
        raise UserError(f"making-of: that isn't JSON. {fix}") from None
    if given is None:
        return None
    try:
        return MakingOf.model_validate(given, context=beats)
    except ValidationError as error:
        said = "\n".join(wrong_fields(error, ["making_of"]))
        raise UserError(f"{said}\n{fix}") from None


def _parsed_zones(text: str) -> list[Zone]:
    try:
        return ZONES.validate_json(text)
    except ValidationError as error:
        said = "\n".join(wrong_fields(error, ["zones"]))
        raise UserError(
            f"{said}\nFix: give a JSON list of zones, see pmag edit zones --help"
        ) from None


def _outlasts_song(
    folder: Folder, clips: list[Clip], reel_start: float, song: Song | None = None
) -> bool:
    total = sum(clip.length for clip in clips)
    frame = 1 / presets(folder).defaults.fps
    return reel_start + total > (song or load_song(folder)).duration + frame


def pin(folder: Folder, number: int, pinned: bool = True) -> Revision:
    def change(clips: list[Clip]) -> list[Clip]:
        new = clip_numbered(clips, number).model_copy(update={"pinned": pinned})
        clips[number - 1] = new
        return clips

    command = f"edit {'pin' if pinned else 'unpin'} {number}"
    return _edit(folder, command, change)


def unpin_all(folder: Folder) -> Revision:
    def change(clips: list[Clip]) -> list[Clip]:
        return [clip.model_copy(update={"pinned": False}) for clip in clips]

    return _edit(folder, "edit unpin --all", change)


def pace(folder: Folder, band: str, value: str) -> Revision:
    changes = {"pacing": {band: value}}
    return _set(folder, changes, f'edit pace {band} "{value}"')


def with_hero(folder: Folder, shot: str, at: str | None) -> dict[str, list[str]]:
    heroes = project_settings(folder).hero_shots
    others = [hero for hero in heroes if hero.partition("@")[0] != shot]
    return {"hero_shots": [f"{shot}@{at}" if at else shot, *others]}


def hero(folder: Folder, shot: str, at: str | None) -> Revision:
    command = f"edit hero {shot}" + (f" --at {at}" if at else "")
    return _set(folder, with_hero(folder, shot, at), command)


def look(folder: Folder, preset: str | None, strength: float | None) -> Revision:
    if preset:
        look_path(preset)
    command = f"edit look {preset or 'null'}"
    changes: dict[str, Any] = {"preset": preset}
    if strength is not None:
        changes["strength"] = strength
        command += f" --strength {strength:g}"
    return _set(folder, {"look": changes}, command)


def _set(folder: Folder, changes: dict[str, Any], command: str) -> Revision:
    require_agreed_story(folder)
    old = load_revision(folder)
    return set_settings(folder, changes, command)[1] or old


def undo(folder: Folder) -> Revision:
    return _go(folder, "edit undo", lambda here: here.parent)


def redo(folder: Folder) -> Revision:
    def after(here: Revision) -> int | None:
        numbers = revision_numbers(folder, here.alternative)
        later = [
            load_revision(folder, Head(alternative=here.alternative, revision=number))
            for number in numbers
            if number > here.revision
        ]
        return max(
            (new.revision for new in later if new.parent == here.revision), default=None
        )

    return _go(folder, "edit redo", after)


def pick(folder: Folder, alternative: str) -> Revision:
    def newest(here: Revision) -> int | None:
        if alternative == here.alternative:
            return here.revision
        numbers = revision_numbers(folder, alternative)
        return max(numbers, default=None)

    return _go(folder, f"edit pick {alternative}", newest, alternative)


def restore(folder: Folder, revision: int, alternative: str | None = None) -> Revision:
    def known(here: Revision) -> int | None:
        place = alternative or here.alternative
        numbers = revision_numbers(folder, place)
        return revision if revision in numbers else None

    command = f"edit restore {revision}"
    command += f" --alternative {alternative}" if alternative else ""
    return _go(folder, command, known, alternative)


def _known_letter(letter: str) -> None:
    if letter not in LETTERS:
        raise UserError(
            f"There is no alternative {letter!r}. Choose from: {', '.join(LETTERS)}"
        )


def fork(folder: Folder, letter: str) -> Revision:
    _known_letter(letter)
    with locked(assemble_step(folder).lock):
        refuse_unread_change(folder)
        here = load_revision(folder)
        if letter == here.alternative:
            others = " or ".join(x for x in LETTERS if x != letter)
            raise UserError(
                f"The cut is already on alternative {letter}. Fix: fork to {others}"
            )
        new = here.model_copy(
            update={
                "alternative": letter,
                "revision": max(revision_numbers(folder, letter), default=0) + 1,
                "parent": None,
                "command": f"edit fork {letter}",
                "actor": actor(),
            }
        )
        note_edit(folder, new, new.command)
        new.save(revision_path(folder, new))
        move_head(folder, new)
        return new


def _go(
    folder: Folder,
    command: str,
    find: Callable[[Revision], int | None],
    alternative: str | None = None,
) -> Revision:
    if alternative:
        _known_letter(alternative)
    with locked(assemble_step(folder).lock):
        refuse_unread_change(folder)
        here = load_revision(folder)
        number = find(here)
        if number is None:
            raise UserError(
                f"There is no revision to go to with {command}. "
                "Fix: pick a revision that was made, counting from 1"
            )
        place = {"alternative": alternative or here.alternative, "revision": number}
        head = Head.model_validate(place)
        new = load_revision(folder, head)
        if _outlasts_song(folder, new.clips, new.settings.song.reel_start):
            raise UserError(
                f"Revision {number} is longer than the song is now. Fix: add its song "
                f"again with: pmag song <file>"
            )
        note_edit(folder, new, command)
        old, wanted = here.settings.model_dump(), new.settings.model_dump()
        old["song"]["delay"] = here.settings.song.delay
        wanted["song"]["delay"] = new.settings.song.delay
        change_settings(folder, _different(old, wanted))
        move_head(folder, new)
        return new


def _different(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    return {
        key: _different(old[key], new[key])
        if isinstance(new.get(key), dict)
        else new.get(key)
        for key in old | new
        if new.get(key) != old.get(key)
    }
