import json
import math
import os
import re
import sys
import tempfile
from collections.abc import Callable
from datetime import datetime
from functools import partial
from itertools import pairwise
from pathlib import Path
from time import monotonic, sleep
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import AwareDatetime, BeforeValidator, ConfigDict, Field, ValidationError

from pocketmagpie import eyes, health, tools
from pocketmagpie.analyse import Shot, load_shots
from pocketmagpie.eyes import Job, Watcher
from pocketmagpie.moments import Action
from pocketmagpie.notes import clip_file, place_rule
from pocketmagpie.presets import fit, h264
from pocketmagpie.project import project_folder
from pocketmagpie.proxies import clips, kept_clips, proxy_path, ready_proxy
from pocketmagpie.scan import File, clip_video
from pocketmagpie.sheets import newest_draft
from pocketmagpie.state import (
    Busy,
    Folder,
    Seconds,
    State,
    UserError,
    WatchSettings,
    clamp_range,
    file_sha256,
    folder_settings,
    is_locked,
    locked,
    short_fingerprint,
)
from pocketmagpie.tools import run_tool

PROMPT_VERSION = 5
STORY_PROMPT_VERSION = 1
MAX_PARTS = 100
MAX_AWKWARD = 5
MAX_EVENTS = 8
MAX_SHAPES = 3
MAX_TEXT_CHARACTERS = 600
SUMMARY_CHARACTERS = 240
CLIP_MAX_TOKENS = 1050
COPY_BITRATE_MBPS = 1
COPY_TIMEOUT_BASE_SECONDS = 60
COPY_TIMEOUT_SECONDS_PER_SECOND = 2
TIME_TOLERANCE = 0.05
RETRY_TEMPERATURE = 0.3
RETRY_PROMPT = " Your last reply was not valid JSON. Reply with only the JSON object."
CODE_FENCE = re.compile(r"```(?:json)?")

START_COMMAND = "pmag watch --all --background"
QUEUE_LOCK_PATIENCE_SECONDS = 1
QUEUE_POLL_SECONDS = 2
START_SECONDS = 10
START_POLL_SECONDS = 0.05
# Claude Code's Bash tool stops a command after 120 seconds unless told otherwise.
MAX_WAIT_SECONDS = 100
# Keeps the results summary under LIMIT in cli.py, which cuts longer lists.
SUMMARY_BUDGET_CHARACTERS = 7000
FULL_TEXT_CHARACTERS = 120

HeldKind = Literal["black", "frozen"]
HELD_SECONDS = 0.5
ROUNDING_SECONDS = 0.001
# On the 10 iPhone clips of test_videos, nothing that was filmed fell under this.
FROZEN_NOISE_DB = -60
HELD_MARK = re.compile(r"lavfi\.(freezedetect\.freeze|black)_(start|end)=([\d.]+)")

NEVER_PLACES = (
    "Describe only what can be seen and heard. Never name a place, city, country, "
    "landmark, street, shop or sign, never read out any written text that says where "
    "this is, and never give coordinates."
)
SOUND_SOURCES = (
    "people talking",
    "people laughing",
    "people singing",
    "people cheering or clapping",
    "a crowd",
    "people walking",
    "glasses or dishes",
    "a train",
    "cars or road traffic",
    "a plane or helicopter",
    "a boat",
    "an emergency vehicle",
    "wind moving trees or grass",
    "running water or waves",
    "rain",
    "birds",
    "insects",
    "other animals",
    "fire",
    "fireworks",
    "bells",
    "music being played",
)
CAMERA_PLACES = (
    "a car or bus",
    "a train",
    "a plane",
    "a boat",
    "on foot",
    "standing still",
    "other",
)
FRAME_PLACES = tuple(
    f"{height} {side}"
    for height in ("upper", "middle", "lower")
    for side in ("left", "centre", "right")
)


CLIP_PROMPT = (
    """You are watching {length:.1f} seconds of a video clip. Answer with one JSON object and nothing else, with exactly these keys:
"action_arc": one or two sentences on what happens from the start to the end,
"camera": how the camera moves (such as static, pan left, push in, handheld),
"mood": two or three words,
"events": a list in time order of at most {max_events} objects {{"start": second, "end": second, "what": text, "sure": true or false}}, one for each thing that happens. Say in plain words who does what to whom or to what. Name only what can be seen. If you cannot see clearly what an object is or what a hand does, write "something" and set "sure" to false rather than guess,
"awkward": a list of at most {max_awkward} objects {{"at": second, "why": short reason}} for moments that would be awkward to cut on or show, such as a jolt, a blur or a person walking out,
"camera_in": where the camera is, exactly one of: {places},
"sound_sources": the things in view that make a sound, as a list of names chosen only from: {sources}. Leave out what you cannot see,
"shapes": a list of at most {max_shapes} objects {{"what": text, "where": place}} for the strongest still shapes and lines in the picture, such as a round clock, a tall tower, a road leading away, the skyline, the horizon or a clear reflection in water. "where" is exactly one of: {frame_places}. Leave out anything faint or small,
"light": its colour, how bright it is and the side it comes from, in a few words.
All times are the seconds shown in the video, between 0 and {length:.1f}. """
    + NEVER_PLACES
)


