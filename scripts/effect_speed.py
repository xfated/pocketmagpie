import argparse
import json
import os
import resource
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, NamedTuple
from unittest import mock

from pocketmagpie import maps, samples
from pocketmagpie.colour import movie_filter
from pocketmagpie.library import Library
from pocketmagpie.toolkit import Tool
from pocketmagpie.tools import run_tool
from pocketmagpie.transitions import Finished

WIDTH, HEIGHT = 1080, 1920
PLAIN = "a plain clip"
WORK_LIMIT = 3.0
MEMORY_LIMIT = 3.5
MEASURED_FOLDERS = (
    "pocketmagpie/effects/",
    "pocketmagpie/transitions/",
    "pocketmagpie/layers/",
)


class Sample(NamedTuple):
    name: str
    example: int = 0
    moving: bool = False

    def __str__(self) -> str:
        moving = " with every setting moving" if self.moving else ""
        return f"{self.name}, example {self.example + 1}{moving}"


class HigherLimit(NamedTuple):
    times: float
    reason: str


# GitHub's machines have neither the browser nor the fonts that these are drawn with.
MAY_GO_UNMEASURED = {"front_page", "screen", "text"}

HIGHER_WORK_LIMITS = {
    Sample("front_page", 0): HigherLimit(
        6, "a browser sets the page, which is then printed"
    ),
    Sample("front_page", 1): HigherLimit(
        6, "a browser sets the page, which is then printed"
    ),
    Sample("slide", 1): HigherLimit(
        4, "its smear averages 64 copies, and fewer show as edges"
    ),
    Sample("step", 3): HigherLimit(
        9, "smooth makes new pictures between the filmed ones"
    ),
}


class Cost(NamedTuple):
    processor_seconds: float
    memory_gb: float


def _encoded(graph: str, output: Path) -> None:
    run_tool(
        "ffmpeg",
        *("-filter_complex", graph, "-map", "[v]", *samples.ENCODE),
        output=output,
        folder=output.parent,
    )


def _draw_clips(folder: Path) -> None:
    # Without grain a drawn clip is far cheaper to read and write than a filmed one.
    grain = f"scale={WIDTH}:{HEIGHT},noise=alls=12:allf=t,{samples.LIMITED_RANGE}[v]"
    for name, drawn in (("before", samples._sunset), ("next", samples._ripples)):
        graph = f"{drawn(samples.EFFECT_FRAMES)},{grain}"
        _encoded(graph, folder / f"{name}.mp4")
    samples._shots_before(folder)
    run_tool(
        "ffmpeg",
        *("-filter_complex", "testsrc2=s=800x600,format=rgba[v]", "-map", "[v]"),
        *("-frames:v", "1"),
        output=folder / "picture.png",
        folder=folder,
    )


# The shots before a transition are finished videos, so drawing them is no work of its own.
def _shots_drawn_before(clips: Path) -> tuple[Finished, ...]:
    videos = sorted(clips.glob("shot*.mp4"))
    return tuple(
        Finished(video, samples.SHOT_FRAMES if video == videos[-1] else 1)
        for video in videos
    )


def _frames_of(clip: Path, frames: int) -> str:
    return (
        f"{movie_filter(clip)},fps={samples.FPS},trim=end_frame={frames},"
        "setpts=PTS-STARTPTS,format=gbrp"
    )


def _make_plain(folder: Path) -> None:
    graph = f"{samples._sunset(samples.EFFECT_FRAMES)},{samples.LIMITED_RANGE}[v]"
    _encoded(graph, folder / "plain.mp4")


def _keys(first: Any, last: Any) -> list[dict[str, Any]]:
    ends = samples.EFFECT_FRAMES / samples.FPS
    return [{"at": samples.EFFECT_STARTS, "value": first}, {"at": ends, "value": last}]


def _keyed_settings(tool: Tool) -> dict[str, dict[str, Any]]:
    settings = tool.settings.model_json_schema()["properties"]
    return {name: facts for name, facts in settings.items() if facts.get("keyed")}


def _moved(tool: Tool, example: dict[str, Any]) -> dict[str, Any]:
    moved = {}
    for name, facts in _keyed_settings(tool).items():
        if facts["type"] == "string":
            moved[name] = _keys("#ff0000", "#0000ff")
        else:
            low, high = facts["minimum"], facts["maximum"]
            usual = example.get(name, facts.get("default")) or low
            towards = high if usual - low < high - usual else low
            moved[name] = _keys(usual, usual + (towards - usual) / 4)
    return example | moved


def _make(sample: Sample, folder: Path) -> None:
    if sample.name == PLAIN:
        return _make_plain(folder)
    kind, tool = samples._found(sample.name)
    example = tool.examples[sample.example]
    if sample.moving:
        example = _moved(tool, example)
    with maps.made_up_land():
        samples._make(kind, sample.name, example, folder / "made.mp4")


def _processor_seconds() -> float:
    used = [
        resource.getrusage(who)
        for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)
    ]
    return sum(each.ru_utime + each.ru_stime for each in used)


def _most_memory_gb() -> float:
    # macOS counts this in bytes, Linux in kilobytes.
    in_a_gb = 1024**3 if sys.platform == "darwin" else 1024**2
    return resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / in_a_gb


