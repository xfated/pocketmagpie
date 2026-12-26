import math
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from itertools import groupby, pairwise
from typing import Annotated, Any, Literal, Protocol

from pydantic import (
    AfterValidator,
    BeforeValidator,
    ConfigDict,
    Field,
    GetCoreSchemaHandler,
    GetJsonSchemaHandler,
)
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, core_schema

from pocketmagpie.song import ExactTime
from pocketmagpie.state import Seconds, State, frame_at

FLOAT_NOISE = 1e-9
# With six, the same keys an hour apart in a piece differed by 2 levels in 255 after the
# resamples of zoom_blur.
TIME_DIGITS = 9
BEZIER_PIECES = 16
BISECTIONS = 40
PAGE_PIECES = 64
SETTLE_DECAY = math.log(500)
FIRST_FREE_REGISTER = 1
SETTING_TIMED_FROM_THE_EFFECT = "parts"
TIMES_FROM_THE_EFFECT = frozenset({"from", "to"})
REEL_TIMES = frozenset({"from", "to", "until", "lands", "at"})
MATTE_TIMES = frozenset({"lands", "at", "until"})
MATTE_KEYS = frozenset({"matte", "within"})
OWN_TIMES = frozenset({"then", "mask"})


def _curve_stays_in_time(curve: list[float]) -> list[float]:
    if not all(0 <= curve[n] <= 1 for n in (0, 2)):
        raise ValueError("a curve's x1 and x2 must be from 0 to 1")
    return curve


Curve = Annotated[
    list[float],
    Field(min_length=4, max_length=4),
    AfterValidator(_curve_stays_in_time),
]


class Settle(State):
    model_config = ConfigDict(frozen=True)

    settle: float = Field(
        ge=0.01,
        le=0.5,
        description="The part of the move by which it passes its end before it "
        "swings back.",
    )


NamedOrCurve = Literal["linear", "cubic-in", "cubic-out", "cubic-in-out"] | Curve
Ease = NamedOrCurve | Settle
EASES_LISTED = (
    "linear, cubic-in, cubic-out, cubic-in-out, a curve [x1, y1, x2, y2] or "
    "{settle: 0.1}, which passes the end by that part of the move, swings back and "
    "comes to rest, as on keys."
)
EASES_THAT_STAY_LISTED = (
    "linear, cubic-in, cubic-out, cubic-in-out or a curve [x1, y1, x2, y2], as on keys."
)


def refuse_settle(ease: Any) -> Any:
    if isinstance(ease, Settle) or (isinstance(ease, dict) and "settle" in ease):
        raise ValueError(
            "settle passes its end and swings back, which would show here. "
            "Fix: a named ease or a curve"
        )
    return ease


EaseThatStays = Annotated[NamedOrCurve, BeforeValidator(refuse_settle)]


class Key(State):
    at: ExactTime
    value: float
    ease: Ease | Literal["hold", "smooth"] = "linear"


class PassedKey(Key):
    leaving: float
    arriving: float


class Timed(Protocol):
    at: float


def check_key_order(keys: Sequence[Timed]) -> None:
    if not keys:
        raise ValueError("keys must not be empty")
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


def _check_keys(keys: list[Key], low: float, high: float) -> None:
    for number, key in enumerate(keys, 1):
        if not low <= key.value <= high:
            raise ValueError(
                f"key {number} (at {key.at:g}): value {key.value:g} is outside "
                f"{low:g} to {high:g}"
            )
    check_key_order(keys)


@dataclass(frozen=True)
class Keyed:
    low: float
    high: float
    plain_too: bool = True
    overshoot: tuple[float, float] | None = None

    def overshoot_limits(self, before: Key, after: Key) -> tuple[float, float]:
        low, high = self.overshoot or (self.low, self.high)
        values = before.value, after.value
        return min(low, *values), max(high, *values)

    def __get_pydantic_core_schema__(
        self, source: Any, handler: GetCoreSchemaHandler
    ) -> CoreSchema:
        def check(value: float | list[Key]) -> float | list[Key]:
            if isinstance(value, list):
                _check_keys(value, self.low, self.high)
            elif (
                value is not None
                and self.plain_too
                and not (self.low <= value <= self.high)
            ):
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
TURN = Keyed(-360, 360)


def _are_keys(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(key, dict) for key in value)