STORY_PROMPT = (
    """You are watching {length:.1f} seconds of an edited video. Answer with one JSON object and nothing else, with exactly these keys:
"what_happens": one or two sentences that tell what happens, as a viewer would retell it to a friend,
"who": the people, animals or things that matter, in a few words,
"mood": two or three words,
"events": a list in time order of at most {max_events} objects {{"start": second, "end": second, "what": text, "sure": true or false}}, one for each thing that happens. Say in plain words who does what to whom or to what. Name only what can be seen. If you cannot see clearly what an object is or what a hand does, write "something" and set "sure" to false rather than guess.
Cuts and changes of shot are on purpose: do not describe the editing, only what happens.
All times are the seconds shown in the video, between 0 and {length:.1f}. """
    + NEVER_PLACES
)


def clip_prompt(length: Seconds) -> str:
    return CLIP_PROMPT.format(
        length=length,
        max_events=MAX_EVENTS,
        max_awkward=MAX_AWKWARD,
        places="; ".join(CAMERA_PLACES),
        sources="; ".join(SOUND_SOURCES),
        max_shapes=MAX_SHAPES,
        frame_places="; ".join(FRAME_PLACES),
    )


def story_prompt(length: Seconds) -> str:
    return STORY_PROMPT.format(length=length, max_events=MAX_EVENTS)


class Reading(State):
    model_config = ConfigDict(extra="ignore")


class Awkward(Reading):
    at: Seconds
    why: str


class Event(Reading):
    start: Seconds | None = None
    end: Seconds | None = None
    what: str | None = None
    sure: bool = False


def _text_or_nothing(answer: Any) -> str:
    return answer if isinstance(answer, str) else ""


def _objects(answer: Any) -> list[Any]:
    listed = answer if isinstance(answer, list) else []
    return [each for each in listed if isinstance(each, (dict, Reading))]


type TextOrNothing = Annotated[str, BeforeValidator(_text_or_nothing)]


class StillShape(Reading):
    what: TextOrNothing = ""
    where: TextOrNothing = ""


class ClipNotes(Reading):
    action_arc: str
    camera: str
    mood: str
    events: list[Event] = Field(default_factory=list)
    awkward: list[Awkward] = Field(default_factory=list)
    camera_in: Any = ""
    sound_sources: Any = None
    shapes: Annotated[list[StillShape], BeforeValidator(_objects)] = Field(
        default_factory=list
    )
    light: TextOrNothing = ""


class StoryNotes(Reading):
    what_happens: str
    who: str
    mood: str
    events: list[Event] = Field(default_factory=list)


OMIT_NONE: Any = Field(default=None, exclude_if=lambda value: value is None)
OMIT_ZERO: Any = Field(default=0, exclude_if=lambda value: value == 0)
OMIT_EMPTY: Any = Field(default_factory=list, exclude_if=lambda value: not value)


class ClipResult(State):
    clip: str
    start: Seconds
    end: Seconds
    watched: bool
    failed: str | None = OMIT_NONE
    dropped: int = 0
    notes: ClipNotes | StoryNotes | None = OMIT_NONE


class Held(State):
    at: Seconds
    until: Seconds
    kind: HeldKind


class DraftResult(State):
    draft: Literal[True] = True
    start: Seconds
    end: Seconds
    defects: list[Held]


class Part(NamedTuple):
    key: str
    source: Path
    clip: str
    start: Seconds
    end: Seconds
    size: tuple[int, int]

    @property
    def length(self) -> Seconds:
        return self.end - self.start


def pieces(
    start: Seconds, end: Seconds, longest: Seconds
) -> list[tuple[Seconds, Seconds]]:
    count = max(1, math.ceil((end - start) / longest - 1e-6))
    edges = [round(start + (end - start) * n / count, 3) for n in range(count + 1)]
    return list(pairwise(edges))


def _window(
    file: File, start: Seconds, end: Seconds, settings: WatchSettings
) -> list[tuple[Seconds, Seconds]]:
    assert file.video
    return pieces(max(0, start), min(end, file.video.duration), settings.max_seconds)


ProxyOf = Callable[[Folder, File], Path]


