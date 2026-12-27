from collections.abc import Callable
from typing import Annotated, NamedTuple

import numpy as np
from pydantic import Field

from pocketmagpie.state import Seconds, State

RATE = 44100
SHORTEST_SECONDS = 0.02
SHORT_KIND_LONGEST_SECONDS, LONGEST_SECONDS = 5, 120
NOISE_LOWEST_HZ, NOISE_HIGHEST_HZ = 200.0, 12000.0
TWO_PI = 2 * np.pi
SILENT_BELOW = 1e-9
REVERB_DECAY_60_DB = 6.9


SEED_HELP = (
    "Another seed, another take. The same for steady tones: beep, buzzer, sub_drop, "
    "tape_stop, sparkle, ting, chime, blip, whine, rising_ring."
)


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
        int,
        Field(
            ge=0,
            description=SEED_HELP,
        ),
    ] = 0


Maker = Callable[[np.ndarray, Settings, np.random.Generator], np.ndarray]


class Kind(NamedTuple):
    length: Seconds
    make: Maker
    about: str
    longest: Seconds = SHORT_KIND_LONGEST_SECONDS
    loops: bool = False


def noise(count: int, rng: np.random.Generator) -> np.ndarray:
    return np.asarray(rng.standard_normal(count), dtype=float)


def lowpassed(noise: np.ndarray, cutoffs: np.ndarray) -> np.ndarray:
    smoothing = 1 - np.exp(-TWO_PI * cutoffs / RATE)
    out = np.empty_like(noise)
    state = 0.0
    for number, (sample, rate) in enumerate(zip(noise, smoothing, strict=True)):
        state += rate * (sample - state)
        out[number] = state
    return out


def cutoffs(count: int, brightness: float, rising: bool) -> np.ndarray:
    high = NOISE_LOWEST_HZ + (NOISE_HIGHEST_HZ - NOISE_LOWEST_HZ) * (
        0.25 + 0.75 * brightness
    )
    low = NOISE_LOWEST_HZ * (1 + 2 * brightness)
    way = np.linspace(low, high, count)
    return way if rising else way[::-1]


def swell(count: int, peak_at: float) -> np.ndarray:
    along = np.linspace(0, 1, count)
    up = np.sin(np.clip(along / peak_at, 0, 1) * np.pi / 2) ** 2
    down = np.cos(np.clip((along - peak_at) / (1 - peak_at), 0, 1) * np.pi / 2) ** 2
    return np.asarray(np.where(along < peak_at, up, down), dtype=float)


def spectrum_shaped(noise: np.ndarray, gain: np.ndarray) -> np.ndarray:
    return np.asarray(np.fft.irfft(np.fft.rfft(noise) * gain, len(noise)), dtype=float)


def steady(signal: np.ndarray) -> np.ndarray:
    return signal / max(float(signal.std()), SILENT_BELOW)


def frequencies(count: int) -> np.ndarray:
    return np.asarray(np.fft.rfftfreq(count, 1 / RATE), dtype=float)


def band(signal: np.ndarray, low_hz: float, high_hz: float) -> np.ndarray:
    hz = frequencies(len(signal))
    above_low = (hz / low_hz) ** 4 / (1 + (hz / low_hz) ** 4)
    below_high = 1 / np.sqrt(1 + (hz / high_hz) ** 8)
    return spectrum_shaped(signal, above_low * below_high)


def noise_band(
    count: int, rng: np.random.Generator, low_hz: float, high_hz: float
) -> np.ndarray:
    return steady(band(noise(count, rng), low_hz, high_hz))


def phone_harmonics(low: np.ndarray, drive: float) -> np.ndarray:
    """Phone speakers play little under about 150 Hz: overtones of a low sound above that
    are what is heard of it there."""
    peak = max(float(np.abs(low).max()), SILENT_BELOW)
    return band(np.tanh(drive * low / peak), 180, 1200) * peak


def stretch_beyond(time: np.ndarray, usual_seconds: Seconds) -> float:
    return max(seconds_of(time) / usual_seconds, 1.0)


