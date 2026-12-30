import json
import subprocess
import tempfile
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
from helpers import ffmpeg
from typer.testing import CliRunner

from pocketmagpie import effects, moves, transitions
from pocketmagpie.cli import app
from pocketmagpie.toolkit import Registry, Tool
from pocketmagpie.tools import (
    _again_if_aborted,
    _run,
    ffmpeg_reads_options_from_files,
    find_tool,
)
from pocketmagpie.transitions.base import cut_frame, off_the_frame

EDGE = 64
# ffmpeg 8 on x86 blackens the last columns of gbrp made from yuv at widths such as 54 and 360.
PORTRAIT_WIDTH, PORTRAIT_HEIGHT = EDGE, 112
LEVELS_UNLIKE_EITHER_SHOT = 5
FPS = 30
CLIP_FRAMES = 30
WINDOW_FRAMES = 12
WINDOW_FRAMES_FOR_TIMES_IN_SECONDS = {"open_along_lines": 60}
EFFECT_FROM, EFFECT_TO = 10 / FPS, 20 / FPS
TIMES_LONG_ENOUGH_TO_LAND = {"magpie": (1 / FPS, (CLIP_FRAMES - 1) / FPS)}
KEYED_FROM, KEYED_TO = 3 / FPS, 9 / FPS
KEYED_TIMES_THAT_EXAMPLES_NEED = {"text": (EFFECT_FROM, EFFECT_TO)}
SOURCES = {"a": "testsrc2", "b": "rgbtestsrc"}
ROUNDING = 3
RESAMPLED_EDGE_SHARE = 0.06
# A picture turned by keys is resampled on another canvas than a plain turn, so its edges
# differ by about a pixel, as much as the small square sticker turns between keys.
# tests/test_overlay.py checks the keyed turn with a long bar instead.
# A key on the glitch rate only moves the chance of a glitch, so tests/effects/test_glitch.py
# checks it over many frames instead.
# A key on the flicker strength, dust or scratches can land on a frame where the wobble is
# near zero, the dust is clean or the scratches are thinner than a pixel, so only the check that a key changes the picture skips them:
# tests/effects/test_flicker.py keys them over many frames.
# A mirror turns only its wedges, so tests/effects/test_mirror.py keys the turn.
# A text number is refused unless the words name it: tests/effects/test_text.py keys it.
SKIPPED_SETTINGS = {
    ("overlay", "rotation"),
    ("glitch", "rate"),
    ("text", "number"),
}
SKIPPED_KEY_CHANGES = SKIPPED_SETTINGS | {
    ("flicker", "strength"),
    ("flicker", "dust"),
    ("flicker", "scratches"),
    ("mirror", "turn"),
}
# A roll is refused with a tilt or keyed spacing: tests/effects/test_text.py refuses them.
REFUSED_WITH_A_ROLL = {"tilt_x", "tilt_y", "spacing"}
# An echo has no older copy until its gap has passed, so its keys start later.
FRAMES_BEFORE_A_CHANGE_SHOWS = {"echo": 3}
SMALL_SHARE, LARGE_SHARE = 0.25, 0.6
UNSEEN_STEP = 10
# One test runs per core. Measured with -n 4 on 4 cores: the effect contracts took
# 64 test-seconds with ffmpeg's own threads and 49 with one thread each.
SINGLE_THREAD = [
    "-threads",
    "1",
    "-filter_threads",
    "1",
    "-filter_complex_threads",
    "1",
]