def _clip_parts(
    folder: Folder,
    file: File,
    windows: list[tuple[Seconds, Seconds]],
    settings: WatchSettings,
    proxy_of: ProxyOf,
) -> list[Part]:
    assert file.video and file.clip
    size = fit(file.video.width, file.video.height, settings.long_edge)
    proxy = proxy_of(folder, file)
    return [Part(file.id, proxy, file.clip, a, b, size) for a, b in windows]


def _checked_parts(parts: list[Part]) -> list[Part]:
    if len(parts) > MAX_PARTS:
        raise UserError(
            f"That is {len(parts)} parts, and at most {MAX_PARTS} are watched at once. "
            "Fix: use --start and --end to pick a part"
        )
    return parts


def _shot_parts(
    folder: Folder,
    file: File,
    shot: Shot,
    settings: WatchSettings,
) -> list[Part]:
    windows = _window(
        file, shot.in_ - settings.margin, shot.out + settings.margin, settings
    )
    return _clip_parts(folder, file, windows, settings, ready_proxy)


def top_parts(folder: Folder, top: int | None) -> list[Part]:
    settings = folder_settings(folder).watch
    count = settings.top if top is None else top
    files = {file.id: file for file in kept_clips(folder)}
    chosen = [shot for shot in load_shots(folder).shots if shot.file in files][:count]
    if not chosen:
        raise UserError("There are no shots to watch. Fix: pmag analyse")
    parts: list[Part] = []
    for shot in chosen:
        parts += _shot_parts(folder, files[shot.file], shot, settings)
    return _checked_parts(parts)


def clip_parts(
    folder: Folder,
    clip: str,
    start: Seconds,
    end: Seconds | None,
    proxy_of: ProxyOf = ready_proxy,
) -> list[Part]:
    file = clip_file(folder, clip)
    video = clip_video(file)
    settings = folder_settings(folder).watch
    first, last = clamp_range(start, end, video.duration, "nothing to watch", clip)
    windows = _window(file, first, last, settings)
    return _checked_parts(_clip_parts(folder, file, windows, settings, proxy_of))


def draft_parts(folder: Folder, start: Seconds, end: Seconds | None) -> list[Part]:
    draft = newest_draft(folder)
    settings = folder_settings(folder).watch
    first, last = clamp_range(start, end, draft.length, "nothing to watch", "The draft")
    size = fit(draft.size.width, draft.size.height, settings.long_edge)
    key = "draft-" + file_sha256(draft.video)[:16]
    return _checked_parts(
        [
            Part(key, draft.video, "draft", a, b, size)
            for a, b in pieces(first, last, settings.max_seconds)
        ]
    )


def check_draft(folder: Folder, start: Seconds, end: Seconds | None) -> DraftResult:
    draft = newest_draft(folder)
    first, last = clamp_range(start, end, draft.length, "nothing to watch", "The draft")
    filters = (
        # freezedetect marks a freeze once `d` has passed on a later frame, so `d` is well
        # under HELD_SECONDS, or one that ends a 10 fps draft is missed.
        f"freezedetect=n={FROZEN_NOISE_DB}dB:d={HELD_SECONDS / 2},"
        "blackdetect,metadata=print:file=-"
    )
    found = run_tool(
        *("ffmpeg", "-ss", f"{first:.3f}", "-t", f"{last - first:.3f}"),
        *("-i", draft.video, "-vf", filters, "-an", "-f", "null"),
        timeout=COPY_TIMEOUT_BASE_SECONDS
        + COPY_TIMEOUT_SECONDS_PER_SECOND * (last - first),
    )
    held = _held(found.decode(), first, last)
    return DraftResult(start=first, end=last, defects=held)


def _held(printed: str, first: Seconds, last: Seconds) -> list[Held]:
    began: dict[HeldKind, Seconds] = {}
    spans = []
    for mark, edge, time in HELD_MARK.findall(printed):
        kind: HeldKind = "black" if mark == "black" else "frozen"
        if edge == "start":
            began[kind] = first + float(time)
        elif kind in began:
            spans.append((began.pop(kind), first + float(time), kind))
    spans += [(at, last, kind) for kind, at in began.items()]
    # blackdetect marks every black picture, however short.
    held = [
        Held(at=round(at, 3), until=round(until, 3), kind=kind)
        for at, until, kind in sorted(spans)
        if until - at >= HELD_SECONDS - ROUNDING_SECONDS
    ]
    black = [each for each in held if each.kind == "black"]
    return [
        each
        for each in held
        if each.kind == "black"
        or not any(b.at <= each.at and each.until <= b.until for b in black)
    ]


def _cache_path(folder: Folder, part: Part, source: str) -> Path:
    name = f"{part.key}-{part.start:.3f}-{part.end:.3f}-{source}.json"
    return folder.state / "cache/watch" / name


