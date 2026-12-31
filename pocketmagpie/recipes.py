import json
import platform
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from functools import cache
from importlib import metadata
from pathlib import Path
from typing import Any, Literal, NamedTuple

import numpy as np
from pydantic import AwareDatetime, Field

from pocketmagpie import effects, making_of
from pocketmagpie import fonts as font_set
from pocketmagpie.analyse import analyse_step
from pocketmagpie.assemble import (
    BY_HAND_COMMAND,
    HISTORY,
    Clip,
    Edit,
    Head,
    Revision,
    assemble_step,
    reel_starts,
    revision_path,
)
from pocketmagpie.collage import Cell
from pocketmagpie.effects import magpie
from pocketmagpie.insets import Inset
from pocketmagpie.presets import h264, presets, unrendered_parts
from pocketmagpie.proxies import clips, proxies_step, proxy_options, proxy_path
from pocketmagpie.scan import File, scan_step
from pocketmagpie.song import song_path, song_step
from pocketmagpie.state import (
    Folder,
    State,
    Step,
    UserError,
    file_hash,
    file_sha256,
    fingerprint,
    locked,
    refuse_claude,
    replace_file,
    short_fingerprint,
)
from pocketmagpie.tools import find_tool, printed_by, run_tool

MISSING = "missing"
SONG_KEY = "audio/song.flac"
CLIPS_KEY = "clips"
COMPARE_PIXELS = 64
COMPARE_SAMPLE_RATE = 16000
RECIPE_VERSION = 1
APPLY_COMMAND = "recipe apply"
CARRIED_COMMANDS = ("assemble", APPLY_COMMAND)
BOUND_SETTINGS = ("hero_shots", "must_include", "exclude", "exclude_clips", "ratings")
CLIP_FIELDS = {
    "file",
    "in_",
    "out",
    "speed",
    "freeze",
    "reverse",
    "crops",
    "shot",
    "zones",
    "making_of",
}
INSET_FIELDS = {"file", "in_", "out"}
VIDEO_NAME = re.compile(
    r"(?P<project>.+)-(?P<format>[a-z0-9_]+)-r(?P<revision>[0-9]+)(?P<letter>[a-z]?)"
    r"(?P<draft>-draft)?-[0-9a-f]{8}"
)


class Kinded(State):
    final: bool

    @property
    def kind(self) -> str:
        return "final" if self.final else "draft"


class Video(Kinded):
    name: str
    path: str
    format: str
    sha256: str
    bytes: int
    made_at: AwareDatetime


class Input(State):
    role: str
    path: str
    sha256: str
    bytes: int


class BoundPart(State):
    part: Literal["clip", "inset", "cell"]
    number: int
    shot: str
    in_: float = Field(alias="in")
    out: float
    speed: Any = 1
    why: str = ""
    reel_from: float
    reel_to: float | None = None


def apply_command(name: str) -> str:
    return f"{APPLY_COMMAND} {name}"


def assemble_command(name: str) -> str:
    return f"assemble --recipe {name}"


class RecipeStep(State):
    number: int
    name: str
    command: str
    actor: str | None = None
    at: AwareDatetime | None = None
    carries_over: bool
    rule: str | None = Field(
        default=None,
        description="What ties this step to the footage it was made on.",
    )
    bound: list[BoundPart] = Field(default_factory=list)
    taken_out: list[str] = Field(default_factory=list)
    details: dict[str, str] = Field(default_factory=dict)


class Environment(State):
    pmag: str
    commit: str | None
    python: str
    os: str
    machine: str
    ffmpeg: str
    ffmpeg_configuration: str
    ffprobe: str
    exiftool: str | None
    encoder: str
    lock: str | None


class Recipe(State):
    version: int = RECIPE_VERSION
    video: Video
    inputs: list[Input]
    steps: list[RecipeStep]
    revision: dict[str, Any]
    presets: dict[str, Any]
    render_fingerprints: dict[str, str]
    environment: Environment
    packages: dict[str, str]
    not_exact: list[str]

    def cut(self) -> Revision:
        return Revision.model_validate(self.revision)


