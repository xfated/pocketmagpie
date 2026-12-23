import numpy as np

from pocketmagpie.sound.synth import (
    RATE,
    TWO_PI,
    Kind,
    Settings,
    band,
    frequencies,
    lowpassed,
    noise,
    noise_band,
    place,
    place_round,
    ramp_in,
    remaining,
    saw,
    seconds_of,
    spectrum_shaped,
    steady,
    stretch_beyond,
    times,
    tone,
    whole_cycles_hz,
)
from pocketmagpie.state import Seconds

BEEP_HZ = 1000
SCRATCH_PLACES = (0, 0.15, 0.35, 0.55, 0.75, 0.88, 1)
SCRATCH_SPEEDS = (0.15, 1.0, 0.0, -0.85, 0.0, 0.5, 0.0)
KEY_GAP_SECONDS = (0.11, 0.17)
KEYLESS_END_SECONDS = 0.1
CASH_REGISTER_SECONDS = 1.2
CLAW_TICKS_PER_SECOND = (18, 24)
CRACKLES_PER_SECOND = 12
SHIMMER_SECONDS = 1.8
CHIME_NOTES_HZ = (659.26, 523.25)
CHIME_SECOND_NOTE_AT = 0.45
CHIME_NOTE_SECONDS = 1.8
CHIME_SECONDS = CHIME_SECOND_NOTE_AT + CHIME_NOTE_SECONDS
CHIME_PARTIALS = ((1, 1.0), (2, 0.18))
CHIME_ATTACK_SECONDS = 0.008
CHIME_RELEASE_SECONDS = 0.2
SHIMMER_SEMITONES = (0, 2, 4, 7, 9, 12, 14, 16, 19, 21, 24, 26, 28, 31)


def _beep(time: np.ndarray, settings: Settings, rng: np.random.Generator) -> np.ndarray:
    return tone(BEEP_HZ * 2 ** (2 * settings.brightness - 1), time)


