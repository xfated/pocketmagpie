from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.machine_budget import processors_of_this_machine
from pocketmagpie.notes import clip_file
from pocketmagpie.presets import fit
from pocketmagpie.proxies import kept_clips, proxy_path, ready_proxy
from pocketmagpie.scan import File
from pocketmagpie.sheets import first_frame
from pocketmagpie.state import Folder, Fraction, Seconds, State

MEASURING_VERSION = 1
PICTURES_PER_CLIP = 5
LONG_EDGE = 64
CLUSTERS = 5
CLUSTERING_SEED = 0
CLUSTERING_ATTEMPTS = 3
CLUSTERING_STOP = cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 0.5
ALIKE_IN_A_CLIP_LAB_DISTANCE = 12.0
# On eight real clips, 12 split the orange of two balloons, and 25 lost dry grass in the greys.
ALIKE_IN_THE_PROJECT_LAB_DISTANCE = 20.0
LIGHTNESS_COUNTS_FULLY = np.ones(3, np.float32)
LIGHTNESS_COUNTS_HALF = np.array((0.5, 1, 1), np.float32)
SMALLEST_SHARE_OF_A_CLIP = 0.05
SHARE_THAT_NAMES_A_CLIP = 0.1
MOST_PROJECT_COLOURS = 8
GREY_BELOW_CHROMA = 12.0

Lab = NDArray[np.float32]


class ClipColour(State):
    hex: str
    share: Fraction


class ClipColours(State):
    clip: str
    colours: list[ClipColour]


class ProjectColour(ClipColour):
    clips: list[str]


class Colours(State):
    clips: list[ClipColours]
    project: list[ProjectColour]


class Patch(NamedTuple):
    lab: Lab
    share: float
    shares_by_clip: dict[str, float]


def clip_colours(folder: Folder, names: list[str]) -> Colours:
    files = (
        [clip_file(folder, name) for name in dict.fromkeys(names)]
        if names
        else kept_clips(folder)
    )
    contexts = [copy_context() for _ in files]
    with ThreadPoolExecutor(processors_of_this_machine()) as threads:
        found = list(
            threads.map(
                lambda context, file: context.run(_saved_or_measured, folder, file),
                contexts,
                files,
            )
        )
    return Colours(clips=found, project=project_colours(found))


def _saved_or_measured(folder: Folder, file: File) -> ClipColours:
    assert file.clip
    name = f"{proxy_path(folder, file).stem}-{MEASURING_VERSION}.json"
    path = folder.analysis / "colours" / name
    if path.exists():
        return ClipColours.load(path).model_copy(update={"clip": file.clip})
    made = ClipColours(clip=file.clip, colours=_main_colours(_pixels(folder, file)))
    made.save(path)
    return made


def _pixels(folder: Folder, file: File) -> Lab:
    assert file.video
    proxy = ready_proxy(folder, file)
    width, height = fit(file.video.width, file.video.height, LONG_EDGE)
    options = ["-vf", f"scale={width}:{height}:flags=area+accurate_rnd"]
    pictures = [
        first_frame(proxy, time, options, (width, height), "rgb24")
        for time in _times(file)
    ]
    return _lab(np.concatenate([picture.reshape(-1, 3) for picture in pictures]))


def _times(file: File) -> list[Seconds]:
    assert file.video
    if file.kind == "photo":
        return [0.0]
    step = file.video.duration / PICTURES_PER_CLIP
    return [step * (number + 0.5) for number in range(PICTURES_PER_CLIP)]


def _lab(rgb: NDArray[np.uint8]) -> Lab:
    unit = rgb.reshape(-1, 1, 3).astype(np.float32) / 255
    return np.asarray(cv2.cvtColor(unit, cv2.COLOR_RGB2Lab).reshape(-1, 3), np.float32)


def _hex(lab: Lab) -> str:
    rgb = cv2.cvtColor(lab.reshape(1, 1, 3), cv2.COLOR_Lab2RGB).reshape(3)
    return "#" + bytes(np.clip(np.round(rgb * 255), 0, 255).astype(np.uint8)).hex()


def _main_colours(pixels: Lab) -> list[ClipColour]:
    cv2.setRNGSeed(CLUSTERING_SEED)
    _, labels, centres = cv2.kmeans(
        pixels,
        min(CLUSTERS, len(pixels)),
        np.empty(0, np.int32),
        CLUSTERING_STOP,
        CLUSTERING_ATTEMPTS,
        cv2.KMEANS_PP_CENTERS,
    )
    counts = np.bincount(np.asarray(labels, np.intp).ravel(), minlength=len(centres))
    shares = counts / len(pixels)
    clusters = [
        Patch(centre, float(share), {})
        for centre, share in zip(centres, shares, strict=True)
    ]
    return [
        ClipColour(hex=_hex(each.lab), share=round(each.share, 2))
        for each in _merged(
            clusters, LIGHTNESS_COUNTS_FULLY, ALIKE_IN_A_CLIP_LAB_DISTANCE
        )
        if each.share >= SMALLEST_SHARE_OF_A_CLIP
    ]


def _chroma(patch: Patch) -> float:
    return float(np.hypot(patch.lab[1], patch.lab[2]))


def _strong_before_grey(patch: Patch) -> tuple[bool, float]:
    chroma = _chroma(patch)
    return chroma < GREY_BELOW_CHROMA, -patch.share * chroma


def _merged(patches: Sequence[Patch], weights: Lab, alike_below: float) -> list[Patch]:
    kept: list[Patch] = []
    for patch in sorted(patches, key=lambda each: -each.share):
        if not patch.share:
            continue
        for index, other in enumerate(kept):
            if np.linalg.norm((patch.lab - other.lab) * weights) < alike_below:
                kept[index] = _joined(other, patch)
                break
        else:
            kept.append(patch)
    return sorted(kept, key=lambda each: -each.share)


def _joined(one: Patch, other: Patch) -> Patch:
    share = one.share + other.share
    lab = (one.lab * one.share + other.lab * other.share) / share
    by_clip = dict(one.shares_by_clip)
    for clip, part in other.shares_by_clip.items():
        by_clip[clip] = by_clip.get(clip, 0) + part
    return Patch(np.asarray(lab, np.float32), share, by_clip)


def project_colours(clips: list[ClipColours]) -> list[ProjectColour]:
    patches = [
        Patch(
            _lab(np.frombuffer(bytes.fromhex(colour.hex[1:]), np.uint8))[0],
            colour.share / len(clips),
            {each.clip: colour.share},
        )
        for each in clips
        for colour in each.colours
    ]
    merged = _merged(patches, LIGHTNESS_COUNTS_HALF, ALIKE_IN_THE_PROJECT_LAB_DISTANCE)
    return [
        ProjectColour(
            hex=_hex(each.lab),
            share=min(round(each.share, 3), 1),
            clips=sorted(
                (
                    clip
                    for clip, share in each.shares_by_clip.items()
                    if share >= SHARE_THAT_NAMES_A_CLIP
                ),
                key=lambda clip: int(clip[1:]),
            ),
        )
        for each in sorted(merged, key=_strong_before_grey)[:MOST_PROJECT_COLOURS]
    ]