class Known(Kinded):
    name: str
    format: str
    revision: int
    alternative: str


class Comparison(State):
    frames: tuple[int, int]
    picture_difference: float
    sound_difference: float


class Difference(State):
    place: str
    a: Any
    b: Any


def recipes_folder(folder: Folder) -> Path:
    return folder.state / "recipes"


def _hash_cache(folder: Folder) -> Path:
    return folder.state / "cache/hashes.json"


def _cached_hashes(folder: Folder) -> dict[str, Any]:
    try:
        found = json.loads(_hash_cache(folder).read_bytes())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def full_hash(folder: Folder, path: Path) -> str:
    facts = path.stat()
    key, stamp = str(path), [facts.st_size, facts.st_mtime_ns]
    known = _cached_hashes(folder)
    kept = known.get(key)
    if (
        isinstance(kept, list)
        and len(kept) == 3
        and kept[:2] == stamp
        and isinstance(kept[2], str)
    ):
        return kept[2]
    found = "sha256:" + file_sha256(path)
    with locked(folder.state / "stamps/hashes.lock"):
        known = _cached_hashes(folder) | {key: [*stamp, found]}
        replace_file(_hash_cache(folder), json.dumps(known).encode())
    return found


def _tool_output(name: str, *args: str) -> str | None:
    tool = find_tool(name)
    return printed_by(tool, *args) if tool else None


def _first_line(text: str | None) -> str:
    lines = text.splitlines() if text else []
    return lines[0].strip() if lines else MISSING


def _configuration(text: str | None) -> str:
    lines = (text or "").splitlines()
    found = next((line for line in lines if line.startswith("configuration:")), None)
    return short_fingerprint(found) if found else MISSING


def _commit(repo: Path) -> str | None:
    if not (repo / ".git").exists():
        return None
    return (
        printed_by("git", "-C", str(repo), "rev-parse", "HEAD") or ""
    ).strip() or None


def _version() -> str:
    try:
        return metadata.version("pocketmagpie")
    except metadata.PackageNotFoundError:
        return MISSING


@cache
def environment() -> Environment:
    repo = Path(__file__).parents[1]
    ffmpeg = _tool_output("ffmpeg", "-version")
    lock = repo / "uv.lock"
    version = _tool_output("exiftool", "-config", "", "-ver")
    return Environment(
        pmag=_version(),
        commit=_commit(repo),
        python=platform.python_version(),
        os=platform.platform(),
        machine=platform.machine(),
        ffmpeg=_first_line(ffmpeg),
        ffmpeg_configuration=_configuration(ffmpeg),
        ffprobe=_first_line(_tool_output("ffprobe", "-version")),
        exiftool=_first_line(version) if version else None,
        encoder=h264(1, 1)[1],
        lock=file_hash(lock) if lock.is_file() else None,
    )


@cache
def packages() -> dict[str, str]:
    found = {
        each.metadata["Name"]: each.version
        for each in metadata.distributions()
        if each.metadata["Name"]
    }
    return dict(sorted(found.items()))


def _uses_installed_fonts(fonts: Iterable[str], words: Iterable[str]) -> bool:
    may_lack_letters = not all(each.isascii() for each in words)
    return may_lack_letters or any(font_set.name_in_set(each) is None for each in fonts)


def _text_effect_uses_installed_fonts(use: effects.Use) -> bool:
    fonts = (use.settings["font"], *use.settings.get("fonts", ()))
    through = use.settings.get("roll", {}).get("through")
    values = through if isinstance(through, list) else []
    return _uses_installed_fonts(fonts, [use.settings["words"], *values])


