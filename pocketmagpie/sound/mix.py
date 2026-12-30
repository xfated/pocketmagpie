import math
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import NamedTuple

import numpy as np

from pocketmagpie.assemble import (
    Clip,
    Revision,
    begin,
    heard_footage,
    sound_reach,
)
from pocketmagpie.insets import Inset
from pocketmagpie.keys import expression
from pocketmagpie.library import hash_of
from pocketmagpie.scan import File, Video, original
from pocketmagpie.sound import Decibels, Placed, VoicesKept
from pocketmagpie.sound.cleanup import RESTART, clean_filters, low_cut_filters
from pocketmagpie.sound.clip_voices import TREATED_RATE, treated, warnings_of
from pocketmagpie.sound.levels import (
    MUFFLED,
    SONG_LEVEL,
    Duck,
    Muffled,
    SongLevel,
)
from pocketmagpie.sound.library import facts_of, read_sound, sounds
from pocketmagpie.sound.loudness import LOUDNESS_METER, limiter, measured_loudness
from pocketmagpie.sound.tracks import best_track, probe_sound
from pocketmagpie.state import Folder, Seconds, file_hash
from pocketmagpie.timing import Speed
from pocketmagpie.tools import run_tool

TAIL_FADE_SECONDS = 0.05
STEREO = "aformat=channel_layouts=stereo"
CLIP_SLACK_SECONDS = 0.5
LEVEL_STEP_SAMPLES = 512
# sidechaincompress sometimes ends its output early when its two inputs come in frames of different sizes:
# 3 of 960 renders on ffmpeg 7.0 under load. The same frame size on both made 0 of 1920 fail.
DUCK_FRAME_SAMPLES = 1024
PLACING_RATE = 48000
RESAMPLER_TAIL_SECONDS = 0.01
LEVEL_RATE = 8000
LEVEL_SMOOTHING_SECONDS = 0.03
HOLD_STEPS = 10
UNCLICKING_SECONDS = 0.005


class Voice(NamedTuple):
    inputs: list[str | Path]
    chain: list[str]
    hash: str
    track: int = 0

    def stream(self, number: int) -> str:
        return f"{number}:a:{self.track}"


class Voices(NamedTuple):
    each: list[Voice]
    duck: Duck | None = None
    keys: tuple[Voice, ...] = ()
    tail: Seconds = 0
    silent: tuple[Voice, ...] = ()

    def also_ducked_by(self, unheard: list[Voice]) -> "Voices":
        if not self.duck or not unheard:
            return self
        return self._replace(
            each=[*self.each, *unheard],
            keys=(*self.keys, *unheard),
            silent=tuple(unheard),
        )

    @property
    def song(self) -> Voice:
        return self.each[0]

    @property
    def mixed(self) -> bool:
        return len(self.each) > 1

    @property
    def inputs(self) -> list[str | Path]:
        return [item for voice in self.each for item in voice.inputs]

    def output(self, first_input: int) -> str:
        if self.mixed or self.tail:
            return "[out]"
        return self.song.stream(first_input)

    def filters(
        self, length: Seconds, first_input: int, loudness: str = ""
    ) -> list[str]:
        last = [loudness] if loudness else []
        if not self.mixed:
            chain = ",".join([*self.each[0].chain, *last])
            if not self.tail:
                return ["-af", chain]
            stream = self.song.stream(first_input)
            graph = self._followed_by_silence(f"[{stream}]{chain}", length)
            return ["-filter_complex", graph]
        lines, names, number = [], [], first_input
        for voice in self.each:
            stream = voice.stream(number)
            lines.append(f"[{stream}]{','.join(voice.chain)},{STEREO}[v{number}]")
            names.append(f"[v{number}]")
            number += voice.inputs.count("-i")
        keyed = [
            name
            for name, voice in zip(names, self.each, strict=True)
            if voice in self.keys
        ]
        silent = [
            name
            for name, voice in zip(names, self.each, strict=True)
            if voice in self.silent
        ]
        if self.duck and keyed:
            rest = [name for name in names[1:] if name not in keyed]
            heard = ["[heard]"]
            if silent:
                audible = [name for name in keyed if name not in silent]
                heard = [f"{name[:-1]}_heard]" for name in audible]
                keyed = [f"{name[:-1]}_key]" for name in audible] + silent
                lines += [
                    f"{name}asplit=2{name[:-1]}_key]{name[:-1]}_heard]"
                    for name in audible
                ]
            lines += _ducked(self.duck, names[0], keyed, length)
            if silent:
                lines.append("[heard]anullsink")
            names = ["[ducked]", *heard, *rest]
        stages = [
            _at_least(length, names),
            f"atrim=duration={length:.6f}",
            fade_tail(length),
            limiter(),
            *last,
        ]
        mixed = ",".join(stages)
        if self.tail:
            lines.append(self._followed_by_silence(mixed, length))
        else:
            lines.append(f"{mixed}[out]")
        return ["-filter_complex", ";".join(lines)]

    def _followed_by_silence(self, edit: str, length: Seconds) -> str:
        whole = length + self.tail
        padded = _at_least(whole, ["[edit]"])
        return f"{edit}[edit];{padded},atrim=duration={whole:.6f}[out]"