def _small_copy(
    folder: Folder, part: Part, settings: WatchSettings, scratch: Path, number: int
) -> Path:
    width, height = part.size
    shape = f"fps={settings.fps:g},scale={width}:{height}"
    shape += ":force_original_aspect_ratio=decrease:force_divisible_by=2"
    copy = scratch / f"part-{number}.mp4"
    run_tool(
        *("ffmpeg", "-ss", f"{part.start:.3f}", "-t", f"{part.length:.3f}"),
        *("-i", part.source, "-vf", shape, "-an", "-pix_fmt", "yuv420p"),
        *h264(COPY_BITRATE_MBPS, max(1, round(settings.fps))),
        output=copy,
        folder=folder.state,
        timeout=COPY_TIMEOUT_BASE_SECONDS
        + COPY_TIMEOUT_SECONDS_PER_SECOND * part.length,
    )
    return copy


def _json_object(text: str) -> Any:
    plain = CODE_FENCE.sub("", text)
    first, last = plain.find("{"), plain.rfind("}")
    if first < 0 or last < first:
        raise ValueError("no JSON object")
    return json.loads(plain[first : last + 1])


class Cleaner:
    def __init__(self) -> None:
        self.dropped = 0

    def text(self, text: str) -> str:
        text = " ".join(text.split())[:MAX_TEXT_CHARACTERS]
        if place_rule(text):
            self.dropped += 1
            return ""
        return text


def _inside(time: Seconds | None, part: Part) -> Seconds | None:
    if time is None or not -TIME_TOLERANCE <= time <= part.length + TIME_TOLERANCE:
        return None
    return round(part.start + min(max(time, 0), part.length), 3)


def _clean_events(events: list[Event], part: Part, cleaner: Cleaner) -> list[Event]:
    cleaned = []
    for event in events:
        start, end = _inside(event.start, part), _inside(event.end, part)
        what = cleaner.text(event.what) if event.what else None
        if start is not None and end is not None and start < end and what:
            cleaned.append(Event(start=start, end=end, what=what, sure=event.sure))
    return cleaned[:MAX_EVENTS]


def _plain(text: str) -> str:
    return " ".join(text.lower().strip(" .").split())


def _chosen(names: tuple[str, ...], answers: list[Any]) -> list[str]:
    given = {_plain(each) for each in answers if isinstance(each, str)}
    return [name for name in names if name in given]


def _one_of(names: tuple[str, ...], answer: Any) -> str:
    return next(iter(_chosen(names, [answer])), "")


def _sources(answer: Any) -> list[str] | None:
    if not isinstance(answer, list):
        return None
    found = _chosen(SOUND_SOURCES, answer)
    listed = all(isinstance(each, str) and _plain(each) in found for each in answer)
    return found if listed else None


def _clean_shapes(shapes: list[StillShape], cleaner: Cleaner) -> list[StillShape]:
    cleaned = []
    for shape in shapes:
        what = cleaner.text(shape.what)
        where = _one_of(FRAME_PLACES, _plain(shape.where).replace("center", "centre"))
        if what and where:
            cleaned.append(StillShape(what=what, where=where))
    return cleaned[:MAX_SHAPES]


def _clean_clip_notes(notes: Any, part: Part, cleaner: Cleaner) -> ClipNotes:
    notes = ClipNotes.model_validate(notes)
    awkward = []
    for each in notes.awkward:
        at = _inside(each.at, part)
        why = cleaner.text(each.why)
        if at is not None and why:
            awkward.append(Awkward(at=at, why=why))
    return ClipNotes(
        action_arc=cleaner.text(notes.action_arc),
        camera=cleaner.text(notes.camera),
        mood=cleaner.text(notes.mood),
        events=_clean_events(notes.events, part, cleaner),
        awkward=awkward[:MAX_AWKWARD],
        camera_in=_one_of(CAMERA_PLACES, notes.camera_in),
        sound_sources=_sources(notes.sound_sources),
        shapes=_clean_shapes(notes.shapes, cleaner),
        light=cleaner.text(notes.light),
    )


def _clean_story_notes(notes: Any, part: Part, cleaner: Cleaner) -> StoryNotes:
    notes = StoryNotes.model_validate(notes)
    return StoryNotes(
        what_happens=cleaner.text(notes.what_happens),
        who=cleaner.text(notes.who),
        mood=cleaner.text(notes.mood),
        events=_clean_events(notes.events, part, cleaner),
    )


class Viewing(NamedTuple):
    prompt: Callable[[Seconds], str]
    version: int
    clean: Callable[[Any, Part, Cleaner], ClipNotes | StoryNotes]


CLIP_VIEWING = Viewing(clip_prompt, PROMPT_VERSION, _clean_clip_notes)
STORY_VIEWING = Viewing(story_prompt, STORY_PROMPT_VERSION, _clean_story_notes)


