from collections.abc import Callable, Iterator
from functools import partial
from typing import Any, Literal, NamedTuple, get_args

from pydantic import Field

from pocketmagpie import edit, transitions
from pocketmagpie.assemble import Clip, Head, Revision, kept_sound_edges, load_revision
from pocketmagpie.layer_sentences import (
    clip_grade_words,
    effect_words,
    plain,
    shortened,
    speed_words,
    transition_words,
    whole_grade_words,
    zoom_words,
)
from pocketmagpie.layer_words import (
    LOOK_EFFECTS,
    Short,
    clip_grade_in_short,
    clip_in_short,
    clip_name,
    cut_out_in_short,
    effect_in_short,
    effect_name,
    grade_in_short,
    readable,
    song_in_short,
    sound_in_short,
    speed_in_short,
    transition_in_short,
    transition_name,
    words_in_short,
    zoom_in_short,
)
from pocketmagpie.presets import presets
from pocketmagpie.scan import File, library
from pocketmagpie.song import song_path
from pocketmagpie.sound.library import facts_of, sounds
from pocketmagpie.state import Folder, Seconds, State, UserError
from pocketmagpie.tools import ToolError

type Group = Literal["words", "overlays", "effects", "clips", "sounds"]
GROUPS: tuple[Group, ...] = get_args(Group.__value__)
LOOK = "look"
WHOLE_VIDEO = "whole_video"
WHOLE_GRADE = "settings/grade"
SONG = "song"

LONGEST_WORDS = 60
UNLISTED_SOUND_SECONDS = 0.5
SILENT_SONG_DECIBELS = -60
AFTER_THE_STRONGEST_SECONDS = 0.03
BEFORE_THE_END_SECONDS = 0.02
ROUNDED_AWAY_SECONDS = 0.001
SMALLEST_SPEED_CHANGE = 0.05
MOST_OF_THE_VIDEO = 0.9
CHANGES_NOTHING = ("too weak to see", "hardly changed")
UNEXPECTED_DATA = (
    KeyError,
    TypeError,
    ValueError,
    AttributeError,
    IndexError,
    ArithmeticError,
)

type Span = tuple[Seconds, Seconds]
type Facts = dict[str, Any]


class Layer(State):
    part: str
    group: Group
    name: str
    start: Seconds
    end: Seconds
    best: Seconds | None = None
    short: Short
    did: str | None = None
    in_look: bool = False
    settings: Facts | None = Field(
        default=None, exclude_if=lambda settings: settings is None
    )


class DraftLayers(State):
    revision: int
    alternative: str
    seconds: Seconds
    layers: list[Layer]


class SoundFile(NamedTuple):
    seconds: Seconds
    peak: Seconds


class Reel(NamedTuple):
    cut: Revision
    plan: Facts
    spans: dict[str, Span]
    seconds: Seconds
    clip_names: list[str]

    def numbered(self, name: str) -> Iterator[tuple[str, Facts]]:
        for number, each in enumerate(self.plan.get(name, []), 1):
            yield f"{name}/{number}", each

    def named_clips(self) -> Iterator[tuple[str, Facts, str]]:
        for (path, clip), name in zip(
            self.numbered("clips"), self.clip_names, strict=True
        ):
            yield path, clip, name

    def clip_name_at(self, second: Seconds) -> str:
        started = [
            number
            for number in range(len(self.clip_names))
            if self.spans[f"clips/{number + 1}"][0] <= second + 0.01
        ]
        return self.clip_names[max(started, default=0)]


def draft_layers(folder: Folder, head: Head | None) -> DraftLayers:
    return _layers_of(folder, load_revision(folder, head))


def layers_at(found: DraftLayers, at: Seconds) -> DraftLayers:
    if not 0 <= at <= found.seconds + ROUNDED_AWAY_SECONDS:
        raise UserError(
            f"The video runs from 0 to {found.seconds:g} s. Fix: choose --at inside it"
        )
    seen_at = min(at, found.seconds - ROUNDED_AWAY_SECONDS)
    on = [
        layer
        for layer in found.layers
        if layer.start <= seen_at + ROUNDED_AWAY_SECONDS and seen_at < layer.end
    ]
    return found.model_copy(update={"layers": on})


def layer_at_part(folder: Folder, cut: Revision, part: str) -> Layer:
    return _find_part(_layers_of(folder, cut), part)