class Reel(NamedTuple):
    folder: Folder
    song: Path
    files: dict[str, File]
    spans: list[tuple[Seconds, Seconds]]
    length: Seconds
    fps: float


Source = Callable[[Revision, Reel, list[str]], Voices]


def join(*parts: Voices) -> Voices:
    return Voices(
        [voice for part in parts for voice in part.each],
        next((part.duck for part in parts if part.duck), None),
        tuple(voice for part in parts for voice in part.keys),
    )


def song_voice(cut: Revision, reel: Reel, warnings: list[str]) -> Voices:
    song = cut.settings.song
    fade = min(song.fade_out, reel.length)
    inputs: list[str | Path] = [
        *("-ss", f"{song.start:.6f}", "-t", f"{reel.length:.6f}", "-i", reel.song)
    ]
    silence = []
    if song.delay:
        silence = [_delay(song.delay), f"atrim=duration={reel.length:.6f}"]
    if song.delay >= reel.length:
        warnings.append("The song is not heard: it comes in after the reel ends.")
    chain = [
        *silence,
        *_song_level(cut.mix.song_volume, reel.fps),
        *_muffled(cut.mix.song_muffled, cut.mix.muffled_above, reel.fps),
        f"afade=t=out:st={reel.length - fade:.6f}:d={fade:.6f}",
    ]
    return Voices([Voice(inputs, chain, file_hash(reel.song))], cut.mix.duck)


def clip_voices(cut: Revision, reel: Reel, warnings: list[str]) -> Voices:
    found = [Voices([])]
    for clip, span in zip(cut.clips, reel.spans, strict=True):
        if clip.sound is not None:
            file = reel.files[clip.file]
            assert file.video
            kept = _within_reach(clip, file.video, span, reel, warnings)
            first, end = span
            found.append(
                footage_source(
                    f"Clip {clip.slot}",
                    reel.folder,
                    file,
                    clip.in_,
                    clip.speed,
                    clip.sound,
                    clip.clean,
                    (first - (kept.sound_before or 0), end + (kept.sound_after or 0)),
                    warnings,
                    clip.reverse,
                    clip.low_cut,
                    earlier=kept.in_ - heard_footage(kept)[0],
                    fades=(kept.sound_fade_in or 0, kept.sound_fade_out or 0),
                    voices=clip.voices,
                )
            )
    return join(*found)


def _within_reach(
    clip: Clip,
    video: Video,
    span: tuple[Seconds, Seconds],
    reel: Reel,
    warnings: list[str],
) -> Clip:
    kept = {}
    reach = sound_reach(clip, video.duration, span, reel.length)
    for name, limits in reach.items():
        wanted = getattr(clip, name) or 0
        kept[name] = max(0, min(wanted, *limits))
        if wanted - kept[name] > 1 / reel.fps:
            warnings.append(
                f"Clip {clip.slot}: {name} is cut from {wanted:g} to "
                f"{kept[name]:.2f} s, where the clip or the reel ends."
            )
    return clip.model_copy(update=kept)


