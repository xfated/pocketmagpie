import io
import wave
from collections.abc import Callable
from typing import Annotated, NamedTuple

import numpy as np
from pydantic import Field

from pocketmagpie.state import Seconds, State, UserError

RATE = 44100
SHORTEST_SECONDS = 0.02
SHORT_KIND_LONGEST_SECONDS, RAIN_LONGEST_SECONDS, THUNDER_LONGEST_SECONDS = 5, 120, 15
LONGEST_SECONDS = max(
    SHORT_KIND_LONGEST_SECONDS, RAIN_LONGEST_SECONDS, THUNDER_LONGEST_SECONDS
)
NOISE_LOWEST_HZ, NOISE_HIGHEST_HZ = 200.0, 12000.0
TWO_PI = 2 * np.pi


class Settings(State):
    length: Seconds | None = Field(
        default=None,
        ge=SHORTEST_SECONDS,
        le=LONGEST_SECONDS,
        description="Seconds. Each kind has its own length if left out, and its own longest.",
    )
    brightness: Annotated[
        float, Field(ge=0, le=1, description="0 is dark and low, 1 is bright and high.")
    ] = 0.5
    seed: Annotated[
        int, Field(ge=0, description="Another seed, another take of the noise.")
    ] = 0


class Kind(NamedTuple):
    length: Seconds
    make: Callable[[np.ndarray, Settings, np.random.Generator], np.ndarray]
    about: str
    longest: Seconds = SHORT_KIND_LONGEST_SECONDS
    loops: bool = False


def _noise(count: int, rng: np.random.Generator) -> np.ndarray:
    return np.asarray(rng.standard_normal(count), dtype=float)


def _lowpassed(noise: np.ndarray, cutoffs: np.ndarray) -> np.ndarray:
    smoothing = 1 - np.exp(-TWO_PI * cutoffs / RATE)
    out = np.empty_like(noise)
    state = 0.0
    for number, (sample, rate) in enumerate(zip(noise, smoothing, strict=True)):
        state += rate * (sample - state)
        out[number] = state
    return out


def _cutoffs(count: int, brightness: float, rising: bool) -> np.ndarray:
    high = NOISE_LOWEST_HZ + (NOISE_HIGHEST_HZ - NOISE_LOWEST_HZ) * (
        0.25 + 0.75 * brightness
    )
    low = NOISE_LOWEST_HZ * (1 + 2 * brightness)
    way = np.linspace(low, high, count)
    return way if rising else way[::-1]


def _swell(count: int, peak_at: float) -> np.ndarray:
    along = np.linspace(0, 1, count)
    up = np.sin(np.clip(along / peak_at, 0, 1) * np.pi / 2) ** 2
    down = np.cos(np.clip((along - peak_at) / (1 - peak_at), 0, 1) * np.pi / 2) ** 2
    return np.asarray(np.where(along < peak_at, up, down), dtype=float)