def _front_page_uses_installed_fonts(settings: dict[str, Any]) -> bool:
    words = [
        settings["name"],
        *settings["headline"],
        *settings["line"],
        *(each[part] for each in settings["stories"] for part in ("title", "text")),
        *settings["captions"],
    ]
    return _uses_installed_fonts((settings["font"], settings["body_font"]), words)


def not_exact(cut: Revision, where: Environment) -> list[str]:
    found = []
    if where.encoder == "h264_videotoolbox":
        found.append(
            "h264_videotoolbox is not bit-exact: a rebuild matches the pictures "
            "closely, not the bytes."
        )
    if (
        making_of.draws_labels(cut)
        or any(
            use.effect == "text" and _text_effect_uses_installed_fonts(use)
            for use in cut.effects
        )
        or any(
            clip.then.transition == "front_page"
            and _front_page_uses_installed_fonts(clip.then.settings)
            for clip in cut.clips
        )
    ):
        found.append(
            "Text outside the font set, or with letters its font lacks, is drawn "
            "with fonts installed on this computer; another computer can draw it "
            "differently."
        )
    return found


class Changes(NamedTuple):
    rules: list[str]
    parts: list[BoundPart]
    taken_out: list[str]


def _bound(
    part: str, number: int, shown: Clip | Inset | Cell, **reel: Any
) -> BoundPart:
    return BoundPart.model_validate(
        {
            "part": part,
            "number": number,
            "shot": shown.shot,
            "in": shown.in_,
            "out": shown.out,
            "speed": shown.speed,
            **reel,
        }
    )


def _clip_bound(number: int, clip: Clip, reel_from: float) -> BoundPart:
    return _bound(
        "clip",
        number,
        clip,
        why=clip.why,
        reel_from=round(reel_from, 6),
        reel_to=round(reel_from + clip.length, 6),
    )


def _inset_bound(number: int, inset: Inset) -> BoundPart:
    return _bound("inset", number, inset, reel_from=inset.from_, reel_to=inset.to)


def _cell_bound(number: int, cell: Cell) -> BoundPart:
    return _bound("cell", number, cell, reel_from=cell.lands)


def _clip_rule(number: int, clip: Clip) -> str:
    why = clip.why or "no reason given"
    rule = f"clip {number}: {clip.shot} from {clip.in_:g} to {clip.out:g} s, {why}"
    left = [zone.name or f"zone {place}" for place, zone in enumerate(clip.zones, 1)]
    if left:
        rule += f"; zones not carried over: {', '.join(left)}"
    if clip.making_of:
        rule += "; making_of not carried over"
    return rule


def _inset_rule(number: int, inset: Inset) -> str:
    return f"inset {number}: {inset.shot} from {inset.in_:g} to {inset.out:g} s"


def _cell_rule(number: int, cell: Cell) -> str:
    return f"collage cell {number}: {cell.shot} from {cell.in_:g} to {cell.out:g} s"


def all_cells(cut: Revision | None) -> list[Cell]:
    return [cell for each in cut.collages for cell in each.cells] if cut else []


def _part_changes(
    noun: str,
    shown: Sequence[Any],
    before: Sequence[Any],
    fields: set[str],
    describe: Callable[[int, Any], tuple[str, BoundPart]],
) -> Changes:
    changed = [
        describe(number, each)
        for number, each in enumerate(shown, 1)
        if number > len(before)
        or before[number - 1].model_dump(include=fields)
        != each.model_dump(include=fields)
    ]
    gone = [
        f"{noun} {number} is taken out"
        for number in range(len(shown) + 1, len(before) + 1)
    ]
    return Changes(
        [rule for rule, _ in changed] + gone,
        [part for _, part in changed],
        [f"{each[0].upper()}{each[1:]}." for each in gone],
    )


def _clip_change(starts: list[float]) -> Callable[[int, Clip], tuple[str, BoundPart]]:
    def describe(number: int, clip: Clip) -> tuple[str, BoundPart]:
        return _clip_rule(number, clip), _clip_bound(number, clip, starts[number - 1])

    return describe


