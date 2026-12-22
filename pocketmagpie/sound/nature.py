from typing import Literal, NamedTuple, get_args

import numpy as np

from pocketmagpie.sound.synth import (
    RATE,
    TWO_PI,
    Kind,
    Settings,
    band,
    frequencies,
    noise,
    noise_band,
    place,
    place_round,
    ramp_in,
    reverbed_round,
    seconds_of,
    slow_wave,
    spectrum_shaped,
    steady,
    times,
    tone,
    whole_cycles_hz,
)
from pocketmagpie.state import Seconds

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


Shape = Literal["down", "up", "arch", "trill"]
SHAPES: tuple[Shape, ...] = get_args(Shape)
Manner = Literal["runs", "turns", "mixed"]
MANNERS: tuple[Manner, ...] = get_args(Manner)
BIRD_LOWEST_HZ, BIRD_HIGHEST_HZ = 2200.0, 7000.0
BIRD_AIR_LEVEL = 0.006
BIRD_REVERB_SECONDS = 1.1


class Syllable(NamedTuple):
    shape: Shape
    seconds: Seconds
    from_hz: float
    to_hz: float
    bend: float
    notes_per_second: float
    harmonic: float


class Bird(NamedTuple):
    repertoire: list[Syllable]
    manner: Manner
    gap_seconds: Seconds


def _syllable(shape: Shape, home_hz: float, rng: np.random.Generator) -> Syllable:
    low, high = home_hz * rng.uniform(0.72, 0.9), home_hz * rng.uniform(1.15, 1.45)
    seconds = rng.uniform(0.04, 0.14)
    ends = {
        "down": (high, low),
        "up": (low, high),
        "arch": (low, low * rng.uniform(0.9, 1.15)),
        "trill": (high, home_hz * rng.uniform(0.85, 0.95)),
    }[shape]
    if shape == "arch":
        seconds = rng.uniform(0.08, 0.18)
    if shape == "trill":
        seconds = rng.uniform(0.16, 0.18)
    return Syllable(
        shape,
        seconds,
        *ends,
        bend=rng.uniform(1.6, 3.0),
        notes_per_second=rng.uniform(17, 25),
        harmonic=rng.uniform(0.05, 0.15),
    )


def _bird(home_hz: float, rng: np.random.Generator) -> Bird:
    shapes = rng.permutation(len(SHAPES))[: int(rng.integers(2, 5))]
    return Bird(
        [_syllable(SHAPES[shape], home_hz, rng) for shape in shapes],
        MANNERS[int(rng.integers(len(MANNERS)))],
        rng.uniform(0.04, 0.13),
    )


def _soft_shape(along: np.ndarray) -> np.ndarray:
    rise = np.sin(np.clip(along / 0.3, 0, 1) * np.pi / 2) ** 2
    fall = np.sin(np.clip((1 - along) / 0.55, 0, 1) * np.pi / 2) ** 2
    return np.asarray(rise * fall, dtype=float)


def _pitch_path(syllable: Syllable, along: np.ndarray) -> np.ndarray:
    start, end = syllable.from_hz, syllable.to_hz
    if syllable.shape == "up":
        return np.asarray(start + (end - start) * along**syllable.bend, dtype=float)
    if syllable.shape == "arch":
        hump = np.sin(np.pi * along**0.8) * start * 0.17 * syllable.bend
        return np.asarray(start + (end - start) * along + hump, dtype=float)
    return np.asarray(end + (start - end) * (1 - along) ** syllable.bend, dtype=float)


def _sung(syllable: Syllable, pitch: float) -> np.ndarray:
    time = times(syllable.seconds)
    along = time / syllable.seconds
    loudness = _soft_shape(along)
    if syllable.shape == "trill":
        note = (time * syllable.notes_per_second) % 1
        along = np.clip(note / 0.75, 0, 1)
        loudness = loudness * _soft_shape(along)
    hz = np.clip(_pitch_path(syllable, along) * pitch, BIRD_LOWEST_HZ, BIRD_HIGHEST_HZ)
    whistle = tone(hz, time) + syllable.harmonic * tone(2 * hz, time)
    return np.asarray(whistle * loudness, dtype=float)