def _whoosh(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    noise = _lowpassed(
        _noise(len(time), rng), _cutoffs(len(time), settings.brightness, True)
    )
    return np.asarray(noise * _swell(len(time), 0.6), dtype=float)


def _swish(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    noise = _lowpassed(
        _noise(len(time), rng), _cutoffs(len(time), settings.brightness, False)
    )
    return np.asarray(noise * _swell(len(time), 0.3), dtype=float)


def _riser(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    noise = _lowpassed(
        _noise(len(time), rng), _cutoffs(len(time), settings.brightness, True)
    )
    return noise * np.linspace(0, 1, len(time)) ** 2


def _reverse_swell(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    return _swish(time, settings, rng)[::-1] * np.linspace(0, 1, len(time)) ** 0.5


def _drop(
    start_hz: float, end_hz: float, decay: float, grit: float
) -> Callable[..., np.ndarray]:
    def make(
        time: np.ndarray, settings: Settings, rng: np.random.Generator
    ) -> np.ndarray:
        scale = 0.6 + settings.brightness
        sweep = end_hz * scale + (start_hz - end_hz) * scale * np.exp(-time * 30)
        tone = np.sin(TWO_PI * np.cumsum(sweep) / RATE)
        noise = _lowpassed(
            _noise(len(time), rng), np.full(len(time), 400 + 4000 * settings.brightness)
        )
        return (tone + grit * noise) * np.exp(-time * decay)

    return make


def _whoomp(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    hit = _drop(140, 35, 6, 0.1)(time, settings, rng)
    return np.asarray(hit * _swell(len(time), 0.35), dtype=float)


def _burst(decay: float, hz: float, grit: float) -> Callable[..., np.ndarray]:
    def make(
        time: np.ndarray, settings: Settings, rng: np.random.Generator
    ) -> np.ndarray:
        tone = np.sin(TWO_PI * hz * (0.5 + settings.brightness) * time)
        noise = np.diff(_noise(len(time) + 1, rng))
        return (tone + grit * noise) * np.exp(-time * decay)

    return make


def _shutter(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    first = _burst(180, 1800, 1.5)(time, settings, rng)
    second = np.roll(_burst(220, 1400, 1.5)(time, settings, rng), int(0.045 * RATE))
    return first + 0.7 * second


def _bell(base_hz: float, decay: float) -> Callable[..., np.ndarray]:
    def make(
        time: np.ndarray, settings: Settings, rng: np.random.Generator
    ) -> np.ndarray:
        lift = 0.7 + 0.8 * settings.brightness
        partials = [(1, 1.0), (2.76, 0.6), (5.4, 0.35), (8.93, 0.2)]
        return np.asarray(
            sum(
                level
                * np.sin(TWO_PI * base_hz * lift * ratio * time)
                * np.exp(-time * decay * ratio**0.5)
                for ratio, level in partials
            ),
            dtype=float,
        )

    return make


def _glitch(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    steps = max(len(time) // 400, 1)
    tones = np.repeat(
        rng.uniform(300, 300 + 3000 * (0.3 + settings.brightness), steps), 400
    )[: len(time)]
    tones = np.pad(tones, (0, len(time) - len(tones)), mode="edge")
    wave_ = np.sign(np.sin(TWO_PI * np.cumsum(tones) / RATE))
    return np.round(wave_ * 4) / 4 * (1 - np.linspace(0, 1, len(time)))


RAIN_DULL_HZ, RAIN_BRIGHT_HZ, RAIN_LOW_CUT_HZ = 1500.0, 9000.0, 250.0
RAIN_TICKS_PER_SECOND = 400
RAIN_TICK_SECONDS = 0.004
RAIN_LOUDEST_TICK = 3
RAIN_PEAK_LIMIT = 3
RAIN_SWELL_SECONDS = 7
RAIN_SWELL_DEPTH = 0.2
THUNDER_RUMBLE_HZ = 110.0
THUNDER_RUMBLE_DELAY_SECONDS = 0.12
THUNDER_CRACK_LEVEL = 0.6


def _spectrum_shaped(noise: np.ndarray, gain: np.ndarray) -> np.ndarray:
    return np.asarray(np.fft.irfft(np.fft.rfft(noise) * gain, len(noise)), dtype=float)


def _steady(signal: np.ndarray) -> np.ndarray:
    return signal / max(float(signal.std()), 1e-9)


def _rain_gain(count: int, brightness: float) -> np.ndarray:
    hz = np.fft.rfftfreq(count, 1 / RATE)
    top = RAIN_DULL_HZ + (RAIN_BRIGHT_HZ - RAIN_DULL_HZ) * brightness
    return np.asarray(
        (hz / (hz + RAIN_LOW_CUT_HZ)) ** 2 / np.sqrt(1 + (hz / top) ** 4), dtype=float
    )


def _rain_ticks(count: int, rng: np.random.Generator, brightness: float) -> np.ndarray:
    rate = RAIN_TICKS_PER_SECOND * (0.3 + 0.7 * brightness)
    drops = np.zeros(count)
    spots = rng.integers(0, count, int(rate * count / RATE))
    np.add.at(
        drops, spots, np.minimum(rng.exponential(1.0, len(spots)), RAIN_LOUDEST_TICK)
    )
    burst = np.zeros(count)
    length = min(int(RAIN_TICK_SECONDS * RATE), count)
    burst[:length] = np.diff(_noise(length + 1, rng)) * np.exp(
        -np.arange(length) / (length / 5)
    )
    return _spectrum_shaped(drops, np.fft.rfft(burst))


def _rain(time: np.ndarray, settings: Settings, rng: np.random.Generator) -> np.ndarray:
    count = len(time)
    gain = _rain_gain(count, settings.brightness)
    hiss = _steady(_spectrum_shaped(_noise(count, rng), gain))
    ticks = _steady(
        _spectrum_shaped(_rain_ticks(count, rng, settings.brightness), gain)
    )
    mixed = hiss + (0.3 + 1.2 * settings.brightness) * ticks
    length = count / RATE
    cycles = max(1, round(length / RAIN_SWELL_SECONDS))
    phase = rng.uniform(0, TWO_PI)
    swell = 1 + RAIN_SWELL_DEPTH * np.sin(TWO_PI * cycles * time / length + phase)
    limit = RAIN_PEAK_LIMIT
    return np.asarray(limit * np.tanh(mixed * swell / limit), dtype=float)


def _thunder(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    count, length = len(time), len(time) / RATE
    hz = np.fft.rfftfreq(count, 1 / RATE)
    crack_top = 1500 + 6000 * settings.brightness
    crack = _steady(
        _spectrum_shaped(_noise(count, rng), 1 / np.sqrt(1 + (hz / crack_top) ** 4))
    )
    crack *= np.exp(-time * (12 + 12 * settings.brightness))
    rumble = _spectrum_shaped(
        _noise(count, rng), 1 / np.sqrt(1 + (hz / THUNDER_RUMBLE_HZ) ** 6)
    )
    swells = np.zeros(count)
    for _ in range(4 + int(length // 2)):
        start = rng.uniform(THUNDER_RUMBLE_DELAY_SECONDS, max(0.2, 0.7 * length))
        rise = rng.uniform(0.2, 0.6)
        fall = rng.uniform(0.8, 2.0)
        height = rng.uniform(0.3, 1.0)
        along = time - start
        swells += height * np.where(
            along < 0,
            0,
            np.minimum(along / rise, 1) * np.exp(-np.maximum(along - rise, 0) / fall),
        )
    behind = np.exp(-time / max(length / 3, 0.3))
    rolling = _steady(rumble) * swells * behind
    near = 0.6 + 0.8 * settings.brightness
    return np.asarray(
        near * THUNDER_CRACK_LEVEL * crack
        + rolling / max(float(np.abs(rolling).max()), 1e-9),
        dtype=float,
    )


KINDS: dict[str, Kind] = {
    "whoosh": Kind(
        0.6, _whoosh, "Noise that sweeps up and fades: motion across a cut."
    ),
    "swish": Kind(0.3, _swish, "A short, quick sweep down: a small wipe or a flick."),
    "riser": Kind(
        1.5, _riser, "Noise that builds to its end: before a drop or a reveal."
    ),
    "reverse_swell": Kind(
        0.8, _reverse_swell, "A swish played backwards: it swells into a hit."
    ),
    "hit": Kind(0.4, _drop(180, 50, 9, 0.35), "A short low hit: something lands."),
    "thump": Kind(0.25, _drop(110, 45, 14, 0.1), "A dull low thump."),
    "boom": Kind(1.2, _drop(120, 38, 3.5, 0.2), "A long low boom."),
    "whoomp": Kind(
        0.8, _whoomp, "A low swell into a hit: weight before a zoom-through."
    ),
    "tick": Kind(
        0.04, _burst(160, 3200, 1.2), "A very short tick: many small changes."
    ),
    "click": Kind(
        0.06, _burst(110, 1800, 0.8), "A precise small click: a word, a tile."
    ),
    "pop": Kind(
        0.12, _burst(55, 500, 0.1), "A soft pop: a sticker or cut-out appearing."
    ),
    "shutter": Kind(0.2, _shutter, "Two quick clicks: a camera shutter."),
    "sparkle": Kind(0.9, _bell(2400, 5), "A bright bell: a glint or shine."),
    "ting": Kind(1.2, _bell(1300, 3), "A lower bell: a small shine."),
    "glitch": Kind(0.25, _glitch, "Crushed blips: a digital glitch."),
    "rain": Kind(
        20,
        _rain,
        "A bed of steady rain that loops with no seam: under a song or a shot.",
        RAIN_LONGEST_SECONDS,
        True,
    ),
    "thunder": Kind(
        6,
        _thunder,
        "A crack and a low rumble that rolls and fades: a storm, a big moment.",
        THUNDER_LONGEST_SECONDS,
    ),
}
FADE_SECONDS = 0.004
LOUDEST_PEAK = 0.8


def render(kind: str, settings: Settings) -> np.ndarray:
    found = KINDS.get(kind)
    if found is None:
        raise UserError(
            f"There is no sound kind {kind}. Fix: choose from {', '.join(KINDS)}"
        )
    length = settings.length or found.length
    if length > found.longest:
        raise UserError(
            f"A {kind} sound can be at most {found.longest} s, not {length:g} s. "
            f"Fix: choose --length up to {found.longest}"
            + (", or place it back to back" if found.loops else "")
        )
    time = np.arange(int(length * RATE)) / RATE
    made = found.make(time, settings, np.random.default_rng(settings.seed))
    if not found.loops:
        fade = max(min(int(FADE_SECONDS * RATE), len(made) // 2), 1)
        made[:fade] *= np.linspace(0, 1, fade)
        made[-fade:] *= np.linspace(1, 0, fade)
    return made / max(float(np.abs(made).max()), 1e-9) * LOUDEST_PEAK


def wav_bytes(samples: np.ndarray) -> bytes:
    made = io.BytesIO()
    with wave.open(made, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes((samples * 32767).astype("<i2").tobytes())
    return made.getvalue()