def check_within(
    settings: dict[str, Any],
    start: Seconds,
    end: Seconds,
    fps: float,
    what: str = "effect's time",
) -> None:
    first, last = frame_at(start, fps), frame_at(end, fps)
    for name, keys in _keys_in(settings):
        for number, key in enumerate(keys, 1):
            if not first <= frame_at(key["at"], fps) <= last:
                raise ValueError(
                    f"{name}: key {number} (at {key['at']:g}) is outside the "
                    f"{what}, {start:g} to {end:g}"
                )
    for name, at in _times_of_items(settings):
        if not first <= frame_at(at, fps) <= last:
            raise ValueError(
                f"{name} {at:g} is outside the {what}, {start:g} to {end:g}"
            )


def _times_of_items(settings: dict[str, Any]) -> Iterator[tuple[str, Seconds]]:
    for name, value in settings.items():
        if name == SETTING_TIMED_FROM_THE_EFFECT or not _are_keys(value):
            continue
        for number, each in enumerate(value, 1):
            if isinstance(each.get("from"), int | float):
                yield f"{name} {number}: from", each["from"]


def _keys_in(
    settings: dict[str, Any], place: str = ""
) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    for name, value in settings.items():
        if not _are_keys(value):
            continue
        if all("at" in each for each in value):
            yield place + name, value
            continue
        for number, each in enumerate(value, 1):
            yield from _keys_in(each, f"{place}{name} {number}: ")


def moved_in_time(
    value: Any, change: Callable[[float], float], times: frozenset[str] = REEL_TIMES
) -> Any:
    if isinstance(value, list):
        return [moved_in_time(each, change, times) for each in value]
    if not isinstance(value, dict):
        return value
    own = OWN_TIMES | (TIMES_FROM_THE_EFFECT if "part" in value else set())
    return {
        key: (
            each
            if key in own
            else change(each)
            if key in times and isinstance(each, int | float)
            else moved_in_time(
                each, change, MATTE_TIMES if key in MATTE_KEYS else times
            )
        )
        for key, each in value.items()
    }


def _bezier_y(curve: list[float], x: float) -> float:
    x1, y1, x2, y2 = curve

    def point(s: float, first: float, second: float) -> float:
        return 3 * (1 - s) ** 2 * s * first + 3 * (1 - s) * s**2 * second + s**3

    low, high = 0.0, 1.0
    for _ in range(BISECTIONS):
        middle = (low + high) / 2
        low, high = (middle, high) if point(middle, x1, x2) < x else (low, middle)
    return point((low + high) / 2, y1, y2)


def _bezier_pieces(curve: list[float]) -> list[float]:
    return list(_bezier_pieces_of(tuple(curve)))


@cache
def _bezier_pieces_of(curve: tuple[float, ...]) -> tuple[float, ...]:
    heights = [
        _bezier_y(list(curve), n / BEZIER_PIECES) for n in range(BEZIER_PIECES + 1)
    ]
    return tuple(after - before for before, after in pairwise(heights))


def _bezier_ease(curve: list[float], progress: str) -> str:
    steps = (
        f"{rise:.6f}*min(1,max(0,{BEZIER_PIECES}*ld(0)-{n}))"
        for n, rise in enumerate(_bezier_pieces(curve))
    )
    return f"(st(0,{progress});{'+'.join(steps)})"


def _bezier_value(curve: list[float], progress: float) -> float:
    return sum(
        rise * min(1, max(0, BEZIER_PIECES * progress - n))
        for n, rise in enumerate(_bezier_pieces(curve))
    )


NAMED_EASES: dict[str, tuple[Callable[[float], float], str]] = {
    "linear": (lambda p: p, "{p}"),
    "cubic-in": (lambda p: p**3, "pow({p},3)"),
    "cubic-out": (lambda p: 1 - (1 - p) ** 3, "(1-pow(1-{p},3))"),
    "cubic-in-out": (
        lambda p: 4 * p**3 if p < 0.5 else 1 - (2 - 2 * p) ** 3 / 2,
        "if(lt({p},0.5),4*pow({p},3),1-pow(2-2*{p},3)/2)",
    ),
}


def _swing(ease: Settle) -> float:
    logarithm = math.log(ease.settle)
    damping = -logarithm / math.hypot(math.pi, logarithm)
    return SETTLE_DECAY / damping * math.sqrt(1 - damping**2)


def _sprung(ease: Settle, progress: float) -> float:
    swing = _swing(ease)
    turned = swing * progress
    left = math.cos(turned) + SETTLE_DECAY / swing * math.sin(turned)
    return 1 - math.exp(-SETTLE_DECAY * progress) * left


def _settle_value(ease: Settle, progress: float) -> float:
    return _sprung(ease, progress) / _sprung(ease, 1)


