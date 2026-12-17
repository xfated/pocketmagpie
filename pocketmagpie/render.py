"""Making the video of a reel: one segment per shot, joined with the song."""

import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from itertools import accumulate, pairwise
from pathlib import Path

from pocketmagpie import colour, effects, steady, timing, transitions
from pocketmagpie.assemble import (
    TOLERANCE,
    Clip,
    Revision,
    begin,
    load_revision,
    slowest,
)
from pocketmagpie.framing import Box, Mode, view
from pocketmagpie.machines import job, use_approval
from pocketmagpie.presets import (
    MAX_EDGE,
    MIN_EDGE,
    Format,
    Presets,
    check_formats,
    decoder,
    h264,
    presets,
)
from pocketmagpie.project import Look, project_folder, project_name
from pocketmagpie.proxies import clips, proxy_path, ready_proxy
from pocketmagpie.scan import File, original
from pocketmagpie.song import load_song, song_path
from pocketmagpie.sound import mix
from pocketmagpie.sound.library import used_hashes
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
from pocketmagpie.steady import Reading, Stabilising
from pocketmagpie.timing import Speed
from pocketmagpie.tools import ToolError, run_tool
from pocketmagpie.windows import (
    Joined,
    last_shot_problem,
    plan,
    used_versions,
    window_frames,
)


class Rendered(State):
    files: list[str]
    warnings: list[str]


