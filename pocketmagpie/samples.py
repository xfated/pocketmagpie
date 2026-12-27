import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any

from pocketmagpie import effects, maps, mattes, transitions
from pocketmagpie.pictures import pictures
from pocketmagpie.render import timed
from pocketmagpie.state import Seconds, UserError, locked, tilde
from pocketmagpie.toolkit import Registry, Tool
from pocketmagpie.tools import run_tool

RECIPE_VERSION = 1
HEIGHT = 480
WIDTH = HEIGHT * 9 // 16
FPS = 30
EFFECT_FRAMES = 60
EFFECT_STARTS: Seconds = 0.5
WINDOW_FRAMES = 24
SHOT_FRAMES = 15
MAKING_SECONDS = 180
HASH_LENGTH = 12
# In ffmpeg 8 a full-range grey layer makes the whole picture full range.
LIMITED_RANGE = "scale=out_range=tv,format=yuv420p"
KINDS: dict[str, Registry] = {
    "transition": transitions.TRANSITIONS,
    "effect": effects.EFFECTS,
}
ENCODE = [
    *("-c:v", "libx264", "-crf", "18", "-preset", "veryfast"),
    *("-pix_fmt", "yuv420p", "-movflags", "+faststart"),
]
# ffmpeg 8 makes full-range video when a drawn grey picture was mixed in.
LIMITED_RANGE = "scale=out_range=tv,format=yuv420p"


def folder() -> Path:
    return Path.home() / ".pocketmagpie/samples"


def _lock() -> Path:
    return folder().with_name("samples.lock")


def _sunset(frames: int) -> str:
    sun = "lt(hypot(X-W/2-W*0.05*sin(T*2),Y-H*0.4),W*0.26)"
    bands = "gt(Y,H*0.355)*lt(mod(Y,H*0.027),(Y-H*0.355)*0.11)"
    hills = "gt(Y,H*0.69+H*0.03*sin(X*15/W)+H*0.02*sin(X*38/W))"

    def channel(name: str, sun_level: int) -> str:
        return (
            f"{name}='if({sun},if({bands},{name}(X,Y),{sun_level}),"
            f"if({hills},{name}(X,Y)*0.18,{name}(X,Y)))'"
        )

    colours = "c0=0x1b1340:c1=0xd9455f:c2=0xf7a541:c3=0x1b1340"
    return (
        f"gradients=s={WIDTH}x{HEIGHT}:r={FPS}:d={frames / FPS:.6f}:{colours}"
        f":x0={WIDTH // 2}:y0=0:x1={WIDTH // 2}:y1={HEIGHT}"
        ":nb_colors=4:speed=0.005:seed=1,"
        f"format=gbrp,geq={channel('r', 255)}:{channel('g', 232)}:{channel('b', 160)}"
    )


def _ripples(frames: int) -> str:
    centre = "hypot(X-W/2-W*0.11*sin(T*1.5),Y-H/2-H*0.04*cos(T*1.2))"
    ring = f"lt(abs(mod({centre},W*0.24)-W*0.12),W*0.011)"

    def channel(name: str) -> str:
        shaded = f"{name}(X,Y)*(1+0.12*sin((X+Y)*47/(W+H)+T*2))"
        return f"{name}='clip({shaded}+if({ring},90,0),0,255)'"

    colours = "c0=0x06283d:c1=0x1b98a8:c2=0x8e5fc4:c3=0xf08cb4"
    return (
        f"gradients=s={WIDTH}x{HEIGHT}:r={FPS}:d={frames / FPS:.6f}:{colours}"
        f":x0=0:y0=0:x1={WIDTH}:y1={HEIGHT}:nb_colors=4:speed=0.005:seed=1,"
        f"format=gbrp,geq={channel('r')}:{channel('g')}:{channel('b')}"
    )


def names() -> list[str]:
    return sorted(name for registry in KINDS.values() for name in registry)


def listed() -> list[dict[str, str]]:
    return [
        {"name": name, "kind": kind, "description": tool.description}
        for kind, registry in KINDS.items()
        for name, tool in sorted(registry.items())
    ]


def _found(name: str) -> tuple[str, Tool]:
    for kind, registry in KINDS.items():
        if name in registry:
            return kind, registry[name]
    raise UserError(
        f"There is no built-in effect or transition called {name}. "
        f"Fix: choose from {', '.join(names())}"
    )


def _with_a_picture(name: str, kind: str, example: dict[str, Any]) -> dict[str, Any]:
    wanted = effects.picture_of(name, example) if kind == "effect" else None
    if wanted is None or pictures.path(wanted):
        return example
    if not (kept := pictures.names()):
        raise UserError(
            f"The {name} sample needs a picture and none is kept. "
            "Fix: pmag pictures add <file>"
        )
    return example | {"picture": kept[0]}


def _use_of(
    name: str, example: dict[str, Any], start: float, end: float
) -> dict[str, Any]:
    return {"effect": name, "from": start, "to": end, "settings": example}