def inset_voices(cut: Revision, reel: Reel, warnings: list[str]) -> Voices:
    found = [Voices([])]
    for number, inset in enumerate(cut.insets, 1):
        if inset.sound is not None and not inset.freeze and inset.from_ < reel.length:
            file = reel.files[inset.file]
            span = _inset_span(inset, reel)
            found.append(
                footage_source(
                    f"Inset {number}",
                    reel.folder,
                    file,
                    inset.in_,
                    inset.speed,
                    inset.sound,
                    inset.clean,
                    span,
                    warnings,
                    inset.reverse,
                    inset.low_cut,
                    voices=inset.voices,
                )
            )
    return join(*found)


def _inset_span(inset: Inset, reel: Reel) -> tuple[Seconds, Seconds]:
    if inset.reverse:
        return inset.from_, inset.to
    return inset.from_, min(inset.to, reel.length)


def effect_voices(cut: Revision, reel: Reel, warnings: list[str]) -> Voices:
    found = [
        (use, voice)
        for number, use in enumerate(cut.sounds, 1)
        if (voice := effect_voice_of(number, use, reel, warnings))
    ]
    return Voices(
        [voice for _, voice in found],
        keys=tuple(voice for use, voice in found if use.voice),
    )


class PlacedSpan(NamedTuple):
    begins: Seconds
    head: Seconds
    played: Seconds

    @property
    def heard(self) -> Seconds:
        return self.played - self.head


def span_of(use: Placed, path: Path) -> PlacedSpan:
    whole = read_sound(path)
    played = min(whole, use.length or whole)
    lead = facts_of(path).peak if use.align == "peak" else 0
    return PlacedSpan(max(use.at - lead, 0), max(lead - use.at, 0), played)


def effect_voice_of(
    number: int, use: Placed, reel: Reel, warnings: list[str]
) -> Voice | None:
    path = sounds.check(use.sound)
    span = span_of(use, path)
    begins, head = span.begins, span.head
    if span.heard <= 0:
        warnings.append(
            f"Sound {number}, {use.sound} is left out: its peak is after the end of its length."
        )
        return None
    if begins >= reel.length:
        warnings.append(
            f"Sound {number}, {use.sound} is left out: it starts after the reel ends."
        )
        return None
    if begins + span.heard > reel.length:
        warnings.append(
            f"Sound {number}, {use.sound} is cut short at {reel.length:.2f} s."
        )
    chain = effect_voice(use, span.heard, head, begins)
    return Voice(["-i", path], chain, hash_of(path))


VOICE_SOURCES: list[Source] = [song_voice, clip_voices, inset_voices, effect_voices]


def voices(cut: Revision, reel: Reel, warnings: list[str]) -> Voices:
    found = join(*(source(cut, reel, warnings) for source in VOICE_SOURCES))
    if found.duck and not found.keys:
        warnings.append(
            "The song is not ducked: no shot has sound and no placed voice is heard."
        )
    return found


def _song_level(level: SongLevel, fps: float) -> list[str]:
    if level == 0:
        return []
    if not isinstance(level, list):
        return [f"volume={level:g}dB"]
    decibels = expression(level, fps, SONG_LEVEL, exact=True)
    return [
        f"asetnsamples=n={LEVEL_STEP_SAMPLES}:p=0",
        f"volume='pow(10,({decibels})/20)':eval=frame",
    ]


def _muffled(amount: Muffled, above: float, fps: float) -> list[str]:
    if amount == 0:
        return []
    wanted = expression(amount, fps, MUFFLED, exact=True)
    follow = f"(1-exp(-1/({UNCLICKING_SECONDS}*s)))"
    glided = f"st(9,if(n,ld(9)+{follow}*(({wanted})-ld(9)),{wanted}))"
    # The two bands of `acrossover` add up to the song with no dip where they meet,
    # which a lowpass beside the unfiltered song has.
    graph = (
        f"acrossover=split={above:g}:order=8th[song_below][song_above];"
        f"[song_above]aeval='val(ch)*(1-{glided})':c=same[song_left_above];"
        "[song_below][song_left_above]amix=inputs=2:normalize=0"
    )
    return [graph]