def _settle_ease(ease: Settle, progress: str) -> str:
    swing = _swing(ease)
    turned = f"{swing:.12f}*ld(0)"
    left = f"(cos({turned})+{SETTLE_DECAY / swing:.12f}*sin({turned}))"
    sprung = f"(1-exp(-{SETTLE_DECAY:.12f}*ld(0))*{left})"
    return f"(st(0,{progress});{sprung}/{_sprung(ease, 1):.12f})"


def eased(ease: Ease, progress: str) -> str:
    if isinstance(ease, Settle):
        return _settle_ease(ease, progress)
    if isinstance(ease, list):
        return _bezier_ease(ease, progress)
    return NAMED_EASES[ease][1].format(p=progress)


def eased_value(ease: Ease, progress: float) -> float:
    if isinstance(ease, Settle):
        return _settle_value(ease, progress)
    if isinstance(ease, list):
        return _bezier_value(ease, progress)
    return NAMED_EASES[ease][0](progress)


def ease_rises(ease: Ease) -> list[float]:
    pieces = PAGE_PIECES if isinstance(ease, list | Settle) else BEZIER_PIECES
    heights = [_unpieced_value(ease, n / pieces) for n in range(pieces + 1)]
    return [after - before for before, after in pairwise(heights)]


def _unpieced_value(ease: Ease, progress: float) -> float:
    if isinstance(ease, list):
        return _bezier_y(ease, progress)
    return eased_value(ease, progress)


def _straight_slope(before: Key, after: Key) -> float:
    return (after.value - before.value) / (after.at - before.at)


def _slopes(run: list[Key]) -> list[float]:
    first, last = _straight_slope(*run[:2]), _straight_slope(*run[-2:])
    inner = [
        _straight_slope(before, after)
        for before, after in zip(run, run[2:], strict=False)
    ]
    if not inner:
        return [first, last]
    return [2 * first - inner[0], *inner, 2 * last - inner[-1]]


def _passed(run: list[Key]) -> Iterator[Key]:
    for (before, after), (leaving, arriving) in zip(
        pairwise(run), pairwise(_slopes(run)), strict=True
    ):
        length = after.at - before.at
        yield PassedKey(
            **dict(after), leaving=leaving * length, arriving=arriving * length
        )


def joined_smoothly(keys: list[Key]) -> list[Key]:
    found = keys[:1]
    for is_smooth, group in groupby(
        keys[1:],
        lambda key: key.ease == "smooth" and not isinstance(key, PassedKey),
    ):
        run = list(group)
        found += _passed([found[-1], *run]) if is_smooth else run
    return found


def _through_factors(before: Key, after: PassedKey) -> tuple[float, float, float]:
    rise = after.value - before.value
    return (
        after.leaving,
        3 * rise - 2 * after.leaving - after.arriving,
        after.leaving + after.arriving - 2 * rise,
    )


def _overshoots(key: Key) -> bool:
    return isinstance(key, PassedKey) or isinstance(key.ease, list | Settle)


def _moved_value(before: Key, after: Key, progress: float) -> float:
    if isinstance(after, PassedKey):
        first, second, third = _through_factors(before, after)
        return before.value + progress * (
            first + progress * (second + progress * third)
        )
    assert after.ease != "hold" and after.ease != "smooth"
    return before.value + (after.value - before.value) * eased_value(
        after.ease, progress
    )


def _moved(before: Key, after: Key, progress: str) -> str:
    if isinstance(after, PassedKey):
        first, second, third = _through_factors(before, after)
        return (
            f"{before.value:.6f}+(st(0,{progress});"
            f"ld(0)*({first:.6f}+ld(0)*({second:.6f}+ld(0)*({third:.6f}))))"
        )
    assert after.ease != "hold" and after.ease != "smooth"
    shaped = eased(after.ease, progress)
    return f"{before.value:.6f}+({after.value - before.value:.6f})*{shaped}"


def _move(before: Key, after: Key, progress: float, low: float, high: float) -> float:
    if after.ease == "hold":
        return before.value
    moved = _moved_value(before, after, progress)
    if _overshoots(after):
        return min(high, max(low, moved))
    return moved


def _segment(
    before: Key, after: Key, times: tuple[float, float], bounds: Keyed, variable: str
) -> str:
    if after.ease == "hold":
        return f"{before.value:.6f}"
    start, end = times
    progress = f"min(1,max(0,({variable}-{start:.{TIME_DIGITS}f})/{end - start:.{TIME_DIGITS}f}))"
    moved = _moved(before, after, progress)
    if _overshoots(after):
        low, high = bounds.overshoot_limits(before, after)
        return f"min({high:.6f},max({low:.6f},{moved}))"
    return moved