def _source(watcher: Watcher, settings: WatchSettings, viewing: Viewing) -> str:
    return short_fingerprint(
        [
            watcher.name,
            watcher.version,
            watcher.model.name,
            eyes.model_fingerprint(),
            settings.fps,
            settings.long_edge,
            settings.max_seconds,
            viewing.version,
        ]
    )


def read_reply(text: str, part: Part, viewing: Viewing = CLIP_VIEWING) -> ClipResult:
    cleaner = Cleaner()
    notes = viewing.clean(_json_object(text), part, cleaner)
    return ClipResult(
        clip=part.clip,
        start=part.start,
        end=part.end,
        watched=True,
        notes=notes,
        dropped=cleaner.dropped,
    )


def _failure(error: Exception) -> str:
    if isinstance(error, ValidationError):
        names = ".".join(str(place) for place in error.errors()[0]["loc"])
        return f"The model's reply had no valid {names}."
    return "The model's reply was not JSON."


def _failed(part: Part, reason: str) -> ClipResult:
    return ClipResult(
        clip=part.clip, start=part.start, end=part.end, watched=True, failed=reason
    )


def _read(part: Part, text: str, viewing: Viewing) -> ClipResult | str:
    try:
        return read_reply(text, part, viewing)
    except (ValueError, ValidationError) as error:
        return _failure(error)


def _ask(
    parts: dict[Path, Part],
    jobs: dict[Path, Job],
    watcher: Watcher,
    scratch: Path,
    viewing: Viewing,
) -> dict[Path, ClipResult | str]:
    texts = watcher.watch(list(jobs.values()), scratch)
    return {
        path: _read(parts[path], text, viewing)
        for path, text in zip(jobs, texts, strict=True)
    }


def _watch_new(
    folder: Folder,
    todo: dict[Path, Part],
    watcher: Watcher,
    settings: WatchSettings,
    viewing: Viewing,
) -> dict[Path, ClipResult]:
    watcher.check_ready()
    work = folder.state / "cache/watch"
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work, prefix="work-") as made:
        scratch = Path(made)
        jobs = {
            path: Job(
                _small_copy(folder, part, settings, scratch, number),
                settings.fps,
                viewing.prompt(part.length),
                CLIP_MAX_TOKENS,
            )
            for number, (path, part) in enumerate(todo.items())
        }
        replies = _ask(todo, jobs, watcher, scratch, viewing)
        retry = {
            path: jobs[path]._replace(
                prompt=jobs[path].prompt + RETRY_PROMPT, temperature=RETRY_TEMPERATURE
            )
            for path, reply in replies.items()
            if isinstance(reply, str)
        }
        if retry:
            replies |= _ask(todo, retry, watcher, scratch, viewing)
    return {
        path: reply if not isinstance(reply, str) else _failed(todo[path], reply)
        for path, reply in replies.items()
    }


def _mark_used(path: Path) -> None:
    os.utime(path)


def _kept(part: Part, path: Path) -> ClipResult:
    _mark_used(path)
    return ClipResult.load(path).model_copy(
        update={"clip": part.clip, "watched": False}
    )


def watch_parts(
    folder: Folder,
    parts: list[Part],
    watcher: Watcher | None = None,
    viewing: Viewing = CLIP_VIEWING,
) -> list[ClipResult]:
    watcher = watcher or eyes.chosen_watcher(folder_settings(folder).health)
    settings = folder_settings(folder).watch
    source = _source(watcher, settings, viewing)
    paths = [_cache_path(folder, part, source) for part in parts]
    todo = {
        path: part for path, part in zip(paths, parts, strict=True) if not path.exists()
    }
    fresh = _watch_new(folder, todo, watcher, settings, viewing) if todo else {}
    for path, result in fresh.items():
        if not result.failed:
            result.save(path)
    return [
        fresh[path] if path in fresh else _kept(part, path)
        for path, part in zip(paths, parts, strict=True)
    ]


def summary(result: ClipResult) -> str:
    line = f"{result.clip}  {result.start:.2f}-{result.end:.2f} s  "
    if result.failed:
        return line + f"failed: {result.failed}"
    if isinstance(result.notes, StoryNotes):
        line += result.notes.what_happens
    elif result.notes:
        notes = result.notes
        line += f"{len(notes.events)} events, {len(notes.awkward)} awkward: "
        line += notes.action_arc
    if result.dropped:
        line += f" ({result.dropped} texts dropped)"
    return line[:SUMMARY_CHARACTERS]


def draft_summary(result: DraftResult) -> str:
    held = [f"{each.kind} {each.at:.2f}-{each.until:.2f} s" for each in result.defects]
    found = ", ".join(held) or "no black or frozen pictures"
    return f"draft  {result.start:.2f}-{result.end:.2f} s  {found}"