def _ducked(duck: Duck, song: str, keys: list[str], length: Seconds) -> list[str]:
    threshold = 10 ** (duck.threshold / 20)
    squeeze = (
        f"threshold={threshold:.6f}:ratio={duck.ratio:g}:makeup=1"
        f":attack={duck.attack * 1000:g}:release={duck.release * 1000:g}"
    )
    heard = length + RESAMPLER_TAIL_SECONDS
    return [
        f"{_at_least(heard, keys)},asplit=2[key_sound][heard]",
        f"[key_sound]{','.join([*_loudest_ahead(duck.lead, heard), _frames()])}[key]",
        f"{song}{_frames()}[song]",
        f"[song][key]sidechaincompress={squeeze}[ducked]",
    ]


def _loudest_ahead(lead: Seconds, length: Seconds) -> list[str]:
    if lead == 0:
        return []
    # `atempo` leaves gaps in the time stamps, and `atrim` would cut by them.
    return [
        "asetpts=N/SR/TB",
        f"atrim=duration={length:.6f}",
        f"aformat=sample_rates={LEVEL_RATE}:channel_layouts=stereo",
        "areverse",
        _smooth_level(),
        *[_hold(lead / HOLD_STEPS)] * HOLD_STEPS,
        "areverse",
        f"aresample={PLACING_RATE}",
    ]


def _smooth_level() -> str:
    follow = 1 - math.exp(-1 / (LEVEL_SMOOTHING_SECONDS * LEVEL_RATE))
    power = "pow((abs(val(0))+abs(val(1)))/2,2)"
    return f"aeval='st(0,ld(0)+{follow:.6f}*({power}-ld(0)));sqrt(ld(0))':c=mono"


def _hold(seconds: Seconds) -> str:
    held, samples_left = "ld(0)", "ld(1)"
    renew = f"st(0,val(0));st(1,{round(seconds * LEVEL_RATE)})"
    louder_or_expired = f"gte(val(0),{held})+lte({samples_left},0)"
    return f"aeval='if({louder_or_expired},{renew},st(1,{samples_left}-1));{held}'"


def _frames() -> str:
    return f"asetnsamples=n={DUCK_FRAME_SAMPLES}:p=0"


def _at_least(length: Seconds, names: list[str]) -> str:
    """Silence in the mix holds its length. On ffmpeg 8.0, `apad` after `amix` hung in 5%
    of 600 renders, and `apad=whole_dur` left the padding out in 9% of 1200."""
    silence = f"rest_of_{names[0].strip('[]')}"
    return (
        f"anullsrc=r={PLACING_RATE}:cl=stereo:d={length:.6f}[{silence}];"
        f"{''.join(names)}[{silence}]amix=inputs={len(names) + 1}"
        ":duration=longest:normalize=0:dropout_transition=0"
    )


def fade_tail(length: Seconds) -> str:
    fade = min(TAIL_FADE_SECONDS, length)
    return f"afade=t=out:st={length - fade:.6f}:d={fade:.6f}"


def loudness(voices: Voices, length: Seconds, wanted: float) -> str:
    gain, louder = 0.0, "volume=0dB"
    for _ in range(4):  # The limiter takes some of the gain back, so measure again.
        measured = voices.filters(length, 0, f"{louder},{LOUDNESS_METER}")
        missing = wanted - measured_loudness(
            *voices.inputs, "-map", voices.output(0), *measured, while_working=True
        )
        if abs(missing) < 0.2 or missing > 50:  # Silence can't be made louder.
            break
        gain += missing
        louder = f"volume={gain:.2f}dB,{limiter()}"
    return louder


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


def _placed_to_the_sample(at: Seconds) -> list[str]:
    """`adelay` rounds fractional milliseconds its own way, which loses or doubles a sample
    between back to back sounds. It counts samples at whatever rate ffmpeg picks for it, so
    the rate is fixed on both sides."""
    return [
        f"apad=pad_dur={RESAMPLER_TAIL_SECONDS}",
        f"aresample={PLACING_RATE}",
        f"adelay=delays={round(at * PLACING_RATE)}S:all=1",
        f"aformat=sample_rates={PLACING_RATE}",
    ]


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


def _window_read(
    start: Seconds, footage: Seconds, reverse: bool
) -> tuple[Seconds, Seconds]:
    if not reverse:
        return start, footage + CLIP_SLACK_SECONDS
    begin_at = max(0.0, start - CLIP_SLACK_SECONDS)
    return begin_at, start + footage - begin_at


