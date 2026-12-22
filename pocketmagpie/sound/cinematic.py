import numpy as np

from pocketmagpie.sound.synth import (
    TWO_PI,
    Kind,
    Settings,
    band,
    cutoffs,
    lowpassed,
    noise,
    noise_band,
    phone_harmonics,
    place_round,
    ramp_in,
    remaining,
    reverbed,
    saw,
    seconds_of,
    slow_wave,
    steady,
    stretch_beyond,
    swell,
    times,
    tone,
    whole_cycles_hz,
)

C1_HZ = 32.7
IMPACT_SECONDS, PING_SECONDS = 2.5, 3.0
IMPACT_DRIVE = 3
BRAAM_ATTACK_ACCENT = 1.5
STING_ATTACK_ACCENT = 3.0
PING_STRIKE_ACCENT = 1.0
BRAAM_PARTIALS = 48
BRAAM_DETUNE = 0.004
CYMBAL_PARTIALS = 40
STING_SEMITONES = (0, 1, 2, 12, 13)
HEARTBEATS_PER_MINUTE = (65, 80)
DUB_AFTER_SECONDS = 0.3


def _impact(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright, count = settings.brightness, len(time)
    stretch = stretch_beyond(time, IMPACT_SECONDS)
    hz = (35 + 95 * np.exp(-time * 10)) * (0.85 + 0.3 * bright)
    swept = tone(hz, time) + 0.25 * tone(2 * hz, time)
    low = np.tanh(IMPACT_DRIVE * swept)
    fall = np.exp(-time * 2.5 / stretch) * (1 + 0.5 * np.exp(-time * 20))
    body = (low + phone_harmonics(low, 3)) * fall
    click = noise_band(count, rng, 1000, 4000 + 10000 * bright) * np.exp(-time * 250)
    crack = noise_band(count, rng, 200, 800 + 6000 * bright) * np.exp(-time * 14)
    dry = body + (0.12 + 0.2 * bright) * click + (0.22 + 0.2 * bright) * crack
    return reverbed(dry * ramp_in(time, 0.002), 1.8 * stretch, rng, 0.25)


def _braam_voice(
    hz: float, time: np.ndarray, cutoff_hz: np.ndarray, rng: np.random.Generator
) -> np.ndarray:
    sag = 1 - 0.03 * time / seconds_of(time)
    return np.asarray(
        sum(
            saw(
                hz * (1 + side * rng.uniform(0.5, 1) * BRAAM_DETUNE) * sag,
                partials=BRAAM_PARTIALS,
                cutoff_hz=cutoff_hz,
            )
            for side in (-1, 1)
        ),
        dtype=float,
    )


def _braam(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    length = seconds_of(time)
    opening = swell(len(time), min(0.15 / length, 0.3))
    cutoff_hz = 250 + (400 + 4000 * settings.brightness) * opening
    brass = np.asarray(
        sum(
            level * _braam_voice(C1_HZ * octave, time, cutoff_hz, rng)
            for octave, level in ((1, 0.9), (2, 1.0), (4, 0.8))
        ),
        dtype=float,
    )
    held = 1 - 0.45 * time / length + BRAAM_ATTACK_ACCENT * np.exp(-time * 5)
    release = np.minimum(remaining(time) / 0.45, 1) ** 1.5
    envelope = ramp_in(time, min(0.1, length * 0.2)) * held * release
    driven = np.tanh(2 * steady(brass))
    bite = 1.5 * settings.brightness * band(driven, 500, 5000)
    return reverbed((driven + bite) * envelope, 1.5, rng, 0.2)


def _sub_drop(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright = settings.brightness
    hz = 90 * (28 / 90) ** (time / seconds_of(time)) * (0.85 + 0.3 * bright)
    low = tone(hz, time) + (0.2 + 0.35 * bright) * tone(2 * hz, time)
    heard = low + 1.2 * phone_harmonics(low, 4)
    fade = remaining(time) ** 0.7
    return np.asarray(heard * fade * ramp_in(time, 0.01), dtype=float)


def _downer(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright, length = settings.brightness, seconds_of(time)
    fall = 0.25 ** (time / length)
    top_hz = (330 + 440 * bright) * fall
    cluster = sum(
        saw(top_hz * ratio * rng.uniform(0.995, 1.005), 10, 4 * top_hz)
        for ratio in (1.0, 1.06, 1.5)
    )
    air = steady(lowpassed(noise(len(time), rng), (1000 + 9000 * bright) * fall))
    fade = remaining(time) ** 1.3 * ramp_in(time, min(0.02, length * 0.1))
    return np.asarray((cluster + 0.5 * air) * fade, dtype=float)


def _drone(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright, length = settings.brightness, seconds_of(time)
    root_hz = 55 * (0.85 + 0.3 * bright)
    partials = (
        (1.0, 1.0),
        (1.007, 0.7),
        (1.5, 0.4),
        (2.0, 0.35),
        (3.01, 0.2 + 0.3 * bright),
        (4.02, 0.1 + 0.4 * bright),
    )
    low = np.asarray(
        sum(
            level
            * np.sin(TWO_PI * whole_cycles_hz(root_hz * ratio, length) * time)
            * (1 + 0.35 * slow_wave(time, rng.uniform(5, 11), rng))
            for ratio, level in partials
        ),
        dtype=float,
    )
    air = noise_band(len(time), rng, 150, 400 + 3000 * bright)
    breathing = 1 + 0.5 * slow_wave(time, 9, rng)
    heard = low + 0.3 * phone_harmonics(low, 4)
    return np.asarray(heard + (0.08 + 0.2 * bright) * air * breathing, dtype=float)


def _in_phase_at_end(hz: np.ndarray, cutoff_hz: np.ndarray) -> np.ndarray:
    return saw(hz[::-1], 16, cutoff_hz[::-1])[::-1]


def _tonal_riser(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright = settings.brightness
    along = time / seconds_of(time)
    root_hz = (110 + 80 * bright) * 4**along
    tones = sum(
        _in_phase_at_end(
            root_hz * ratio * rng.uniform(0.996, 1.004), (2 + 8 * bright) * root_hz
        )
        for ratio in (1.0, 1.5, 2.0)
    )
    air = steady(lowpassed(noise(len(time), rng), cutoffs(len(time), bright, True)))
    shakes = np.cumsum(3 + 13 * along**2) / len(time) * seconds_of(time)
    tremolo = 1 - 0.25 * (1 - np.cos(TWO_PI * (shakes - shakes[-1])))
    surge = 1 + np.exp(-(seconds_of(time) - time) / 0.05)
    return np.asarray((tones + 0.4 * air) * tremolo * along**3 * surge, dtype=float)


def _reverse_cymbal(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright, count = settings.brightness, len(time)
    top_hz = 5000 + 9000 * bright
    metal = sum(
        np.sin(TWO_PI * hz * time + rng.uniform(0, TWO_PI))
        for hz in rng.uniform(400 + 1500 * bright, top_hz, CYMBAL_PARTIALS)
    )
    wash = noise_band(count, rng, 2000 + 3000 * bright, top_hz + 4000)
    grown = np.exp(-(seconds_of(time) - time) / (seconds_of(time) * 0.28))
    return np.asarray((0.7 * steady(metal) + wash) * grown, dtype=float)


def _ping(time: np.ndarray, settings: Settings, rng: np.random.Generator) -> np.ndarray:
    bright = settings.brightness
    base_hz = 700 * (0.7 + 0.6 * bright)
    partials = ((1.0, 1.0), (2.32, 0.5), (3.86, 0.35), (5.19, 0.2))
    stretch = stretch_beyond(time, PING_SECONDS)
    metal = sum(
        level
        * np.sin(TWO_PI * base_hz * ratio * time)
        * np.exp(-time * 0.9 / stretch * ratio**0.7)
        for ratio, level in partials
    )
    strike = 1 + PING_STRIKE_ACCENT * np.exp(-time * 40)
    struck = np.asarray(metal * ramp_in(time, 0.001) * strike, dtype=float)
    return reverbed(struck, 2.5 * stretch, rng, 0.15)


def _sting(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright, length = settings.brightness, seconds_of(time)
    root_hz = 233 * (0.75 + 0.5 * bright)
    vibrato = 1 + 0.006 * np.sin(TWO_PI * 5.5 * time)
    strings = sum(
        saw(
            root_hz * 2 ** (step / 12) * rng.uniform(0.997, 1.003) * vibrato,
            20,
            1200 + 5000 * bright,
        )
        for step in STING_SEMITONES
    )
    bowing = 1 - 0.2 * (1 + np.sin(TWO_PI * 11 * time + rng.uniform(0, TWO_PI)))
    attack = min(0.15, length * 0.25)
    accent = 1 + STING_ATTACK_ACCENT * np.exp(-time * 5)
    envelope = ramp_in(time, attack) ** 2 * accent * remaining(time) ** 0.8
    return reverbed(np.asarray(strings * bowing * envelope, dtype=float), 1.5, rng, 0.3)


def _heart_thump(hz: float, settings: Settings, rng: np.random.Generator) -> np.ndarray:
    time = times(0.2)
    pitch = (hz + 20 * np.exp(-time * 40)) * (0.8 + 0.6 * settings.brightness)
    skin = noise_band(len(time), rng, 60, 150 + 900 * settings.brightness)
    body = tone(pitch, time) + 0.35 * tone(2 * pitch, time) + 0.2 * skin
    return np.asarray(body * ramp_in(time, 0.006) * np.exp(-time * 28), dtype=float)


def _heartbeat(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    length = seconds_of(time)
    beats = max(round(length * rng.uniform(*HEARTBEATS_PER_MINUTE) / 60), 1)
    every = length / beats
    lub = _heart_thump(48, settings, rng)
    dub = _heart_thump(58, settings, rng)
    made = np.zeros(len(time))
    for beat in range(beats):
        place_round(made, lub, beat * every)
        place_round(made, dub, beat * every + min(DUB_AFTER_SECONDS, every * 0.4), 0.7)
    return np.asarray(made + 0.4 * phone_harmonics(made, 4), dtype=float)


def _whip(time: np.ndarray, settings: Settings, rng: np.random.Generator) -> np.ndarray:
    bright, count = settings.brightness, len(time)
    crack_at = 0.65 * seconds_of(time)
    since = time - crack_at
    before = np.clip(time / crack_at, 0, 1)
    rising = lowpassed(noise(count, rng), cutoffs(count, bright, True))
    air = steady(rising) * np.where(since < 0, before**3, 0)
    snap = noise_band(count, rng, 1200, 5000 + 12000 * bright)
    crack = snap * np.where(since < 0, 0, np.exp(-np.maximum(since, 0) * 110))
    return np.asarray(0.25 * air + crack, dtype=float)


def _ringing(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    hz = 3000 + 3000 * settings.brightness
    beating_hz = rng.uniform(1.0, 2.5)
    pair = np.sin(TWO_PI * hz * time) + 0.6 * np.sin(TWO_PI * (hz + beating_hz) * time)
    envelope = ramp_in(time, min(0.08, seconds_of(time) * 0.1)) * remaining(time) ** 1.5
    return np.asarray(pair * envelope, dtype=float)


KINDS: dict[str, Kind] = {
    "impact": Kind(
        IMPACT_SECONDS, _impact, "A deep trailer hit with a tail: a title lands.", 8
    ),
    "braam": Kind(3, _braam, "A huge low brass blast: once, for the big reveal.", 8),
    "sub_drop": Kind(2, _sub_drop, "A bass tone sliding down: after a hit.", 6),
    "downer": Kind(2, _downer, "A falling, fading sweep: energy leaves a scene.", 8),
    "drone": Kind(
        20, _drone, "A low tense bed: under suspense or a slow reveal.", 120, True
    ),
    "tonal_riser": Kind(3, _tonal_riser, "A pitched build to a cut or a title.", 10),
    "reverse_cymbal": Kind(1.5, _reverse_cymbal, "A cymbal sucked into the cut.", 5),
    "ping": Kind(
        PING_SECONDS, _ping, "A metal ping with a long echo: a quiet key moment.", 8
    ),
    "sting": Kind(2, _sting, "A tense string stab: a shock or a twist.", 6),
    "heartbeat": Kind(4, _heartbeat, "A lub-dub heartbeat: waiting, nerves.", 60, True),
    "whip": Kind(0.35, _whip, "A rush and a crack: a whip pan or a snap zoom.", 2),
    "ringing": Kind(4, _ringing, "Ringing ears: after a blast or a shock.", 15),
}
