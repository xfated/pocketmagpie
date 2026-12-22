import numpy as np

from pocketmagpie.sound.synth import (
    Kind,
    Settings,
    frequencies,
    noise,
    noise_band,
    place,
    place_round,
    ramp_in,
    seconds_of,
    slow_wave,
    spectrum_shaped,
    steady,
    times,
    tone,
)

WAVE_EVERY_SECONDS = 7.5
CLAPS_PER_SECOND = 90
CLAP_VOICES = 16
CLAP_AIR = 0.15


def _wave_envelopes(
    period: float, rng: np.random.Generator
) -> tuple[np.ndarray, np.ndarray]:
    time = times(period * 1.3)
    breaks_at = period * rng.uniform(0.45, 0.55)
    since = np.maximum(time - breaks_at, 0)
    building = np.sin(np.clip(time / breaks_at, 0, 1) * np.pi / 2) ** 2
    ending = np.clip((period * 1.3 - time) / (period * 0.3), 0, 1)
    body = np.where(time < breaks_at, building, np.exp(-since / (period * 0.22)))
    after = ramp_in(since, period * 0.05) * np.exp(-since / (period * 0.18))
    return body * ending, after * ending


def _waves(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright, count, length = settings.brightness, len(time), seconds_of(time)
    waves = max(round(length / WAVE_EVERY_SECONDS), 1)
    period = length / waves
    swelling = np.full(count, 0.15)
    foaming = np.full(count, 0.03)
    for number in range(waves):
        body, foam = _wave_envelopes(period, rng)
        level = rng.uniform(0.7, 1.0)
        place_round(swelling, body, number * period, level)
        place_round(foaming, foam, number * period, level)
    water = noise_band(count, rng, 70, 500 + 2500 * bright)
    fizz = noise_band(count, rng, 1500 + 1500 * bright, 5000 + 10000 * bright)
    return np.asarray(
        water * swelling + (0.6 + 1.2 * bright) * fizz * foaming, dtype=float
    )


def _whistle(count: int, hz: float, rng: np.random.Generator) -> np.ndarray:
    near = np.exp(-(((frequencies(count) - hz) / (0.03 * hz)) ** 2))
    return steady(spectrum_shaped(noise(count, rng), near))


def _wind(time: np.ndarray, settings: Settings, rng: np.random.Generator) -> np.ndarray:
    bright, count = settings.brightness, len(time)
    gust = 0.65 + 0.25 * slow_wave(time, 6, rng) + 0.1 * slow_wave(time, 2.3, rng)
    low = noise_band(count, rng, 80, 350 + 900 * bright)
    high = noise_band(count, rng, 400, 1200 + 4500 * bright)
    whistle = _whistle(count, 600 + 900 * bright, rng)
    return np.asarray(
        low * gust + (0.15 + 0.3 * bright) * high * gust**2 + 0.15 * whistle * gust**4,
        dtype=float,
    )


def _chirp(hz: float) -> np.ndarray:
    pulse_time = times(0.018)
    pulse = tone(hz, pulse_time) * np.sin(np.pi * pulse_time / pulse_time[-1]) ** 2
    chirp = np.zeros(len(times(0.09)))
    for number in range(3):
        place(chirp, pulse, number * 0.033)
    return chirp


def _crickets(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    length = seconds_of(time)
    made = np.zeros(len(time))
    for insect in range(int(rng.integers(2, 4))):
        hz = 4100 + 700 * settings.brightness + rng.uniform(-100, 200)
        chirp = _chirp(hz)
        chirps = max(round(length * rng.uniform(1.4, 2.6)), 1)
        level = 1.0 if insect == 0 else rng.uniform(0.25, 0.6)
        start = 0.0 if insect == 0 else rng.uniform(0, length)
        for number in range(chirps):
            at = start + (number + rng.uniform(-0.04, 0.04)) * length / chirps
            place_round(made, chirp, at, level)
    return made


def _drip(time: np.ndarray, settings: Settings, rng: np.random.Generator) -> np.ndarray:
    drop_time = times(0.12)
    start_hz = 600 * (0.6 + 0.8 * settings.brightness) * rng.uniform(0.9, 1.1)
    hz = start_hz * (1 + np.minimum(drop_time / 0.04, 1.2))
    drop = tone(hz, drop_time) * ramp_in(drop_time, 0.003) * np.exp(-drop_time * 45)
    made = np.zeros(len(time))
    for at, level in ((0.0, 1.0), (0.11, 0.25), (0.23, 0.08)):
        place(made, drop, at, level)
    return made


def _clap(settings: Settings, rng: np.random.Generator) -> np.ndarray:
    time = times(0.03)
    centre_hz = (700 + 1500 * settings.brightness) * rng.uniform(0.6, 1.6)
    snap = noise_band(len(time), rng, centre_hz * 0.7, centre_hz * 1.8)
    air = noise_band(len(time), rng, 6000, 12000)
    slap = ramp_in(time, 0.001) * np.exp(-time * rng.uniform(180, 320))
    return np.asarray((snap + CLAP_AIR * air) * slap, dtype=float)


def _crowd_level(time: np.ndarray, length: float) -> np.ndarray:
    gathering = np.clip(0.4 + time / (0.12 * length), 0, 1)
    thinning = np.clip((length - time) / (0.45 * length), 0, 1)
    return np.asarray(gathering * thinning, dtype=float)


def _applause(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    length = seconds_of(time)
    voices = [_clap(settings, rng) for _ in range(CLAP_VOICES)]
    offered = rng.uniform(0, length, max(int(length * CLAPS_PER_SECOND * 1.4), 1))
    crowd = _crowd_level(offered, length)
    kept = rng.random(len(offered)) < crowd
    made = np.zeros(len(time))
    place(made, voices[0], 0, 0.3)
    for at, level in zip(offered[kept], crowd[kept], strict=True):
        voice = voices[int(rng.integers(CLAP_VOICES))]
        place(made, voice, at, rng.uniform(0.2, 1.0) * np.sqrt(level))
    return np.asarray(np.tanh(made / 3) * 3, dtype=float)


KINDS: dict[str, Kind] = {
    "waves": Kind(16, _waves, "Surf breaking on a beach: under a sea shot.", 120, True),
    "wind": Kind(12, _wind, "Gusting wind: hills, open places.", 120, True),
    "crickets": Kind(8, _crickets, "Night insects: an evening outdoors.", 120, True),
    "drip": Kind(0.5, _drip, "A water drop: a tiny detail.", 0.5),
    "applause": Kind(4, _applause, "A crowd clapping, thinning out: a win.", 30),
}
