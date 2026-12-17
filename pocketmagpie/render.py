"""Making the video of a reel: one segment per shot, joined with the song."""

import re
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from functools import partial
from itertools import accumulate, pairwise
from pathlib import Path

from pocketmagpie import colour, effects, sound
from pocketmagpie.assemble import TOLERANCE, Clip, Revision, load_revision, slowest
from pocketmagpie.framing import Box, view
from pocketmagpie.machines import job, use_approval
from pocketmagpie.outings import Look, Outing, outing_folder
from pocketmagpie.presets import Format, check_formats, decoder, h264, presets
from pocketmagpie.proxies import clips, proxy_path, ready_proxy
from pocketmagpie.scan import File, original
from pocketmagpie.song import load_song, song_path
from pocketmagpie.state import (
    Folder,
    State,
    Step,
    UserError,
    actor,
    file_hash,
    fingerprint,
    locked,
    refuse_links,
)
from pocketmagpie.tools import ToolError, run_tool


class Rendered(State):
    files: list[str]
    warnings: list[str]


def render_step(folder: Folder, outing: Outing, *, final: bool) -> Step:
    def inputs() -> dict[str, str]:
        files = {file.id: file for file in clips(folder, outing)}
        cut, song = load_revision(folder, outing), song_path(folder, outing)
        found = presets(folder)
        return {
            "revision": fingerprint(cut.fingerprinted()),
            "audio/song.flac": file_hash(song) if song.exists() else "missing",
            **sound.used_hashes(cut.sounds),
            "presets": fingerprint(found.model_dump(exclude={"proxy"})),
            # How the clips are converted, and a change of the clips themselves.
            "clips": fingerprint(
                [
                    proxy_path(folder, files[clip.file]).name
                    if clip.file in files
                    else "missing"
                    for clip in cut.clips
                ]
            ),
        }

    name = "final" if final else "draft"
    return Step(name, outing_folder(folder, outing) / "stamps", inputs)


class Made(State):
    """A video that a render made. Its name says what is in it."""

    name: str
    outing: str  # The id now if it is current, or else at the time of the render.
    format: str
    revision: int
    alternative: str
    final: bool
    at: datetime
    current: bool  # It shows the cut as it is now.


def rendered(folder: Folder, cuts: list[tuple[Outing, str]]) -> dict[Path, Made]:
    """Every draft and final video, with the newest first. The cuts are fingerprints of
    `render_step`, to find the videos that show them."""
    current = {}
    for outing, inputs in cuts:
        for final in (False, True):
            step = render_step(folder, outing, final=final)
            if (stamp := step.stamp()) and fingerprint(stamp.inputs) == inputs:
                for output in stamp.outputs:
                    current[(step.stamps.parent / output).resolve()] = outing.id
    found = {}
    for place, kind in ((_place(folder, False), "-draft"), (_place(folder, True), "")):
        name = re.compile(
            f"(.+)-([a-z0-9_]+)-r([0-9]+)([a-z]?){kind}-[0-9a-f]{{8}}[.]mp4"
        )
        for path in place.glob("*.mp4"):
            parts = name.fullmatch(path.name)
            if not parts or path.is_symlink():
                continue
            with suppress(FileNotFoundError):  # It was deleted just now.
                owner = current.get(path.resolve())
                found[path] = Made(
                    name=path.name,
                    # An id can be used again after a rename, so the stamp goes first.
                    outing=owner or parts[1],
                    format=parts[2],
                    revision=int(parts[3]),
                    alternative=parts[4] or "a",
                    final=not kind,
                    at=datetime.fromtimestamp(path.stat().st_mtime).astimezone(),
                    current=owner is not None,
                )
    return dict(sorted(found.items(), key=lambda item: item[1].at, reverse=True))


def _place(folder: Folder, final: bool) -> Path:
    return folder.root / "Exports" if final else folder.state / "renders"


