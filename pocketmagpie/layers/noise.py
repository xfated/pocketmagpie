import io
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from pocketmagpie.state import refuse_links, replace_file, short_fingerprint

NOISE_VERSION = 1
MATTE_ROWS = 540
WIDEST_PLANE = 4096
DEEPEST = 65535
SMALLEST_CELL = 2
GRID = 512
# Picked by eye on 540x960 travel footage: blobs that look like spread ink, not a grid.
WARP, PERSISTENCE = 0.35, 0.7


@dataclass(frozen=True)
class Toward:
    degrees: float

    def over(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        across = math.cos(math.radians(self.degrees))
        down = math.sin(math.radians(self.degrees))
        return _zero_to_one(x * across + y * down)


@dataclass(frozen=True)
class OutFrom:
    x: float
    y: float

    def over(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        return _zero_to_one(np.hypot(x - self.x * x.max(), y - self.y * y.max()))


@dataclass(frozen=True)
class InFromTheEdges:
    def over(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        return 1 - _zero_to_one(
            np.hypot(x / x.max() * 2 - 1, y / y.max() * 2 - 1),
        )


Ramp = Toward | OutFrom | InFromTheEdges


def _zero_to_one(values: np.ndarray) -> np.ndarray:
    low, high = values.min(), values.max()
    if high == low:
        return np.zeros_like(values)
    spread: np.ndarray = (values - low) / (high - low)
    return spread


def plane_width(width: int, height: int, rows: int) -> int:
    return min(WIDEST_PLANE, max(2, round(rows * width / height)))


def noise_table(
    cache: Path,
    width: int,
    height: int,
    *,
    size: float,
    detail: float,
    seed: int,
    rows: int = MATTE_ROWS,
    ramp: Ramp | None = None,
    spread: float = 1,
) -> Path:
    columns = plane_width(width, height, rows)
    wanted = [NOISE_VERSION, columns, rows, size, detail, seed, repr(ramp), spread]

    def made() -> np.ndarray:
        noise = _equalised(_fractal(columns, rows, size * rows, detail, seed))
        if ramp is None:
            return noise
        y, x = np.mgrid[0:rows, 0:columns].astype(float) + 0.5
        return _equalised((1 - spread) * ramp.over(x, y) + spread * noise)

    return _table(cache, short_fingerprint(wanted, 16), made)


def _table(cache: Path, name: str, made: Callable[[], np.ndarray]) -> Path:
    path = cache / "mattes" / f"noise-{name}.pgm"
    refuse_links(path)
    if path.is_file() and not path.is_symlink():
        return path
    levels = np.round(made() * DEEPEST).astype(">u2")
    rows, columns = levels.shape
    pgm = io.BytesIO()
    pgm.write(f"P5\n{columns} {rows}\n{DEEPEST}\n".encode())
    pgm.write(levels.tobytes())
    path.parent.mkdir(parents=True, exist_ok=True)
    replace_file(path, pgm.getvalue())
    return path


def _equalised(values: np.ndarray) -> np.ndarray:
    _, where, counts = np.unique(values, return_inverse=True, return_counts=True)
    middles = np.cumsum(counts) - (counts + 1) / 2
    ranked: np.ndarray = (middles / max(1, values.size - 1))[where]
    return ranked.reshape(values.shape)


def _fractal(
    columns: int, rows: int, cell: float, detail: float, seed: int
) -> np.ndarray:
    chance = np.random.default_rng(seed)
    y, x = np.mgrid[0:rows, 0:columns].astype(float) + 0.5
    cell = max(SMALLEST_CELL, cell)
    bend = detail * WARP * cell
    x, y = (
        x + bend * _gradient_noise(x / cell, y / cell, chance),
        y + bend * _gradient_noise(x / cell, y / cell, chance),
    )
    total = _gradient_noise(x / cell, y / cell, chance)
    weight = 1.0
    while (cell := cell / 2) >= SMALLEST_CELL:
        weight *= PERSISTENCE * detail
        total += weight * _gradient_noise(x / cell, y / cell, chance)
    return total


def _fade(t: np.ndarray) -> np.ndarray:
    faded: np.ndarray = t * t * t * (t * (t * 6 - 15) + 10)
    return faded


def _gradient_noise(
    x: np.ndarray, y: np.ndarray, chance: np.random.Generator
) -> np.ndarray:
    angles = chance.uniform(0, 2 * math.pi, (GRID, GRID))
    across, down = np.cos(angles), np.sin(angles)
    left, top = np.floor(x).astype(int), np.floor(y).astype(int)
    right_of, below = x - left, y - top

    def corner(dx: int, dy: int) -> np.ndarray:
        at = (top + dy) % GRID, (left + dx) % GRID
        dot: np.ndarray = across[at] * (right_of - dx) + down[at] * (below - dy)
        return dot

    mix_x, mix_y = _fade(right_of), _fade(below)
    upper = corner(0, 0) + mix_x * (corner(1, 0) - corner(0, 0))
    lower = corner(0, 1) + mix_x * (corner(1, 1) - corner(0, 1))
    noise: np.ndarray = upper + mix_y * (lower - upper)
    return noise