def clip_voice(
    source: Path,
    rate: int,
    start: Seconds,
    speed: float,
    span: tuple[Seconds, Seconds],
    volume: Decibels,
    clean: Decibels | None = None,
    reverse: bool = False,
    low_cut: float | None = None,
    fades: tuple[Seconds, Seconds] = (0, 0),
) -> tuple[list[str | Path], list[str]]:
    first, end = span
    start, reach = _window_read(start, (end - first) * speed, reverse)
    inputs: list[str | Path] = [
        "-ss",
        f"{start:.6f}",
        "-t",
        f"{reach:.6f}",
        "-i",
        source,
    ]
    backwards = ["apad", f"atrim=duration={reach:.6f}", "areverse"] if reverse else []
    chain = [
        # A file's sound can start after or end before its picture.
        "aresample=async=1:first_pts=0",
        *backwards,
        *low_cut_filters(low_cut),
        *clean_filters(clean),
        *play(speed, rate, end - first),
        *_fades(*fades, end - first),
        f"volume={volume:g}dB",
        _delay(first),
    ]
    return inputs, chain


def footage_source(
    label: str,
    folder: Folder,
    file: File,
    in_: Seconds,
    speed: Speed,
    sound: Decibels,
    clean: Decibels | None,
    span: tuple[Seconds, Seconds],
    warnings: list[str],
    reverse: bool = False,
    low_cut: float | None = None,
    earlier: Seconds = 0,
    fades: tuple[Seconds, Seconds] = (0, 0),
    voices: VoicesKept | None = None,
) -> Voices:
    assert file.video
    source = original(folder, file)
    track = best_track(probe_sound(source))
    if track is None:
        warnings.append(f"{label} has no sound of its own.")
        return Voices([])
    if isinstance(speed, list):
        warnings.append(f"{label} has keyed speed, so its sound is left out.")
        return Voices([])
    start = begin(in_, file.video) - earlier + file.video.start
    rate, number, sound_hash = track.rate, track.number, file.id
    if voices:
        footage = (span[1] - span[0]) * speed
        read_from, reach = _window_read(start, footage, reverse)
        made = treated(
            folder,
            file,
            source,
            number,
            (start, start + footage),
            (read_from, read_from + reach),
            voices,
        )
        warnings.extend(warnings_of(label, voices, made.change))
        source, start = made.path, start - made.begins
        rate, number, sound_hash = TREATED_RATE, 0, made.name
    inputs, chain = clip_voice(
        source, rate, start, speed, span, sound, clean, reverse, low_cut, fades
    )
    voice = Voice(inputs, chain, sound_hash, number)
    return Voices([voice], keys=(voice,))


def _constant_power_pan(
    ends: tuple[float, float], head: Seconds, whole: Seconds
) -> list[str]:
    first, last = ends
    position = f"({first:.6f}+{last - first:.6f}*(t+{head:.6f})/{whole:.6f})"
    angle = f"({position}+1)*PI/4"
    return [
        "aformat=channel_layouts=stereo",
        f"aeval='val(0)*sqrt(2)*cos({angle})|val(1)*sqrt(2)*sin({angle})':c=same",
    ]


def _fades(fade_in: Seconds, fade_out: Seconds, heard: Seconds) -> list[str]:
    chain = []
    if fade_in:
        chain.append(f"afade=t=in:d={min(fade_in, heard):.6f}")
    if fade_out:
        out = min(fade_out, heard)
        chain.append(f"afade=t=out:st={heard - out:.6f}:d={out:.6f}")
    return chain


def effect_voice(
    use: Placed, heard: Seconds, head: Seconds = 0, begins: Seconds | None = None
) -> list[str]:
    chain = [f"atrim=start={head:.6f}:duration={heard:.6f}", RESTART]
    chain += _fades(use.fade_in, use.fade_out, heard)
    if use.pan_ends != (0, 0):
        chain += _constant_power_pan(use.pan_ends, head, head + heard)
    start = use.at if begins is None else begins
    return [*chain, f"volume={use.volume:g}dB", *_placed_to_the_sample(start)]