def _versions(kind: str, name: str, example: dict[str, Any]) -> dict[str, str]:
    if kind == "effect":
        return effects.used_hashes(
            [effects.Use.model_validate(_use_of(name, example, 0, 1))]
        )
    matte = example.get("matte")
    return mattes.used_versions([matte["matte"]]) if matte else {}


def _file(name: str, tool: Tool, kind: str, example: dict[str, Any]) -> Path:
    recipe = [RECIPE_VERSION, kind, name, tool.version, example]
    text = json.dumps([*recipe, _versions(kind, name, example)], sort_keys=True)
    made = hashlib.sha256(text.encode()).hexdigest()[:HASH_LENGTH]
    return folder() / f"{name}-{made}.mp4"


def _effect_graph(name: str, example: dict[str, Any], cache: Path) -> str:
    use = effects.Use.model_validate(
        _use_of(name, example, EFFECT_STARTS, EFFECT_FRAMES / FPS)
    )
    on = effects.Canvas(
        WIDTH, HEIGHT, FPS, use.from_, use.to, cache, 0, EFFECT_FRAMES, "effect"
    )
    return (
        f"{_sunset(EFFECT_FRAMES)},fps={FPS},"
        f"{timed(0, [effects.filters(use, on)])},{LIMITED_RANGE}[v]"
    )


def _shots_before(cache: Path) -> tuple[transitions.Finished, ...]:
    drawn = [_ripples(1), f"{_sunset(1)},hue=h=90", f"{_ripples(1)},hue=h=180"]
    shots = []
    for number, picture in enumerate([*drawn, _sunset(SHOT_FRAMES)]):
        made = cache / f"shot{number}.mp4"
        chain = ("-filter_complex", f"{picture},{LIMITED_RANGE}[v]", "-map", "[v]")
        run_tool("ffmpeg", *chain, *ENCODE, output=made, folder=cache)
        frames = SHOT_FRAMES if number == len(drawn) else 1
        shots.append(transitions.Finished(made, frames))
    return tuple(shots)


def _transition_graph(name: str, example: dict[str, Any], cache: Path) -> str:
    shown = _shots_before(cache) if transitions.shots_needed(name) > 1 else ()
    on = transitions.Window(
        WIDTH, HEIGHT, FPS, WINDOW_FRAMES, cache, shots_up_to_here=shown
    )
    middle = transitions.graph(transitions.Then(transition=name, settings=example), on)
    return ";".join(
        [
            f"{_sunset(SHOT_FRAMES + WINDOW_FRAMES)},fps={FPS},split=2[first_head][first_rest]",
            f"[first_head]trim=end_frame={SHOT_FRAMES},setpts=PTS-STARTPTS[before]",
            f"[first_rest]trim=start_frame={SHOT_FRAMES},setpts=PTS-STARTPTS[a]",
            f"{_ripples(WINDOW_FRAMES + SHOT_FRAMES)},fps={FPS},split=2[next_head][next_rest]",
            f"[next_head]trim=end_frame={WINDOW_FRAMES},setpts=PTS-STARTPTS[b]",
            f"[next_rest]trim=start_frame={WINDOW_FRAMES},setpts=PTS-STARTPTS[after]",
            f"{middle},fps={FPS}[window]",
            f"[before][window][after]concat=n=3:v=1:a=0,{LIMITED_RANGE}[v]",
        ]
    )


def _make(kind: str, name: str, example: dict[str, Any], target: Path) -> None:
    graph = _effect_graph if kind == "effect" else _transition_graph
    frames = EFFECT_FRAMES if kind == "effect" else 2 * SHOT_FRAMES + WINDOW_FRAMES
    with tempfile.TemporaryDirectory(prefix=".partial-", dir=folder()) as cache:
        run_tool(
            "ffmpeg",
            *("-filter_complex", graph(name, example, Path(cache).resolve())),
            *("-map", "[v]", "-an", *ENCODE, "-frames:v", str(frames)),
            output=target,
            folder=folder(),
            timeout=MAKING_SECONDS,
        )


def _drop_older(name: str, kept: Path) -> None:
    for path in folder().glob(f"{name}-*.mp4"):
        if path != kept:
            path.unlink()


@maps.made_up_land()
def sample(name: str) -> Path:
    kind, tool = _found(name)
    if folder().resolve() != Path.home().resolve() / ".pocketmagpie/samples":
        raise UserError(
            f"{tilde(folder())} is or is inside a link. Fix: remove the link, so that "
            "~/.pocketmagpie is a normal folder"
        )
    example = _with_a_picture(name, kind, tool.examples[0])
    target = _file(name, tool, kind, example)
    if not target.is_symlink() and target.is_file():
        return target
    folder().mkdir(parents=True, exist_ok=True)
    with locked(_lock(), MAKING_SECONDS):
        if target.is_symlink():
            target.unlink()
        if not target.is_file():
            _make(kind, name, example, target)
            _drop_older(name, target)
    return target