def measure_here(sample: Sample, clips: Path) -> Cost:
    with (
        mock.patch.object(Library, "check", lambda *_: clips / "picture.png"),
        tempfile.TemporaryDirectory(dir=clips) as made,
        mock.patch.multiple(
            samples,
            WIDTH=WIDTH,
            HEIGHT=HEIGHT,
            folder=lambda: Path(made),
            _sunset=lambda frames: _frames_of(clips / "before.mp4", frames),
            _ripples=lambda frames: _frames_of(clips / "next.mp4", frames),
            _shots_before=lambda cache: _shots_drawn_before(clips),
        ),
    ):
        before = _processor_seconds()
        _make(sample, Path(made))
        return Cost(_processor_seconds() - before, _most_memory_gb())


# The memory of finished programs is only known as the most of all of them, so each sample
# gets a process of its own.
def _measured(sample: Sample, clips: Path) -> Cost | str:
    asked = json.dumps([*sample, str(clips)])
    command = [sys.executable, "-m", "scripts.effect_speed", "--measure-here", asked]
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    if done.returncode:
        said = done.stderr.strip().splitlines()
        return said[-1] if said else f"it ended with code {done.returncode}"
    return Cost(*json.loads(done.stdout))


def _limit(sample: Sample) -> float:
    higher = HIGHER_WORK_LIMITS.get(sample)
    return higher.times if higher else WORK_LIMIT


def _times_plain(cost: Cost, plain: Cost) -> tuple[float, float]:
    return (
        cost.processor_seconds / plain.processor_seconds,
        cost.memory_gb / plain.memory_gb,
    )


def too_heavy(sample: Sample, cost: Cost, plain: Cost) -> list[str]:
    work, memory = _times_plain(cost, plain)
    found = []
    if work > _limit(sample):
        found.append(f"{work:.1f} times the work of {PLAIN}, over {_limit(sample):g}")
    if memory > MEMORY_LIMIT:
        found.append(f"{memory:.1f} times the memory of {PLAIN}, over {MEMORY_LIMIT:g}")
    return found


def every_example(names: Iterable[str]) -> list[Sample]:
    wanted = []
    for name in names:
        tool = samples._found(name)[1]
        wanted += [Sample(name, number) for number in range(len(tool.examples))]
        if _keyed_settings(tool):
            wanted.append(Sample(name, moving=True))
    return wanted


def samples_for(changed: Iterable[str]) -> list[Sample]:
    known, names, shared = set(samples.names()), set(), False
    for path in map(Path, changed):
        if not str(path).startswith(MEASURED_FOLDERS):
            continue
        if path.stem in known and path.parent.name != "layers":
            names.add(path.stem)
        else:
            shared = True
    others = sorted(known - names) if shared else []
    return every_example(sorted(names)) + [Sample(name) for name in others]


def _changed_since(base: str) -> list[str]:
    start = subprocess.check_output(["git", "merge-base", base, "HEAD"], text=True)
    names = ["git", "diff", "--name-only", "--diff-filter=d", start.strip()]
    return subprocess.check_output(names, text=True).splitlines()


def _checked_against_plain(wanted: list[Sample]) -> Iterator[tuple[Sample, list[str]]]:
    with tempfile.TemporaryDirectory() as folder:
        clips = Path(folder).resolve()
        _draw_clips(clips)
        plain = _measured(Sample(PLAIN), clips)
        if isinstance(plain, str):
            raise SystemExit(f"{PLAIN} was not measured: {plain}")
        print(f"{PLAIN}: {plain.processor_seconds:.1f} s, {plain.memory_gb:.2f} GB")
        # Each one uses about two processors.
        with ThreadPoolExecutor(max(1, (os.cpu_count() or 1) // 2)) as pool:
            costs = pool.map(lambda sample: _measured(sample, clips), wanted)
            for sample, cost in zip(wanted, costs, strict=True):
                if isinstance(cost, str):
                    print(f"{sample}: not measured: {cost}", flush=True)
                    if sample.name not in MAY_GO_UNMEASURED:
                        yield sample, ["not measured"]
                    continue
                work, memory = _times_plain(cost, plain)
                print(
                    f"{sample}: {work:.1f} times the work, {memory:.1f} the memory",
                    flush=True,
                )
                yield sample, too_heavy(sample, cost, plain)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Measure the work and memory of effects and transitions against a plain clip."
    )
    parser.add_argument(
        "names", nargs="*", help="Left out: all that this branch changed."
    )
    parser.add_argument("--measure-here", help=argparse.SUPPRESS)
    asked = parser.parse_args()
    if asked.measure_here:
        *sample, clips = json.loads(asked.measure_here)
        print(json.dumps(measure_here(Sample(*sample), Path(clips))))
        return
    wanted = (
        every_example(asked.names)
        if asked.names
        else samples_for(_changed_since("origin/main"))
    )
    if not wanted:
        print("No effect or transition changed.")
        return
    heavy = [
        (sample, found) for sample, found in _checked_against_plain(wanted) if found
    ]
    for sample, found in heavy:
        print(f"Too heavy: {sample}: {'; '.join(found)}")
    if heavy:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