class Queue(State):
    started: AwareDatetime | None = None
    finished: AwareDatetime | None = None
    total: int = 0
    done: int = 0
    current: str | None = None
    failed: dict[str, str] = Field(default_factory=dict)
    waiting: str | None = OMIT_NONE
    error: str | None = OMIT_NONE


class Progress(Queue):
    running: bool

    @property
    def stopped(self) -> bool:
        return not (self.running or self.finished or self.error)


NO_QUEUE = Queue()
NO_QUEUE_LINE = f"No clips are being watched. Fix: {START_COMMAND}"
ALREADY_RUNNING = (
    "Clips are already being watched in the background. "
    f"Fix: pmag watch --progress --wait {MAX_WAIT_SECONDS}"
)


class Started(State):
    started: bool
    total: int


class Everything(NamedTuple):
    parts: list[ClipResult]
    failed: dict[str, str]


class ClipSummary(State):
    clip: str
    parts: int
    failed: int = OMIT_ZERO
    unwatched: int = OMIT_ZERO
    notes: list[str] = OMIT_EMPTY
    reason: str | None = OMIT_NONE


class Summary(State):
    clips: list[ClipSummary]
    hint: str | None = OMIT_NONE


class KeptResults(NamedTuple):
    parts: list[ClipResult]
    missing: int


def _queue_path(folder: Folder) -> Path:
    return folder.state / "watch-queue.json"


def _lock_path(folder: Folder) -> Path:
    return folder.state / "watch-queue.lock"


def _now() -> datetime:
    return datetime.now().astimezone()


def _current(clip: str | None) -> str:
    return f" ({clip} now)" if clip else ""


def _saved_queue(folder: Folder) -> Queue | None:
    path = _queue_path(folder)
    if not path.is_file():
        return None
    try:
        return Queue.load(path)
    except UserError:
        return None


def failed_clips(folder: Folder) -> dict[str, str]:
    return dict((_saved_queue(folder) or NO_QUEUE).failed)


def _queue_running(folder: Folder) -> bool:
    return is_locked(_lock_path(folder))


def _merged_windows(
    file: File, shots: list[Shot], settings: WatchSettings
) -> list[tuple[Seconds, Seconds]]:
    assert file.video
    around = sorted(
        (
            max(0, shot.in_ - settings.margin),
            min(shot.out + settings.margin, file.video.duration),
        )
        for shot in shots
    )
    spans: list[tuple[Seconds, Seconds]] = []
    for start, end in around:
        if spans and start <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], end))
        else:
            spans.append((start, end))
    return [
        piece
        for start, end in spans
        for piece in pieces(start, end, settings.max_seconds)
    ]


def _saved(folder: Folder, part: Part, source: str) -> bool:
    return _cache_path(folder, part, source).exists()


def _clip_all_parts(
    folder: Folder,
    file: File,
    shots: list[Shot],
    settings: WatchSettings,
    proxy_of: ProxyOf,
    source: str,
) -> list[Part]:
    length = clip_video(file).duration
    whole = _clip_parts(
        folder, file, _window(file, 0, length, settings), settings, proxy_of
    )
    windows = _merged_windows(file, shots, settings)
    parts = _clip_parts(folder, file, windows, settings, proxy_of)
    watched_whole = len(whole) <= MAX_PARTS and any(
        _saved(folder, part, source) for part in whole
    )
    if (
        not shots
        or len(windows) > MAX_PARTS
        or (watched_whole and not all(_saved(folder, part, source) for part in parts))
    ):
        return _checked_parts(whole)
    return parts


def _known_shots(folder: Folder) -> list[Shot]:
    if not (project_folder(folder) / "shots.json").exists():
        return []
    return load_shots(folder).shots


def _wait_for_room(folder: Folder, queue: Queue, clip: str) -> None:
    def mark(waiting: str | None) -> None:
        queue.waiting = waiting
        queue.save(_queue_path(folder))

    health.wait_for_room(
        f"watching {clip}",
        folder_settings(folder).health,
        on_wait=lambda _: mark(clip),
    )
    if queue.waiting:
        mark(None)


def _watch_when_there_is_room(
    folder: Folder, queue: Queue, clip: str, watch_clip: Callable[[], list[ClipResult]]
) -> list[ClipResult]:
    _wait_for_room(folder, queue, clip)
    try:
        return watch_clip()
    except health.ShortOfMemory:
        _wait_for_room(folder, queue, clip)
        return watch_clip()