def one_part(folder: Folder, head: Head | None, part: str) -> DraftLayers:
    cut = load_revision(folder, head)
    found = _layers_of(folder, cut)
    layer = _find_part(found, part)
    told = layer.model_copy(update={"settings": _settings_of(folder, cut, part)})
    return found.model_copy(update={"layers": [told]})


def _find_part(found: DraftLayers, part: str) -> Layer:
    if part == WHOLE_VIDEO:
        return _whole_video(found.seconds)
    for layer in found.layers:
        if layer.part == part:
            return layer
    if part == LOOK:
        return _look_layer(found.layers, found.seconds)
    raise UserError(f"There is no part {part!r} in this draft. Fix: pmag layers")


def _settings_of(folder: Folder, cut: Revision, part: str) -> Facts:
    if part in (WHOLE_GRADE, LOOK):
        return {
            "grade": cut.settings.grade.model_dump(),
            "look": cut.settings.look.model_dump(),
        }
    if part == WHOLE_VIDEO:
        return {}
    given = edit.show(folder, cut=cut)
    if part == SONG:
        return {
            name: given[name]
            for name in ("song_start", "song_delay", "mix")
            if name in given
        }
    name, number, *_ = part.split("/")
    held: Facts = given[name][int(number) - 1]
    return held


def _layers_of(folder: Folder, cut: Revision) -> DraftLayers:
    reel = _read_reel(folder, cut)
    rows = [
        *_word_rows(reel),
        *_overlay_rows(reel),
        *_effect_rows(reel, presets(folder).magpie.hidden_in_videos),
        *_clip_change_rows(reel),
        *_colour_rows(reel),
        *_clip_rows(reel),
        *_sound_rows(reel),
        *(_song_rows(reel) if song_path(folder).exists() else []),
    ]
    rows = _inside_the_video(rows, reel.seconds)
    return DraftLayers(
        revision=cut.revision,
        alternative=cut.alternative,
        seconds=round(reel.seconds, 3),
        layers=_in_order(_with_look(rows, reel.seconds)),
    )


def _read_reel(folder: Folder, cut: Revision) -> Reel:
    plan = edit.show(folder, as_seconds=True, cut=cut)
    spans: dict[str, Span] = {}
    began = 0.0
    for number, clip in enumerate(plan["clips"], 1):
        spans[f"clips/{number}"] = (began, clip["until"])
        began = clip["until"]
    for name in ("effects", "insets", "collages"):
        for number, each in enumerate(plan.get(name, []), 1):
            spans[f"{name}/{number}"] = (each.get("from", 0.0), each["to"])
    for number, sound in enumerate(plan.get("sounds", []), 1):
        spans[f"sounds/{number}"] = (sound["at"], sound["at"])
    files = {file.id: file for file in library(folder).files}
    for number, shown in enumerate(cut.clips, 1):
        if shown.sound is not None:
            spans[f"clips/{number}/sound"] = _heard_span(
                shown, files[shown.file], spans[f"clips/{number}"], began
            )
    names = [
        clip_name(clip.get("why", ""), number)
        for number, clip in enumerate(plan["clips"], 1)
    ]
    return Reel(cut, plan, spans, began, names)


def _heard_span(clip: Clip, file: File, span: Span, reel_length: Seconds) -> Span:
    if file.video is None:
        return span
    kept = kept_sound_edges(clip, file.video.duration, span, reel_length)
    return span[0] - kept["sound_before"], span[1] + kept["sound_after"]


def _row(
    part: str,
    group: Group,
    name: str,
    span: Span,
    *,
    short: Callable[[], Short] | Short | None = None,
    did: Callable[[], str | None] | str | None = None,
    best: Seconds | None = None,
    in_look: bool = False,
) -> Layer:
    in_short = _none_if_unreadable(short) if callable(short) else short
    return Layer(
        part=part,
        group=group,
        name=name,
        start=span[0],
        end=span[1],
        best=best,
        short=in_short or Short(name=name),
        did=_none_if_unreadable(did) if callable(did) else did,
        in_look=in_look,
    )


def _none_if_unreadable[Told](in_words: Callable[[], Told]) -> Told | None:
    try:
        return in_words()
    except UNEXPECTED_DATA:
        return None


