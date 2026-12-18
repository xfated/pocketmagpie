import json
import math
import re
import tempfile
from itertools import pairwise
from pathlib import Path
from typing import Any, Literal, NamedTuple

from pydantic import ConfigDict, Field, ValidationError

from pocketmagpie import eyes
from pocketmagpie.analyse import load_shots
from pocketmagpie.eyes import Job, Watcher
from pocketmagpie.notes import clip_file, place_rule
from pocketmagpie.presets import fit, h264
from pocketmagpie.proxies import clips, ready_proxy
from pocketmagpie.scan import File
from pocketmagpie.sheets import newest_draft
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    UserError,
    WatchSettings,
    clamp_range,
    folder_settings,
    short_fingerprint,
)
from pocketmagpie.tools import run_tool

PROMPT_VERSION = 2
MAX_PARTS = 100
MAX_AWKWARD = 5
MAX_TEXT_CHARACTERS = 600
SUMMARY_CHARACTERS = 240
CLIP_MAX_TOKENS = 600
COPY_BITRATE_MBPS = 1
COPY_TIMEOUT_BASE_SECONDS = 60
COPY_TIMEOUT_SECONDS_PER_SECOND = 2
TIME_TOLERANCE = 0.05
RETRY_TEMPERATURE = 0.3
RETRY_PROMPT = " Your last reply was not valid JSON. Reply with only the JSON object."
CODE_FENCE = re.compile(r"```(?:json)?")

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
CLIP_PROMPT = (
    """You are watching {length:.1f} seconds of a video clip. Answer with one JSON object and nothing else, with exactly these keys:
"action_arc": one or two sentences on what happens from the start to the end,
"camera": how the camera moves (such as static, pan left, push in, handheld),
"mood": two or three words,
"reveal_at": the second where the main thing is revealed, or null if there is none,
"best_in": the second where the best part starts,
"best_out": the second where the best part ends,
"awkward": a list of at most 5 objects {{"at": second, "why": short reason}} for moments that would be awkward to cut on or show, such as a jolt, a blur or a person walking out.
All times are in seconds from the start of this video, between 0 and {length:.1f}. """
    + NEVER_PLACES
)


class Reading(State):
    model_config = ConfigDict(extra="ignore")


class Awkward(Reading):
    at: Seconds
    why: str


class ClipNotes(Reading):
    action_arc: str
    camera: str
    mood: str
    reveal_at: Seconds | None = None
    best_in: Seconds | None
    best_out: Seconds | None
    awkward: list[Awkward] = Field(default_factory=list)


OMIT_NONE: Any = Field(default=None, exclude_if=lambda value: value is None)


class ClipResult(State):
    clip: str
    start: Seconds
    end: Seconds
    watched: bool
    failed: str | None = OMIT_NONE
    dropped: int = 0
    notes: ClipNotes | None = OMIT_NONE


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


def _clip_parts(
    folder: Folder,
    file: File,
    windows: list[tuple[Seconds, Seconds]],
    settings: WatchSettings,
) -> list[Part]:
    assert file.video and file.clip
    size = fit(file.video.width, file.video.height, settings.long_edge)
    proxy = ready_proxy(folder, file)
    return [Part(file.id, proxy, file.clip, a, b, size) for a, b in windows]


def _checked_parts(parts: list[Part]) -> list[Part]:
    if len(parts) > MAX_PARTS:
        raise UserError(
            f"That is {len(parts)} parts, and at most {MAX_PARTS} are watched at once. "
            "Fix: use --start and --end to pick a part"
        )
    return parts


def top_parts(folder: Folder, top: int | None) -> list[Part]:
    settings = folder_settings(folder).watch
    count = settings.top if top is None else top
    files = {file.id: file for file in clips(folder)}
    chosen = [shot for shot in load_shots(folder).shots if shot.file in files][:count]
    if not chosen:
        raise UserError("There are no shots to watch. Fix: pmag analyse")
    parts: list[Part] = []
    for shot in chosen:
        file = files[shot.file]
        windows = _window(
            file, shot.in_ - settings.margin, shot.out + settings.margin, settings
        )
        parts += _clip_parts(folder, file, windows, settings)
    return _checked_parts(parts)


def clip_parts(
    folder: Folder, clip: str, start: Seconds, end: Seconds | None
) -> list[Part]:
    file = clip_file(folder, clip)
    if not file.video:
        raise UserError(f"{clip} is a photo. Fix: pick a video clip")
    settings = folder_settings(folder).watch
    first, last = clamp_range(start, end, file.video.duration, "nothing to watch", clip)
    windows = _window(file, first, last, settings)
    return _checked_parts(_clip_parts(folder, file, windows, settings))


