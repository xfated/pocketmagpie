import tempfile
from pathlib import Path

import numpy as np

from pocketmagpie.song import RATE, Samples
from pocketmagpie.sound.timeline import Window, chosen_classifier
from pocketmagpie.state import Seconds, State, UserError, config
from pocketmagpie.tools import run_tool

# These were set on synthetic audio in the cloud and are not verified on real CapCut exports.
# A normal ending with a final chord after a pause may be proposed as a stitch.
FRAME_SECONDS = 0.05
SILENT_DB = -45
MIN_SILENCE_SECONDS = 0.5
TAIL_SECONDS = 15
BREAK_DB = -30
MIN_BREAK_SECONDS = 0.15
MOST_STITCH_SECONDS = 8
BEAT_TOLERANCE = 0.07
SAMPLE_BEFORE_SECONDS = 8
CENTROID_RATIO = 1.6
MIN_TALK_SECONDS = 2

FRAME_SIZE = int(FRAME_SECONDS * RATE)
EPSILON = 1e-6
CUT_DECIMALS = 2
ROUNDED_HALF_STEP: Seconds = 0.5 * 10**-CUT_DECIMALS
SOUND_CHECKS = ["silence", "ending stitch"]
TALKING_CHECK = "talking"


class Cut(State):
    start: Seconds
    end: Seconds
    reason: str


class Proposals(State):
    proposed: list[Cut]
    checked: list[str]


def frame_start(index: int) -> Seconds:
    return index * FRAME_SIZE / RATE


def frame_loudness(samples: Samples) -> np.ndarray:
    frames = len(samples) // FRAME_SIZE
    shaped = samples[: frames * FRAME_SIZE].reshape(frames, FRAME_SIZE)
    power = np.square(shaped, dtype=np.float32).mean(axis=1, dtype=np.float64)
    rms = np.sqrt(power)
    loudest = rms.max() if frames else 0
    return 20 * np.log10(np.maximum(rms, EPSILON) / max(loudest, EPSILON))


def quiet_runs(
    loudness: np.ndarray, below: float, shortest: Seconds
) -> list[tuple[int, int]]:
    runs, begin = [], None
    for place, value in enumerate([*loudness, 0.0]):
        if value < below and begin is None:
            begin = place
        elif value >= below and begin is not None:
            if frame_start(place - begin) >= shortest - EPSILON:
                runs.append((begin, place))
            begin = None
    return runs


def trailing_silence(loudness: np.ndarray) -> tuple[int, int] | None:
    runs = quiet_runs(loudness, SILENT_DB, MIN_SILENCE_SECONDS)
    if runs and runs[-1][1] == len(loudness) and runs[-1][0] > 0:
        return runs[-1]
    return None


def silence_at_the_ends(loudness: np.ndarray, length: Seconds) -> list[Cut]:
    cuts = []
    runs = quiet_runs(loudness, SILENT_DB, MIN_SILENCE_SECONDS)
    if runs and runs[0][0] == 0:
        cuts.append(
            Cut(start=0, end=frame_start(runs[0][1]), reason="silence at the start")
        )
    if trailing := trailing_silence(loudness):
        cuts.append(
            Cut(start=frame_start(trailing[0]), end=length, reason="silence at the end")
        )
    return cuts


def centroid(samples: Samples) -> float:
    spectrum = np.abs(np.fft.rfft(samples))
    pitches = np.fft.rfftfreq(len(samples), 1 / RATE)
    total = spectrum.sum()
    return float((pitches * spectrum).sum() / total) if total else 0.0


def off_the_beat(
    beats: list[Seconds], break_start: Seconds, stitch_start: Seconds
) -> bool:
    before = [b for b in beats if b < break_start]
    if len(before) < 2:
        return False
    gap = float(np.median(np.diff(before)))
    inside = [b for b in beats if b >= stitch_start]
    if not inside:
        return True
    near = sum(
        abs((b - before[-1]) - round((b - before[-1]) / gap) * gap) <= BEAT_TOLERANCE
        for b in inside
    )
    return near < len(inside) / 2


def different_sound(samples: Samples, break_start: Seconds, stitch: Samples) -> bool:
    begin = max(0, int((break_start - SAMPLE_BEFORE_SECONDS) * RATE))
    before = samples[begin : int(break_start * RATE)]
    if len(before) < RATE or len(stitch) < RATE // 10:
        return False
    low, high = sorted([centroid(before), centroid(stitch)])
    return low > 0 and high / low > CENTROID_RATIO