def _phrase_order(bird: Bird, count: int, rng: np.random.Generator) -> list[int]:
    kinds = len(bird.repertoire)
    if bird.manner == "runs":
        first = int(rng.integers(kinds))
        return [(first + number * kinds // count) % kinds for number in range(count)]
    if bird.manner == "turns":
        return [number % 2 for number in range(count)]
    return [int(one) for one in rng.integers(0, kinds, count)]


def _phrase(bird: Bird, rng: np.random.Generator) -> np.ndarray:
    parts = []
    for number in _phrase_order(bird, int(rng.integers(3, 9)), rng):
        pitch = 1 + rng.uniform(-0.025, 0.025)
        parts.append(_sung(bird.repertoire[number], pitch) * rng.uniform(0.6, 1.0))
        parts.append(np.zeros(len(times(bird.gap_seconds * rng.uniform(0.8, 1.25)))))
    return np.concatenate(parts[:-1])


def _singing(
    count: int, bird: Bird, first_at: Seconds, rng: np.random.Generator
) -> np.ndarray:
    track = np.zeros(count)
    length = count / RATE
    elapsed: Seconds = 0.0
    while True:
        phrase = _phrase(bird, rng)
        takes = len(phrase) / RATE + rng.uniform(1.0, 4.0)
        if elapsed and elapsed + takes > length:
            return track
        place_round(track, phrase, first_at + elapsed)
        elapsed += takes


def _birds(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright, count, length = settings.brightness, len(time), seconds_of(time)
    birds = int(rng.integers(3, 5))
    homes = rng.permutation(np.linspace(3300, 5200, birds))
    lift = 0.85 + 0.3 * bright
    air = noise_band(count, rng, 250, 2000 + 5000 * bright)
    made = BIRD_AIR_LEVEL * air
    for number in range(birds):
        bird = _bird(homes[number] * lift * rng.uniform(0.95, 1.05), rng)
        first_at = (number + rng.uniform(0.0, 0.5)) * length / birds
        track = _singing(count, bird, first_at, rng)
        far = 0.0 if number == 0 else rng.uniform(0.4, 1.0)
        if far:
            track = band(track, 1000, 9000 - 6000 * far + 3000 * bright)
        level = 1 - (0.85 - 0.25 * bright) * far
        wet = 0.12 + 0.6 * far * (1.2 - 0.5 * bright)
        made += level * reverbed_round(track, BIRD_REVERB_SECONDS, rng, wet)
    return np.asarray(made, dtype=float)


BUBBLE_SMALLEST_M, BUBBLE_LARGEST_M = 0.0004, 0.006
BUBBLE_BANK = 60
MINNAERT_HZ_METRES = 3
STREAM_WATER_LEVEL = 0.016
CLUSTER_BUBBLES = 5
CLUSTER_SPREAD_SECONDS = 0.015
CROWDING_HZ = 0.8


def _bubble(radius_m: float, rise: float) -> np.ndarray:
    """The pitch is Minnaert's resonance and the decay is van den Doel's fit, with the rise
    of Moss et al. 2009, "Sounding Liquids"."""
    hz = MINNAERT_HZ_METRES / radius_m
    decay = 0.13 / radius_m + 0.0072 * radius_m**-1.5
    time = times(5 / decay)
    ringing = tone(hz * (1 + rise * decay * time), time)
    return np.asarray(ringing * ramp_in(time, 0.001) * np.exp(-decay * time))


def _clustered_times(
    length: Seconds, per_second: float, rng: np.random.Generator
) -> np.ndarray:
    starts = rng.uniform(0, length, max(int(length * per_second / CLUSTER_BUBBLES), 1))
    crowding_hz = whole_cycles_hz(CROWDING_HZ, length)
    phase = rng.uniform(0, TWO_PI)
    crowding = 1 + 0.5 * np.sin(TWO_PI * crowding_hz * starts + phase)
    sizes = rng.poisson(CLUSTER_BUBBLES * crowding)
    spread = rng.exponential(CLUSTER_SPREAD_SECONDS, int(sizes.sum()))
    return np.asarray(np.repeat(starts, sizes) + spread, dtype=float)


def _stream(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright, count, length = settings.brightness, len(time), seconds_of(time)
    largest = BUBBLE_LARGEST_M * (1 - 0.45 * bright)
    radii = np.geomspace(BUBBLE_SMALLEST_M, largest, BUBBLE_BANK)
    bank = [_bubble(radius * rng.uniform(0.95, 1.05), 0.1) for radius in radii]
    share = radii ** -(0.7 + 0.5 * bright)
    offered = _clustered_times(length, 200 + 220 * bright, rng)
    picks = rng.choice(BUBBLE_BANK, len(offered), p=share / share.sum())
    levels = (radii[picks] / BUBBLE_LARGEST_M) ** 0.8 * rng.uniform(
        0.1, 1.0, len(offered)
    ) ** 1.5
    bubbles = np.zeros(count)
    for at, pick, level in zip(offered, picks, levels, strict=True):
        place_round(bubbles, bank[pick], at, level)
    water = noise_band(count, rng, 400, 2000 + 2000 * bright)
    swelling = 1 + 0.25 * slow_wave(time, 4, rng) + 0.15 * slow_wave(time, 1.7, rng)
    return np.asarray(bubbles + STREAM_WATER_LEVEL * water * swelling, dtype=float)


def _flutter(
    count: int, rng: np.random.Generator, per_second: float, depth: float
) -> np.ndarray:
    wander = noise_band(count, rng, per_second / 4, per_second)
    return np.asarray(np.exp(depth * wander), dtype=float)


def _waterfall(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright, count = settings.brightness, len(time)
    hz = frequencies(count)
    top = 1800 + 9000 * bright
    pinkish = (
        (hz / (hz + 120)) ** 2
        / np.maximum(hz, 30) ** 0.4
        / np.sqrt(1 + (hz / top) ** 2)
    )
    body = steady(spectrum_shaped(noise(count, rng), pinkish))
    spray = noise_band(count, rng, 2000, 5000 + 9000 * bright)
    rumble = noise_band(count, rng, 60, 200)
    return np.asarray(
        body * _flutter(count, rng, 14, 0.08)
        + (0.08 + 0.35 * bright) * spray * _flutter(count, rng, 25, 0.12)
        + (0.55 - 0.3 * bright) * rumble * _flutter(count, rng, 6, 0.18),
        dtype=float,
    )


CRACKLE_BANK = 48
FIRE_BURSTS_PER_SECOND = 2.2
FIRE_LONE_CLICKS_PER_SECOND = 5
FIRE_POPS_PER_SECOND = 0.45
FIRE_ROAR_LEVEL = 0.05
FIRE_HISS_LEVEL = 0.004
FIRE_PEAK_LIMIT = 0.4


def _crackle(brightness: float, rng: np.random.Generator) -> np.ndarray:
    seconds = rng.uniform(0.001, 0.005)
    time = times(seconds)
    low_hz = rng.uniform(1000, 3000) * (0.7 + 0.6 * brightness)
    high_hz = low_hz * rng.uniform(1.6, 3.0)
    snap = noise_band(4 * len(time), rng, low_hz, high_hz)[: len(time)]
    return np.asarray(snap * ramp_in(time, 0.0002) * np.exp(-time * 5 / seconds))


def _pop(brightness: float, rng: np.random.Generator) -> np.ndarray:
    time = times(0.08)
    body_hz = rng.uniform(140, 320) * (0.8 + 0.4 * brightness)
    body = tone(body_hz, time) * ramp_in(time, 0.001) * np.exp(-time * 70)
    snap = noise_band(len(time), rng, 800, 4000 + 4000 * brightness)
    return np.asarray(0.5 * body + 0.4 * snap * np.exp(-time * 350), dtype=float)


def _crackle_levels(count: int, rng: np.random.Generator) -> np.ndarray:
    return np.asarray(np.minimum(0.07 * (1 + rng.pareto(1.3, count)), 1.0))


def _crackle_times(length: Seconds, rng: np.random.Generator) -> np.ndarray:
    bursts = max(int(length * FIRE_BURSTS_PER_SECOND), 1)
    found = [rng.uniform(0, length, int(length * FIRE_LONE_CLICKS_PER_SECOND))]
    for start in rng.uniform(0, length, bursts):
        gaps = rng.exponential(rng.uniform(0.008, 0.05), int(rng.pareto(1.2) * 4) % 24)
        found.append(start + np.concatenate([[0.0], np.cumsum(gaps)]))
    return np.concatenate(found)


def _campfire(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright, count, length = settings.brightness, len(time), seconds_of(time)
    roar = noise_band(count, rng, 80, 250 + 300 * bright) * _flutter(count, rng, 8, 0.4)
    hiss = noise_band(count, rng, 1500, 4000 + 6000 * bright)
    made = FIRE_ROAR_LEVEL * roar + FIRE_HISS_LEVEL * (0.5 + bright) * hiss * _flutter(
        count, rng, 2, 0.3
    )
    bank = [_crackle(bright, rng) for _ in range(CRACKLE_BANK)]
    offered = _crackle_times(length, rng)
    for at, level in zip(offered, _crackle_levels(len(offered), rng), strict=True):
        place_round(made, bank[int(rng.integers(CRACKLE_BANK))], at, level)
    for at in rng.uniform(0, length, max(int(length * FIRE_POPS_PER_SECOND), 1)):
        place_round(made, _pop(bright, rng), at, rng.uniform(0.5, 1.0))
    return np.asarray(FIRE_PEAK_LIMIT * np.tanh(made / FIRE_PEAK_LIMIT), dtype=float)


CICADA_SWELL_LOWEST = 0.12


def _cicada(time: np.ndarray, centre_hz: float, rng: np.random.Generator) -> np.ndarray:
    length = seconds_of(time)
    near = np.exp(-(((frequencies(len(time)) - centre_hz) / (0.07 * centre_hz)) ** 2))
    rasp = steady(spectrum_shaped(noise(len(time), rng), near))
    pulses_hz = whole_cycles_hz(rng.uniform(100, 170), length)
    wavering = 0.6 * slow_wave(time, 0.4, rng)
    cycle = 0.5 + 0.5 * np.cos(TWO_PI * pulses_hz * time + wavering)
    rise = 0.5 + 0.5 * slow_wave(time, rng.uniform(3, 6), rng)
    swelling = CICADA_SWELL_LOWEST + (1 - CICADA_SWELL_LOWEST) * rise**1.5
    return np.asarray(rasp * (0.05 + cycle**3) * swelling, dtype=float)


def _cicadas(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    insects = int(rng.integers(2, 4))
    homes = rng.permutation(np.linspace(-500, 500, insects))
    made = np.zeros(len(time))
    for number in range(insects):
        centre_hz = 5000 + 1500 * settings.brightness + homes[number]
        level = 1.0 if number == 0 else rng.uniform(0.25, 0.55)
        made += level * _cicada(time, centre_hz + rng.uniform(-150, 150), rng)
    return made


UNDERWATER_GROUP_EVERY_SECONDS = 3.5


def _bubble_group(brightness: float, rng: np.random.Generator) -> np.ndarray:
    made = np.zeros(int(2.0 * RATE))
    at: Seconds = 0.0
    base_hz = rng.uniform(350, 600) * (0.8 + 0.5 * brightness)
    for _ in range(int(rng.integers(5, 13))):
        hz = np.clip(base_hz * rng.uniform(0.75, 1.5), 300, 900)
        place(made, _bubble(MINNAERT_HZ_METRES / hz, 0.25), at, rng.uniform(0.25, 1.0))
        at += rng.exponential(0.07) + 0.02
    return made


def _underwater(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright, count, length = settings.brightness, len(time), seconds_of(time)
    hz = frequencies(count)
    muffled = (hz / (hz + 40)) ** 2 / np.sqrt(1 + (hz / (250 + 450 * bright)) ** 8)
    deep = muffled / np.maximum(hz, 40) ** 0.5
    water = steady(spectrum_shaped(noise(count, rng), deep))
    swelling = 1 + 0.3 * slow_wave(time, 6, rng) + 0.2 * slow_wave(time, 2.7, rng)
    groups = max(round(length / UNDERWATER_GROUP_EVERY_SECONDS), 1)
    bubbles = np.zeros(count)
    for number in range(groups):
        at = (number + rng.uniform(0.1, 0.7)) * length / groups
        place_round(bubbles, _bubble_group(bright, rng), at, rng.uniform(0.5, 1.0))
    heard = reverbed_round(bubbles, 0.6, rng, 0.35)
    return np.asarray(0.3 * water * swelling + 1.2 * heard, dtype=float)


KINDS: dict[str, Kind] = {
    "waves": Kind(16, _waves, "Surf breaking on a beach: under a sea shot.", 120, True),
    "wind": Kind(12, _wind, "Gusting wind: hills, open places.", 120, True),
    "crickets": Kind(8, _crickets, "Night insects: an evening outdoors.", 120, True),
    "drip": Kind(0.5, _drip, "A water drop: a tiny detail.", 0.5),
    "applause": Kind(4, _applause, "A crowd clapping, thinning out: a win.", 30),
    "birds": Kind(
        12, _birds, "A few small birds calling: a quiet morning background.", 120, True
    ),
    "stream": Kind(12, _stream, "A brook running: by a stream, in woods.", 120, True),
    "waterfall": Kind(12, _waterfall, "A waterfall's steady rush.", 120, True),
    "campfire": Kind(
        12, _campfire, "A wood fire: low roar, crackles and pops.", 120, True
    ),
    "cicadas": Kind(
        10, _cicadas, "Cicadas' rasping drone: a hot summer day.", 120, True
    ),
    "underwater": Kind(
        12,
        _underwater,
        "Muffled water and rising bubbles: under the surface.",
        120,
        True,
    ),
}
