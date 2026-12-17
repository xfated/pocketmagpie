from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import NamedTuple

import numpy as np

from pocketmagpie.assemble import Clip, Revision, begin
from pocketmagpie.library import hash_of
from pocketmagpie.scan import File, original
from pocketmagpie.sound import Decibels, Placed
from pocketmagpie.sound.library import read_sound, sounds
from pocketmagpie.state import Folder, Seconds, file_hash
from pocketmagpie.tools import run_tool

RESTART = "asetpts=PTS-STARTPTS"
PEAK_LIMIT_DECIBELS = -1.5
TAIL_FADE_SECONDS = 0.05
CLIP_SLACK_SECONDS = 0.5


class Voice(NamedTuple):
    inputs: list[str | Path]
    chain: list[str]
    hash: str


class Voices(NamedTuple):
    each: list[Voice]

    @property
    def mixed(self) -> bool:
        return len(self.each) > 1

    @property
    def inputs(self) -> list[str | Path]:
        return [item for voice in self.each for item in voice.inputs]

    def output(self, first_input: int) -> str:
        return "[out]" if self.mixed else f"{first_input}:a:0"

    def filters(
        self, length: Seconds, first_input: int, loudness: str = ""
    ) -> list[str]:
        last = [loudness] if loudness else []
        if not self.mixed:
            return ["-af", ",".join([*self.each[0].chain, *last])]
        stereo = "aformat=channel_layouts=stereo"
        lines, names, number = [], "", first_input
        for voice in self.each:
            lines.append(f"[{number}:a]{','.join(voice.chain)},{stereo}[v{number}]")
            names += f"[v{number}]"
            number += voice.inputs.count("-i")
        stages = [
            _sum(len(self.each)),
            *_to_length(length),
            _fade_tail(length),
            limiter(),
            *last,
        ]
        lines.append(f"{names}{','.join(stages)}[out]")
        return ["-filter_complex", ";".join(lines)]


class Reel(NamedTuple):
    folder: Folder
    song: Path
    files: dict[str, File]
    spans: list[tuple[Seconds, Seconds]]
    length: Seconds


Source = Callable[[Revision, Reel, list[str]], Voices]


def join(*parts: Voices) -> Voices:
    return Voices([voice for part in parts for voice in part.each])


def song_voice(cut: Revision, reel: Reel, warnings: list[str]) -> Voices:
    song = cut.settings.song
    fade = min(song.fade_out, reel.length)
    inputs: list[str | Path] = [
        *("-ss", f"{song.start:.6f}", "-t", f"{reel.length:.6f}", "-i", reel.song)
    ]
    chain = f"afade=t=out:st={reel.length - fade:.6f}:d={fade:.6f}"
    return Voices([Voice(inputs, [chain], file_hash(reel.song))])


def clip_voices(cut: Revision, reel: Reel, warnings: list[str]) -> Voices:
    found = [Voices([])]
    for clip, span in zip(cut.clips, reel.spans, strict=True):
        if clip.sound is not None and not clip.freeze:
            file = reel.files[clip.file]
            found.append(clip_source(reel.folder, clip, file, span, warnings))
    return join(*found)


def effect_voices(cut: Revision, reel: Reel, warnings: list[str]) -> Voices:
    found = [Voices([])]
    for number, use in enumerate(cut.sounds, 1):
        path = sounds.check(use.sound)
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
        voice = Voice(["-i", path], effect_voice(use, played), hash_of(path))
        found.append(Voices([voice]))
    return join(*found)


VOICE_SOURCES: list[Source] = [song_voice, clip_voices, effect_voices]


def voices(cut: Revision, reel: Reel, warnings: list[str]) -> Voices:
    return join(*(source(cut, reel, warnings) for source in VOICE_SOURCES))


def _sum(count: int) -> str:
    return f"amix=inputs={count}:duration=longest:normalize=0:dropout_transition=0"


def _to_length(length: Seconds) -> list[str]:
    return ["apad", f"atrim=duration={length:.6f}"]


def _fade_tail(length: Seconds) -> str:
    fade = min(TAIL_FADE_SECONDS, length)
    return f"afade=t=out:st={length - fade:.6f}:d={fade:.6f}"


def limiter() -> str:
    # Without `latency` the limiter delays the sound by its attack, 5 ms.
    return f"alimiter=limit={PEAK_LIMIT_DECIBELS}dB:level=disabled:latency=1"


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


def play(speed: float, rate: int, span: Seconds) -> list[str]:
    if speed == 1:
        return _trim(span)
    lag = _lag(speed, rate)
    return [*_atempo(speed), *_trim(span - lag), _shift(lag)]


def clip_voice(
    source: Path,
    rate: int,
    start: Seconds,
    speed: float,
    span: tuple[Seconds, Seconds],
    volume: Decibels,
    reverse: bool = False,
) -> tuple[list[str | Path], list[str]]:
    first, end = span
    reach = (end - first) * speed + CLIP_SLACK_SECONDS
    if reverse:
        # The slack is read before the part, so that after reversing it follows it.
        begin_at = max(0.0, start - CLIP_SLACK_SECONDS)
        reach = start + (end - first) * speed - begin_at
        start = begin_at
    inputs: list[str | Path] = [
        "-ss",
        f"{start:.6f}",
        "-t",
        f"{reach:.6f}",
        "-i",
        source,
    ]
    backwards = ["areverse"] if reverse else []
    chain = [
        *backwards,
        *play(speed, rate, end - first),
        f"volume={volume:g}dB",
        _delay(first),
    ]
    return inputs, chain


def clip_source(
    folder: Folder,
    clip: Clip,
    file: File,
    span: tuple[Seconds, Seconds],
    warnings: list[str],
) -> Voices:
    assert file.video
    assert clip.sound is not None
    source = original(folder, file)
    rate = sound_rate(source)
    if rate is None:
        warnings.append(f"Clip {clip.slot} has no sound of its own.")
        return Voices([])
    if isinstance(clip.speed, list):
        warnings.append(f"Clip {clip.slot} has keyed speed, so its sound is left out.")
        return Voices([])
    start = begin(clip, file.video) + file.video.start
    inputs, chain = clip_voice(
        source, rate, start, clip.speed, span, clip.sound, clip.reverse
    )
    return Voices([Voice(inputs, chain, file.id)])


def effect_voice(use: Placed, played: Seconds) -> list[str]:
    chain = [f"atrim=duration={played:.6f}", RESTART]
    if use.fade_in:
        chain.append(f"afade=t=in:d={min(use.fade_in, played):.6f}")
    if use.fade_out:
        out = min(use.fade_out, played)
        chain.append(f"afade=t=out:st={played - out:.6f}:d={out:.6f}")
    return [*chain, f"volume={use.volume:g}dB", _delay(use.at)]
