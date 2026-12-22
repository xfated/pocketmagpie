import random
from itertools import pairwise
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray

from pocketmagpie import keys
from pocketmagpie.insets import POSITION, Rest
from pocketmagpie.keys import Key
from pocketmagpie.object_keys import smoothed, thinned
from pocketmagpie.sound import QUIETEST_DECIBELS, Decibels, Placed
from pocketmagpie.state import Seconds
from pocketmagpie.typing_seen import KeyPress

HOLD_SECONDS = 0.4
NEAR_SECONDS = 1
SMOOTH_SECONDS = 0.4
TOLERANCE = 0.004
UNEVEN_DECIBELS = 4
DIGITS = 4

Track = NDArray[np.float64]


class TypedBurst(NamedTuple):
    keys: list[KeyPress]
    sent: int | None

    @property
    def first(self) -> int:
        return self.keys[0].frame

    def release(self, fps: float) -> int:
        if self.sent is None:
            return self.keys[-1].frame + round(HOLD_SECONDS * fps)
        return self.sent


def _stays(
    bursts: list[TypedBurst], fps: float, ease: Seconds
) -> list[list[TypedBurst]]:
    stays: list[list[TypedBurst]] = []
    for burst in bursts:
        near = (2 * ease + NEAR_SECONDS) * fps
        if stays and burst.first - stays[-1][-1].release(fps) < near:
            stays[-1].append(burst)
        else:
            stays.append([burst])
    return stays


def _eased(share: Track) -> Track:
    return np.asarray(
        [keys.eased_value("cubic-in-out", each) for each in share], np.float64
    )


def _rise(times: Track, start: float, length: float) -> Track:
    if length <= 0:
        return (times >= start + length).astype(np.float64)
    return _eased(np.clip((times - start) / length, 0, 1))


def _share(
    stays: list[list[TypedBurst]], frames: int, fps: float, ease: Seconds
) -> Track:
    times = np.arange(frames, dtype=np.float64)
    share = np.zeros(frames)
    for stay in stays:
        release = max(burst.release(fps) for burst in stay)
        lead = min(ease * fps, stay[0].first)
        inside = _rise(times, stay[0].first - lead, lead)
        outside = _rise(times, release, ease * fps) * (times > release)
        share = np.maximum(share, inside * (1 - outside))
    return share


def _caret(bursts: list[TypedBurst], frames: int) -> Track:
    pressed = [key for burst in bursts for key in burst.keys]
    latest = np.searchsorted([key.frame for key in pressed], np.arange(frames), "right")
    return np.asarray([pressed[max(0, at - 1)][1:] for at in latest], np.float64)


def _glided(stay: list[TypedBurst], frames: int, lead: float) -> Track:
    caret = _caret(stay, frames)
    times = np.arange(frames, dtype=np.float64)
    for before, after in pairwise(stay):
        last, x, y = before.keys[-1]
        start = max(last, after.first - lead)
        across = (times > last) & (times < after.first)
        share = _rise(times, start, after.first - start)[across, None]
        caret[across] = (x, y) + (np.array(after.keys[0][1:]) - (x, y)) * share
    return caret


def camera(bursts: list[TypedBurst], frames: int, fps: float, ease: Seconds) -> Track:
    stays = _stays(bursts, fps, ease)
    lead = ease * fps
    jumps = [0, *(max(0, round(stay[0].first - lead)) for stay in stays[1:]), frames]
    reach = int(SMOOTH_SECONDS * fps / 2)
    aim = np.concatenate(
        [
            smoothed(_glided(stay, frames, lead)[start:end], reach)
            for stay, (start, end) in zip(stays, pairwise(jumps), strict=True)
            if end > start
        ]
    )
    return np.column_stack([_share(stays, frames, fps, ease), aim])


def zoomed(track: Track, zoom: float) -> Track:
    share, aim = track[:, :1], track[:, 1:]
    seen = 0.5 / zoom
    centre = 0.5 + (np.clip(aim, seen, 1 - seen) - 0.5) * share
    return np.column_stack([1 + (zoom - 1) * share, centre])


def grown(track: Track, rest: Rest, size: tuple[float, float], zoom: float) -> Track:
    share, aim = track[:, :1], track[:, 1:]
    scale = rest.scale * zoom
    half = np.array(size) * scale / 2
    held = 0.5 - (aim - 0.5) * half * 2
    floats_above_and_below = size[1] * rest.scale < 1
    clamped = 1 if floats_above_and_below else 2
    held[:, :clamped] = np.clip(
        held, np.minimum(half, 1 - half), np.maximum(half, 1 - half)
    )[:, :clamped]
    held = np.clip(held, POSITION.low, POSITION.high)
    start = np.array([rest.x, rest.y])
    centre = start + (held - start) * share
    return np.column_stack([centre, rest.scale + (scale - rest.scale) * share])


def keyed_columns(values: Track, first: int, fps: float) -> list[list[Key]]:
    rounded = values.round(DIGITS)
    kept = thinned(rounded, TOLERANCE)
    return [
        [
            Key(at=round((first + at) / fps, 6), value=float(rounded[at, column]))
            for at in kept
        ]
        for column in range(rounded.shape[1])
    ]


def taps(
    frames: list[int], names: list[str], volume: Decibels, fps: float
) -> list[Placed]:
    placed: list[Placed] = []
    for number, frame in enumerate(sorted(set(frames))):
        chance = random.Random(number)
        others = [name for name in names if not placed or name != placed[-1].sound]
        quieter = volume - chance.uniform(0, UNEVEN_DECIBELS)
        placed.append(
            Placed(
                sound=chance.choice(others or names),
                at=round(frame / fps, 6),
                volume=max(QUIETEST_DECIBELS, round(quieter, 1)),
                align="peak",
            )
        )
    return placed
