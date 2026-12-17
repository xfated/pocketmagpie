import json
import math
import re
import tempfile
from itertools import pairwise
from pathlib import Path
from typing import Any, Literal, NamedTuple, get_args

from pydantic import ConfigDict, Field, ValidationError, field_validator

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
MAX_DEFECTS = 10
MAX_TEXT_CHARACTERS = 600
SUMMARY_CHARACTERS = 240
CLIP_MAX_TOKENS = 600
DRAFT_MAX_TOKENS = 700
COPY_BITRATE_MBPS = 1
COPY_TIMEOUT_BASE_SECONDS = 60
COPY_TIMEOUT_SECONDS_PER_SECOND = 2
TIME_TOLERANCE = 0.05
RETRY_TEMPERATURE = 0.3
RETRY_PROMPT = " Your last reply was not valid JSON. Reply with only the JSON object."
CODE_FENCE = re.compile(r"```(?:json)?")

DefectKind = Literal[
    "jolt",
    "awkward_cut",
    "unreadable_text",
    "pacing_drop",
    "black_or_frozen",
    "other",
]
DEFECT_KINDS: tuple[DefectKind, ...] = get_args(DefectKind)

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
DRAFT_PROMPT = (
    """You are watching {length:.1f} seconds of a finished reel. Answer with one JSON object and nothing else, with exactly these keys:
"defects": a list of at most 10 objects {{"at": second, "kind": one of jolt, awkward_cut, unreadable_text, pacing_drop, black_or_frozen, other, "why": short reason}},
"pacing": one sentence on how the pace feels.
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


class Defect(Reading):
    at: Seconds
    kind: DefectKind
    why: str

    @field_validator("kind", mode="before")
    @classmethod
    def _known(cls, kind: object) -> object:
        return kind if kind in DEFECT_KINDS else "other"


class Checklist(Reading):
    defects: list[Defect] = Field(default_factory=list)
    pacing: str


OMIT_NONE: Any = Field(default=None, exclude_if=lambda value: value is None)


class Watched(State):
    start: Seconds
    end: Seconds
    watched: bool
    failed: str | None = OMIT_NONE
    dropped: int = 0


class ClipResult(Watched):
    clip: str
    notes: ClipNotes | None = OMIT_NONE


class DraftResult(Watched):
    draft: Literal[True] = True
    checklist: Checklist | None = OMIT_NONE


Result = ClipResult | DraftResult


class Part(NamedTuple):
    key: str
    source: Path
    clip: str | None
    start: Seconds
    end: Seconds
    size: tuple[int, int]

    @property
    def draft(self) -> bool:
        return self.clip is None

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
    assert file.video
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


def draft_parts(folder: Folder, start: Seconds, end: Seconds | None) -> list[Part]:
    settings = folder_settings(folder).watch
    draft = newest_draft(folder)
    first, last = clamp_range(start, end, draft.length, "nothing to watch", "The draft")
    size = fit(draft.size.width, draft.size.height, settings.long_edge)
    return _checked_parts(
        [
            Part(draft.video.stem, draft.video, None, a, b, size)
            for a, b in pieces(first, last, settings.max_seconds)
        ]
    )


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


def _prompt(part: Part) -> str:
    return (DRAFT_PROMPT if part.draft else CLIP_PROMPT).format(length=part.length)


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


def _clean_checklist(found: Checklist, part: Part, cleaner: Cleaner) -> Checklist:
    defects = []
    for each in found.defects:
        at = _inside(each.at, part)
        why = cleaner.text(each.why)
        if at is not None and why:
            defects.append(Defect(at=at, kind=each.kind, why=why))
    return Checklist(defects=defects[:MAX_DEFECTS], pacing=cleaner.text(found.pacing))


def read_reply(text: str, part: Part) -> Result:
    cleaner = Cleaner()
    found = _json_object(text)
    if part.clip is None:
        checklist = _clean_checklist(Checklist.model_validate(found), part, cleaner)
        return DraftResult(
            start=part.start,
            end=part.end,
            watched=True,
            checklist=checklist,
            dropped=cleaner.dropped,
        )
    notes = _clean_notes(ClipNotes.model_validate(found), part, cleaner)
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


def _failed(part: Part, reason: str) -> Result:
    if part.clip is None:
        return DraftResult(start=part.start, end=part.end, watched=True, failed=reason)
    return ClipResult(
        clip=part.clip, start=part.start, end=part.end, watched=True, failed=reason
    )


def _read(part: Part, text: str) -> Result | str:
    try:
        return read_reply(text, part)
    except (ValueError, ValidationError) as error:
        return _failure(error)


def _ask(
    parts: dict[Path, Part], jobs: dict[Path, Job], watcher: Watcher, scratch: Path
) -> dict[Path, Result | str]:
    texts = watcher.watch(list(jobs.values()), scratch)
    return {
        path: _read(parts[path], text) for path, text in zip(jobs, texts, strict=True)
    }


def _watch_new(
    folder: Folder,
    todo: dict[Path, Part],
    watcher: Watcher,
    settings: WatchSettings,
) -> dict[Path, Result]:
    watcher.check_ready()
    work = folder.state / "cache/watch"
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work, prefix="work-") as made:
        scratch = Path(made)
        jobs = {
            path: Job(
                _small_copy(folder, part, settings, scratch, number),
                settings.fps,
                _prompt(part),
                DRAFT_MAX_TOKENS if part.draft else CLIP_MAX_TOKENS,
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


def _kept(part: Part, path: Path) -> Result:
    if part.clip is None:
        return DraftResult.load(path).model_copy(update={"watched": False})
    return ClipResult.load(path).model_copy(
        update={"clip": part.clip, "watched": False}
    )


def watch_parts(
    folder: Folder, parts: list[Part], watcher: Watcher | None = None
) -> list[Result]:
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


def summary(result: Result) -> str:
    what = result.clip if isinstance(result, ClipResult) else "draft"
    line = f"{what}  {result.start:.2f}-{result.end:.2f} s  "
    if result.failed:
        return line + f"failed: {result.failed}"
    if isinstance(result, ClipResult) and result.notes:
        notes = result.notes
        best = "no best part"
        if notes.best_in is not None and notes.best_out is not None:
            best = f"best {notes.best_in:.2f}-{notes.best_out:.2f} s"
        line += f"{best}, {len(notes.awkward)} awkward: {notes.action_arc}"
    if isinstance(result, DraftResult) and result.checklist:
        line += f"{len(result.checklist.defects)} defects: {result.checklist.pacing}"
    if result.dropped:
        line += f" ({result.dropped} texts dropped)"
    return line[:SUMMARY_CHARACTERS]