def inset_change(number: int, inset: Inset) -> tuple[str, BoundPart]:
    return _inset_rule(number, inset), _inset_bound(number, inset)


def cell_change(number: int, cell: Cell) -> tuple[str, BoundPart]:
    return _cell_rule(number, cell), _cell_bound(number, cell)


def _setting_text(value: Any) -> str:
    if isinstance(value, dict):
        return ", ".join(f"{key}: {each}" for key, each in value.items())
    return ", ".join(map(str, value))


def bound_setting_values(cut: Revision) -> dict[str, str]:
    values = {name: getattr(cut.settings, name) for name in BOUND_SETTINGS}
    return {name: _setting_text(value) for name, value in values.items() if value}


def _bound_setting_changes(cut: Revision, parent: Revision) -> list[str]:
    return [
        f"{name}: {_setting_text(getattr(cut.settings, name)) or 'none'}"
        for name in BOUND_SETTINGS
        if getattr(cut.settings, name) != getattr(parent.settings, name)
    ]


def _was_reassembled_by_the_app(cut: Revision, parent: Revision | None) -> bool:
    return (
        parent is not None
        and not cut.command.startswith(("build", BY_HAND_COMMAND))
        and cut.settings != parent.settings
    )


def _changes(cut: Revision, parent: Revision | None) -> Changes:
    if cut.command.startswith(CARRIED_COMMANDS):
        return Changes([], [], [])
    if parent and _was_reassembled_by_the_app(cut, parent):
        return Changes(_bound_setting_changes(cut, parent), [], [])
    clips_before = parent.clips if parent else []
    insets_before = parent.insets if parent else []
    found = [
        _part_changes(
            "clip",
            cut.clips,
            clips_before,
            CLIP_FIELDS,
            _clip_change([start for _, start in reel_starts(cut.clips)]),
        ),
        _part_changes("inset", cut.insets, insets_before, INSET_FIELDS, inset_change),
        _part_changes(
            "collage cell", all_cells(cut), all_cells(parent), INSET_FIELDS, cell_change
        ),
    ]
    return Changes(
        [rule for each in found for rule in each.rules],
        [part for each in found for part in each.parts],
        [text for each in found for text in each.taken_out],
    )


def revisions(folder: Folder, cut: Revision) -> list[Revision]:
    found = [cut]
    while found[-1].parent is not None:
        head = Head(alternative=cut.alternative, revision=found[-1].parent)
        path = revision_path(folder, head)
        if not path.exists():
            break
        found.append(Revision.load(path))
    return found[::-1]


def _edit_time(edits: list[Edit], cut: Revision) -> datetime | None:
    same = [
        edit
        for edit in edits
        if (edit.alternative, edit.revision) == (cut.alternative, cut.revision)
    ]
    return same[-1].at if same else None


def _edit_steps(folder: Folder, cut: Revision, first: int) -> list[RecipeStep]:
    edits = Edit.load_lines(folder.artifacts / HISTORY)
    found: list[RecipeStep] = []
    before = None
    for each in revisions(folder, cut):
        changes = _changes(each, before)
        found.append(
            RecipeStep(
                number=first + len(found),
                name="edit",
                command=each.command,
                actor=each.actor,
                at=_edit_time(edits, each),
                carries_over=not changes.rules,
                rule="; ".join(changes.rules) or None,
                bound=changes.parts,
                taken_out=changes.taken_out,
                details={"revision": f"{each.alternative}{each.revision}"},
            )
        )
        before = each
    return found


def _used_files(folder: Folder, cut: Revision) -> list[File]:
    files = {file.id: file for file in clips(folder)}
    shown: list[Clip | Inset | Cell] = [*cut.clips, *cut.insets, *all_cells(cut)]
    names = dict.fromkeys(each.file for each in shown)
    return [files[name] for name in names if name in files]


