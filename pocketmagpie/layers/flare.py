import random
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
from numpy.typing import NDArray

from pocketmagpie.layers import cached_layer, drawn_once_while_held
from pocketmagpie.layers.light import Plane

DRAWING_VERSION = 1
CHANNEL_RING_RADII = (1.05, 1, 0.95)
CORE_WHITENESS = 0.75

type Light = NDArray[Any]


class Ghost(NamedTuple):
    past_the_centre: float
    radius_per_size: float
    brightness: float
    hollow: bool
    channels: tuple[float, float, float]


class Pose(NamedTuple):
    x: float
    y: float
    size: float
    strength: float
    streak: float
    ring: float
    colour: tuple[int, ...]


def scattered_ghosts(count: int, seed: int) -> list[Ghost]:
    chance = random.Random(seed)
    return [
        Ghost(
            past_the_centre=0.2 + (number + chance.random()) * 1.6 / count,
            radius_per_size=chance.uniform(0.1, 0.65),
            brightness=chance.uniform(0.12, 0.3),
            hollow=chance.random() < 0.35,
            channels=(
                chance.uniform(0.5, 1),
                chance.uniform(0.6, 1),
                chance.uniform(0.6, 1),
            ),
        )
        for number in range(count)
    ]


def _ghost_shape(ghost: Ghost, pose: Pose, across: Light, down: Light) -> Light:
    centre_x = across.mean()
    place_x = centre_x + (centre_x - pose.x) * ghost.past_the_centre
    place_y = 0.5 + (0.5 - pose.y) * ghost.past_the_centre
    away = np.hypot(across - place_x, down - place_y)
    away /= pose.size * ghost.radius_per_size
    if ghost.hollow:
        hollow: Light = np.exp(-(((away - 0.9) / 0.08) ** 2))
        return hollow
    shape: Light = np.clip((1 - away) / 0.12, 0, 1)
    shape *= 0.5 + 0.5 * np.minimum(1, away**3)
    return shape


def _streak(pose: Pose, from_x: Light, from_y: Light) -> Light:
    thickness = max(0.004, 0.012 * pose.size)
    along = np.maximum(0, 1 - np.abs(from_x) / (5 * pose.size)) ** 2
    line = np.exp(-((from_y / thickness) ** 2))
    glow = 0.25 * np.exp(-((from_y / (4 * thickness)) ** 2))
    streak: Light = along * (line + glow)
    return streak


def _drawn(pose: Pose, ghosts: list[Ghost], plane: Plane) -> NDArray[np.uint8]:
    aspect = plane.width / plane.height
    across = ((np.arange(plane.width, dtype=np.float32) + 0.5) / plane.width)[None]
    across = across * aspect
    down = ((np.arange(plane.height, dtype=np.float32) + 0.5) / plane.height)[:, None]
    pose = pose._replace(x=pose.x * aspect)
    from_x, from_y = across - pose.x, down - pose.y
    away = np.hypot(from_x, from_y)
    core = np.exp(-((away / (0.09 * pose.size)) ** 2))
    halo = 0.55 * np.maximum(0, 1 - away / (1.6 * pose.size)) ** 3
    streak = pose.streak * _streak(pose, from_x, from_y)
    shapes = [_ghost_shape(ghost, pose, across, down) for ghost in ghosts]
    channels = []
    for channel, level in enumerate(pose.colour):
        radius = CHANNEL_RING_RADII[channel] * 0.8 * pose.size
        band = (away - radius) / (0.03 * pose.size + 0.003)
        light = halo + streak + 0.6 * pose.ring * np.exp(-(band**2))
        for ghost, shape in zip(ghosts, shapes, strict=True):
            light = light + ghost.brightness * ghost.channels[channel] * shape
        share = level / 255
        whitened = core * (share + (1 - share) * CORE_WHITENESS)
        channels.append(255 * pose.strength * (whitened + light * share))
    return np.minimum(255, np.stack(channels, axis=2)).astype(np.uint8)


def layer(
    poses: Sequence[Pose], ghosts: list[Ghost], plane: Plane, fps: float, cache: Path
) -> Path:
    def draw(pose: Pose) -> NDArray[np.uint8]:
        return _drawn(pose, ghosts, plane)

    made_from = [DRAWING_VERSION, poses, ghosts, plane, fps]
    frames = drawn_once_while_held(poses, draw)
    return cached_layer("flare", made_from, frames, plane, fps, cache, "rgb24")
