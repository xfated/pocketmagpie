import math
from dataclasses import dataclass
from itertools import pairwise
from typing import Annotated, Any, Literal

from pydantic import (
    Field,
    GetCoreSchemaHandler,
    GetJsonSchemaHandler,
    field_validator,
)
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, core_schema

from pocketmagpie.song import Time
from pocketmagpie.state import Seconds, State

FLOAT_NOISE = 1e-9
BEZIER_PIECES = 16
BISECTIONS = 40

Curve = Annotated[list[float], Field(min_length=4, max_length=4)]
Ease = Literal["linear", "hold", "cubic-in", "cubic-out", "cubic-in-out"] | Curve


class Key(State):
    at: Time
    value: float
    ease: Ease = "linear"

    @field_validator("ease")
    @classmethod
    def _curve_stays_in_time(cls, ease: Ease) -> Ease:
        if isinstance(ease, list) and not all(0 <= ease[n] <= 1 for n in (0, 2)):
            raise ValueError("a curve's x1 and x2 must be from 0 to 1")
        return ease


def frame_at(seconds: Seconds, fps: float) -> int:
    return math.ceil(seconds * fps - 0.5 - FLOAT_NOISE)


def _check_keys(keys: list[Key], low: float, high: float) -> None:
    if not keys:
        raise ValueError("keys must not be empty")
    for number, key in enumerate(keys, 1):
        if not low <= key.value <= high:
            raise ValueError(
                f"key {number} (at {key.at:g}): value {key.value:g} is outside "
                f"{low:g} to {high:g}"
            )
    for number, (before, key) in enumerate(pairwise(keys), 2):
        if key.at == before.at:
            raise ValueError(
                f"key {number} (at {key.at:g}): at the same time as key {number - 1}"
            )
        if key.at < before.at:
            raise ValueError(
                f"key {number} (at {key.at:g}): out of order, after key {number - 1} "
                f"at {before.at:g}"
            )