def _word_rows(reel: Reel) -> Iterator[Layer]:
    for path, effect in reel.numbered("effects"):
        if effect["effect"] == "text":
            settings = effect.get("settings") or {}
            words = _none_if_unreadable(partial(plain, settings.get("words", ""))) or ""
            yield _row(
                path,
                "words",
                shortened(words, LONGEST_WORDS) or effect_name("text"),
                reel.spans[path],
                short=partial(words_in_short, settings),
            )


def _overlay_rows(reel: Reel) -> Iterator[Layer]:
    for path, inset in reel.numbered("insets"):
        cut_out = (inset.get("matte") or {}).get("matte") == "subject"
        yield _row(
            path,
            "overlays",
            _inset_name(reel, inset, cut_out),
            reel.spans[path],
            short=partial(_inset_in_short, reel, path, inset, cut_out),
            did="Cut out of another clip and put on top of the video."
            if cut_out
            else "A second clip plays on top of the video.",
        )
    for path, _ in reel.numbered("collages"):
        yield _row(
            path,
            "overlays",
            "Clips side by side",
            reel.spans[path],
            short=Short(name="Side by side", words="several clips at once"),
            did="Several clips play next to each other.",
        )


def _inset_name(reel: Reel, inset: Facts, cut_out: bool) -> str:
    kind = "Cut-out" if cut_out else "Clip on top"
    for _, clip, name in reel.named_clips():
        if clip["clip"] == inset["clip"]:
            return f"{kind}: {name}"
    return kind


def _inset_in_short(reel: Reel, path: str, inset: Facts, cut_out: bool) -> Short:
    if not cut_out:
        return Short(name="Clip on top", words="a second clip over this one")
    pieces = inset["matte"].get("settings", {}).get("pieces") or [{}]
    return cut_out_in_short(
        plain(pieces[0].get("of") or ""), _is_before_words(reel, path)
    )


def _is_before_words(reel: Reel, inset: str) -> bool:
    start, end = reel.spans[inset]
    return any(
        effect["effect"] == "text"
        and (effect.get("settings") or {}).get("under_insets") is True
        and reel.spans[path][0] < end
        and start < reel.spans[path][1]
        for path, effect in reel.numbered("effects")
    )


def _effect_rows(reel: Reel, shows_magpie: bool) -> Iterator[Layer]:
    seen = set()
    for path, effect in reel.numbered("effects"):
        kind = effect["effect"]
        if kind == "text" or (kind == "magpie" and not shows_magpie):
            continue
        name = effect_name(kind)
        start, end = reel.spans[path]
        if (name, start, end) in seen:
            continue
        seen.add((name, start, end))
        if end - start < reel.seconds / 2:
            name = f"{name}: {reel.clip_name_at(start)}"
        settings = effect.get("settings", {})
        yield _row(
            path,
            "effects",
            name,
            (start, end),
            short=partial(effect_in_short, kind, settings),
            did=partial(effect_words, kind, settings),
            best=_none_if_unreadable(
                partial(_strongest_second, settings, start, end, reel.seconds)
            ),
            in_look=kind in LOOK_EFFECTS,
        )


def _strongest_second(
    settings: Facts, start: Seconds, end: Seconds, seconds: Seconds
) -> Seconds | None:
    for name in ("opacity", "strength", "amount"):
        if keys := _timed_keys(settings.get(name)):
            top = max(keys, key=lambda key: key["value"])
            after = min(
                top["at"] + AFTER_THE_STRONGEST_SECONDS,
                min(end, seconds) - BEFORE_THE_END_SECONDS,
            )
            return float(round(max(after, start), 3))
    return None


def _timed_keys(setting: Any) -> list[Facts]:
    if not isinstance(setting, list):
        return []
    return [
        key
        for key in setting
        if isinstance(key, dict) and _is_number(key.get("at")) and "value" in key
    ]


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float)


def _clip_change_rows(reel: Reel) -> Iterator[Layer]:
    for number, (path, clip, name) in enumerate(reel.named_clips(), 1):
        yield from _zoom_rows(path, clip, name)
        yield from _whole_clip_rows(
            reel, path, clip, name, reel.cut.clips[number - 1].out
        )
        if number < len(reel.clip_names):
            yield from _transition_rows(path, clip, reel.spans[path][1])
        else:
            yield from _fade_at_the_end_rows(path, clip, reel.spans[path])