def render(
    folder: Folder, outing: Outing, *, final: bool, confirmed: str | None = None
) -> Rendered:
    """Make a video in each format of the outing: a draft, or the final one.

    `confirmed` is the fingerprint of the final that a person saw and agreed to.
    """
    load_revision(folder, outing)  # Without a cut, nothing starts.
    step = render_step(folder, outing, final=final)
    approved = None

    def check() -> None:
        if approved and fingerprint(step.inputs()) != approved:
            raise UserError(
                "Something changed during the render, such as a preset, so it stopped. "
                "Fix: start again"
            )

    def work() -> tuple[Rendered, list[Path]]:
        cut = load_revision(folder, outing)
        found = presets(folder)
        paths, warnings = [], []
        names = cut.settings.formats or found.defaults.formats
        check_formats(found, names)
        for name in names:
            path, warning = _render(folder, outing, cut, name, check, final=final)
            paths.append(path)
            warnings += warning
        return Rendered(files=[str(path) for path in paths], warnings=warnings), paths

    asks = actor() == "claude"
    if not final or not (asks or confirmed is not None):
        with job(step):
            return step.run(work)
    # Nothing that was approved or confirmed may change before it is rendered.
    with locked(step.stamps / "edit.lock"), locked(step.lock):
        approved = fingerprint(step.inputs())
        if asks:
            use_approval(
                folder,
                outing=outing.id,
                command=f"render {outing.id} --final",
                revision=load_revision(folder, outing).revision,
                inputs=approved,
            )
        elif approved != confirmed:
            raise UserError(
                "The cut changed after you saw it, so nothing was rendered. Fix: look "
                "at it again."
            )
        with job(step):
            return step.run(work)


def _render(
    folder: Folder,
    outing: Outing,
    cut: Revision,
    name: str,
    check: Callable[[], None],
    *,
    final: bool,
) -> tuple[Path, list[str]]:
    """`check` is called when everything was read, before the video appears."""
    song = song_path(folder, outing)
    start = cut.settings.song.start
    if start >= load_song(folder, outing).duration:
        raise UserError(f"The song ends before {start} s. Fix: choose an earlier start")
    files = {file.id: file for file in clips(folder, outing)}
    gone = [clip.shot for clip in cut.clips if clip.file not in files]
    if gone:
        raise UserError(
            f"The files of {', '.join(gone)} are gone. Fix: put them back, or: "
            f"pmag assemble {outing.id}"
        )
    style = presets(folder).formats[name]
    mode = cut.settings.framing.default_mode
    warnings = []
    if final:
        width, height = _size(style, style.long_edge)
        shown = [
            (file, view(file.video, width / height, c.subject, c.crops.get(name), mode))
            for c in cut.clips
            if (file := files[c.file]).video
        ]
        width, height, upscale = frame_size(style, shown)
        if upscale > 1:
            warnings.append(
                f"{name} is {upscale:.1f} times larger than the part of the clips that "
                "it shows, so it looks softer than they do."
            )
        bitrate = style.bitrate_mbps
    else:
        draft = presets(folder).draft
        width, height = _size(style, draft.long_edge)
        bitrate = draft.bitrate_mbps

    # Counted from the start of the reel, so that rounding never adds up.
    ends = accumulate((clip.length for clip in cut.clips), initial=0.0)
    counts = [round(b * style.fps) - round(a * style.fps) for a, b in pairwise(ends)]
    cache = folder.state / "cache/effects"
    reel = sum(counts)
    for number, use in enumerate(cut.effects, 1):
        if round(use.from_ * style.fps) >= reel:
            warnings.append(
                f"Effect {number}, {use.effect} is left out: it starts after the reel "
                "ends."
            )
        elif round(use.to * style.fps) > reel:
            warnings.append(
                f"Effect {number}, {use.effect} is cut short at {reel / style.fps:.2f} s."
            )
    segments = []
    voices = sound.NO_VOICES
    before = accumulate(counts[:-1], initial=0)
    for clip, frames, done in zip(cut.clips, counts, before, strict=True):
        file = files[clip.file]
        assert file.video
        # The format can have been chosen after the cut.
        if clip.speed < slowest(file.video, style.fps) / TOLERANCE:
            warnings.append(
                f"Clip {clip.slot} is too slow for the {style.fps:g} pictures per second "
                f"of {name}, so some are shown twice."
            )
        crop = clip.crops.get(name)
        first, end = done / style.fps, (done + frames) / style.fps
        half = 0.5 / style.fps
        under = [
            effects.filters(
                use,
                effects.Canvas(width, height, style.fps, use.from_, use.to, cache),
            )
            for use in cut.effects
            if use.from_ < end - half and use.to > first + half
        ]
        options = [
            *_filters(
                folder,
                file,
                view(file.video, width / height, clip.subject, crop, mode),
                (width, height),
                style.fps,
                cut.settings.look,
                final,
                clip.speed,
                clip.gamma,
                done,
                under,
            ),
            # Without B-frames, so that joined segments keep even times.
            *(*h264(bitrate, keyframe_every=round(style.fps * 2)), "-bf", "0"),
            *("-frames:v", str(frames)),
        ]
        segments.append(_segment(folder, clip, file, options, final=final))
        if clip.sound is not None:
            voices = sound.join(
                voices, _clip_voice(folder, clip, file, (first, end), warnings)
            )

    length = sum(counts) / style.fps
    voices = sound.join(voices, sound.effect_voices(cut.sounds, length, warnings))
    fade = min(cut.settings.song.fade_out, length)
    fade_out = f"afade=t=out:st={length - fade:.6f}:d={fade:.6f}"
    audio = presets(folder).audio
    part: list[str | Path] = ["-ss", f"{start:.6f}", "-t", f"{length:.6f}", "-i", song]
    part += voices.inputs
    loud = _loudness(part, fade_out, audio.loudness_lufs, voices) if final else ""
    options = [
        *("-map", "0:v:0", "-map", voices.output(1), "-c:v", "copy"),
        *voices.filters(fade_out, loud, 1),
        *("-c:a", "aac", "-b:a", f"{audio.bitrate_kbps}k", "-movflags", "+faststart"),
    ]
    sources = [
        file_hash(song),
        *(segment.name for segment in segments),
        *voices.sources,
    ]
    made = fingerprint([*sources, *map(str, options), start])
    place = _place(folder, final)
    kind = "" if final else "-draft"
    # The name says what is in it, so a video with this name is never replaced.
    short = made.removeprefix("b2:")[:8]
    letter = "" if cut.alternative == "a" else cut.alternative
    output = place / f"{outing.id}-{name}-r{cut.revision}{letter}{kind}-{short}.mp4"
    check()
    if not output.exists():
        refuse_links(output)
        place.mkdir(exist_ok=True)
        try:
            run_tool(
                "ffmpeg",
                *part,
                *options,
                join=segments,
                output=output,
                folder=place,
                timeout=60 + 10 * length,
            )
        except ToolError as error:
            raise ToolError(
                f"The shots couldn't be joined. Fix: delete {segments[0].parent} and "
                f"try again. {error}"
            ) from error
    return output, warnings