def rgb_frames(
    args: list[str],
    width: int,
    height: int,
    frames: int | None = None,
    *,
    fed: bytes | None = None,
) -> np.ndarray:
    limit = [] if frames is None else ["-frames:v", str(frames)]
    command = [find_tool("ffmpeg"), "-v", "error", *args, *limit]
    command += ["-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    raw = subprocess.run(command, check=True, capture_output=True, input=fed).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3)


def decode(
    args: list[str],
    script: str | None = None,
    width: int = EDGE,
    height: int = EDGE,
) -> np.ndarray:
    fed = None if script is None else script.encode()
    return rgb_frames([*SINGLE_THREAD, *args], width, height, fed=fed).astype(int)


def drawn(
    uses: list[moves.Use], source_args: list[str] | None = None
) -> tuple[np.ndarray, tuple[int, int]]:
    size, stage = moves.stage(uses, (EDGE, EDGE), [EDGE, EDGE], FPS, 0)
    frames = decode([*(source_args or source("a")), "-vf", f"format=gbrp,{stage}"])
    return frames, size


def decode_gray(value: str, frames: int) -> list[int]:
    size = f"s=1x1:r={FPS}:d={frames / FPS:.6f}"
    graph = f"nullsrc={size},format=gbrp,geq=r='{value}':g='{value}':b='{value}'"
    command = [find_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", graph]
    command += ["-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    raw = subprocess.run(command, check=True, capture_output=True).stdout
    return list(raw[::3])


def source(
    name: str, frames: int = CLIP_FRAMES, width: int = EDGE, height: int = EDGE
) -> list[str]:
    size = f"s={width}x{height}:r={FPS}:d={frames / FPS:.6f}"
    return ["-f", "lavfi", "-i", f"{SOURCES[name]}={size}"]


def listing(command: str, key: str) -> dict[str, str]:
    result = CliRunner().invoke(app, [command, "--json"])
    return json.loads(result.stdout)[key]


def check_listed_and_described(
    command: str, key: str, registry: Registry, name: str
) -> None:
    tool = registry[name]
    assert listing(command, key)[name] == tool.description != ""
    for setting, facts in tool.settings.model_json_schema()["properties"].items():
        assert facts.get("description"), f"{name}.{setting} has no description"
    assert tool.examples and tool.version >= 1


def check_examples_are_valid_and_stable(tool: Tool) -> None:
    for example in tool.examples:
        saved = tool.settings.model_validate(example).model_dump(mode="json")
        assert tool.settings.model_validate(saved).model_dump(mode="json") == saved


def settings_of(tool: Tool, example: dict[str, Any]) -> dict[str, Any]:
    return dict(tool.settings.model_validate(example))


def cache_state(cache: Path) -> dict[str, int]:
    return {str(path): path.stat().st_mtime_ns for path in sorted(cache.rglob("*"))}


def effect_canvas(cache: Path, name: str = "") -> effects.Canvas:
    start, end = TIMES_LONG_ENOUGH_TO_LAND.get(name, (EFFECT_FROM, EFFECT_TO))
    return effects.Canvas(EDGE, EDGE, FPS, start, end, cache, 0, CLIP_FRAMES, "effect")


def run_effect(filter_text: str, frames: int = CLIP_FRAMES) -> np.ndarray:
    if filter_text == "null" and frames == CLIP_FRAMES:
        return untouched_clip()
    return decode_effect(filter_text, frames)


def run_effects(filter_texts: list[str], frames: int) -> list[np.ndarray]:
    chains = [effect_chain(filter_text) for filter_text in filter_texts]
    return run_chains(source("a"), chains, frames)


def run_chains(
    source_args: list[str], chains: list[str], frames: int
) -> list[np.ndarray]:
    """One ffmpeg for all of them, because starting it costs more than a clip of effect."""

    def draw() -> list[np.ndarray]:
        with tempfile.TemporaryDirectory() as work:
            command = [find_tool("ffmpeg"), "-v", "error", *SINGLE_THREAD, *source_args]
            paths = [Path(work) / f"{number}.raw" for number in range(len(chains))]
            for chain, path in zip(chains, paths, strict=True):
                command += ["-vf", chain, "-frames:v", str(frames)]
                command += ["-fps_mode", "passthrough", "-pix_fmt", "rgb24"]
                command += ["-f", "rawvideo", str(path)]
            _run("ffmpeg", command, timeout=60)
            return [
                np.frombuffer(path.read_bytes(), np.uint8)
                .reshape(-1, EDGE, EDGE, 3)
                .astype(int)
                for path in paths
            ]

    return _again_if_aborted(draw)


def effect_chain(filter_text: str) -> str:
    return f"fps={FPS},format=gbrp,setpts=PTS+0,{filter_text},setpts=PTS-STARTPTS"


def decode_effect(
    filter_text: str, frames: int, width: int = EDGE, height: int = EDGE
) -> np.ndarray:
    args = [*source("a", width=width, height=height), "-vf", effect_chain(filter_text)]
    return decode([*args, "-frames:v", str(frames)], width=width, height=height)


@cache
def untouched_clip(width: int = EDGE, height: int = EDGE) -> np.ndarray:
    clip = decode_effect("null", CLIP_FRAMES, width, height)
    clip.flags.writeable = False
    return clip


def keyed_canvas(tool: Tool, cache: Path) -> effects.Canvas:
    start, end = KEYED_TIMES_THAT_EXAMPLES_NEED.get(
        tool.settings.__name__, (KEYED_FROM, KEYED_TO)
    )
    return effect_canvas(cache)._replace(start=start, end=end)


def portrait_source(name: str, frames: int) -> list[str]:
    return source(name, frames, PORTRAIT_WIDTH, PORTRAIT_HEIGHT)


def frames_through(on: effects.Canvas) -> int:
    return effects.covered_frames(on)[-1] + 1


def keyed_numbers(tool: Tool) -> dict[str, tuple[float, float]]:
    return {
        name: (facts["minimum"], facts["maximum"])
        for name, facts in tool.settings.model_json_schema()["properties"].items()
        if facts.get("keyed") and facts["type"] == "number"
    }


def keyed_runs(
    tool: Tool,
    example: dict[str, Any],
    on: effects.Canvas,
    changes: list[tuple[str, Any]],
) -> list[np.ndarray]:
    texts = [
        tool.make(on, **settings_of(tool, example | {name: value}))
        for name, value in changes
    ]
    return run_effects(texts, frames_through(on))


def check_key_changes_the_picture_at_its_time(
    tool: Tool, example: dict[str, Any], cache: Path
) -> None:
    on = keyed_canvas(tool, cache)
    wait = FRAMES_BEFORE_A_CHANGE_SHOWS.get(tool.settings.__name__, 0)
    first = effects.covered_frames(on)[wait]
    last = effects.covered_frames(on)[-1]
    names = [
        name
        for name in keyed_numbers(tool)
        if (tool.settings.__name__, name) not in SKIPPED_KEY_CHANGES
    ]
    if not names:
        return
    changes = []
    for name in names:
        low, high = keyed_numbers(tool)[name]
        small = low + SMALL_SHARE * (high - low)
        large = low + LARGE_SHARE * (high - low)
        keys = [
            {"at": first / FPS, "value": small},
            {"at": last / FPS, "value": large},
        ]
        changes += [(name, keys), (name, small), (name, large)]
    runs = iter(keyed_runs(tool, example, on, changes))
    for name in names:
        keyed, with_small, with_large = next(runs), next(runs), next(runs)
        for frame, same, other in [
            (first, with_small, with_large),
            (last, with_large, with_small),
        ]:
            assert np.abs(keyed[frame] - same[frame]).max() <= ROUNDING, name
            assert np.abs(keyed[frame] - other[frame]).max() > ROUNDING, name


def still(colour: str, first: int, last: int) -> list[dict[str, Any]]:
    return [{"at": first / FPS, "value": colour}, {"at": last / FPS, "value": colour}]


def keyed_colours(tool: Tool) -> list[str]:
    return [
        name
        for name, facts in tool.settings.model_json_schema()["properties"].items()
        if facts.get("keyed") and facts["type"] == "string"
    ]


def check_colour_keys_change_the_colour_at_their_time(
    tool: Tool, example: dict[str, Any], cache: Path
) -> None:
    on = keyed_canvas(tool, cache)
    first, last = effects.covered_frames(on)[0], effects.covered_frames(on)[-1]
    names = keyed_colours(tool)
    keys = [
        {"at": first / FPS, "value": "#ff0000"},
        {"at": last / FPS, "value": "#0000ff"},
    ]
    changes = []
    for name in names:
        changes += [
            (name, keys),
            (name, still("#ff0000", first, last)),
            (name, still("#0000ff", first, last)),
        ]
    runs = iter(keyed_runs(tool, example, on, changes))
    for name in names:
        keyed, with_red, with_blue = next(runs), next(runs), next(runs)
        assert np.abs(keyed[first] - with_red[first]).max() <= ROUNDING, name
        assert np.abs(keyed[last] - with_blue[last]).max() <= ROUNDING, name
        assert np.abs(keyed[first] - with_blue[first]).max() > ROUNDING, name
        assert np.abs(keyed[last] - with_red[last]).max() > ROUNDING, name


def changed_box(frame: np.ndarray, background: np.ndarray) -> tuple[int, ...] | None:
    rows, columns = np.where(np.abs(frame - background).max(axis=2) > ROUNDING)
    if not len(rows):
        return None
    return rows.min(), rows.max(), columns.min(), columns.max()


def constant_keys(covered: list[int], value: float) -> list[dict[str, Any]]:
    return [
        {"at": covered[0] / FPS, "value": value},
        {"at": covered[-1] / FPS, "value": value},
    ]


def keyed_constant_matches_plain(
    keyed: np.ndarray, plain: np.ndarray, covered: list[int]
) -> bool:
    background = run_effect("null")
    for frame in covered:
        if changed_box(keyed[frame], background[frame]) != changed_box(
            plain[frame], background[frame]
        ):
            return False
        differing = np.abs(keyed[frame] - plain[frame]).max(axis=2) > ROUNDING
        if differing.mean() > RESAMPLED_EDGE_SHARE:
            return False
    return True


def numbers_that_can_stay_keyed(
    tool: Tool, example: dict[str, Any]
) -> dict[str, tuple[float, float]]:
    return {
        name: span
        for name, span in keyed_numbers(tool).items()
        if (tool.settings.__name__, name) not in SKIPPED_SETTINGS
        and not ("roll" in example and name in REFUSED_WITH_A_ROLL)
    }


def check_keyed_constant_equals_the_plain_value(
    tool: Tool, example: dict[str, Any], cache: Path
) -> None:
    on = keyed_canvas(tool, cache)
    covered = list(effects.covered_frames(on))
    spans = numbers_that_can_stay_keyed(tool, example)
    middles = {name: sum(span) / 2 for name, span in spans.items()}
    changes = []
    for name, middle in middles.items():
        changes += [(name, constant_keys(covered, middle)), (name, middle)]
    runs = iter(keyed_runs(tool, example, on, changes))
    for name in middles:
        keyed, plain = next(runs), next(runs)
        assert keyed_constant_matches_plain(keyed, plain, covered), name


def check_keyed_constants_together_equal_the_plain_values(
    tool: Tool, example: dict[str, Any], cache: Path
) -> None:
    on = keyed_canvas(tool, cache)
    covered = list(effects.covered_frames(on))
    spans = numbers_that_can_stay_keyed(tool, example)
    apart = {
        name: low + (high - low) * (0.4 + 0.05 * (number % 5))
        for number, (name, (low, high)) in enumerate(spans.items())
    }
    keys = {name: constant_keys(covered, value) for name, value in apart.items()}
    texts = [
        tool.make(on, **settings_of(tool, example | given)) for given in (keys, apart)
    ]
    keyed, plain = run_effects(texts, frames_through(on))
    untouched = run_effect("null")
    assert np.abs(plain[covered] - untouched[covered]).max() > ROUNDING, "draws nothing"
    assert keyed_constant_matches_plain(keyed, plain, covered), [*apart]


def check_effect_keeps_its_time(tool: Tool, example: dict[str, Any], cache: Path):
    on = effect_canvas(cache, tool.settings.__name__)._replace(
        width=PORTRAIT_WIDTH, height=PORTRAIT_HEIGHT
    )
    size = (PORTRAIT_WIDTH, PORTRAIT_HEIGHT)
    text = tool.make(on, **settings_of(tool, example))
    changed = decode_effect(text, CLIP_FRAMES, *size)
    plain = untouched_clip(*size)
    covered = list(effects.covered_frames(on))
    outside = [n for n in range(CLIP_FRAMES) if n not in covered]
    assert changed.shape == (CLIP_FRAMES, PORTRAIT_HEIGHT, PORTRAIT_WIDTH, 3)
    assert plain.shape == changed.shape
    assert np.abs(changed[outside] - plain[outside]).max() <= ROUNDING
    assert np.abs(changed[covered] - plain[covered]).max() > ROUNDING
    kept = cache_state(cache)
    text = tool.make(on, **settings_of(tool, example))
    again = decode_effect(text, CLIP_FRAMES, *size)
    assert (again == changed).all()
    assert cache_state(cache) == kept


def window_of(cache: Path) -> transitions.Window:
    return transitions.Window(EDGE, EDGE, FPS, WINDOW_FRAMES, cache)


def finished_portrait_shots(
    count: int, cache: Path
) -> tuple[transitions.Finished, ...]:
    cache.mkdir(parents=True, exist_ok=True)
    video = cache / "shot.mp4"
    ffmpeg(*portrait_source("a", WINDOW_FRAMES), video)
    return (transitions.Finished(video, WINDOW_FRAMES),) * count


def check_transition_goes_from_one_shot_to_the_next(
    tool: Tool, example: dict[str, Any], cache: Path
) -> None:
    needed = tool.extra["shots_needed"]
    shots = finished_portrait_shots(needed, cache) if needed > 1 else ()
    window_frames = WINDOW_FRAMES_FOR_TIMES_IN_SECONDS.get(
        tool.make.__name__, WINDOW_FRAMES
    )
    on = window_of(cache)._replace(
        width=PORTRAIT_WIDTH,
        height=PORTRAIT_HEIGHT,
        shots_up_to_here=shots,
        frames=window_frames,
    )
    graph = tool.make(on, **settings_of(tool, example))
    sources = [portrait_source(name, window_frames) for name in ("a", "b")]
    prefix = "[0:v]format=gbrp,fps=30[a];[1:v]format=gbrp,fps=30[b];"
    size = {"width": PORTRAIT_WIDTH, "height": PORTRAIT_HEIGHT}
    inputs = [*sources[0], *sources[1], "-filter_complex", prefix + graph]
    frames = decode(inputs, **size)
    shot_before, next_shot = (
        decode([*each, "-vf", "format=gbrp"], **size) for each in sources
    )
    assert frames.shape == (window_frames, PORTRAIT_HEIGHT, PORTRAIT_WIDTH, 3)
    assert np.abs(frames[0] - shot_before[0]).max() <= ROUNDING
    assert np.abs(frames[-1] - next_shot[-1]).max() <= ROUNDING
    if tool.make.__name__ != "cut":
        apart = [
            np.abs(frames - shot).mean(axis=(1, 2, 3))
            for shot in (shot_before, next_shot)
        ]
        unlike_both = np.minimum(*apart)
        times_in_seconds = tool.make.__name__ in WINDOW_FRAMES_FOR_TIMES_IN_SECONDS
        seen = (
            unlike_both.max() if times_in_seconds else unlike_both[window_frames // 2]
        )
        assert seen > LEVELS_UNLIKE_EITHER_SHOT, "only shows the shots"


def check_transition_without_overlap_reads_no_spare_footage(
    tool: Tool, example: dict[str, Any], cache: Path
) -> None:
    on = window_of(cache)
    graph = tool.make(on, **settings_of(tool, example))
    here = cut_frame(on.frames)

    def poisoned(colour: str) -> np.ndarray:
        size = f"s={EDGE}x{EDGE}:r={FPS}"
        paint = f"color=c={colour}:{size},format=gbrp"
        keep_a = f"trim=end_frame={here},setpts=PTS-STARTPTS"
        keep_b = f"trim=start_frame={here},setpts=PTS-STARTPTS"
        spare_a = f"{paint},trim=end_frame={on.frames - here},setpts=PTS-STARTPTS"
        spare_b = f"{paint},trim=end_frame={here},setpts=PTS-STARTPTS"
        chains = [
            f"[0:v]format=gbrp,fps={FPS},{keep_a}[a1];{spare_a}[a2]",
            "[a1][a2]concat=n=2:v=1:a=0[a]",
            f"{spare_b}[b1];[1:v]format=gbrp,fps={FPS},{keep_b}[b2]",
            "[b1][b2]concat=n=2:v=1:a=0[b]",
        ]
        inputs = [*source("a", WINDOW_FRAMES), *source("b", WINDOW_FRAMES)]
        return decode([*inputs, "-filter_complex", ";".join([*chains, graph])])

    assert (poisoned("magenta") == poisoned("lime")).all()


def check_matte_opens_from_black_to_white(
    tool: Tool, example: dict[str, Any], cache: Path
) -> None:
    graph = tool.make(window_of(cache), **settings_of(tool, example))
    frames = decode(["-filter_complex", graph])
    assert frames.shape == (WINDOW_FRAMES, EDGE, EDGE, 3)
    assert frames[0].max() <= ROUNDING and frames[-1].min() >= 255 - ROUNDING
    assert (frames[..., 0] == frames[..., 1]).all()
    assert (frames[..., 0] == frames[..., 2]).all()


def make_picture(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg("-f", "lavfi", "-i", "color=red:s=16x16", "-frames:v", "1", path)


def graph_from_stdin() -> list[str]:
    from_file = ffmpeg_reads_options_from_files()
    return ["-/filter_complex" if from_file else "-filter_complex_script", "/dev/stdin"]


def transitioned(
    name: str, cache: Path, frames: int = WINDOW_FRAMES, **settings: Any
) -> np.ndarray:
    tool = transitions.TRANSITIONS[name]
    on = transitions.Window(EDGE, EDGE, FPS, frames, cache)
    graph = tool.make(on, **dict(tool.settings.model_validate(settings)))
    inputs = [*source("a", frames), *source("b", frames)]
    prefix = "[0:v]format=gbrp,fps=30[a];[1:v]format=gbrp,fps=30[b];"
    return decode([*inputs, *graph_from_stdin()], prefix + graph).astype(float)


def shot_frames(name: str) -> np.ndarray:
    return decode([*source(name, WINDOW_FRAMES), "-vf", "format=gbrp"]).astype(float)


def two_colour_frames(
    graph: str,
    width: int,
    height: int,
    frames: int,
    colours: tuple[str, str] = ("red", "blue"),
    chains: tuple[str, str] = ("format=gbrp", "format=gbrp"),
) -> np.ndarray:
    solid = f"s={width}x{height}:r={FPS}:d={frames / FPS:.6f}"
    command = []
    for colour in colours:
        command += ["-f", "lavfi", "-i", f"color={colour}:{solid}"]
    command += graph_from_stdin()
    script = f"[0:v]{chains[0]}[a];[1:v]{chains[1]}[b];{graph}".encode()
    return rgb_frames(command, width, height, frames, fed=script).astype(int)


def biggest_jump(frame: np.ndarray) -> int:
    return max(np.abs(np.diff(frame, axis=axis)).max() for axis in (0, 1))


def along_a_down_right_angle(side: int, angle: float) -> np.ndarray:
    centres = (np.arange(side) + 0.5) / side
    along = centres[None, :].repeat(side, axis=0)
    down = off_the_frame(angle)[1]
    if down:
        along = np.minimum(along, centres[:, None] / down)
    return along