def _scratch(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright = settings.brightness
    places = np.asarray(SCRATCH_PLACES, dtype=float)
    places[1:-1] += rng.uniform(-0.04, 0.04, len(places) - 2)
    hand = np.interp(time / seconds_of(time), places, SCRATCH_SPEEDS)
    speed = np.abs(hand)
    groove = saw((300 + 900 * bright) * speed, 14, 1500 + 6000 * bright)
    dust = lowpassed(noise(len(time), rng), 200 + (1500 + 8000 * bright) * speed)
    return np.asarray((groove + 0.6 * steady(dust)) * np.sqrt(speed), dtype=float)


def _tape_stop(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright = settings.brightness
    speed = remaining(time) ** 1.5
    root_hz = 220 * (0.7 + 0.6 * bright) * speed
    chord = sum(
        saw(root_hz * ratio, 12, (3 + 12 * bright) * root_hz + 1)
        for ratio in (1.0, 1.26, 1.5)
    )
    return band(chord * remaining(time) ** 0.4, 30, 18000)


def _rewind(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright, length = settings.brightness, seconds_of(time)
    along = time / length
    chirps = np.cumsum(14 + 22 * along) * length / len(time)
    number = chirps.astype(int)
    pitches = rng.uniform(0.7, 1.4, int(number[-1]) + 1)[number]
    within = chirps - number
    warble = 1 + 0.12 * np.sin(TWO_PI * 47 * time)
    hz = (600 + 1600 * bright) * (1 + 0.8 * along) * pitches * (0.6 + within) * warble
    chatter = saw(hz, 5) * np.sin(np.pi * within) ** 0.5
    hiss = noise_band(len(time), rng, 2000, 6000 + 8000 * bright)
    made = chatter + (0.1 + 0.2 * bright) * hiss
    return np.asarray(made * ramp_in(time, min(0.04, length * 0.2)), dtype=float)


def _click(
    seconds: float, high_hz: float, rng: np.random.Generator, decay: float
) -> np.ndarray:
    time = times(seconds)
    snap = noise_band(len(time), rng, 700, high_hz)
    return np.asarray(snap * ramp_in(time, 0.0005) * np.exp(-time * decay), dtype=float)


def _keystroke(settings: Settings, rng: np.random.Generator) -> np.ndarray:
    high_hz = (2500 + 7000 * settings.brightness) * rng.uniform(0.8, 1.2)
    time = times(0.12)
    thock_hz = (150 + 150 * settings.brightness) * rng.uniform(0.85, 1.15)
    made = 0.2 * tone(thock_hz, time) * ramp_in(time, 0.001) * np.exp(-time * 90)
    place(made, _click(0.02, high_hz, rng, 350), 0, 0.5)
    place(made, _click(0.015, high_hz * 1.3, rng, 450), rng.uniform(0.05, 0.08), 0.2)
    return np.asarray(made, dtype=float)


def _typing(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    made = np.zeros(len(time))
    at = 0.0
    while at == 0 or at < seconds_of(time) - KEYLESS_END_SECONDS:
        place(made, _keystroke(settings, rng), at, rng.uniform(0.6, 1.0))
        at += rng.uniform(*KEY_GAP_SECONDS)
    return made


def _till_bell(hz: float, stretch: float, rng: np.random.Generator) -> np.ndarray:
    time = times(stretch)
    partials = ((1.0, 1.0), (2.0, 0.3), (2.76, 0.45), (5.4, 0.2))
    rung = sum(
        level
        * np.sin(TWO_PI * hz * ratio * rng.uniform(0.999, 1.001) * time)
        * np.exp(-time * 4 / stretch * ratio**0.5)
        for ratio, level in partials
    )
    return np.asarray(rung * ramp_in(time, 0.001), dtype=float)


def _cash_register(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright = settings.brightness
    pace = min(seconds_of(time) / CASH_REGISTER_SECONDS, 1)
    stretch = stretch_beyond(time, CASH_REGISTER_SECONDS)
    made = np.zeros(len(time))
    for at in (0.0, 0.08):
        place(made, _click(0.04, 2000 + 6000 * bright, rng, 150), at * pace, 0.3)
    bell_hz = 2000 * (0.75 + 0.5 * bright)
    place(made, _till_bell(bell_hz, stretch, rng), 0.18 * pace, 0.7)
    place(made, _till_bell(bell_hz * 1.335, stretch, rng), 0.3 * pace)
    return made


def _buzzer(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright = settings.brightness
    hz = np.full(len(time), 140 * (0.8 + 0.4 * bright))
    squares = sum(
        saw(hz * ratio, 39, 500 + 5000 * bright, every=2) for ratio in (1.0, 1.06)
    )
    return np.asarray(squares, dtype=float)


def _static(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright, count, length = settings.brightness, len(time), seconds_of(time)
    hiss = noise_band(count, rng, 300, 2500 + 11000 * bright)
    spikes = noise(count, rng) * (rng.random(count) < 60 / RATE) * 12
    crackle = band(spikes, 500, 4000 + 10000 * bright)
    steps = max(round(length * 14), 1)
    levels = rng.uniform(0.5, 1.0, steps)
    levels[rng.random(steps) < 0.15] = 0.08
    stepped = levels[np.arange(count) * steps // count]
    hz = frequencies(count)
    gain = spectrum_shaped(stepped, np.exp(-((hz / 250) ** 2)))
    return np.asarray((hiss + crackle) * gain, dtype=float)


def _claw_tick(settings: Settings, rng: np.random.Generator) -> np.ndarray:
    time = times(0.02)
    snap = _click(0.02, 2000 + 7000 * settings.brightness, rng, 400)
    knock = noise_band(len(time), rng, 80, 500) * np.exp(-time * 220)
    return np.asarray(0.4 * snap + 0.7 * knock * ramp_in(time, 0.001), dtype=float)


def _projector(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright, count, length = settings.brightness, len(time), seconds_of(time)
    hum = sum(
        level * np.sin(TWO_PI * whole_cycles_hz(hz, length) * time)
        for hz, level in ((100, 0.18), (200, 0.08), (300, 0.04))
    )
    whir = noise_band(count, rng, 200, 900 + 4000 * bright)
    made = np.asarray(hum + (0.05 + 0.05 * bright) * whir, dtype=float)
    ticks = max(round(length * rng.uniform(*CLAW_TICKS_PER_SECOND)), 1)
    claws = [_claw_tick(settings, rng) for _ in range(6)]
    for number in range(ticks):
        at = (number + rng.uniform(-0.05, 0.05)) * length / ticks
        place_round(made, claws[number % len(claws)], at, rng.uniform(0.7, 1.0))
    return made


def _scattered(
    count: int, hits: int, shape: np.ndarray, rng: np.random.Generator
) -> np.ndarray:
    drops = np.zeros(count)
    loudness = np.minimum(rng.exponential(1.0, hits), 3) * rng.choice((-1, 1), hits)
    np.add.at(drops, rng.integers(0, count, hits), loudness)
    return spectrum_shaped(drops, np.fft.rfft(shape, count))


def _vinyl(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    bright, count, length = settings.brightness, len(time), seconds_of(time)
    hiss = noise_band(count, rng, 500, 3000 + 9000 * bright)
    crackle = _click(0.004, 3000 + 9000 * bright, rng, 1500)
    pop = _click(0.02, 1500 + 2000 * bright, rng, 300)
    crackles = _scattered(
        count, max(round(length * CRACKLES_PER_SECOND), 2), crackle, rng
    )
    pops = _scattered(count, max(round(length * 0.4), 1), pop, rng)
    return np.asarray(0.05 * hiss + 0.25 * crackles + 0.5 * pops, dtype=float)


def _clock_tick(hz: float, settings: Settings, rng: np.random.Generator) -> np.ndarray:
    time = times(0.08)
    pitch = hz * (0.7 + 0.6 * settings.brightness)
    wood = tone(pitch, time) + 0.4 * tone(pitch * 2.6, time)
    struck = wood * ramp_in(time, 0.001) * np.exp(-time * 110)
    place(struck, _click(0.008, 4000 + 8000 * settings.brightness, rng, 800), 0, 0.3)
    return np.asarray(struck, dtype=float)


def _clock(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    length = seconds_of(time)
    ticks = max(2 * round(length / 2), 2)
    tick = _clock_tick(2200, settings, rng)
    tock = _clock_tick(1700, settings, rng)
    made = np.zeros(len(time))
    for number in range(ticks):
        place_round(made, tock if number % 2 else tick, number * length / ticks)
    return made


def chime_notes(rate: int, seconds: Seconds, pitch: float = 1) -> np.ndarray:
    made = np.zeros(round(seconds * rate))
    for note_hz, start_seconds in zip(
        CHIME_NOTES_HZ, (0, CHIME_SECOND_NOTE_AT), strict=True
    ):
        start = round(start_seconds * rate)
        ring = np.arange(min(round(CHIME_NOTE_SECONDS * rate), len(made) - start))
        time = ring / rate
        bell = sum(
            level
            * np.sin(TWO_PI * note_hz * pitch * number * time)
            * np.exp(-time * (2.6 + number))
            for number, level in CHIME_PARTIALS
        )
        attack = np.minimum(time / CHIME_ATTACK_SECONDS, 1)
        release = np.clip((len(ring) / rate - time) / CHIME_RELEASE_SECONDS, 0, 1)
        made[start : start + len(ring)] += bell * attack * release
    return made


def _chime(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    return chime_notes(RATE, seconds_of(time), 0.5 + settings.brightness)


def _shimmer(
    time: np.ndarray, settings: Settings, rng: np.random.Generator
) -> np.ndarray:
    length = seconds_of(time)
    base_hz = 1500 * (0.7 + 0.6 * settings.brightness)
    stretch = stretch_beyond(time, SHIMMER_SECONDS)
    ring = times(0.8 * stretch)
    made = np.zeros(len(time))
    for number, step in enumerate(SHIMMER_SEMITONES):
        hz = base_hz * 2 ** (step / 12) * rng.uniform(0.995, 1.005)
        bell = tone(hz, ring) + 0.3 * tone(min(hz * 2.76, 19000), ring)
        bell *= ramp_in(ring, 0.002) * np.exp(-ring * 7 / stretch)
        along = (number + rng.uniform(0, 0.6)) / len(SHIMMER_SEMITONES)
        place(made, bell, along * length * 0.55, rng.uniform(0.5, 1.0))
    return made


KINDS: dict[str, Kind] = {
    "beep": Kind(0.5, _beep, "A flat tone: censor a word, or a camera beep."),
    "scratch": Kind(0.5, _scratch, "A record scratch: stop, wait, what?", 2),
    "tape_stop": Kind(1, _tape_stop, "Music slowing to a halt: a freeze frame.", 4),
    "rewind": Kind(1.2, _rewind, "Chattering tape: jump back in time.", 6),
    "typing": Kind(2.5, _typing, "Keys being typed: text appearing on screen.", 30),
    "cash_register": Kind(
        CASH_REGISTER_SECONDS, _cash_register, "Cha-ching: a price or a bargain.", 3
    ),
    "buzzer": Kind(0.7, _buzzer, "A wrong answer buzzer: a fail.", 3),
    "static": Kind(
        0.5, _static, "Broken signal noise: a cut as bad reception.", 30, True
    ),
    "projector": Kind(
        10, _projector, "A film projector running: old film looks.", 120, True
    ),
    "vinyl": Kind(10, _vinyl, "Record crackle: warmth under a memory.", 120, True),
    "clock": Kind(
        4,
        _clock,
        "A ticking clock: time passing or running out. One tick a second at an even "
        "whole number of seconds.",
        120,
        True,
    ),
    "chime": Kind(
        CHIME_SECONDS, _chime, "Two falling soft bell notes: an announcement comes."
    ),
    "shimmer": Kind(
        SHIMMER_SECONDS, _shimmer, "A run of little bells going up: magic.", 6
    ),
}