@dataclass(frozen=True)
class Keyed:
    low: float
    high: float

    def __get_pydantic_core_schema__(
        self, source: Any, handler: GetCoreSchemaHandler
    ) -> CoreSchema:
        def check(value: float | list[Key]) -> float | list[Key]:
            if isinstance(value, list):
                _check_keys(value, self.low, self.high)
            elif not self.low <= value <= self.high:
                raise ValueError(f"must be from {self.low:g} to {self.high:g}")
            return value

        return core_schema.no_info_after_validator_function(check, handler(source))

    def __get_pydantic_json_schema__(
        self, schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        shown = handler(schema)
        shown.pop("anyOf", None)
        return shown | {
            "type": "number",
            "keyed": True,
            "minimum": self.low,
            "maximum": self.high,
        }


UNIT = Keyed(0, 1)
WIDTH = Keyed(0.01, 1)


def check_within(
    settings: dict[str, Any], start: Seconds, end: Seconds, fps: float
) -> None:
    first, last = frame_at(start, fps), frame_at(end, fps)
    for name, keys in settings.items():
        if not isinstance(keys, list):
            continue
        for number, key in enumerate(keys, 1):
            if not first <= frame_at(key["at"], fps) <= last:
                raise ValueError(
                    f"{name}: key {number} (at {key['at']:g}) is outside the "
                    f"effect's time, {start:g} to {end:g}"
                )


def _bezier_y(curve: list[float], x: float) -> float:
    x1, y1, x2, y2 = curve

    def point(s: float, first: float, second: float) -> float:
        return 3 * (1 - s) ** 2 * s * first + 3 * (1 - s) * s**2 * second + s**3

    low, high = 0.0, 1.0
    for _ in range(BISECTIONS):
        middle = (low + high) / 2
        low, high = (middle, high) if point(middle, x1, x2) < x else (low, middle)
    return point((low + high) / 2, y1, y2)


def _bezier_ease(curve: list[float], progress: str) -> str:
    heights = [_bezier_y(curve, n / BEZIER_PIECES) for n in range(BEZIER_PIECES + 1)]
    steps = (
        f"{after - before:.6f}*min(1,max(0,{BEZIER_PIECES}*ld(0)-{n}))"
        for n, (before, after) in enumerate(pairwise(heights))
    )
    return f"(st(0,{progress});{'+'.join(steps)})"


def _eased(ease: Ease, progress: str) -> str:
    if isinstance(ease, list):
        return _bezier_ease(ease, progress)
    match ease:
        case "cubic-in":
            return f"pow({progress},3)"
        case "cubic-out":
            return f"(1-pow(1-{progress},3))"
        case "cubic-in-out":
            return (
                f"if(lt({progress},0.5),4*pow({progress},3),1-pow(2-2*{progress},3)/2)"
            )
        case _:
            return progress


def _segment(
    before: Key, after: Key, times: tuple[float, float], bounds: Keyed, variable: str
) -> str:
    if after.ease == "hold":
        return f"{before.value:.6f}"
    start, end = times
    progress = f"min(1,max(0,({variable}-{start:.6f})/{end - start:.6f}))"
    eased = _eased(after.ease, progress)
    moved = f"{before.value:.6f}+({after.value - before.value:.6f})*{eased}"
    if isinstance(after.ease, list):
        return f"min({bounds.high:.6f},max({bounds.low:.6f},{moved}))"
    return moved


def expression(
    keys: float | list[Key], fps: float, bounds: Keyed, variable: str = "t"
) -> str:
    if not isinstance(keys, list):
        return f"{keys:.6f}"
    times = [frame_at(key.at, fps) / fps for key in keys]
    half_frame = 0.5 / fps
    text = f"{keys[-1].value:.6f}"
    for number in range(len(keys) - 1, 0, -1):
        before, after = keys[number - 1], keys[number]
        span = (times[number - 1], times[number])
        if span[1] <= span[0]:
            continue
        moved = _segment(before, after, span, bounds, variable)
        text = f"if(lt({variable},{times[number] - half_frame:.6f}),{moved},{text})"
    return f"if(lt({variable},{times[0] - half_frame:.6f}),{keys[0].value:.6f},{text})"


def _eased_value(ease: Ease, progress: float) -> float:
    if isinstance(ease, list):
        return _bezier_y(ease, progress)
    match ease:
        case "cubic-in":
            return progress**3
        case "cubic-out":
            return 1 - (1 - progress) ** 3
        case "cubic-in-out":
            if progress < 0.5:
                return 4 * progress**3
            return 1 - (2 - 2 * progress) ** 3 / 2
        case _:
            return progress


def _value_on_frame(
    keys: list[Key], times: list[float], fps: float, bounds: Keyed, frame: int
) -> float:
    now = frame / fps
    half_frame = 0.5 / fps
    if now < times[0] - half_frame:
        return keys[0].value
    for number in range(1, len(keys)):
        start, end = times[number - 1], times[number]
        if end <= start or now >= end - half_frame:
            continue
        before, after = keys[number - 1], keys[number]
        if after.ease == "hold":
            return before.value
        progress = min(1, max(0, (now - start) / (end - start)))
        moved = before.value + (after.value - before.value) * _eased_value(
            after.ease, progress
        )
        if isinstance(after.ease, list):
            return min(bounds.high, max(bounds.low, moved))
        return moved
    return keys[-1].value


def commands(
    keys: list[Key],
    fps: float,
    frames: range,
    target: str,
    options: list[str],
    *,
    bounds: Keyed,
) -> str:
    times = [frame_at(key.at, fps) / fps for key in keys]
    lines: list[str] = []
    sent: str | None = None
    for frame in frames:
        value = f"{_value_on_frame(keys, times, fps, bounds, frame):.6f}"
        if value == sent:
            continue
        sent = value
        when = (frame - 0.5) / fps
        sends = ", ".join(f"{target} {option} {value}" for option in options)
        lines.append(f"{when:.6f} {sends}")
    return ";".join(lines)