def _zoom_rows(path: str, clip: Facts, name: str) -> Iterator[Layer]:
    for move in clip.get("moves", []):
        if move["move"] != "frame":
            continue
        keys = _timed_keys(move.get("settings", {}).get("zoom"))
        values = [key["value"] for key in keys]
        if len(set(values)) > 1:
            first, last = values[0], values[-1]
            goes_in = last > first or (last == first and max(values) > first)
            start, end = keys[0]["at"], keys[-1]["at"]
            yield _row(
                f"{path}/zoom",
                "effects",
                f"Zoom {'in' if goes_in else 'out'}: {name}",
                (start, end),
                short=partial(zoom_in_short, values, end - start),
                did=partial(zoom_words, values),
            )
            return


def _whole_clip_rows(
    reel: Reel, path: str, clip: Facts, name: str, out: Seconds
) -> Iterator[Layer]:
    def changed(
        part: str,
        change: str,
        short: Callable[[], Short] | Short,
        did: Callable[[], str | None] | str,
    ) -> Layer:
        return _row(
            f"{path}/{part}",
            "effects",
            f"{change}: {name}",
            reel.spans[path],
            short=short,
            did=did,
            in_look=part == "grade",
        )

    speed = clip.get("speed", 1)
    if isinstance(speed, list) or abs(speed - 1) > SMALLEST_SPEED_CHANGE:
        change = "Slow motion"
        if isinstance(speed, list):
            change = "Speed change"
        elif speed > 1:
            change = "Faster"
        yield changed(
            "speed",
            change,
            partial(speed_in_short, change, speed),
            partial(speed_words, speed),
        )
    if clip.get("freeze"):
        yield changed(
            "freeze",
            "Still picture",
            Short(name="Still picture", words="stands still, like a photo"),
            "The clip stands still, like a photo.",
        )
    if clip.get("reverse"):
        yield changed(
            "reverse",
            "Backwards",
            Short(name="Backwards", words="the clip plays in reverse"),
            "The clip plays backwards.",
        )
    if clip.get("steady") is not None:
        yield changed(
            "steady",
            "Steadied",
            Short(name="Steadied", words="less shaking"),
            "The camera's shaking was smoothed out.",
        )
    graded = clip | {"out": out}
    if _none_if_unreadable(partial(clip_grade_words, graded)):
        yield changed(
            "grade",
            "Colours",
            partial(clip_grade_in_short, graded),
            partial(clip_grade_words, graded),
        )


def _transition_rows(path: str, clip: Facts, at: Seconds) -> Iterator[Layer]:
    then = clip["then"]
    kind = then["transition"]
    if kind == transitions.CUT:
        return
    length = then.get("length") or transitions.default_length(kind) or 0
    share_before_the_cut = {"before": 1, "after": 0}.get(then.get("align"), 0.5)
    start = at - length * share_before_the_cut
    yield _row(
        f"{path}/then",
        "effects",
        transition_name(kind),
        (start, start + length),
        short=partial(transition_in_short, kind, then.get("settings") or {}),
        did=partial(transition_words, kind, then),
    )


def _fade_at_the_end_rows(path: str, clip: Facts, span: Span) -> Iterator[Layer]:
    length = clip["then"].get("length")
    if clip["then"]["transition"] != "dip" or length is None:
        return
    start, end = span
    colour = {"colour": (clip["then"].get("settings") or {}).get("colour", "black")}
    yield _row(
        f"{path}/then",
        "effects",
        "Fade at the end",
        (max(start, end - length), end),
        short=partial(effect_in_short, "fade", colour),
        did=partial(effect_words, "fade", colour),
    )


def _colour_rows(reel: Reel) -> Iterator[Layer]:
    grade = reel.cut.settings.grade.model_dump()
    look = reel.cut.settings.look.model_dump()
    if not any(grade.values()) and not look["preset"]:
        return
    yield _row(
        WHOLE_GRADE,
        "effects",
        "Colours of the whole video",
        (0, reel.seconds),
        short=partial(grade_in_short, "Colours", grade, look),
        did=partial(whole_grade_words, grade, look),
        in_look=True,
    )


def _clip_rows(reel: Reel) -> Iterator[Layer]:
    for path, _, name in reel.named_clips():
        yield _row(
            path,
            "clips",
            name,
            reel.spans[path],
            short=partial(clip_in_short, name),
        )