def _stamped(folder: Folder, cut: Revision) -> list[RecipeStep]:
    steps: dict[str, Step] = {
        "scan": scan_step(folder),
        "proxies": proxies_step(folder),
        "song": song_step(folder),
        "analyse": analyse_step(folder),
        "assemble": assemble_step(folder),
    }
    used = _used_files(folder, cut)
    found: list[RecipeStep] = []
    for name, step in steps.items():
        if not (stamp := step.stamp()):
            continue
        details = {"stamp inputs": fingerprint(stamp.inputs)}
        if name == "proxies":
            details |= {
                f"options for {file.path}": " ".join(proxy_options(folder, file))
                for file in used
            }
        found.append(
            RecipeStep(
                number=len(found) + 1,
                name=name,
                command=f"pmag {name}",
                actor=stamp.actor,
                at=stamp.ran_at,
                carries_over=True,
                details=details,
            )
        )
    return found


def recipe_steps(folder: Folder, cut: Revision, video: Video) -> list[RecipeStep]:
    found = _stamped(folder, cut)
    found += _edit_steps(folder, cut, len(found) + 1)
    return [
        *found,
        RecipeStep(
            number=len(found) + 1,
            name="render",
            command=f"pmag render --{video.kind}",
            at=datetime.now().astimezone(),
            carries_over=True,
            details={"format": video.format, "encoder": environment().encoder},
        ),
    ]


def missing_proxies(folder: Folder, cut: Revision) -> bool:
    return any(
        not proxy_path(folder, file).exists() for file in _used_files(folder, cut)
    )


def _input(folder: Folder, role: str, path: Path) -> Input:
    try:
        found, size = full_hash(folder, path), path.stat().st_size
    except (OSError, UserError):
        found, size = MISSING, 0
    return Input(
        role=role,
        path=path.relative_to(folder.root).as_posix(),
        sha256=found,
        bytes=size,
    )


def _inputs(folder: Folder, cut: Revision, final: bool) -> list[Input]:
    used = _used_files(folder, cut)
    found = [_input(folder, "original", folder.root / file.path) for file in used]
    if not final:
        found += [
            _input(folder, "proxy", path)
            for file in used
            if (path := proxy_path(folder, file)).exists()
        ]
    if (song := song_path(folder)).exists():
        found.append(_input(folder, "song", song))
    return found


def describes(folder: Folder, video: Path) -> bool:
    path = recipes_folder(folder) / f"{video.stem}.json"
    return path.exists() and Recipe.load(path).video.sha256 == full_hash(folder, video)


def _recorded_presets(folder: Folder, cut: Revision) -> dict[str, Any]:
    found = presets(folder)
    excluded = unrendered_parts(found, cut.settings.formats)
    shown = magpie.shown_uses(cut.effects, found)
    if any(use.effect == magpie.NAME for use in shown):
        del excluded[magpie.NAME]
    return found.model_dump(mode="json", exclude=excluded)


def write(
    folder: Folder,
    cut: Revision,
    name: str,
    video: Path,
    final: bool,
    fingerprints: dict[str, str],
) -> Recipe:
    where = environment()
    made = Video(
        name=video.name,
        path=video.relative_to(folder.root).as_posix(),
        format=name,
        final=final,
        sha256=full_hash(folder, video),
        bytes=video.stat().st_size,
        made_at=datetime.fromtimestamp(video.stat().st_mtime).astimezone(),
    )
    recipe = Recipe(
        video=made,
        inputs=_inputs(folder, cut, final),
        steps=recipe_steps(folder, cut, made),
        revision=cut.model_dump(mode="json", by_alias=True),
        presets=_recorded_presets(folder, cut),
        render_fingerprints=fingerprints,
        environment=where,
        packages=packages(),
        not_exact=not_exact(cut, where),
    )
    recipe.save(recipes_folder(folder) / f"{video.stem}.json")
    return recipe


