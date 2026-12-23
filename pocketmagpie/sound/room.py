import io
import wave
from pathlib import Path

import numpy as np
from pydantic import Field, model_validator

from pocketmagpie.sound.cleanup import (
    HighCutHertz,
    LowCutHertz,
    check_high_above_low,
)
from pocketmagpie.sound.library import (
    SoundRecord,
    check_free_name,
    read_record,
    read_sound,
    sounds,
    store_sound,
)
from pocketmagpie.sound.synth import REVERB_DECAY_60_DB, SILENT_BELOW
from pocketmagpie.state import Seconds, State, UserError, replace_file
from pocketmagpie.tools import run_tool

TREATED_RATE = 48000
LONGEST_TREATED_SECONDS = 600
PEAK_LIMIT_DECIBELS = -1
ROOM_STARTS_SECONDS = 0.012
ROOM_RAMP_SECONDS = 0.02
ROOM_LOWEST_HZ, ROOM_HIGHEST_HZ = 300, 3000
ROOM_SEED = 3
DEFAULT_ROOM_SECONDS = 0.7
BYTES_PER_SAMPLE = 3
FULL_SCALE = 2 ** (8 * BYTES_PER_SAMPLE - 1) - 1
CARRIED_OVER = {
    "source",
    "licence",
    "credit",
    "cleared",
    "role",
    "lines",
    "url",
    "clip",
}


class Treatment(State):
    low_cut: LowCutHertz | None = None
    high_cut: HighCutHertz | None = None
    room: float = Field(default=0, ge=0, le=1)
    room_seconds: Seconds = Field(default=DEFAULT_ROOM_SECONDS, ge=0.2, le=3)

    @model_validator(mode="after")
    def _high_above_low(self) -> "Treatment":
        check_high_above_low(self.low_cut, self.high_cut)
        return self

    @property
    def changes_nothing(self) -> bool:
        return self.low_cut is None and self.high_cut is None and not self.room


def _channels(source: Path) -> int:
    found = run_tool(
        "ffprobe",
        *("-select_streams", "a:0", "-show_entries", "stream=channels"),
        *("-of", "csv=p=0", source),
    )
    return int(found.split()[0])


def _gentle_cuts(treatment: Treatment) -> list[str]:
    # One filter each, 12 dB an octave, as in the sample the user chose. The cuts of
    # `sounds clean` are two, which takes audibly more off a voice.
    wanted = (("highpass", treatment.low_cut), ("lowpass", treatment.high_cut))
    return [f"{name}=f={hertz:g}" for name, hertz in wanted if hertz is not None]


def _cut(source: Path, treatment: Treatment) -> np.ndarray:
    channels = _channels(source)
    # In the file's own 16 bits a filter that rings past full scale would clip.
    chain = [
        f"aformat=sample_fmts=dblp:sample_rates={TREATED_RATE}",
        *_gentle_cuts(treatment),
    ]
    raw = run_tool(
        "ffmpeg",
        *("-i", source, "-map", "0:a:0", "-af", ",".join(chain)),
        *("-c:a", "pcm_f64le", "-f", "f64le"),
    )
    return np.frombuffer(raw, dtype="<f8").reshape(-1, channels)


def _band_limited_noise(count: int) -> np.ndarray:
    noise = np.random.default_rng(ROOM_SEED).standard_normal(count)
    hz = np.fft.rfftfreq(count, 1 / TREATED_RATE)
    below_highest = 1 / np.sqrt(1 + (hz / ROOM_HIGHEST_HZ) ** 4)
    above_lowest = (hz / ROOM_LOWEST_HZ) ** 2 / np.sqrt(1 + (hz / ROOM_LOWEST_HZ) ** 4)
    band = np.fft.rfft(noise) * below_highest * above_lowest
    return np.asarray(np.fft.irfft(band, count), dtype=float)


def _room_response(seconds: Seconds) -> np.ndarray:
    count = round(seconds * TREATED_RATE)
    time = np.arange(count) / TREATED_RATE
    ramp = np.clip((time - ROOM_STARTS_SECONDS) / ROOM_RAMP_SECONDS, 0, 1)
    decay = np.exp(-REVERB_DECAY_60_DB * time / seconds)
    # Filtered before the envelope: the filter would otherwise smear sound ahead of it.
    response = _band_limited_noise(count) * ramp * decay
    return np.asarray(response / np.sqrt((response**2).sum()), dtype=float)


def _in_room(dry: np.ndarray, level: float, seconds: Seconds) -> np.ndarray:
    # Not ffmpeg: its `aecho` sounds grainy and `afir` normalises differently
    # between versions.
    response = _room_response(seconds)
    whole = len(dry) + len(response) - 1
    size = 1 << whole.bit_length()
    spectrum = np.fft.rfft(response, size)
    wet = np.empty((whole, dry.shape[1]))
    for channel in range(dry.shape[1]):
        echoes = np.fft.irfft(np.fft.rfft(dry[:, channel], size) * spectrum, size)
        wet[:, channel] = level * echoes[:whole]
    wet[: len(dry)] += dry
    return wet


def under_the_peak_limit(samples: np.ndarray) -> np.ndarray:
    limit = 10 ** (PEAK_LIMIT_DECIBELS / 20)
    peak = max(float(np.abs(samples).max()), SILENT_BELOW)
    return samples * min(limit / peak, 1)


def wav_bytes(samples: np.ndarray) -> bytes:
    whole = np.round(samples * FULL_SCALE).astype("<i4")
    low_bytes = whole.reshape(-1, 1).view(np.uint8)[:, :BYTES_PER_SAMPLE]
    made = io.BytesIO()
    with wave.open(made, "wb") as out:
        out.setnchannels(samples.shape[1])
        out.setsampwidth(BYTES_PER_SAMPLE)
        out.setframerate(TREATED_RATE)
        out.writeframes(low_bytes.tobytes())
    return made.getvalue()


def treated(
    source: Path,
    treatment: Treatment,
    silent_before: Seconds = 0,
    silent_after: Seconds = 0,
) -> np.ndarray:
    cut = _cut(source, treatment)
    if not len(cut):
        raise UserError(f"{source.stem} has no sound in it")
    ends = (round(silent_before * TREATED_RATE), round(silent_after * TREATED_RATE))
    samples = np.pad(cut, (ends, (0, 0)))
    if treatment.room:
        return _in_room(samples, treatment.room, treatment.room_seconds)
    return samples


def treat_sound(sound: str, name: str, treatment: Treatment) -> Path:
    if treatment.changes_nothing:
        raise UserError(
            "There is nothing to do. Fix: give --low-cut, --high-cut or --room above 0"
        )
    source = sounds.check(sound)
    check_free_name(name)
    if read_sound(source) > LONGEST_TREATED_SECONDS:
        raise UserError(
            f"{sound} is over {LONGEST_TREATED_SECONDS // 60} minutes. "
            "Fix: treat a shorter sound"
        )
    known = read_record(source).model_dump(include=CARRIED_OVER)
    record = SoundRecord.model_validate(known)
    content = wav_bytes(under_the_peak_limit(treated(source, treatment)))
    return store_sound(name, record, lambda target: replace_file(target, content))
