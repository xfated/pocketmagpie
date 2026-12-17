from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import NamedTuple

import numpy as np

from pocketmagpie.assemble import Clip, Revision
from pocketmagpie.scan import File, original
from pocketmagpie.sound import Decibels, Placed
from pocketmagpie.sound.library import check_sound, read_sound
from pocketmagpie.state import Folder, Seconds, file_hash
from pocketmagpie.tools import run_tool

RESTART = "asetpts=PTS-STARTPTS"
PEAK_LIMIT_DECIBELS = -1.5
TAIL_FADE_SECONDS = 0.05
CLIP_SLACK_SECONDS = 0.5


class Voices(NamedTuple):
    inputs: list[str | Path]
    chains: list[str]
    sources: list[str]

    def output(self, song_input: int) -> str:
        return "[out]" if len(self.chains) > 1 else f"{song_input}:a:0"

    def filters(self, length: Seconds, song_input: int, finish: str = "") -> list[str]:
        after = bus(len(self.chains), length, finish)
        if len(self.chains) == 1:
            return ["-af", ",".join([*self.chains, *after])]
        stereo = "aformat=channel_layouts=stereo"
        lines, names = [], ""
        for number, chain in enumerate(self.chains, song_input):
            lines.append(f"[{number}:a]{chain},{stereo}[v{number}]")
            names += f"[v{number}]"
        lines.append(f"{names}{','.join(after)}[out]")
        return ["-filter_complex", ";".join(lines)]


class Reel(NamedTuple):
    folder: Folder
    song: Path
    files: dict[str, File]
    spans: list[tuple[Seconds, Seconds]]
    length: Seconds


Source = Callable[[Revision, Reel, list[str]], Voices]
Stage = Callable[[int, Seconds], list[str]]


NO_VOICES = Voices([], [], [])


def join(*parts: Voices) -> Voices:
    return Voices(
        [item for part in parts for item in part.inputs],
        [item for part in parts for item in part.chains],
        [item for part in parts for item in part.sources],
    )


def song_voice(cut: Revision, reel: Reel, warnings: list[str]) -> Voices:
    song = cut.settings.song
    fade = min(song.fade_out, reel.length)
    inputs: list[str | Path] = [
        *("-ss", f"{song.start:.6f}", "-t", f"{reel.length:.6f}", "-i", reel.song)
    ]
    chain = f"afade=t=out:st={reel.length - fade:.6f}:d={fade:.6f}"
    return Voices(inputs, [chain], [file_hash(reel.song)])


def clip_voices(cut: Revision, reel: Reel, warnings: list[str]) -> Voices:
    found = [NO_VOICES]
    for clip, (first, end) in zip(cut.clips, reel.spans, strict=True):
        if clip.sound is not None:
            file = reel.files[clip.file]
            found.append(_clip_voice(reel.folder, clip, file, first, end, warnings))
    return join(*found)


def effect_voices(cut: Revision, reel: Reel, warnings: list[str]) -> Voices:
    found = [NO_VOICES]
    for number, use in enumerate(cut.sounds, 1):
        path = check_sound(use.sound)
        whole = read_sound(path)
        played = min(whole, use.length or whole)
        if use.at >= reel.length:
            warnings.append(
                f"Sound {number}, {use.sound} is left out: it starts after the reel ends."
            )
            continue
        if use.at + played > reel.length:
            warnings.append(
                f"Sound {number}, {use.sound} is cut short at {reel.length:.2f} s."
            )
        found.append(
            Voices(["-i", path], [effect_voice(use, played)], [file_hash(path)])
        )
    return join(*found)


SOURCES: list[Source] = [song_voice, clip_voices, effect_voices]


def voices(cut: Revision, reel: Reel, warnings: list[str]) -> Voices:
    return join(*(source(cut, reel, warnings) for source in SOURCES))


def _sum(count: int, length: Seconds) -> list[str]:
    return [f"amix=inputs={count}:duration=first:normalize=0:dropout_transition=0"]


def _fade_tail(count: int, length: Seconds) -> list[str]:
    fade = min(TAIL_FADE_SECONDS, length)
    return [f"afade=t=out:st={length - fade:.6f}:d={fade:.6f}"]


def _limit(count: int, length: Seconds) -> list[str]:
    return [limiter()]


STAGES: list[Stage] = [_sum, _fade_tail, _limit]


def limiter() -> str:
    # Without `latency` the limiter delays the sound by its attack, 5 ms.
    return f"alimiter=limit={PEAK_LIMIT_DECIBELS}dB:level=disabled:latency=1"


def bus(count: int, length: Seconds, finish: str) -> list[str]:
    stages = [] if count == 1 else [f for stage in STAGES for f in stage(count, length)]
    return [*stages, *([finish] if finish else [])]


