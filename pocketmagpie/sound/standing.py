from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise
from typing import Literal, NamedTuple

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from numpy.typing import NDArray

from pocketmagpie.assemble import Revision, load_revision
from pocketmagpie.captions import Caption, KnownWords, known_words
from pocketmagpie.render import draft_reel
from pocketmagpie.sound import Placed, mix
from pocketmagpie.sound.library import sounds
from pocketmagpie.sound.loudness import limiter
from pocketmagpie.state import (
    ROUNDED_TIME_SECONDS,
    CheckSettings,
    Folder,
    Seconds,
    State,
    and_joined,
    folder_settings,
)
from pocketmagpie.tools import required_tools, run_tool

RATE = 32000
WINDOW_SAMPLES = RATE // 10
HOP_SAMPLES = WINDOW_SAMPLES // 2
WINDOWS_AT_ONCE = 512
BAND_EDGES_HZ = (40, 150, 300, 600, 1200, 2400, 4800, 9600, 16000)
COUNTED_UNDER_STRONGEST_DECIBELS = 30
SILENT_POWER = 1e-6
MOST_DECIBELS = 60.0
DECODED_AT_ONCE = 4
# The owner's judgement of one voice over a song, 8 dB too loud, was measured over these
# windows. The pauses between words must not count: there the song is meant to come back.
WORDS_UNDER_LOUDEST_DECIBELS = 25

Powers = NDArray[np.float64]
Samples = NDArray[np.float32] | NDArray[np.float64]
Problem = Literal["buried", "loud"]


class SoundLevel(State):
    number: int
    sound: str
    at: Seconds
    stands_out: float
    louder: float | None
    problem: Problem | None


class VoiceLevel(State):
    sound: str | None
    shot: int | None
    at: Seconds
    over_song: float
    problem: Literal["song_near_voice"] | None

    @property
    def name(self) -> str:
        return self.sound or f"shot {self.shot}"


class SoundLevels(State):
    sounds: list[SoundLevel]
    voices: list[VoiceLevel]
    warnings: list[str]


def band_powers(samples: Samples, length: int) -> Powers:
    padded = np.zeros(HOP_SAMPLES + length + WINDOW_SAMPLES)
    kept = samples[:length]
    padded[HOP_SAMPLES : HOP_SAMPLES + len(kept)] = kept
    windows = sliding_window_view(padded, WINDOW_SAMPLES)[::HOP_SAMPLES]
    taper = np.hanning(WINDOW_SAMPLES)
    scale = 2 / (WINDOW_SAMPLES * np.sum(taper**2))
    hertz = np.fft.rfftfreq(WINDOW_SAMPLES, 1 / RATE)
    bands = [(hertz >= low) & (hertz < high) for low, high in pairwise(BAND_EDGES_HZ)]
    found = []
    for first in range(0, len(windows), WINDOWS_AT_ONCE):
        spectrum = np.fft.rfft(windows[first : first + WINDOWS_AT_ONCE] * taper)
        power = np.abs(spectrum) ** 2 * scale
        found.append(np.stack([power[:, band].sum(axis=1) for band in bands], axis=1))
    return np.concatenate(found)


def _decibels(ratio: float) -> float:
    if ratio <= 0:
        return -MOST_DECIBELS
    decibels = np.clip(10 * np.log10(ratio), -MOST_DECIBELS, MOST_DECIBELS)
    return round(float(decibels), 1)


def _stands_out(effect: Powers, under: Powers) -> float:
    counted = effect >= effect.max() * 10 ** (-COUNTED_UNDER_STRONGEST_DECIBELS / 10)
    return _decibels(float(np.max(effect[counted] / (under[counted] + SILENT_POWER))))


def _louder(effect: Powers, under: Powers) -> float | None:
    totals = under.sum(axis=1)
    heard = totals[totals > SILENT_POWER]
    if not len(heard):
        return None
    return _decibels(float(effect.sum(axis=1).max() / np.median(heard)))


def compare(effect: Powers, under: Powers) -> tuple[float, float | None]:
    return _stands_out(effect, under), _louder(effect, under)


def over_song(voice: Powers, song: Powers, lines: Sequence[Caption]) -> float | None:
    spoken = voice.sum(axis=1)
    middles = np.arange(len(spoken)) * HOP_SAMPLES / RATE
    inside = np.full(len(spoken), not lines)
    for line in lines:
        inside |= (middles >= line.start) & (middles <= line.end)
    loudest = spoken[inside].max(initial=0)
    if loudest <= SILENT_POWER:
        return None
    floor = loudest * 10 ** (-WORDS_UNDER_LOUDEST_DECIBELS / 10)
    words = inside & (spoken >= floor)
    under = song.sum(axis=1)[words].mean() + SILENT_POWER
    return _decibels(float(spoken[words].mean() / under))


def problem(
    stands_out: float, louder: float | None, checks: CheckSettings
) -> Problem | None:
    if stands_out < checks.sound_buried:
        return "buried"
    if louder is not None and louder > checks.sound_loud:
        return "loud"
    return None


def _heard_powers(voices: mix.Voices, length: Seconds) -> Powers:
    # ffmpeg turns mono into stereo at 3 dB less on each side, so both sides of a comparison
    # go through stereo.
    as_mixed = [] if voices.mixed else [mix.fade_tail(length), limiter()]
    last = ",".join([*as_mixed, mix.STEREO])
    raw = run_tool(
        "ffmpeg",
        *voices.inputs,
        *("-map", voices.output(0), *voices.filters(length, 0, last)),
        *("-t", f"{length:.6f}", "-ar", str(RATE), "-f", "f32le"),
        timeout=60 + 10 * length,
    )
    left, right = np.frombuffer(raw, np.float32).reshape(-1, 2).T
    samples = round(length * RATE)
    return band_powers(left, samples) + band_powers(right, samples)


