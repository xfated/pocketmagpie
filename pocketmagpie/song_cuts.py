import tempfile
from pathlib import Path

import numpy as np

from pocketmagpie.song import RATE, Samples
from pocketmagpie.sound.timeline import Window, chosen_classifier
from pocketmagpie.state import Seconds, State, UserError, config
from pocketmagpie.tools import run_tool

# These were set on synthetic audio in the cloud and are not verified on real CapCut exports.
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

SOUND_CHECKS = ["silence", "ending stitch"]
TALKING_CHECK = "talking"


class Cut(State):
    start: Seconds
    end: Seconds
    reason: str


class Proposals(State):
    proposed: list[Cut]
    checked: list[str]


def frame_loudness(samples: Samples) -> np.ndarray:
    size = int(FRAME_SECONDS * RATE)
    frames = len(samples) // size
    shaped = samples[: frames * size].reshape(frames, size).astype(np.float64)
    rms = np.sqrt((shaped**2).mean(axis=1))
    loudest = rms.max() if frames else 0
    return 20 * np.log10(np.maximum(rms, 1e-9) / max(loudest, 1e-9))


def quiet_runs(
    loudness: np.ndarray, below: float, shortest: Seconds
) -> list[tuple[int, int]]:
    runs, begin = [], None
    for place, value in enumerate([*loudness, 0.0]):
        if value < below and begin is None:
            begin = place
        elif value >= below and begin is not None:
            if (place - begin) * FRAME_SECONDS >= shortest - 1e-9:
                runs.append((begin, place))
            begin = None
    return runs


def silence_at_the_ends(loudness: np.ndarray, length: Seconds) -> list[Cut]:
    cuts = []
    runs = quiet_runs(loudness, SILENT_DB, MIN_SILENCE_SECONDS)
    if runs and runs[0][0] == 0:
        cuts.append(
            Cut(start=0, end=runs[0][1] * FRAME_SECONDS, reason="silence at the start")
        )
    if runs and runs[-1][1] == len(loudness) and runs[-1][0] > 0:
        cuts.append(
            Cut(
                start=runs[-1][0] * FRAME_SECONDS,
                end=length,
                reason="silence at the end",
            )
        )
    return cuts


def centroid(samples: Samples) -> float:
    spectrum = np.abs(np.fft.rfft(samples))
    pitches = np.fft.rfftfreq(len(samples), 1 / RATE)
    total = spectrum.sum()
    return float((pitches * spectrum).sum() / total) if total else 0.0


def off_the_beat(
    beats: list[Seconds], break_start: Seconds, stitch_start: Seconds
) -> bool | None:
    before = [b for b in beats if b < break_start]
    if len(before) < 2:
        return None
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


def ending_stitch(
    samples: Samples, loudness: np.ndarray, beats: list[Seconds], length: Seconds
) -> Cut | None:
    tail_from = max(0, int((length - TAIL_SECONDS) / FRAME_SECONDS))
    runs = [
        (begin, end)
        for begin, end in quiet_runs(loudness, BREAK_DB, MIN_BREAK_SECONDS)
        if begin >= max(tail_from, 1) and end < len(loudness)
    ]
    if not runs:
        return None
    begin, end = runs[-1]
    break_start, stitch_start = begin * FRAME_SECONDS, end * FRAME_SECONDS
    if length - stitch_start > MOST_STITCH_SECONDS:
        return None
    reasons = []
    if off_the_beat(beats, break_start, stitch_start):
        reasons.append("off the beat")
    stitch = samples[int(stitch_start * RATE) :]
    if different_sound(samples, break_start, stitch):
        reasons.append("different sound")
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
        if cuts and window.start <= cuts[-1].end + 1e-6:
            cuts[-1] = cuts[-1].model_copy(update={"end": window.end})
        else:
            cuts.append(Cut(start=window.start, end=window.end, reason="talking"))
    return [cut for cut in cuts if cut.end - cut.start >= MIN_TALK_SECONDS - 1e-9]


def merged(cuts: list[Cut]) -> list[Cut]:
    joined: list[Cut] = []
    for cut in sorted(cuts, key=lambda c: (c.start, c.end)):
        if joined and cut.start <= joined[-1].end + 1e-6:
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
        Cut(start=round(c.start, 2), end=round(c.end, 2), reason=c.reason)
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
    classifier = chosen_classifier()
    try:
        classifier.check_ready()
    except UserError:
        return None
    with tempfile.TemporaryDirectory(prefix="pmag-heard-") as scratch:
        wav = Path(scratch) / "sound.wav"
        run_tool(
            *("ffmpeg", "-i", flac, "-map", "0:a:0", "-ac", "1", "-c:a", "pcm_s16le"),
            output=wav,
            folder=Path(scratch),
            timeout=600,
        )
        return classifier.classify(wav)