def _sound_rows(reel: Reel) -> Iterator[Layer]:
    files: dict[str, SoundFile | None] = {}
    for path, sound in reel.numbered("sounds"):
        identifier = sound["sound"]
        peaks = sound.get("align") == "peak"
        if identifier not in files:
            files[identifier] = _sound_file(identifier, peaks)
        start, end = _sound_span(sound, files[identifier], peaks)
        if end <= start:
            continue
        is_voice = sound.get("voice") is True
        short = (
            Short(name="Voice", words="someone talking")
            if is_voice
            else sound_in_short(identifier)
        )
        name = "Voice" if is_voice else readable(identifier)
        yield _row(path, "sounds", name, (start, end), short=short)
    for path, clip, name in reel.named_clips():
        if clip.get("sound") is not None:
            yield _row(
                f"{path}/sound",
                "sounds",
                f"Sound of the clip: {name}",
                reel.spans[f"{path}/sound"],
                short=Short(name="Clip's sound", words="what the camera recorded"),
            )


def _sound_file(name: str, peaks: bool) -> SoundFile | None:
    path = sounds.path(name)
    if path is None:
        return None
    try:
        return SoundFile(sounds.read_facts(path), facts_of(path).peak if peaks else 0)
    except (UserError, ToolError):
        return None


def _sound_span(sound: Facts, file: SoundFile | None, peaks: bool) -> Span:
    at, length = sound["at"], sound.get("length")
    if file is None:
        return at, at + (length or UNLISTED_SOUND_SECONDS)
    lead = file.peak if peaks else 0
    played = min(file.seconds, length or file.seconds)
    return max(at - lead, 0), max(at - lead, 0) + played - max(lead - at, 0)


def _song_rows(reel: Reel) -> Iterator[Layer]:
    if _is_song_silent(reel.plan):
        return
    yield _row(
        SONG,
        "sounds",
        "Song",
        (reel.plan.get("song_delay", 0), reel.seconds),
        short=partial(song_in_short, reel.plan.get("song_start", 0)),
    )


def _is_song_silent(plan: Facts) -> bool:
    volume = plan.get("mix", {}).get("song_volume", 0)
    levels = [key["value"] for key in _timed_keys(volume)] or [volume]
    return all(_is_number(level) and level <= SILENT_SONG_DECIBELS for level in levels)


def _inside_the_video(rows: list[Layer], seconds: Seconds) -> list[Layer]:
    end = round(seconds, 3)
    inside = [
        row.model_copy(
            update={
                "start": round(max(row.start, 0), 3),
                "end": round(min(row.end, seconds), 3),
            }
        )
        for row in rows
    ]
    return [row for row in inside if row.start < end]


def _in_order(rows: list[Layer]) -> list[Layer]:
    return sorted(
        rows,
        key=lambda row: (GROUPS.index(row.group), row.part == SONG, row.start),
    )


def _with_look(rows: list[Layer], seconds: Seconds) -> list[Layer]:
    in_look = [row for row in rows if row.in_look]
    if len(in_look) < 2:
        return rows
    said_of_the_whole = {row.short.name for row in in_look if _is_of_most(row, seconds)}
    told_apart = [
        _only_here(row)
        if row.in_look
        and not _is_of_most(row, seconds)
        and row.short.name in said_of_the_whole
        else row
        for row in rows
    ]
    return [*told_apart, _look_layer(rows, seconds)]


def _is_of_most(row: Layer, seconds: Seconds) -> bool:
    return row.end - row.start >= seconds * MOST_OF_THE_VIDEO


def _only_here(row: Layer) -> Layer:
    words = ", ".join(filter(None, [row.short.words, "only here"]))
    return row.model_copy(
        update={"short": row.short.model_copy(update={"words": words})}
    )


def _look_layer(rows: list[Layer], seconds: Seconds) -> Layer:
    in_look = [row for row in rows if row.in_look]
    whole = [row for row in in_look if _is_of_most(row, seconds)]
    words = [row.short.words or row.short.name.lower() for row in whole or in_look]
    told = dict.fromkeys(each for each in words if each not in CHANGES_NOTHING)
    return Layer(
        part=LOOK,
        group="effects",
        name="The look of the video",
        start=0,
        end=round(seconds, 3),
        short=Short(name="Look"),
        did=", ".join(told) or None,
    )


def _whole_video(seconds: Seconds) -> Layer:
    return Layer(
        part=WHOLE_VIDEO,
        group="clips",
        name="The whole video",
        start=0,
        end=seconds,
        short=Short(name="Whole video"),
    )
