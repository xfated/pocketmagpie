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
from typing import NamedTuple
from unittest import mock

from pocketmagpie import maps, samples
from pocketmagpie.colour import movie_filter
from pocketmagpie.tools import run_tool

WIDTH, HEIGHT = 1080, 1920
PLAIN = "a plain clip"
WORK_LIMIT = 3.0
MEMORY_LIMIT = 3.5
SEEN_BY_EVERY_TOOL = (
    "pocketmagpie/effects",
    "pocketmagpie/transitions",
    "pocketmagpie/layers",
)


class Sample(NamedTuple):
    name: str
    example: int = 0


class HigherLimit(NamedTuple):
    times: float
    reason: str


HIGHER_WORK_LIMITS = {
    Sample("front_page", 0): HigherLimit(
        6, "a browser sets the page, which is then printed"
    ),
    Sample("front_page", 1): HigherLimit(
        6, "a browser sets the page, which is then printed"
    ),
    Sample("step", 3): HigherLimit(
        9, "smooth makes new pictures between the filmed ones"
    ),
}


class Cost(NamedTuple):
    processor_seconds: float
    memory_gb: float


def _draw_clips(folder: Path) -> None:
    # Without grain a drawn clip is far cheaper to read and write than a filmed one.
    grain = f"scale={WIDTH}:{HEIGHT},noise=alls=12:allf=t,{samples.LIMITED_RANGE}[v]"
    for name, drawn in (("before", samples._sunset), ("next", samples._ripples)):
        graph = f"{drawn(samples.EFFECT_FRAMES)},{grain}"
        run_tool(
            "ffmpeg",
            *("-filter_complex", graph, "-map", "[v]", *samples.ENCODE),
            output=folder / f"{name}.mp4",
            folder=folder,
        )


def _frames_of(clip: Path, frames: int) -> str:
    return (
        f"{movie_filter(clip)},fps={samples.FPS},trim=end_frame={frames},"
        "setpts=PTS-STARTPTS,format=gbrp"
    )


def _make_plain(folder: Path) -> None:
    graph = f"{samples._sunset(samples.EFFECT_FRAMES)},{samples.LIMITED_RANGE}[v]"
    run_tool(
        "ffmpeg",
        *("-filter_complex", graph, "-map", "[v]", *samples.ENCODE),
        output=folder / "plain.mp4",
        folder=folder,
    )


def _make(sample: Sample, folder: Path) -> None:
    if sample.name == PLAIN:
        return _make_plain(folder)
    kind, tool = samples._found(sample.name)
    example = samples._with_a_picture(sample.name, kind, tool.examples[sample.example])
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
        tempfile.TemporaryDirectory(dir=clips) as made,
        mock.patch.multiple(
            samples,
            WIDTH=WIDTH,
            HEIGHT=HEIGHT,
            folder=lambda: Path(made),
            _sunset=lambda frames: _frames_of(clips / "before.mp4", frames),
            _ripples=lambda frames: _frames_of(clips / "next.mp4", frames),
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
        return done.stderr.strip().splitlines()[-1]
    return Cost(*json.loads(done.stdout))


def _limit(sample: Sample) -> float:
    higher = HIGHER_WORK_LIMITS.get(sample)
    return higher.times if higher else WORK_LIMIT


def too_heavy(sample: Sample, cost: Cost, plain: Cost) -> list[str]:
    work = cost.processor_seconds / plain.processor_seconds
    memory = cost.memory_gb / plain.memory_gb
    found = []
    if work > _limit(sample):
        found.append(f"{work:.1f} times the work of {PLAIN}, over {_limit(sample):g}")
    if memory > MEMORY_LIMIT:
        found.append(f"{memory:.1f} times the memory of {PLAIN}, over {MEMORY_LIMIT:g}")
    return found


def every_example(names: Iterable[str]) -> list[Sample]:
    return [
        Sample(name, number)
        for name in names
        for number in range(len(samples._found(name)[1].examples))
    ]


def samples_for(changed: Iterable[str]) -> list[Sample]:
    known, names, shared = set(samples.names()), set(), False
    for path in map(Path, changed):
        if not str(path).startswith(SEEN_BY_EVERY_TOOL):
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


def _compared(wanted: list[Sample]) -> Iterator[tuple[Sample, list[str]]]:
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
                label = f"{sample.name}, example {sample.example + 1}"
                if isinstance(cost, str):
                    print(f"{label}: not measured: {cost}", flush=True)
                    continue
                work = cost.processor_seconds / plain.processor_seconds
                memory = cost.memory_gb / plain.memory_gb
                print(
                    f"{label}: {work:.1f} times the work, {memory:.1f} the memory",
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
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--measure-here", help=argparse.SUPPRESS)
    asked = parser.parse_args()
    if asked.measure_here:
        name, example, clips = json.loads(asked.measure_here)
        print(json.dumps(measure_here(Sample(name, example), Path(clips))))
        return
    changed = _changed_since(asked.base) if not asked.names else []
    wanted = every_example(asked.names) or samples_for(changed)
    if not wanted:
        print("No effect or transition changed.")
        return
    heavy = [(sample, found) for sample, found in _compared(wanted) if found]
    for sample, found in heavy:
        print(
            f"Too heavy: {sample.name}, example {sample.example + 1}: {'; '.join(found)}"
        )
    if heavy:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
