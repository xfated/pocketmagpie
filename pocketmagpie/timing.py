from itertools import pairwise

from pocketmagpie.keys import Key, value_at
from pocketmagpie.state import Seconds

type Speed = float | list[Key]

SIMPSON_INTERVALS = 32
BISECTIONS = 60


def is_keyed(speed: Speed) -> bool:
    return isinstance(speed, list)


def values(speed: Speed) -> list[float]:
    return [key.value for key in speed] if isinstance(speed, list) else [speed]


def slowest(speed: Speed) -> float:
    return min(values(speed))


def speed_at(speed: Speed, shot_time: Seconds) -> float:
    if isinstance(speed, list):
        return value_at(speed, shot_time)
    return speed


def _area(before: Key, after: Key, first: Seconds, last: Seconds) -> float:
    if after.ease == "hold":
        return before.value * (last - first)
    pair = [before, after]
    if after.ease == "linear":
        return (value_at(pair, first) + value_at(pair, last)) / 2 * (last - first)
    step = (last - first) / SIMPSON_INTERVALS
    heights = [value_at(pair, first + n * step) for n in range(SIMPSON_INTERVALS + 1)]
    odd, even = sum(heights[1:-1:2]), sum(heights[2:-1:2])
    return step / 3 * (heights[0] + heights[-1] + 4 * odd + 2 * even)


def _footage_from_first_key(keys: list[Key], shot_time: Seconds) -> float:
    if shot_time <= keys[0].at:
        return keys[0].value * (shot_time - keys[0].at)
    total = 0.0
    for before, after in pairwise(keys):
        if shot_time <= before.at:
            break
        total += _area(before, after, before.at, min(after.at, shot_time))
        if shot_time <= after.at:
            return total
    return total + keys[-1].value * (shot_time - keys[-1].at)


def clip_time(speed: Speed, shot_time: Seconds) -> Seconds:
    if isinstance(speed, list):
        return _footage_from_first_key(speed, shot_time) - _footage_from_first_key(
            speed, 0
        )
    return shot_time * speed


def reel_time(speed: Speed, clip_seconds: Seconds) -> Seconds:
    if not isinstance(speed, list):
        return clip_seconds / speed
    low, high = 0.0, clip_seconds / slowest(speed)
    for _ in range(BISECTIONS):
        middle = (low + high) / 2
        low, high = (
            (middle, high) if clip_time(speed, middle) < clip_seconds else (low, middle)
        )
    return (low + high) / 2


def clip_end(start: Seconds, speed: Speed, length: Seconds) -> Seconds:
    return round(start + clip_time(speed, length), 6)


def shifted(speed: Speed, by: Seconds) -> Speed:
    if not isinstance(speed, list):
        return speed
    return [
        key.model_copy(update={"at": max(0.0, round(key.at + by, 6))}) for key in speed
    ]


def spare_after(speed: Speed, length: Seconds, frames: int, fps: float) -> Seconds:
    return frames * speed_at(speed, length) / fps


def spare_before(speed: Speed, frames: int, fps: float) -> Seconds:
    return frames * speed_at(speed, 0) / fps


def _pieces(
    speed: Speed, first: int, frames: int, fps: float
) -> list[tuple[float, float, float]]:
    base = clip_time(speed, first / fps)
    ends = [
        (clip_time(speed, (first + n) / fps) - base, n / fps) for n in range(frames + 1)
    ]
    return [(c0, r0, (r1 - r0) / (c1 - c0)) for (c0, r0), (c1, r1) in pairwise(ends)]


def _tree(pieces: list[tuple[float, float, float]], low: int, high: int) -> str:
    if high - low == 1:
        clip_start, reel_start, slope = pieces[low]
        return f"{reel_start:.6f}+(T-{clip_start:.6f})*{slope:.9f}"
    middle = (low + high) // 2
    return (
        f"if(lt(T,{pieces[middle][0]:.6f}),"
        f"{_tree(pieces, low, middle)},{_tree(pieces, middle, high)})"
    )


def retime(speed: Speed, first: int, frames: int, fps: float) -> str:
    if not isinstance(speed, list):
        return f"PTS/{speed}"
    pieces = _pieces(speed, first, max(1, frames), fps)
    return f"'({_tree(pieces, 0, len(pieces))})/TB'"