def last_break_near_the_end(
    loudness: np.ndarray, length: Seconds
) -> tuple[Seconds, Seconds] | None:
    tail_from = max(0, int((length - TAIL_SECONDS) * RATE / FRAME_SIZE))
    runs = [
        (begin, end)
        for begin, end in quiet_runs(loudness, BREAK_DB, MIN_BREAK_SECONDS)
        if begin >= max(tail_from, 1) and end < len(loudness)
    ]
    if not runs:
        return None
    return frame_start(runs[-1][0]), frame_start(runs[-1][1])


def why_stitched(
    samples: Samples,
    beats: list[Seconds],
    break_start: Seconds,
    stitch_start: Seconds,
    stitch_end: Seconds,
) -> list[str]:
    reasons = []
    if off_the_beat([b for b in beats if b < stitch_end], break_start, stitch_start):
        reasons.append("off the beat")
    stitch = samples[int(stitch_start * RATE) : int(stitch_end * RATE)]
    if different_sound(samples, break_start, stitch):
        reasons.append("different sound")
    return reasons


def ending_stitch(
    samples: Samples, loudness: np.ndarray, beats: list[Seconds], length: Seconds
) -> Cut | None:
    found = last_break_near_the_end(loudness, length)
    if not found:
        return None
    break_start, stitch_start = found
    silence = trailing_silence(loudness)
    stitch_end = frame_start(silence[0]) if silence else length
    if stitch_end - stitch_start > MOST_STITCH_SECONDS:
        return None
    reasons = why_stitched(samples, beats, break_start, stitch_start, stitch_end)
    if not reasons:
        return None
    return Cut(
        start=break_start, end=length, reason=f"ending stitch: {' and '.join(reasons)}"
    )


def talking(windows: list[Window]) -> list[Cut]:
    sure = config().sound_min_confidence
    cuts: list[Cut] = []
    for window in windows:
        speech = window.scores.get("speech", 0) >= sure
        music = window.scores.get("music", 0) >= sure
        if not speech or music:
            continue
        if cuts and window.start <= cuts[-1].end + EPSILON:
            cuts[-1] = cuts[-1].model_copy(update={"end": window.end})
        else:
            cuts.append(Cut(start=window.start, end=window.end, reason=TALKING_CHECK))
    return [cut for cut in cuts if cut.end - cut.start >= MIN_TALK_SECONDS - EPSILON]


def merged(cuts: list[Cut]) -> list[Cut]:
    joined: list[Cut] = []
    for cut in sorted(cuts, key=lambda c: (c.start, c.end)):
        if joined and cut.start <= joined[-1].end + EPSILON:
            last = joined[-1]
            reasons = [*last.reason.split("; "), cut.reason]
            joined[-1] = Cut(
                start=last.start,
                end=max(last.end, cut.end),
                reason="; ".join(dict.fromkeys(reasons)),
            )
        else:
            joined.append(cut)
    return [
        Cut(
            start=round(c.start, CUT_DECIMALS),
            end=round(c.end, CUT_DECIMALS),
            reason=c.reason,
        )
        for c in joined
    ]


def propose_cuts(
    samples: Samples, beats: list[Seconds], heard: list[Window] | None
) -> Proposals:
    length = len(samples) / RATE
    loudness = frame_loudness(samples)
    found = silence_at_the_ends(loudness, length)
    if stitch := ending_stitch(samples, loudness, beats, length):
        found.append(stitch)
    checked = list(SOUND_CHECKS)
    if heard is not None:
        found += talking(heard)
        checked.append(TALKING_CHECK)
    return Proposals(proposed=merged(found), checked=checked)


def heard_whole_song(flac: Path) -> list[Window] | None:
    try:
        classifier = chosen_classifier()
        classifier.check_ready()
        with tempfile.TemporaryDirectory(prefix="pmag-heard-") as scratch:
            wav = Path(scratch) / "sound.wav"
            run_tool(
                *("ffmpeg", "-i", flac, "-map", "0:a:0", "-ac", "1"),
                *("-c:a", "pcm_s16le"),
                output=wav,
                folder=Path(scratch),
                timeout=600,
            )
            return classifier.classify(wav)
    except UserError:
        return None