def piece_in_force(pieces: Sequence[tuple[Seconds, str]], variable: str) -> str:
    # ffmpeg refuses an expression with about 100 ifs inside each other.
    if len(pieces) == 1:
        return pieces[0][1]
    half = len(pieces) // 2
    earlier = piece_in_force(pieces[:half], variable)
    later = piece_in_force(pieces[half:], variable)
    return f"if(lt({variable},{pieces[half][0]:.6f}),{earlier},{later})"


def expression(
    keys: float | list[Key],
    fps: float,
    bounds: Keyed,
    variable: str = "t",
    exact: bool = False,
) -> str:
    if not isinstance(keys, list):
        return f"{keys:.6f}"
    keys = joined_smoothly(keys)
    times = [key.at if exact else frame_at(key.at, fps) / fps for key in keys]
    half_frame = 0 if exact else 0.5 / fps
    pieces = [(-math.inf, f"{keys[0].value:.6f}")]
    for (before, after), span in zip(pairwise(keys), pairwise(times), strict=True):
        if span[1] <= span[0]:
            continue
        moved = _segment(before, after, span, bounds, variable)
        pieces.append((span[0] - half_frame, moved))
    pieces.append((times[-1] - half_frame, f"{keys[-1].value:.6f}"))
    return piece_in_force(pieces, variable)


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
        progress = min(1, max(0, (now - start) / (end - start)))
        return _move(before, after, progress, *bounds.overshoot_limits(before, after))
    return keys[-1].value


def on_frames(
    keys: float | list[Key], fps: float, bounds: Keyed
) -> Callable[[int], float]:
    if not isinstance(keys, list):
        return lambda _: keys
    drawn = joined_smoothly(keys)
    times = [frame_at(key.at, fps) / fps for key in keys]
    return lambda frame: _value_on_frame(drawn, times, fps, bounds, frame)


def scaled(amount: float | list[Key], factor: float) -> float | list[Key]:
    if isinstance(amount, list):
        return [key.model_copy(update={"value": key.value * factor}) for key in amount]
    return amount * factor


def first_value(amount: float | list[Key]) -> float:
    return amount[0].value if isinstance(amount, list) else amount


def value_at(keys: list[Key], at: Seconds) -> float:
    keys = joined_smoothly(keys)
    if at <= keys[0].at:
        return keys[0].value
    for before, after in pairwise(keys):
        if at >= after.at:
            continue
        progress = (at - before.at) / (after.at - before.at)
        low, high = sorted((before.value, after.value))
        return _move(before, after, progress, low, high)
    return keys[-1].value


def _gentler(before: float | None, after: float | None) -> float:
    if before is None or after is None:
        return before or after or 0
    if before * after <= 0:
        return 0
    return min(before, after, key=abs)


def moved_in_a_frame(values: Sequence[float], number: int) -> float:
    def step(to: int) -> float | None:
        if 0 < to < len(values):
            return values[to] - values[to - 1]
        return None

    return _gentler(step(number), step(number + 1))


def command_time(frame: int, fps: float) -> Seconds:
    # ffmpeg 6.1 doesn't apply a command at a negative time, such as half a frame
    # before the first frame.
    return max(0.0, (frame - 0.5) / fps)


def sendcmd_script(
    frames: range,
    fps: float,
    target: str,
    values_on: Callable[[int], Mapping[str, float | str]],
) -> str:
    lines: list[str] = []
    sent: dict[str, str] = {}
    for frame in frames:
        changed = {
            option: text
            for option, value in values_on(frame).items()
            if (text := value if isinstance(value, str) else f"{value:.6f}")
            != sent.get(option)
        }
        if not changed:
            continue
        sent |= changed
        sends = ", ".join(
            f"{target} {option} {value}" for option, value in changed.items()
        )
        lines.append(f"{command_time(frame, fps):.6f} {sends}")
    return ";".join(lines)


def sendcmd_prefix(
    amount: float | list[Key],
    fps: float,
    frames: range,
    target: str,
    options: list[str],
    bounds: Keyed,
) -> str:
    if not isinstance(amount, list):
        return ""
    amount_on = on_frames(amount, fps, bounds)
    script = sendcmd_script(
        frames, fps, target, lambda frame: dict.fromkeys(options, amount_on(frame))
    )
    return f"sendcmd=c='{script}',"