def _known(name: str) -> Known | None:
    parts = VIDEO_NAME.fullmatch(name.removesuffix(".mp4"))
    if not parts:
        return None
    return Known(
        name=name,
        format=parts["format"],
        revision=int(parts["revision"]),
        alternative=parts["letter"] or "a",
        final=not parts["draft"],
    )


def _outside(folder: Folder, path: Path) -> bool:
    return not path.resolve().is_relative_to(folder.root.resolve())


def _existing(folder: Folder, target: str) -> Path | None:
    for path in (Path(target).expanduser(), folder.root / target):
        if path.is_file():
            return path.absolute()
    return None


def find(folder: Folder, target: str) -> Recipe | Known:
    path = _existing(folder, target)
    if path and _outside(folder, path):
        refuse_claude(
            "Only the user looks at a file outside the folder. "
            "Fix: use the name of a video in the folder, or ask the user to run "
            "the command with the path"
        )
    if path and path.suffix == ".json":
        return Recipe.load(path)
    name = (path or Path(target)).name
    kept = recipes_folder(folder) / f"{Path(name).stem}.json"
    if kept.is_file():
        return Recipe.load(kept)
    if path:
        found = full_hash(folder, path)
        for recipe in list_recipes(folder):
            if recipe.video.sha256 == found:
                return recipe
    if known := _known(name):
        return known
    raise UserError(
        f"{target} is not a video with a recipe. Fix: pmag recipe list, and use a name from it"
    )


def find_recipe(folder: Folder, target: str) -> Recipe:
    found = find(folder, target)
    if isinstance(found, Known):
        raise UserError(
            f"{found.name} has no recipe: it was made before recipes were kept. "
            "Fix: render it again"
        )
    return found


def video_to_compare(folder: Folder, target: str, recipe: Recipe) -> Path:
    path = _existing(folder, target)
    if path and path.suffix != ".json":
        return path
    return folder.root / recipe.video.path


def list_recipes(folder: Folder) -> list[Recipe]:
    found = []
    for path in sorted(recipes_folder(folder).glob("*.json")):
        try:
            found.append(Recipe.load(path))
        except UserError:
            continue
    return sorted(found, key=lambda recipe: recipe.video.made_at, reverse=True)


def _flat(value: object, place: str = "") -> dict[str, object]:
    items: Iterable[tuple[Any, object]]
    if isinstance(value, dict):
        items = value.items()
    elif isinstance(value, list):
        items = enumerate(value)
    else:
        return {place: value}
    found: dict[str, object] = {}
    for key, each in items:
        found |= _flat(each, f"{place}.{key}" if place else str(key))
    return found or {place: value}


def _compare(a: Mapping[str, object], b: Mapping[str, object]) -> list[Difference]:
    return [
        Difference(place=place, a=a.get(place), b=b.get(place))
        for place in sorted(a.keys() | b.keys())
        if a.get(place) != b.get(place)
    ]


def _surroundings(where: Environment, installed: dict[str, str]) -> dict[str, object]:
    return _flat({"environment": where.model_dump(mode="json"), "packages": installed})


def _places(recipe: Recipe) -> dict[str, object]:
    return _flat(
        {
            "inputs": {
                f"{each.role}:{each.path}": each.sha256 for each in recipe.inputs
            },
            "revision": recipe.revision,
            "presets": recipe.presets,
            "render_fingerprints": recipe.render_fingerprints,
        }
    ) | _surroundings(recipe.environment, recipe.packages)


def _step_counts(recipe: Recipe) -> Mapping[str, object]:
    return Counter(f"steps.{step.name}: {step.command}" for step in recipe.steps)


def differences(a: Recipe, b: Recipe) -> list[Difference]:
    return [
        *_compare(_places(a), _places(b)),
        *_compare(_step_counts(a), _step_counts(b)),
    ]


def preset_differences(folder: Folder, recipe: Recipe) -> list[Difference]:
    now = _recorded_presets(folder, recipe.cut())
    return _compare(_flat({"presets": recipe.presets}), _flat({"presets": now}))


