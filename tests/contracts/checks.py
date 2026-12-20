import json
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
from helpers import ffmpeg
from typer.testing import CliRunner

from pocketmagpie import effects, moves, transitions
from pocketmagpie.cli import app
from pocketmagpie.toolkit import Registry, Tool
from pocketmagpie.tools import find_tool
from pocketmagpie.transitions.base import cut_frame

EDGE = 64
FPS = 30
CLIP_FRAMES = 30
WINDOW_FRAMES = 12
EFFECT_FROM, EFFECT_TO = 10 / FPS, 20 / FPS
SOURCES = {"a": "testsrc2", "b": "rgbtestsrc"}
ROUNDING = 3
RESAMPLED_EDGE_SHARE = 0.06
# A picture turned by keys is resampled on another canvas than a plain turn, so its edges
# differ by about a pixel, as much as the small square sticker turns between keys.
# tests/test_overlay.py checks the keyed turn with a long bar instead.
RESAMPLED_WHEN_KEYED = {("overlay", "rotation")}
# A key on the glitch rate only moves the chance of a glitch, so tests/effects/test_glitch.py
# checks it over many frames instead.
LEFT_TO_CHANCE = {("glitch", "rate")}
SMALL_SHARE, LARGE_SHARE = 0.25, 0.6


def decode(args: list[str]) -> np.ndarray:
    command = [find_tool("ffmpeg"), "-v", "error", *args]
    command += ["-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    raw = subprocess.run(command, check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, EDGE, EDGE, 3).astype(int)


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


def source(name: str, frames: int = CLIP_FRAMES) -> list[str]:
    size = f"s={EDGE}x{EDGE}:r={FPS}:d={frames / FPS:.6f}"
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


def effect_canvas(cache: Path) -> effects.Canvas:
    return effects.Canvas(
        EDGE, EDGE, FPS, EFFECT_FROM, EFFECT_TO, cache, 0, CLIP_FRAMES, "effect"
    )


def run_effect(filter_text: str) -> np.ndarray:
    chain = f"fps={FPS},format=gbrp,setpts=PTS+0,{filter_text},setpts=PTS-STARTPTS"
    return decode([*source("a"), "-vf", chain])


def keyed_numbers(tool: Tool) -> dict[str, tuple[float, float]]:
    return {
        name: (facts["minimum"], facts["maximum"])
        for name, facts in tool.settings.model_json_schema()["properties"].items()
        if facts.get("keyed") and facts["type"] == "number"
    }


def keyed_run(
    tool: Tool, example: dict[str, Any], on: effects.Canvas, name: str, value: Any
) -> np.ndarray:
    settings = settings_of(tool, example | {name: value})
    return run_effect(tool.make(on, **settings))


def check_key_changes_the_picture_at_its_time(
    tool: Tool, example: dict[str, Any], cache: Path
) -> None:
    on = effect_canvas(cache)
    first, last = effects.covered_frames(on)[0], effects.covered_frames(on)[-1]
    for name, (low, high) in keyed_numbers(tool).items():
        if (tool.settings.__name__, name) in RESAMPLED_WHEN_KEYED | LEFT_TO_CHANCE:
            continue
        small = low + SMALL_SHARE * (high - low)
        large = low + LARGE_SHARE * (high - low)
        keys = [
            {"at": first / FPS, "value": small},
            {"at": last / FPS, "value": large},
        ]
        keyed = keyed_run(tool, example, on, name, keys)
        with_small = keyed_run(tool, example, on, name, small)
        with_large = keyed_run(tool, example, on, name, large)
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
    on = effect_canvas(cache)
    first, last = effects.covered_frames(on)[0], effects.covered_frames(on)[-1]
    for name in keyed_colours(tool):
        keys = [
            {"at": first / FPS, "value": "#ff0000"},
            {"at": last / FPS, "value": "#0000ff"},
        ]
        keyed = keyed_run(tool, example, on, name, keys)
        with_red = keyed_run(tool, example, on, name, still("#ff0000", first, last))
        with_blue = keyed_run(tool, example, on, name, still("#0000ff", first, last))
        assert np.abs(keyed[first] - with_red[first]).max() <= ROUNDING, name
        assert np.abs(keyed[last] - with_blue[last]).max() <= ROUNDING, name
        assert np.abs(keyed[first] - with_blue[first]).max() > ROUNDING, name
        assert np.abs(keyed[last] - with_red[last]).max() > ROUNDING, name


def changed_box(frame: np.ndarray, background: np.ndarray) -> tuple[int, ...]:
    rows, columns = np.where(np.abs(frame - background).max(axis=2) > ROUNDING)
    if not len(rows):
        return ()
    return rows.min(), rows.max(), columns.min(), columns.max()


def check_keyed_constant_equals_the_plain_value(
    tool: Tool, example: dict[str, Any], cache: Path
) -> None:
    on = effect_canvas(cache)
    covered = effects.covered_frames(on)
    background = run_effect("null")
    for name, (low, high) in keyed_numbers(tool).items():
        middle = (low + high) / 2
        keys = [
            {"at": covered[0] / FPS, "value": middle},
            {"at": covered[-1] / FPS, "value": middle},
        ]
        keyed = keyed_run(tool, example, on, name, keys)
        plain = keyed_run(tool, example, on, name, middle)
        for frame in covered:
            assert changed_box(keyed[frame], background[frame]) == changed_box(
                plain[frame], background[frame]
            ), name
            differing = np.abs(keyed[frame] - plain[frame]).max(axis=2) > ROUNDING
            assert differing.mean() <= RESAMPLED_EDGE_SHARE, name


def check_effect_keeps_its_time(tool: Tool, example: dict[str, Any], cache: Path):
    on = effect_canvas(cache)
    changed = run_effect(tool.make(on, **settings_of(tool, example)))
    plain = run_effect("null")
    covered = list(effects.covered_frames(on))
    outside = [n for n in range(CLIP_FRAMES) if n not in covered]
    assert changed.shape == plain.shape == (CLIP_FRAMES, EDGE, EDGE, 3)
    assert np.abs(changed[outside] - plain[outside]).max() <= ROUNDING
    assert np.abs(changed[covered] - plain[covered]).max() > ROUNDING
    kept = cache_state(cache)
    again = run_effect(tool.make(on, **settings_of(tool, example)))
    assert (again == changed).all()
    assert cache_state(cache) == kept


def window_of(cache: Path) -> transitions.Window:
    return transitions.Window(EDGE, EDGE, FPS, WINDOW_FRAMES, cache)


def check_transition_goes_from_one_shot_to_the_next(
    tool: Tool, example: dict[str, Any], cache: Path
) -> None:
    on = window_of(cache)
    graph = tool.make(on, **settings_of(tool, example))
    inputs = [*source("a", WINDOW_FRAMES), *source("b", WINDOW_FRAMES)]
    prefix = "[0:v]format=gbrp,fps=30[a];[1:v]format=gbrp,fps=30[b];"
    frames = decode([*inputs, "-filter_complex", prefix + graph])
    shot_before = decode([*source("a", WINDOW_FRAMES), "-vf", "format=gbrp"])
    next_shot = decode([*source("b", WINDOW_FRAMES), "-vf", "format=gbrp"])
    assert frames.shape == (WINDOW_FRAMES, EDGE, EDGE, 3)
    assert np.abs(frames[0] - shot_before[0]).max() <= ROUNDING
    assert np.abs(frames[-1] - next_shot[-1]).max() <= ROUNDING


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


def transitioned(
    name: str, cache: Path, frames: int = WINDOW_FRAMES, **settings: Any
) -> np.ndarray:
    tool = transitions.TRANSITIONS[name]
    on = transitions.Window(EDGE, EDGE, FPS, frames, cache)
    graph = tool.make(on, **dict(tool.settings.model_validate(settings)))
    inputs = [*source("a", frames), *source("b", frames)]
    prefix = "[0:v]format=gbrp,fps=30[a];[1:v]format=gbrp,fps=30[b];"
    return decode([*inputs, "-filter_complex", prefix + graph]).astype(float)


def shot_frames(name: str) -> np.ndarray:
    return decode([*source(name, WINDOW_FRAMES), "-vf", "format=gbrp"]).astype(float)
