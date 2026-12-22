from collections.abc import Iterable
from pathlib import Path

import numpy as np

from pocketmagpie.state import refuse_links, short_fingerprint
from pocketmagpie.tools import encode_gray_frames


def cached_gray_layer(
    name: str,
    made_from: object,
    frames: Iterable[bytes],
    size: tuple[int, int],
    fps: float,
    cache: Path,
) -> Path:
    output = cache / f"{name}-{short_fingerprint(made_from, 24)}.mkv"
    if output.exists():
        return output
    refuse_links(output)
    cache.mkdir(parents=True, exist_ok=True)
    encode_gray_frames(frames, size, fps, output)
    return output


HASH_SEEDS = [0x9E3779B97F4A7C15, 0xC2B2AE3D27D4EB4F, 0x165667B19E3779F9]
HASH_STEPS = [(30, 0xBF58476D1CE4E5B9), (27, 0x94D049BB133111EB)]


def unit(seed: int, first: np.ndarray, second: np.ndarray, salt: int) -> np.ndarray:
    parts = [np.uint64(seed % 2**64), first, second]
    with np.errstate(over="ignore"):
        state = np.full(first.shape, np.uint64(salt) * np.uint64(HASH_SEEDS[0]))
        for part, step in zip(parts, HASH_SEEDS, strict=True):
            state = state + np.asarray(part, np.uint64) * np.uint64(step)
        for shift, factor in HASH_STEPS:
            state = (state ^ (state >> np.uint64(shift))) * np.uint64(factor)
        state = state ^ (state >> np.uint64(31))
    return np.asarray(state >> np.uint64(11), float) / 2.0**53