def changed_surroundings(recipe: Recipe) -> list[Difference]:
    return _compare(
        _surroundings(recipe.environment, recipe.packages),
        _surroundings(environment(), packages()),
    )


def _input_name(each: Input) -> str:
    if each.role == "song":
        return "the song"
    return f"the {each.role} {each.path}"


def changed_input_names(folder: Folder, inputs: list[Input]) -> list[str]:
    names = []
    for each in inputs:
        path = folder.root / each.path
        if not path.is_file() or full_hash(folder, path) != each.sha256:
            names.append(_input_name(each))
    return names


def _pictures(path: Path, length: float) -> np.ndarray:
    scale = f"scale={COMPARE_PIXELS}:{COMPARE_PIXELS}"
    raw = run_tool(
        "ffmpeg",
        *("-i", path, "-an", "-vf", scale, "-pix_fmt", "gray", "-f", "rawvideo"),
        timeout=60 + 10 * length,
    )
    return np.frombuffer(raw, np.uint8).reshape(-1, COMPARE_PIXELS * COMPARE_PIXELS)


def _sound(path: Path, length: float) -> np.ndarray:
    raw = run_tool(
        "ffmpeg",
        *("-i", path, "-vn", "-ac", "1", "-ar", str(COMPARE_SAMPLE_RATE)),
        *("-f", "f32le"),
        timeout=60 + 10 * length,
    )
    return np.frombuffer(raw, np.float32)


def _picture_difference(a: np.ndarray, b: np.ndarray) -> float:
    both = min(len(a), len(b))
    if not both:
        return 0.0
    gaps = np.abs(a[:both].astype(np.int16) - b[:both].astype(np.int16))
    return float(gaps.mean(axis=1).max())


def _sound_difference(a: np.ndarray, b: np.ndarray) -> float:
    both = min(len(a), len(b))
    return float(np.abs(a[:both] - b[:both]).max()) if both else 0.0


def compare_videos(kept: Path, made: Path, length: float) -> Comparison:
    before, after = _pictures(kept, length), _pictures(made, length)
    return Comparison(
        frames=(len(before), len(after)),
        picture_difference=_picture_difference(before, after),
        sound_difference=_sound_difference(_sound(kept, length), _sound(made, length)),
    )


def _short(sha256: str) -> str:
    return sha256.removeprefix("sha256:")[:12]


def _when(at: datetime | None) -> str:
    return at.astimezone().strftime("%Y-%m-%d %H:%M") if at else "-"


def _step_line(step: RecipeStep) -> str:
    tie = "carries over" if step.carries_over else f"bound to the footage: {step.rule}"
    who = f", {step.actor}" if step.actor else ""
    return f"{step.number}. {step.name}: {step.command}{who}, {_when(step.at)}, {tie}"


def summary(found: Recipe | Known) -> list[str]:
    if isinstance(found, Known):
        cut = f"revision {found.revision}{found.alternative}"
        return [
            f"{found.name} has no recipe: it was made before recipes were kept.",
            f"Its name says: {found.kind}, format {found.format}, {cut}.",
        ]
    video = found.video
    lines = [f"{video.name}: {video.kind}, {video.format}, {_short(video.sha256)}"]
    lines += [_step_line(step) for step in found.steps]
    lines += [
        f"{each.role}: {each.path} {_short(each.sha256)}" for each in found.inputs
    ]
    return lines + [f"Not exact: {sentence}" for sentence in found.not_exact]


def listing_lines(found: list[Recipe]) -> list[str]:
    return [
        f"{each.video.name}  {each.video.format}  "
        f"{each.video.kind}  {_when(each.video.made_at)}"
        for each in found
    ]


def difference_lines(found: list[Difference]) -> list[str]:
    return [f"{each.place}: {each.a} -> {each.b}" for each in found]