def _watch_clip(
    folder: Folder,
    file: File,
    shots: list[Shot],
    settings: WatchSettings,
    watcher: Watcher,
) -> list[ClipResult]:
    own = [shot for shot in shots if shot.file == file.id]
    source = _source(watcher, settings, CLIP_VIEWING)
    parts = _clip_all_parts(folder, file, own, settings, ready_proxy, source)
    return watch_parts(folder, parts, watcher)


def _watch_each(
    folder: Folder, watcher: Watcher, queue: Queue, files: list[File]
) -> list[ClipResult]:
    settings = folder_settings(folder).watch
    shots = _known_shots(folder)
    results: list[ClipResult] = []
    for file in files:
        assert file.clip
        queue.current = file.clip
        queue.save(_queue_path(folder))
        try:
            found = _watch_when_there_is_room(
                folder,
                queue,
                file.clip,
                partial(_watch_clip, folder, file, shots, settings, watcher),
            )
        except health.ShortOfMemory:
            queue.waiting = file.clip
            raise
        except Busy:
            raise
        except UserError as error:
            queue.failed[file.clip] = str(error)
        else:
            results += found
            if reason := next((each.failed for each in found if each.failed), None):
                queue.failed[file.clip] = reason
        queue.done += 1
    return results


def _with_proxy(folder: Folder) -> list[File]:
    return [file for file in kept_clips(folder) if proxy_path(folder, file).exists()]


def _added_clips(folder: Folder, files: list[File]) -> list[File]:
    known = {file.id for file in files}
    return [file for file in _with_proxy(folder) if file.id not in known]


def watch_all(folder: Folder, watcher: Watcher | None = None) -> Everything:
    with locked(_lock_path(folder), QUEUE_LOCK_PATIENCE_SECONDS, ALREADY_RUNNING):
        files = _with_proxy(folder)
        queue = Queue(started=_now(), total=len(files))
        queue.save(_queue_path(folder))
        try:
            watcher = watcher or eyes.chosen_watcher(folder_settings(folder).health)
            watcher.check_ready()
            results = _watch_each(folder, watcher, queue, files)
            while added := _added_clips(folder, files):
                files += added
                queue.total += len(added)
                results += _watch_each(folder, watcher, queue, added)
        except UserError as error:
            queue.error, queue.current = str(error), None
            queue.save(_queue_path(folder))
            raise
        queue.current = None
        queue.finished = _now()
        queue.save(_queue_path(folder))
    return Everything(results, queue.failed)


def _wait_until_running(folder: Folder, process: tools.Detached) -> None:
    deadline = monotonic() + START_SECONDS
    while process.running() and not _queue_running(folder) and monotonic() < deadline:
        sleep(START_POLL_SECONDS)


def start_queue(folder: Folder, watcher: Watcher | None = None) -> Started:
    if _queue_running(folder):
        return Started(started=False, total=(_saved_queue(folder) or NO_QUEUE).total)
    (watcher or eyes.chosen_watcher(folder_settings(folder).health)).check_ready()
    if not kept_clips(folder):
        raise UserError("There are no clips to watch. Fix: pmag scan")
    total = len(_with_proxy(folder))
    if not total:
        raise UserError("No clip has a proxy to watch yet. Fix: pmag proxies")
    process = tools.Detached(
        [
            *(sys.executable, "-m", "pocketmagpie", "watch", "--all"),
            *("--folder", str(folder.root)),
        ],
        output=folder.state / "watch-queue.log",
        errors=folder.state / "watch-queue-errors.log",
    )
    _wait_until_running(folder, process)
    return Started(started=True, total=total)


def progress(folder: Folder, wait: float = 0) -> Progress:
    deadline = monotonic() + min(wait, MAX_WAIT_SECONDS)
    while True:
        running = _queue_running(folder)
        left = deadline - monotonic()
        if not running or left <= 0:
            queue = _saved_queue(folder) or NO_QUEUE
            return Progress.model_validate(dict(queue) | {"running": running})
        sleep(min(QUEUE_POLL_SECONDS, left))


def status_line(folder: Folder) -> str | None:
    queue = _saved_queue(folder) or NO_QUEUE
    if _queue_running(folder):
        line = f"Watching clips: {queue.done} of {queue.total}{_current(queue.current)}"
        return line + (" is waiting for memory" if queue.waiting else "")
    if queue.error:
        return f"Watching clips stopped: {queue.error}"
    return None


def progress_line(found: Progress) -> str:
    if found.stopped and not found.started:
        return NO_QUEUE_LINE
    if found.running:
        line = f"Watched {found.done} of {found.total} clips{_current(found.current)}."
    elif found.finished:
        line = f"Watched all {found.total} clips."
    elif found.error:
        line = f"The watching stopped after {found.done} of {found.total} clips: "
        line += found.error
        if found.waiting:
            line += (
                f" {found.waiting} is waiting, not failed. To go on: {START_COMMAND}"
            )
    else:
        line = (
            f"The watching stopped after {found.done} of {found.total} clips. "
            f"Fix: {START_COMMAND}"
        )
    if found.failed:
        line += f" {len(found.failed)} failed: {', '.join(found.failed)}."
    return line