def frame_size(style: Format, shown: list[tuple[File, Box]]) -> tuple[int, int, float]:
    """The size of the final video, and how much the smallest part is enlarged."""
    width, height = _size(style, style.long_edge)
    upscale = 0.0
    for file, part in shown:
        across, down = _pixels(file, part)
        upscale = max(upscale, min(width / across, height / down))
    if upscale > style.max_upscale:
        width, height = _size(style, style.long_edge * style.max_upscale / upscale)
        upscale = style.max_upscale
    return width, height, upscale


def _size(style: Format, long_edge: float) -> tuple[int, int]:
    """The size in even numbers."""
    across, down = map(int, style.aspect.split(":"))
    scale = long_edge / max(across, down) / 2
    return max(1, round(across * scale)) * 2, max(1, round(down * scale)) * 2


def _pixels(file: File, part: Box) -> tuple[float, float]:
    assert file.video
    return file.video.width * part[2], file.video.height * part[3]


def _filters(
    folder: Folder,
    file: File,
    part: Box,
    size: tuple[int, int],
    fps: float,
    look: Look,
    final: bool,
    speed: float,
    gamma: colour.Gamma | None = None,
    before: int = 0,  # Frames of the reel before this shot, for the effects.
    under: list[str] | None = None,  # The filters of the effects over it.
) -> list[str]:
    width, height = size
    left, top, across, down = part
    wide, high = _pixels(file, part)
    scale = min(width / wide, height / high)
    # A crop has the shape of the video. A whole picture may need bars.
    inner = [max(1, round(edge * scale / 2)) * 2 for edge in (wide, high)]
    # Proxies are in normal colour already.
    convert = colour.to_rgb(folder, file) if final else colour.FROM_709
    filters = (
        f"setpts=PTS/{speed},fps={fps}:start_time=0,"
        f"crop=iw*{across:.6f}:ih*{down:.6f}:iw*{left:.6f}:ih*{top:.6f},"
        f"zscale=w={inner[0]}:h={inner[1]}:filter=lanczos,{convert},"
    )
    if gamma:
        filters += colour.curves(gamma)
    if look.preset and look.strength:
        lut = colour.quote(colour.look_path(look.preset))
        filters += (
            f"split[plain][l];[l]lut3d={lut}[look];"
            f"[look][plain]blend=all_mode=normal:all_opacity={look.strength},"
        )
    # A clip can end a frame early, and then its last frame stays.
    fill = f"pad={width}:{height}:-1:-1,tpad=stop=-1:stop_mode=clone"
    out = "zscale=m=709:r=limited,setsar=1,format=yuv420p"
    if under:
        # Effects work on RGB, with `t` as the time in the reel. Without `zscale`, the
        # change to 8 bits makes the picture a level darker.
        rgb = "zscale=min=gbr:m=gbr:rin=full:r=full:d=none,format=gbrp"
        # After `fps`, a unit of PTS is a frame, so whole numbers are exact. Seconds aren't.
        timed = f"setpts=PTS+{before},{','.join(under)},setpts=PTS-STARTPTS"
        # In RGB, so the middle is rounded down to even, as in the chroma of `yuv420p`.
        even = "'trunc((ow-iw)/4)*2':'trunc((oh-ih)/4)*2'"
        fill = fill.replace("-1:-1", even)
        filters += f"{fill},{rgb},{timed},{out}"
    else:
        filters += f"{out},{fill}"
    return ["-map", "0:V:0", "-an", "-vf", filters]