def _all_heard_powers(heard: list[mix.Voices], length: Seconds) -> list[Powers]:
    with ThreadPoolExecutor(DECODED_AT_ONCE) as pool:
        return list(pool.map(lambda each: _heard_powers(each, length), heard))


def measured_sounds(
    cut: Revision, reel: mix.Reel, checks: CheckSettings
) -> tuple[list[SoundLevel], list[str]]:
    warnings: list[str] = []
    placed = [
        (number, use, voice)
        for number, use in enumerate(cut.sounds, 1)
        if (voice := mix.effect_voice_of(number, use, reel, warnings))
    ]
    each_alone = [mix.Voices([voice]) for _, _, voice in placed]
    spoken = [voice for _, use, voice in placed if use.voice]
    everything_else = mix.voices(
        cut.model_copy(update={"sounds": []}), reel, []
    ).also_ducked_by(spoken)
    under, *alone = _all_heard_powers([everything_else, *each_alone], reel.length)
    found = []
    for (number, use, _), effect in zip(placed, alone, strict=True):
        stands_out, louder = compare(effect, under)
        found.append(
            SoundLevel(
                number=number,
                sound=use.sound,
                at=use.at,
                stands_out=stands_out,
                louder=louder,
                problem=problem(stands_out, None if use.voice else louder, checks),
            )
        )
    return found, warnings


class _Speaking(NamedTuple):
    sound: str | None
    shot: int | None
    at: Seconds
    alone: mix.Voices
    lines: list[Caption]


def _lines_of_use(use: Placed, lines: list[Caption]) -> list[Caption]:
    span = mix.span_of(use, sounds.check(use.sound))
    first = span.begins - ROUNDED_TIME_SECONDS
    last = span.begins + span.heard + ROUNDED_TIME_SECONDS
    return [
        line
        for line in lines
        if line.sound == use.sound and first <= line.start and line.end <= last
    ]


def _placed_speaking(
    cut: Revision, reel: mix.Reel, words: KnownWords
) -> list[_Speaking]:
    found = []
    for number, use in enumerate(cut.sounds, 1):
        if use.voice and (voice := mix.effect_voice_of(number, use, reel, [])):
            said = _lines_of_use(use, words.lines)
            if said or use.sound not in words.sounds_with_lines:
                alone = mix.Voices([voice])
                found.append(_Speaking(use.sound, None, use.at, alone, said))
    return found


def _talking_shots(
    cut: Revision, reel: mix.Reel, lines: list[Caption]
) -> list[_Speaking]:
    found = []
    for clip, span in zip(cut.clips, reel.spans, strict=True):
        said = [line for line in lines if line.clip == clip.slot]
        if not said:
            continue
        this_shot = cut.model_copy(update={"clips": [clip]})
        alone = mix.clip_voices(this_shot, reel._replace(spans=[span]), [])
        if alone.each:
            found.append(_Speaking(None, clip.slot, said[0].start, alone, said))
    return found


def measured_voices(
    cut: Revision, reel: mix.Reel, words: KnownWords, checks: CheckSettings
) -> list[VoiceLevel]:
    speaking = [
        *_placed_speaking(cut, reel, words),
        *_talking_shots(cut, reel, words.lines),
    ]
    if not speaking:
        return []
    keys = list(mix.voices(cut, reel, []).keys)
    dipped = mix.song_voice(cut, reel, []).also_ducked_by(keys)
    song, *alone = _all_heard_powers(
        [dipped, *(each.alone for each in speaking)], reel.length
    )
    found = []
    for each, voice in zip(speaking, alone, strict=True):
        over = over_song(voice, song, each.lines)
        if over is None:
            continue
        near = over < checks.song_near_voice
        found.append(
            VoiceLevel(
                sound=each.sound,
                shot=each.shot,
                at=each.at,
                over_song=over,
                problem="song_near_voice" if near else None,
            )
        )
    return found


def _nobody_listened(cut: Revision, words: KnownWords) -> list[str]:
    insets = [
        number
        for number, inset in enumerate(cut.insets, 1)
        if inset.sound is not None and not inset.freeze
    ]
    named = []
    for noun, numbers in (("shot", words.not_listened), ("inset", insets)):
        if numbers:
            plural = "s" if len(numbers) > 1 else ""
            named.append(f"{noun}{plural} {and_joined(numbers)}")
    if not named:
        return []
    warning = (
        f"Nobody looked for words in the sound of {and_joined(named)}. If someone "
        "talks in a shot, run pmag captions, then this again. Insets are never "
        "listened to."
    )
    return [warning]


def sound_levels(folder: Folder) -> SoundLevels:
    cut = load_revision(folder)
    words = known_words(folder, cut)
    unheard = _nobody_listened(cut, words)
    if not cut.sounds and not words.lines:
        return SoundLevels(sounds=[], voices=[], warnings=unheard)
    required_tools("ffmpeg", "ffprobe")
    checks = folder_settings(folder).checks
    reel = draft_reel(folder, cut)
    found, warnings = measured_sounds(cut, reel, checks) if cut.sounds else ([], [])
    return SoundLevels(
        sounds=found,
        voices=measured_voices(cut, reel, words, checks),
        warnings=warnings + unheard,
    )
