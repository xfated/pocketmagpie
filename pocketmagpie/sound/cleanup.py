from pathlib import Path
from typing import Annotated

import numpy as np
from pydantic import Field, model_validator

from pocketmagpie.sound import Decibels
from pocketmagpie.sound.facts import RATE
from pocketmagpie.state import Seconds, State, UserError
from pocketmagpie.tools import run_tool

RESTART = "asetpts=PTS-STARTPTS"
CLEAN_DELAY_SECONDS = 0.025
TRIM_DECIBELS = -50
NORMAL_PEAK_DECIBELS = -1
GATE_ATTACK_MILLISECONDS = 1
GATE_RELEASE_MILLISECONDS = 20
PEAK_FLOOR = 1e-6


LowCutHertz = Annotated[float, Field(ge=20, le=2000, strict=True)]
HighCutHertz = Annotated[float, Field(ge=1000, le=20000, strict=True)]


def check_high_above_low(low: float | None, high: float | None) -> None:
    if low and high and high <= low:
        raise ValueError("high_cut must be above low_cut")


def _cut(name: str, hertz: float) -> list[str]:
    # One `highpass` or `lowpass` falls by only 12 dB an octave.
    return [f"{name}=f={hertz:g}"] * 2


def low_cut_filters(below: float | None) -> list[str]:
    return [] if below is None else _cut("highpass", below)


def high_cut_filters(above: float | None) -> list[str]:
    return [] if above is None else _cut("lowpass", above)


def clean_filters(clean: Decibels | None) -> list[str]:
    if clean is None:
        return []
    # `afftdn` plays everything 25 ms late and the file ends as long as before.
    return [f"afftdn=nr={clean:g}", f"atrim=start={CLEAN_DELAY_SECONDS}", RESTART]


class Cleanup(State):
    low_cut: LowCutHertz | None = Field(
        default=None, description="Hz: sound below this goes."
    )
    high_cut: HighCutHertz | None = Field(
        default=None, description="Hz: sound above this goes."
    )
    clean: Annotated[Decibels, Field(ge=1, le=40, strict=True)] | None = Field(
        default=None, description="Noise reduction in dB."
    )
    gate: Annotated[Decibels, Field(ge=-80, le=-10, strict=True)] | None = Field(
        default=None, description="dB: sound quieter than this is silenced."
    )
    trim: bool = Field(
        default=False,
        description="Remove the quiet at both ends, quiet being under the gate level "
        f"or {TRIM_DECIBELS} dB.",
    )
    fade_in: Seconds | None = Field(default=None, gt=0)
    fade_out: Seconds | None = Field(default=None, gt=0)
    normalise: bool = Field(
        default=False, description=f"Raise the peak to {NORMAL_PEAK_DECIBELS} dBFS."
    )

    @model_validator(mode="after")
    def _high_above_low(self) -> "Cleanup":
        check_high_above_low(self.low_cut, self.high_cut)
        return self

    def check_fades_fit(self, length: Seconds) -> None:
        if max(self.fade_in or 0, self.fade_out or 0) > length / 2:
            raise UserError(
                "A fade is longer than half of the sound. Fix: a shorter --fade-in or "
                "--fade-out"
            )


def _gate(level: Decibels | None) -> list[str]:
    if level is None:
        return []
    gate = f"agate=threshold={10 ** (level / 20):.6f}:ratio=9000:range=0"
    return [
        f"{gate}:attack={GATE_ATTACK_MILLISECONDS}:release={GATE_RELEASE_MILLISECONDS}"
    ]


def _trim(cleanup: Cleanup) -> list[str]:
    if not cleanup.trim:
        return []
    threshold = TRIM_DECIBELS if cleanup.gate is None else cleanup.gate
    quiet = f"silenceremove=start_periods=1:start_threshold={threshold}dB"
    return [quiet, "areverse", quiet, "areverse"]


def _fades(cleanup: Cleanup) -> list[str]:
    fade_in = [f"afade=t=in:d={cleanup.fade_in:g}"] if cleanup.fade_in else []
    fade_out = (
        ["areverse", f"afade=t=in:d={cleanup.fade_out:g}", "areverse"]
        if cleanup.fade_out
        else []
    )
    return [*fade_in, *fade_out]


def _before_fades(cleanup: Cleanup) -> list[str]:
    return [
        *low_cut_filters(cleanup.low_cut),
        *high_cut_filters(cleanup.high_cut),
        *clean_filters(cleanup.clean),
        *_gate(cleanup.gate),
        *_trim(cleanup),
    ]


def _filter_arguments(chain: list[str]) -> list[str]:
    return ["-af", ",".join(chain)] if chain else []


def _peak_decibels(source: Path, chain: list[str]) -> float:
    raw = run_tool("ffmpeg", "-i", source, *_filter_arguments(chain), "-f", "f32le")
    samples = np.frombuffer(raw, dtype="<f4")
    peak = float(np.abs(samples).max()) if len(samples) else 0
    return float(20 * np.log10(max(peak, PEAK_FLOOR)))


def _kept_length(source: Path, cleanup: Cleanup) -> Seconds:
    raw = run_tool(
        "ffmpeg",
        *("-i", source),
        *_filter_arguments(_before_fades(cleanup)),
        *("-ac", "1", "-ar", str(RATE), "-f", "f32le"),
    )
    if not raw:
        raise UserError(
            "Nothing is left after --gate and --trim. Fix: a lower --gate, or no --trim"
        )
    return len(raw) / 4 / RATE


def apply_cleanup(source: Path, target: Path, cleanup: Cleanup) -> None:
    cleanup.check_fades_fit(_kept_length(source, cleanup))
    chain = [*_before_fades(cleanup), *_fades(cleanup)]
    if cleanup.normalise:
        gain = NORMAL_PEAK_DECIBELS - _peak_decibels(source, chain)
        chain = [*chain, f"volume={gain:.3f}dB"]
    run_tool(
        "ffmpeg",
        "-i",
        source,
        *_filter_arguments(chain),
        *("-c:a", "pcm_s16le"),
        output=target,
        folder=target.parent,
    )