def check_draft(folder: Folder, start: Seconds, end: Seconds | None) -> DraftResult:
    draft = newest_draft(folder)
    first, last = clamp_range(start, end, draft.length, "nothing to watch", "The draft")
    filters = (
        # freezedetect marks a freeze once `d` has passed, so with `d` at the full length
        # one that lasts exactly that long at the end is missed.
        f"freezedetect=n={FROZEN_NOISE_DB}dB:d={HELD_SECONDS - TIME_TOLERANCE},"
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


def _source(watcher: Watcher, settings: WatchSettings) -> str:
    return short_fingerprint(
        [
            watcher.name,
            watcher.version,
            watcher.model.name,
            eyes.model_fingerprint(),
            settings.fps,
            settings.long_edge,
            PROMPT_VERSION,
        ]
    )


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


def _clean_notes(notes: ClipNotes, part: Part, cleaner: Cleaner) -> ClipNotes:
    best_in, best_out = _inside(notes.best_in, part), _inside(notes.best_out, part)
    if best_in is None or best_out is None or best_in >= best_out:
        best_in = best_out = None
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
        reveal_at=_inside(notes.reveal_at, part),
        best_in=best_in,
        best_out=best_out,
        awkward=awkward[:MAX_AWKWARD],
    )


def read_reply(text: str, part: Part) -> ClipResult:
    cleaner = Cleaner()
    notes = ClipNotes.model_validate(_json_object(text))
    notes = _clean_notes(notes, part, cleaner)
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


def _read(part: Part, text: str) -> ClipResult | str:
    try:
        return read_reply(text, part)
    except (ValueError, ValidationError) as error:
        return _failure(error)


def _ask(
    parts: dict[Path, Part], jobs: dict[Path, Job], watcher: Watcher, scratch: Path
) -> dict[Path, ClipResult | str]:
    texts = watcher.watch(list(jobs.values()), scratch)
    return {
        path: _read(parts[path], text) for path, text in zip(jobs, texts, strict=True)
    }


def _watch_new(
    folder: Folder,
    todo: dict[Path, Part],
    watcher: Watcher,
    settings: WatchSettings,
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
                CLIP_PROMPT.format(length=part.length),
                CLIP_MAX_TOKENS,
            )
            for number, (path, part) in enumerate(todo.items())
        }
        replies = _ask(todo, jobs, watcher, scratch)
        retry = {
            path: jobs[path]._replace(
                prompt=jobs[path].prompt + RETRY_PROMPT, temperature=RETRY_TEMPERATURE
            )
            for path, reply in replies.items()
            if isinstance(reply, str)
        }
        if retry:
            replies |= _ask(todo, retry, watcher, scratch)
    return {
        path: reply if not isinstance(reply, str) else _failed(todo[path], reply)
        for path, reply in replies.items()
    }


def _kept(part: Part, path: Path) -> ClipResult:
    return ClipResult.load(path).model_copy(
        update={"clip": part.clip, "watched": False}
    )


def watch_parts(
    folder: Folder, parts: list[Part], watcher: Watcher | None = None
) -> list[ClipResult]:
    watcher = watcher or eyes.chosen_watcher()
    settings = folder_settings(folder).watch
    source = _source(watcher, settings)
    paths = [_cache_path(folder, part, source) for part in parts]
    todo = {
        path: part for path, part in zip(paths, parts, strict=True) if not path.exists()
    }
    fresh = _watch_new(folder, todo, watcher, settings) if todo else {}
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
    if result.notes:
        notes = result.notes
        best = "no best part"
        if notes.best_in is not None and notes.best_out is not None:
            best = f"best {notes.best_in:.2f}-{notes.best_out:.2f} s"
        line += f"{best}, {len(notes.awkward)} awkward: {notes.action_arc}"
    if result.dropped:
        line += f" ({result.dropped} texts dropped)"
    return line[:SUMMARY_CHARACTERS]


def draft_summary(result: DraftResult) -> str:
    held = [f"{each.kind} {each.at:.2f}-{each.until:.2f} s" for each in result.defects]
    found = ", ".join(held) or "no black or frozen pictures"
    return f"draft  {result.start:.2f}-{result.end:.2f} s  {found}"