def loudness(voices: Voices, length: Seconds, wanted: float) -> str:
    meter = "ebur128=metadata=1,ametadata=print:key=lavfi.r128.I:file=-"
    gain, louder = 0.0, "volume=0dB"
    for _ in range(4):  # The limiter takes some of the gain back, so measure again.
        measured = voices.filters(length, 0, f"{louder},{meter}")
        printed = run_tool(
            "ffmpeg", *voices.inputs, "-map", voices.output(0), *measured, "-f", "null"
        )
        missing = wanted - float(printed.decode().rsplit("=", 1)[-1])
        if abs(missing) < 0.2 or missing > 50:  # Silence can't be made louder.
            break
        gain += missing
        louder = f"volume={gain:.2f}dB,{limiter()}"
    return louder


def sound_rate(path: Path) -> int | None:
    found = run_tool(
        *("ffprobe", "-select_streams", "a:0"),
        *("-show_entries", "stream=sample_rate", "-of", "csv=p=0", path),
    )
    return int(found.split()[0]) if found.strip() else None


def _atempo(speed: float) -> list[str]:
    """`atempo` takes factors from 0.5 to 2."""
    steps = []
    while speed < 0.5:
        steps.append("atempo=0.5")
        speed /= 0.5
    while speed > 2:
        steps.append("atempo=2")
        speed /= 2
    return [*steps, f"atempo={speed:.6f}"]


def _delay(seconds: Seconds) -> str:
    return f"adelay=delays={seconds * 1000:.3f}:all=1"


def _shift(lag: Seconds) -> str:
    if lag >= 0:
        return _delay(lag)
    return f"atrim=start={-lag:.6f},{RESTART}"


def _trim(span: Seconds) -> list[str]:
    return [f"atrim=duration={span:.6f}", RESTART]


@cache
def _lag(speed: float, rate: int) -> Seconds:
    """`atempo` plays the start early by a time that depends on the speed, the sample rate
    and the version of ffmpeg, so it is measured on a beep of known time. `rubberband`
    was worse: it is only in some builds, and it was up to 40 ms off at 0.125."""
    beep_at, beep_length = 0.5, 0.1
    beep = f"aevalsrc='if(between(t,{beep_at},{beep_at + beep_length}),sin(2*PI*1000*t),0)'"
    chain = [*_atempo(speed), *_trim(2 / speed)]
    raw = run_tool(
        "ffmpeg",
        *("-filter_complex", f"{beep}:s={rate}:d=2,{','.join(chain)}[out]"),
        *("-map", "[out]", "-f", "f32le"),
    )
    energy = np.frombuffer(raw, np.float32).astype(np.float64) ** 2
    heard = float(np.sum(energy * np.arange(len(energy))) / np.sum(energy)) / rate
    return (beep_at + beep_length / 2) / speed - heard


def _play(speed: float, rate: int, span: Seconds) -> list[str]:
    if speed == 1:
        return _trim(span)
    lag = _lag(speed, rate)
    return [*_atempo(speed), *_trim(span - max(lag, 0)), _shift(lag)]


def begin(clip: Clip, file: File) -> float:
    assert file.video
    # Early enough to find a frame, even when the clip has only a few per second.
    return max(0, min(clip.in_, file.video.duration - 1.5 / file.video.fps))


def clip_voice(
    source: Path,
    rate: int,
    start: Seconds,
    speed: float,
    first: Seconds,
    end: Seconds,
    volume: Decibels,
) -> tuple[list[str | Path], str]:
    span = end - first
    reach = span * speed + CLIP_SLACK_SECONDS
    inputs: list[str | Path] = [
        "-ss",
        f"{start:.6f}",
        "-t",
        f"{reach:.6f}",
        "-i",
        source,
    ]
    chain = [
        *_play(speed, rate, span),
        f"volume={volume:g}dB",
        _delay(first),
    ]
    return inputs, ",".join(chain)


def _clip_voice(
    folder: Folder,
    clip: Clip,
    file: File,
    first: Seconds,
    end: Seconds,
    warnings: list[str],
) -> Voices:
    assert file.video
    assert clip.sound is not None
    source = original(folder, file)
    rate = sound_rate(source)
    if rate is None:
        warnings.append(f"Clip {clip.slot} has no sound of its own.")
        return NO_VOICES
    start = begin(clip, file) + file.video.start
    inputs, chain = clip_voice(source, rate, start, clip.speed, first, end, clip.sound)
    return Voices(inputs, [chain], [file.id])


def effect_voice(use: Placed, played: Seconds) -> str:
    chain = [f"atrim=duration={played:.6f}", RESTART]
    if use.fade_in:
        chain.append(f"afade=t=in:d={min(use.fade_in, played):.6f}")
    if use.fade_out:
        out = min(use.fade_out, played)
        chain.append(f"afade=t=out:st={played - out:.6f}:d={out:.6f}")
    return ",".join([*chain, f"volume={use.volume:g}dB", _delay(use.at)])