def _segment(
    folder: Folder, clip: Clip, file: File, options: list[str], *, final: bool
) -> Path:
    """The video of one shot, which is kept until something about it changes."""
    assert file.video
    source = original(folder, file) if final else ready_proxy(folder, file)
    if final:
        colour.check_lut(folder, file)
    begin = _begin(clip, file)
    # ffmpeg counts from the start of the file, which can be before the video's. With
    # fewer decimals, the cut can start one frame late.
    start = f"{begin + (file.video.start if final else 0):.6f}"
    content = file.id if final else source.name  # Originals can be renamed.
    made = fingerprint([content, start, options]).removeprefix("b2:")
    output = folder.state / "cache/segments" / f"{made[:24]}.mp4"
    if not output.exists():
        refuse_links(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        make = partial(
            run_tool,
            "ffmpeg",
            *decoder(),
            output=output,
            folder=folder.state,
            timeout=60 + 60 * (clip.out - clip.in_),
        )
        try:
            make("-ss", start, "-i", source, *options)
        except ToolError:
            # The last picture can stay for seconds, as in a recording of a screen. A
            # jump into that finds no frame, so play the file from its start.
            slowed = float(start) / clip.speed
            late = f":start_time=0,trim=start={slowed:.6f},setpts=PTS-STARTPTS,"
            make("-i", source, *(o.replace(":start_time=0,", late, 1) for o in options))
    return output


def _begin(clip: Clip, file: File) -> float:
    assert file.video
    # Early enough to find a frame, even when the clip has only a few per second.
    return max(0, min(clip.in_, file.video.duration - 1.5 / file.video.fps))


def _clip_voice(
    folder: Folder,
    clip: Clip,
    file: File,
    span: tuple[float, float],
    warnings: list[str],
) -> sound.Voices:
    assert file.video
    assert clip.sound is not None
    source = original(folder, file)
    if not sound.has_sound(source):
        warnings.append(f"Clip {clip.slot} has no sound of its own.")
        return sound.NO_VOICES
    start = _begin(clip, file) + file.video.start
    inputs, chain = sound.clip_voice(source, start, clip.speed, *span, clip.sound)
    return sound.Voices(inputs, [chain], [file.id])


def _loudness(
    part: list[str | Path],
    song: str,
    wanted: float,
    voices: sound.Voices = sound.NO_VOICES,
) -> str:
    """Filters that bring the mix to this loudness without changing its dynamics."""
    meter = "ebur128=metadata=1,ametadata=print:key=lavfi.r128.I:file=-"
    gain, louder = 0.0, "volume=0dB"
    for _ in range(4):  # The limiter takes some of the gain back, so measure again.
        measured = voices.filters(song, f"{louder},{meter}", 0)
        printed = run_tool(
            "ffmpeg", *part, "-map", voices.output(0), *measured, "-f", "null"
        )
        missing = wanted - float(printed.decode().rsplit("=", 1)[-1])
        if abs(missing) < 0.2 or missing > 50:  # Silence can't be made louder.
            break
        gain += missing
        # The limiter keeps peaks under the level where players distort them.
        louder = f"volume={gain:.2f}dB,alimiter=limit=-1.5dB:level=disabled"
    return louder