def seconds_of(time: np.ndarray) -> Seconds:
    return len(time) / RATE


def times(seconds: Seconds) -> np.ndarray:
    return np.arange(max(int(seconds * RATE), 1)) / RATE


def ramp_in(time: np.ndarray, attack_seconds: Seconds) -> np.ndarray:
    return np.asarray(np.minimum(time / attack_seconds, 1), dtype=float)


def remaining(time: np.ndarray) -> np.ndarray:
    return np.asarray(1 - time / seconds_of(time), dtype=float)


def tone(hz: np.ndarray | float, time: np.ndarray) -> np.ndarray:
    steps = np.broadcast_to(hz, time.shape)
    return np.asarray(np.sin(TWO_PI * np.cumsum(steps) / RATE), dtype=float)


def saw(
    hz: np.ndarray,
    partials: int,
    cutoff_hz: np.ndarray | float = RATE,
    every: int = 1,
) -> np.ndarray:
    turn = np.exp(1j * TWO_PI * np.cumsum(hz) / RATE)
    step = turn**every
    darkening = (hz / cutoff_hz) ** 4
    made = np.zeros(len(turn))
    for number in range(1, partials + 1, every):
        level = 1 / (number * np.sqrt(1 + number**4 * darkening))
        made += np.where(number * hz < RATE / 2, level, 0) * turn.imag
        turn = turn * step
    return made


def whole_cycles_hz(hz: float, seconds: Seconds) -> float:
    return max(round(hz * seconds), 1) / seconds


def slow_wave(
    time: np.ndarray, every_seconds: Seconds, rng: np.random.Generator
) -> np.ndarray:
    hz = whole_cycles_hz(1 / every_seconds, seconds_of(time))
    return np.asarray(np.sin(TWO_PI * hz * time + rng.uniform(0, TWO_PI)), dtype=float)


def room_echoes(
    count: int, tail_seconds: Seconds, rng: np.random.Generator
) -> np.ndarray:
    time = np.arange(count) / RATE
    decay = np.exp(-time * REVERB_DECAY_60_DB / tail_seconds)
    dark = band(noise(count, rng), 80, 2500) * decay
    air = band(noise(count, rng), 2500, 9000) * decay**2.5
    room = dark + 0.6 * air
    return np.asarray(
        room / max(float(np.sqrt((room**2).sum())), SILENT_BELOW), dtype=float
    )


def reverbed(
    dry: np.ndarray, tail_seconds: Seconds, rng: np.random.Generator, wet: float
) -> np.ndarray:
    count = max(min(int(tail_seconds * RATE), len(dry)), 1)
    room = room_echoes(count, tail_seconds, rng)
    size = 1 << (len(dry) + count).bit_length()
    echoes = np.fft.irfft(np.fft.rfft(dry, size) * np.fft.rfft(room, size), size)
    return np.asarray(dry + wet * echoes[: len(dry)], dtype=float)


def reverbed_round(
    dry: np.ndarray, tail_seconds: Seconds, rng: np.random.Generator, wet: float
) -> np.ndarray:
    room = np.zeros(len(dry))
    place_round(room, room_echoes(int(tail_seconds * RATE), tail_seconds, rng), 0)
    echoes = np.fft.irfft(np.fft.rfft(dry) * np.fft.rfft(room), len(dry))
    return np.asarray(dry + wet * echoes, dtype=float)


def place(
    out: np.ndarray, piece: np.ndarray, at_seconds: Seconds, level: float = 1.0
) -> None:
    start = int(at_seconds * RATE)
    fits = max(min(len(piece), len(out) - start), 0)
    out[start : start + fits] += level * piece[:fits]


def place_round(
    out: np.ndarray, piece: np.ndarray, at_seconds: Seconds, level: float = 1.0
) -> None:
    spots = (int(at_seconds * RATE) + np.arange(len(piece))) % len(out)
    np.add.at(out, spots, level * piece)