def render_step(folder: Folder, *, final: bool) -> Step:
    def inputs() -> dict[str, str]:
        files = {file.id: file for file in clips(folder)}
        cut, song = load_revision(folder), song_path(folder)
        found = presets(folder)
        return {
            "revision": fingerprint(cut.fingerprinted()),
            "audio/song.flac": file_hash(song) if song.exists() else "missing",
            **used_hashes(cut.sounds),
            **effects.used_hashes(cut.effects),
            **used_versions(cut.clips),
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
    return Step(name, project_folder(folder) / "stamps", inputs)


class Made(State):
    """A video that a render made. Its name says what is in it."""

    name: str
    format: str
    revision: int
    alternative: str
    final: bool
    at: datetime
    current: bool  # It shows the cut as it is now.


def rendered(folder: Folder, cut: str | None) -> dict[Path, Made]:
    """Every draft and final video, with the newest first. The cut is the fingerprint of
    `render_step`, to find the videos that show it."""
    current: set[Path] = set()
    for final in (False, True):
        step = render_step(folder, final=final)
        if cut and (stamp := step.stamp()) and fingerprint(stamp.inputs) == cut:
            current |= {
                (step.stamps.parent / output).resolve() for output in stamp.outputs
            }
    found = {}
    for place, kind in ((_place(folder, False), "-draft"), (_place(folder, True), "")):
        name = re.compile(
            f".+-([a-z0-9_]+)-r([0-9]+)([a-z]?){kind}-[0-9a-f]{{8}}[.]mp4"
        )
        for path in place.glob("*.mp4"):
            parts = name.fullmatch(path.name)
            if not parts or path.is_symlink():
                continue
            with suppress(FileNotFoundError):  # It was deleted just now.
                found[path] = Made(
                    name=path.name,
                    format=parts[1],
                    revision=int(parts[2]),
                    alternative=parts[3] or "a",
                    final=not kind,
                    at=datetime.fromtimestamp(path.stat().st_mtime).astimezone(),
                    current=path.resolve() in current,
                )
    return dict(sorted(found.items(), key=lambda item: item[1].at, reverse=True))


def _place(folder: Folder, final: bool) -> Path:
    return folder.root / "Exports" if final else folder.state / "renders"


def render(folder: Folder, *, final: bool, confirmed: str | None = None) -> Rendered:
    """Make a video in each format of the project: a draft, or the final one.

    `confirmed` is the fingerprint of the final that a person saw and agreed to.
    """
    load_revision(folder)
    step = render_step(folder, final=final)
    approved = None

    def check() -> None:
        if approved and fingerprint(step.inputs()) != approved:
            raise UserError(
                "Something changed during the render, such as a preset, so it stopped. "
                "Fix: start again"
            )

    def work() -> tuple[Rendered, list[Path]]:
        cut = load_revision(folder)
        found = presets(folder)
        paths, warnings = [], []
        names = cut.settings.formats or found.defaults.formats
        check_formats(found, names)
        for name in names:
            path, warning = _render(folder, cut, name, check, final=final)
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
                command="render --final",
                revision=load_revision(folder).revision,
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
    cut: Revision,
    name: str,
    check: Callable[[], None],
    *,
    final: bool,
) -> tuple[Path, list[str]]:
    """`check` is called when everything was read, before the video appears."""
    song = song_path(folder)
    start = cut.settings.song.start
    if start >= load_song(folder).duration:
        raise UserError(f"The song ends before {start} s. Fix: choose an earlier start")
    files = _files_of_cut(folder, cut)
    found = presets(folder)
    style = found.formats[name]
    planned = _plan(found, name, cut, files, final=final)
    width, height, mode = planned.width, planned.height, planned.mode
    warnings = []
    if planned.upscale and planned.upscale > 1:
        warnings.append(
            f"{name} is {planned.upscale:.1f} times larger than the part of the clips "
            "that it shows, so it looks softer than they do."
        )
    bitrate = style.bitrate_mbps if final else found.draft.bitrate_mbps

    # Counted from the start of the reel, so that rounding never adds up.
    ends = accumulate((clip.length for clip in cut.clips), initial=0.0)
    counts = [round(b * style.fps) - round(a * style.fps) for a, b in pairwise(ends)]
    cache = folder.state / "cache/effects"
    total_frames = sum(counts)
    for number, use in enumerate(cut.effects, 1):
        covered = effects.frames_between(use.from_, use.to, style.fps)
        if covered.start >= total_frames:
            warnings.append(
                f"Effect {number}, {use.effect} is left out: it starts after the reel "
                "ends."
            )
        elif covered.stop > total_frames:
            warnings.append(
                f"Effect {number}, {use.effect} is cut short at {total_frames / style.fps:.2f} s."
            )
    before = list(accumulate(counts[:-1], initial=0))
    spans = [
        (done / style.fps, (done + frames) / style.fps)
        for done, frames in zip(before, counts, strict=True)
    ]
    length = sum(counts) / style.fps
    reel = mix.Reel(folder, song, files, spans, length)
    voices = mix.voices(cut, reel, warnings)
    for clip in cut.clips:
        file = files[clip.file]
        assert file.video
        # The format can have been chosen after the cut.
        if timing.slowest(clip.speed) < slowest(file.video, style.fps) / TOLERANCE:
            warnings.append(
                f"Clip {clip.slot} is too slow for the {style.fps:g} pictures per second "
                f"of {name}, so some are shown twice."
            )
    footage = {id: each.video.duration for id, each in files.items() if each.video}
    windows, refused = plan(cut.clips, counts, style.fps, footage)
    warnings += [f"{problem}. A cut is used instead." for problem in refused]
    if problem := last_shot_problem(cut.clips[-1]):
        warnings.append(f"{problem}. A cut is used instead.")
    uses = [*cut.effects, *_dip_out(cut.clips[-1], counts[-1], total_frames, style.fps)]
    readings = [_reading(n, cut.clips, counts, windows) for n in range(len(cut.clips))]
    shoot = Shoot(
        folder,
        cut,
        name,
        style,
        (width, height),
        mode,
        final,
        cache,
        files,
        bitrate,
        uses,
        readings,
    )
    segments = []
    for number, clip in enumerate(cut.clips):
        skip = windows[number - 1].after if number - 1 in windows else 0
        tail = windows[number].before if number in windows else 0
        shown = counts[number] - skip - tail
        if shown > 0:
            segments.append(shoot.shot(number, before[number] + skip, shown, skip))
        if number in windows:
            first = before[number] + counts[number] - tail
            segments.append(
                shoot.window(number, windows[number], first, counts[number])
            )

    audio = presets(folder).audio
    loudness_filter = mix.loudness(voices, length, audio.loudness_lufs) if final else ""
    options = [
        *("-map", "0:v:0", "-map", voices.output(1), "-c:v", "copy"),
        *voices.filters(length, 1, loudness_filter),
        *("-c:a", "aac", "-b:a", f"{audio.bitrate_kbps}k", "-movflags", "+faststart"),
    ]
    song_voice, *other_voices = voices.each
    sources = [
        song_voice.hash,
        *(segment.name for segment in segments),
        *(voice.hash for voice in other_voices),
    ]
    made = fingerprint([*sources, *map(str, options), start])
    place = _place(folder, final)
    kind = "" if final else "-draft"
    # The name says what is in it, so a video with this name is never replaced.
    short = made.removeprefix("b2:")[:8]
    letter = "" if cut.alternative == "a" else cut.alternative
    output = (
        place
        / f"{project_name(folder)}-{name}-r{cut.revision}{letter}{kind}-{short}.mp4"
    )
    check()
    if not output.exists():
        refuse_links(output)
        place.mkdir(exist_ok=True)
        try:
            run_tool(
                "ffmpeg",
                *voices.inputs,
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


def _reading(
    number: int, clips: list[Clip], counts: list[int], windows: dict[int, Joined]
) -> Reading:
    earlier, later = windows.get(number - 1), windows.get(number)
    lead = (
        earlier.before
        if earlier and transitions.needs_overlap(clips[number - 1].then.transition)
        else 0
    )
    skip = earlier.after if earlier else 0
    tail = later.before if later else 0
    ends = []
    if counts[number] - skip - tail > 0:
        ends.append(counts[number] - tail)
    if later:
        ends.append(counts[number] - later.before + later.frames)
    if earlier:
        ends.append(earlier.frames - lead)
    return Reading(-lead, max(ends, default=0))


def _files_of_cut(folder: Folder, cut: Revision) -> dict[str, File]:
    files = {file.id: file for file in clips(folder)}
    gone = [clip.shot for clip in cut.clips if clip.file not in files]
    if gone:
        raise UserError(
            f"The files of {', '.join(gone)} are gone. Fix: put them back, or: "
            "pmag assemble"
        )
    return files


class PlannedSize(State):
    format: str
    width: int
    height: int
    mode: Mode
    upscale: float | None


def _plan(
    found: Presets,
    name: str,
    cut: Revision,
    files: dict[str, File],
    *,
    final: bool,
) -> PlannedSize:
    style = found.formats[name]
    mode = style.mode or cut.settings.framing.default_mode
    if not final:
        width, height = _size(style, found.draft.long_edge)
        return PlannedSize(
            format=name, width=width, height=height, mode=mode, upscale=None
        )
    across, down = style.shape()
    shown = [
        (file, view(file.video, across / down, c.subject, c.crops.get(name), mode))
        for c in cut.clips
        if (file := files[c.file]).video
    ]
    width, height, upscale = frame_size(style, shown)
    return PlannedSize(
        format=name, width=width, height=height, mode=mode, upscale=upscale
    )


def planned_sizes(folder: Folder, *, final: bool) -> list[PlannedSize]:
    cut = load_revision(folder)
    found = presets(folder)
    names = cut.settings.formats or found.defaults.formats
    check_formats(found, names)
    files = _files_of_cut(folder, cut)
    return [_plan(found, name, cut, files, final=final) for name in names]


def frame_size(style: Format, shown: list[tuple[File, Box]]) -> tuple[int, int, float]:
    exact = style.exact()
    if exact:
        return *exact, _upscale(*exact, shown)
    long_edge = style.long_edge
    if not isinstance(long_edge, int):
        return largest_without_enlarging(style, shown)
    width, height = _size(style, long_edge)
    upscale = _upscale(width, height, shown)
    if upscale > style.max_upscale:
        width, height = _size(style, long_edge * style.max_upscale / upscale)
        upscale = style.max_upscale
    return width, height, upscale


def _upscale(width: int, height: int, shown: list[tuple[File, Box]]) -> float:
    upscale = 0.0
    for file, part in shown:
        across, down = _pixels(file, part)
        upscale = max(upscale, min(width / across, height / down))
    return upscale


def largest_without_enlarging(
    style: Format, shown: list[tuple[File, Box]]
) -> tuple[int, int, float]:
    across, down = style.shape()
    long_over_short = max(across, down) / min(across, down)
    edge = float(MAX_EDGE)
    for file, part in shown:
        short_side = min(_pixels(file, part))
        edge = min(edge, short_side * long_over_short)
    edge = max(edge, MIN_EDGE)
    width, height = _size(style, edge, floor=True)
    return width, height, min(1.0, _upscale(width, height, shown))


def _size(style: Format, long_edge: float, *, floor: bool = False) -> tuple[int, int]:
    across, down = style.shape()
    scale = long_edge / max(across, down) / 2
    rounding = math.floor if floor else round
    return max(1, rounding(across * scale)) * 2, max(1, rounding(down * scale)) * 2


def _pixels(file: File, part: Box) -> tuple[float, float]:
    assert file.video
    return file.video.width * part[2], file.video.height * part[3]


def _prepared(
    folder: Folder,
    file: File,
    part: Box,
    size: tuple[int, int],
    fps: float,
    look: Look,
    final: bool,
    speed: Speed,
    span: tuple[int, int],
    gamma: colour.Gamma | None,
    stabilising: Stabilising | None = None,
) -> tuple[str, list[int]]:
    width, height = size
    left, top, across, down = part
    wide, high = _pixels(file, part)
    scale = min(width / wide, height / high)
    # A crop has the shape of the video. A whole picture may need bars.
    inner = [max(1, round(edge * scale / 2)) * 2 for edge in (wide, high)]
    # Proxies are in normal colour already.
    convert = (
        colour.to_rgb(folder, file) if final and not stabilising else colour.FROM_709
    )
    retime = stabilising.retime if stabilising else timing.retime(speed, *span, fps)
    filters = f"setpts={retime},fps={fps}:start_time=0,"
    if stabilising:
        filters += _stabilised(folder, file, stabilising, span[0], final)
    filters += (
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
    return filters, inner


def _stabilised(
    folder: Folder, file: File, stabilising: Stabilising, offset: int, final: bool
) -> str:
    before = f"{colour.to_rgb(folder, file)},{steady.EIGHT_BIT_709}," if final else ""
    skipped = offset - stabilising.reading.first
    return (
        f"{before}{stabilising.transform()},"
        f"trim=start_frame={skipped},setpts=PTS-STARTPTS,"
    )


OUT = "zscale=m=709:r=limited,setsar=1,format=yuv420p"
# Effects work on RGB, with `t` as the time in the reel. Without `zscale`, the change to
# 8 bits makes the picture a level darker.
RGB = "zscale=min=gbr:m=gbr:rin=full:r=full:d=none,format=gbrp"
# In RGB, so the middle is rounded down to even, as in the chroma of `yuv420p`.
EVEN_MIDDLE = "'trunc((ow-iw)/4)*2':'trunc((oh-ih)/4)*2'"
# A clip can end a frame early, and then its last frame stays.
HOLD_LAST = "tpad=stop=-1:stop_mode=clone"


def _timed(before: int, under: list[str]) -> str:
    # After `fps`, a unit of PTS is a frame, so whole numbers are exact. Seconds aren't.
    return f"setpts=PTS+{before},{','.join(under)},setpts=PTS-STARTPTS"


def _filters(
    folder: Folder,
    file: File,
    part: Box,
    size: tuple[int, int],
    fps: float,
    look: Look,
    final: bool,
    speed: Speed,
    span: tuple[int, int],
    gamma: colour.Gamma | None = None,
    before: int = 0,
    under: list[str] | None = None,
    stabilising: Stabilising | None = None,
) -> list[str]:
    width, height = size
    filters, _ = _prepared(
        folder, file, part, size, fps, look, final, speed, span, gamma, stabilising
    )
    if under:
        fill = f"pad={width}:{height}:{EVEN_MIDDLE},{HOLD_LAST}"
        filters += f"{fill},{RGB},{_timed(before, under)},{OUT}"
    else:
        filters += f"{OUT},pad={width}:{height}:-1:-1,{HOLD_LAST}"
    return ["-map", "0:V:0", "-an", *_filter_option(folder, filters)]


# One argument can be 128 KiB at most on Linux, and a chain of keyed speed grows with the shot.
LONGEST_INLINE_FILTERS = 60_000


def _filter_option(folder: Folder, filters: str) -> list[str]:
    if len(filters) <= LONGEST_INLINE_FILTERS:
        return ["-vf", filters]
    script = folder.state / "cache/filters" / f"{fingerprint(filters)[3:27]}.txt"
    if not script.exists():
        refuse_links(script)
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(filters)
    return ["-filter_script:v", str(script)]


def instance_names(uses: list[effects.Use]) -> list[str]:
    seen: Counter[str] = Counter()
    names = []
    for use in uses:
        digest = hashlib.sha1(
            json.dumps(use.model_dump(by_alias=True), sort_keys=True).encode()
        ).hexdigest()[:8]
        names.append(f"effect{digest}{seen[digest]}")
        seen[digest] += 1
    return names


@dataclass
class Shoot:
    folder: Folder
    cut: Revision
    name: str
    style: Format
    size: tuple[int, int]
    mode: Mode
    final: bool
    cache: Path
    files: dict[str, File]
    bitrate: float
    uses: list[effects.Use]
    readings: list[Reading]

    def _stabilising(self, number: int) -> Stabilising | None:
        clip = self.cut.clips[number]
        if clip.steady is None:
            return None
        file, reading, fps = (
            self.files[clip.file],
            self.readings[number],
            self.style.fps,
        )
        source = (
            original(self.folder, file)
            if self.final
            else ready_proxy(self.folder, file)
        )
        start = _start(
            clip, file, timing.clip_time(clip.speed, reading.first / fps), self.final
        )
        content = file.id if self.final else source.name
        trace = steady.trace_path(
            self.folder.state / "cache", content, start, reading, clip.speed, fps
        )
        return Stabilising(clip.steady, reading, trace, source, start, clip.speed, fps)

    def _under(self, first: int, frames: int) -> tuple[list[str], dict[str, int]]:
        width, height = self.size
        canvases = [
            (
                use,
                effects.Canvas(
                    width,
                    height,
                    self.style.fps,
                    use.from_,
                    use.to,
                    self.cache,
                    first,
                    frames,
                    f"effect{number}",
                ),
            )
            for number, use in enumerate(self.uses)
        ]
        touching = [(use, c) for use, c in canvases if effects.touches(c)]
        under = [effects.filters(use, canvas) for use, canvas in touching]
        return under, {
            use.effect: effects.find(use.effect).version for use, _ in touching
        }

    def _encode(self) -> list[str]:
        # Without B-frames, so that joined segments keep even times.
        keyframes = round(self.style.fps * 2)
        return [*h264(self.bitrate, keyframe_every=keyframes), "-bf", "0"]

    def _part(self, clip: Clip, file: File) -> Box:
        assert file.video
        width, height = self.size
        crop = clip.crops.get(self.name)
        return view(file.video, width / height, clip.subject, crop, self.mode)

    def shot(self, number: int, first: int, frames: int, skip: int) -> Path:
        clip = self.cut.clips[number]
        file = self.files[clip.file]
        stabilising = self._stabilising(number)
        under, versions = self._under(first, frames)
        options = [
            *_filters(
                self.folder,
                file,
                self._part(clip, file),
                self.size,
                self.style.fps,
                self.cut.settings.look,
                self.final,
                clip.speed,
                (skip, frames),
                clip.gamma,
                first,
                under,
                stabilising,
            ),
            *self._encode(),
            *("-frames:v", str(frames)),
        ]
        read_from = stabilising.reading.first if stabilising else skip
        later = timing.clip_time(clip.speed, read_from / self.style.fps)
        return _segment(
            self.folder, clip, file, options, versions, self.final, later, stabilising
        )

    def window(self, number: int, joined: Joined, first: int, shot_frames: int) -> Path:
        clip = self.cut.clips[number]
        name, frames = clip.then.transition, joined.frames
        overlap = transitions.needs_overlap(name)
        fps, (width, height) = self.style.fps, self.size
        frame_count = f"setpts=N/({fps}*TB)"
        hold_a = (
            f",trim=end_frame={joined.before},{frame_count}"
            f",tpad=stop={joined.after}:stop_mode=clone"
        )
        hold_b = (
            f",trim=end_frame={joined.after},{frame_count}"
            f",tpad=start={joined.before}:start_mode=clone,{frame_count}"
        )
        shots = [
            (number, shot_frames - joined.before, "a", "" if overlap else hold_a),
            (
                number + 1,
                -joined.before if overlap else 0,
                "b",
                "" if overlap else hold_b,
            ),
        ]
        chains: list[str] = []
        sources: list[tuple[Clip, File, float]] = []
        stabilised: list[Stabilising] = []
        for input_number, (clip_number, offset, label, hold) in enumerate(shots):
            each = self.cut.clips[clip_number]
            file = self.files[each.file]
            assert file.video
            stabilising = self._stabilising(clip_number)
            read = stabilising.reading.first if stabilising else offset
            sources.append((each, file, timing.clip_time(each.speed, read / fps)))
            if stabilising:
                stabilised.append(stabilising)
            fill = f"pad={width}:{height}:{EVEN_MIDDLE},{HOLD_LAST}"
            head, _ = _prepared(
                self.folder,
                file,
                self._part(each, file),
                self.size,
                fps,
                self.cut.settings.look,
                self.final,
                each.speed,
                (offset, joined.frames),
                each.gamma,
                stabilising,
            )
            chains.append(
                f"[{input_number}:V:0]{head}{fill},{RGB},setsar=1{hold}[{label}]"
            )
        under, versions = self._under(first, frames)
        on = transitions.Window(width, height, fps, frames, self.cache)
        graph = transitions.graph(clip.then, on)
        tail = f",{_timed(first, under)}" if under else ""
        last = f"{graph},fps={fps}:start_time=0{tail},{OUT}[v]"
        options = [
            *("-filter_complex", ";".join([*chains, last])),
            *("-map", "[v]", "-an"),
            *self._encode(),
            *("-frames:v", str(frames)),
        ]
        return _window_segment(
            self.folder,
            sources,
            options,
            versions | used_versions([clip]),
            self.final,
            stabilised,
        )


def _dip_out(last: Clip, frames: int, total: int, fps: float) -> list[effects.Use]:
    then = last.then
    if then.transition != "dip" or then.length is None:
        return []
    covered = min(window_frames(then.length, fps), frames)
    fade = {"way": "out", "colour": then.settings["colour"]}
    return [
        effects.Use.model_validate(
            {
                "effect": "fade",
                "from": round((total - covered) / fps, 6),
                "to": round(total / fps, 6),
                "settings": fade,
            }
        )
    ]


def _segment(
    folder: Folder,
    clip: Clip,
    file: File,
    options: list[str],
    versions: dict[str, int],
    final: bool,
    skip_seconds: float = 0,
    stabilising: Stabilising | None = None,
) -> Path:
    """The video of one shot, which is kept until something about it changes."""
    assert file.video
    source = original(folder, file) if final else ready_proxy(folder, file)
    if final:
        colour.check_lut(folder, file)
    start = _start(clip, file, skip_seconds, final)
    content = file.id if final else source.name  # Originals can be renamed.
    made = fingerprint(
        [content, start, options, *([versions] if versions else [])]
    ).removeprefix("b2:")
    return _make_segment(
        folder,
        made,
        [(source, start, clip.speed)],
        options,
        60 + 60 * (clip.out - clip.in_),
        [stabilising] if stabilising else [],
    )


def _make_segment(
    folder: Folder,
    made: str,
    sources: list[tuple[Path, str, Speed]],
    options: list[str],
    timeout: float,
    stabilised: list[Stabilising],
) -> Path:
    output = folder.state / "cache/segments" / f"{made[:24]}.mp4"
    if output.exists():
        return output
    refuse_links(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    for stabilising in stabilised:
        _measure(stabilising, timeout)
    make = partial(
        run_tool, "ffmpeg", output=output, folder=folder.state, timeout=timeout
    )
    _play(make, sources, options)
    return output


def _measure(stabilising: Stabilising, timeout: float) -> None:
    if stabilising.trace.exists():
        return
    source = [(stabilising.source, stabilising.start, stabilising.speed)]
    with steady.writing(stabilising.trace) as result:
        options = [
            *("-map", "0:V:0", "-an"),
            *("-vf", stabilising.measuring_filters(result)),
            *("-frames:v", str(stabilising.reading.frames), "-f", "null"),
        ]
        _play(partial(run_tool, "ffmpeg", timeout=timeout), source, options)


def _play(
    make: Callable[..., object],
    sources: list[tuple[Path, str, Speed]],
    options: list[str],
) -> None:
    seeking: list[str | Path] = []
    for path, start, _ in sources:
        seeking += [*decoder(), "-ss", start, "-i", path]
    try:
        make(*seeking, *options)
    except ToolError:
        # The last picture can stay for seconds, as in a recording of a screen. A
        # jump into that finds no frame, so play each file from its start.
        slowed = [float(start) / _plain(speed) for _, start, speed in sources]
        playing = [argument for path, _, _ in sources for argument in ("-i", path)]
        make(*playing, *(_trimmed(option, slowed) for option in options))


def _plain(speed: Speed) -> float:
    if isinstance(speed, list):
        raise ToolError("A shot with keyed speed can't be played from the file's start")
    return speed


def _trimmed(option: str, starts: list[float]) -> str:
    remaining = iter(starts)

    def trim(found: re.Match[str]) -> str:
        start = next(remaining, None)
        if start is None:
            return found.group()
        return f":start_time=0,trim=start={start:.6f},setpts=PTS-STARTPTS,"

    return re.sub(":start_time=0,", trim, option)


def _start(clip: Clip, file: File, offset: float, final: bool) -> str:
    assert file.video
    # ffmpeg counts from the start of the file, which can be before the video's. With
    # fewer decimals, the cut can start one frame late.
    seconds = begin(clip, file.video) + (file.video.start if final else 0) + offset
    return f"{max(0.0, seconds):.6f}"


def _window_segment(
    folder: Folder,
    sources: list[tuple[Clip, File, float]],
    options: list[str],
    versions: dict[str, int | str],
    final: bool,
    stabilised: list[Stabilising],
) -> Path:
    named: list[object] = []
    seeking: list[tuple[Path, str, Speed]] = []
    for clip, file, offset in sources:
        assert file.video
        if final:
            colour.check_lut(folder, file)
        path = original(folder, file) if final else ready_proxy(folder, file)
        start = _start(clip, file, offset, final)
        seeking.append((path, start, clip.speed))
        named += [file.id if final else path.name, start]
    made = fingerprint([named, options, versions]).removeprefix("b2:")
    frames = int(options[options.index("-frames:v") + 1])
    return _make_segment(folder, made, seeking, options, 60 + 10 * frames, stabilised)