def _kept_parts(folder: Folder, parts: list[Part], source: str) -> list[ClipResult]:
    paths = [_cache_path(folder, part, source) for part in parts]
    return [_kept(part, path) for part, path in zip(parts, paths) if path.exists()]


def _kept_results(
    folder: Folder, file: File, shots: list[Shot], settings: WatchSettings, source: str
) -> KeptResults:
    own = [shot for shot in shots if shot.file == file.id]
    parts = _clip_all_parts(folder, file, own, settings, proxy_path, source)
    kept = _kept_parts(folder, parts, source)
    return KeptResults(kept, len(parts) - len(kept))


def _unwatched(
    folder: Folder, file: File, shots: list[Shot], settings: WatchSettings, source: str
) -> bool:
    own = [shot for shot in shots if shot.file == file.id]
    try:
        parts = _clip_all_parts(folder, file, own, settings, proxy_path, source)
    except UserError:
        return True
    return not all(_saved(folder, part, source) for part in parts)


class SavedView(NamedTuple):
    shots: list[Shot]
    settings: WatchSettings
    source: str


def _saved_view(folder: Folder) -> SavedView:
    settings = folder_settings(folder).watch
    source = _source(eyes.chosen_watcher(), settings, CLIP_VIEWING)
    return SavedView(_known_shots(folder), settings, source)


def unwatched_clips(folder: Folder) -> list[str]:
    try:
        view = _saved_view(folder)
    except UserError:
        return []
    failed = failed_clips(folder)
    return [
        file.clip
        for file in _with_proxy(folder)
        if file.clip and file.clip not in failed and _unwatched(folder, file, *view)
    ]


def saved_results(folder: Folder, clip: str) -> KeptResults:
    return _kept_results(folder, clip_file(folder, clip), *_saved_view(folder))


def event_actions(folder: Folder) -> list[Action]:
    found: list[Action] = []
    for file in clips(folder):
        assert file.clip
        try:
            kept = saved_results(folder, file.clip)
        except UserError:
            continue
        found += [
            Action(
                file=file.id,
                start=event.start,
                end=event.end,
                what=event.what,
                source="notes",
                sure=event.sure,
            )
            for result in kept.parts
            if result.notes
            for event in result.notes.events
            if event.start is not None and event.end is not None and event.what
        ]
    return list(dict.fromkeys(found))


def _part_note(result: ClipResult, characters: int) -> str:
    arc = result.notes.action_arc if isinstance(result.notes, ClipNotes) else ""
    return f"{result.start:g}-{result.end:g} {arc}"[:characters]


SUMMARY_HINT = (
    "Notes were shortened or left out to fit. For full notes: pmag watch --results "
    "<clip>. For the reasons: pmag watch --progress"
)


def _cut(text: str | None, characters: int) -> str | None:
    if text is None or characters == 0:
        return None
    return text if len(text) <= characters else f"{text[: characters - 1]}…"


def _clip_summary(
    clip: str, kept: KeptResults, reason: str | None, characters: int, with_notes: bool
) -> ClipSummary:
    notes = [_part_note(each, characters) for each in kept.parts]
    return ClipSummary(
        clip=clip,
        parts=len(kept.parts) + kept.missing,
        notes=notes if with_notes else [],
        reason=_cut(reason, characters),
        failed=kept.missing if reason is not None else 0,
        unwatched=0 if reason is not None else kept.missing,
    )


def _shortenings() -> list[tuple[int, bool]]:
    lengths = [FULL_TEXT_CHARACTERS >> step for step in range(8)]
    return [(each, True) for each in lengths if each] + [
        (each, False) for each in lengths
    ]


def saved_summary(folder: Folder) -> Summary:
    reasons = failed_clips(folder)
    view = _saved_view(folder)
    found: dict[str, KeptResults] = {}
    for file in clips(folder):
        assert file.clip
        try:
            found[file.clip] = _kept_results(folder, file, *view)
        except UserError as error:
            found[file.clip] = KeptResults([], 0)
            reasons[file.clip] = str(error)
    for attempt, (characters, with_notes) in enumerate(_shortenings()):
        summary = Summary(
            clips=[
                _clip_summary(clip, kept, reasons.get(clip), characters, with_notes)
                for clip, kept in found.items()
            ],
            hint=SUMMARY_HINT if attempt else None,
        )
        if (
            len(json.dumps(summary.model_dump(mode="json")))
            <= SUMMARY_BUDGET_CHARACTERS
        ):
            break
    return summary
