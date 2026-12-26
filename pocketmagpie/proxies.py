import json
import tempfile
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np

from pocketmagpie import colour, health
from pocketmagpie.presets import HARDWARE, Presets, decoder, fit, h264, presets
from pocketmagpie.project import project_settings
from pocketmagpie.scan import File, library, original
from pocketmagpie.state import (
    Folder,
    FolderSettings,
    Seconds,
    State,
    Step,
    UserError,
    and_joined,
    fingerprint,
    folder_settings,
    is_locked,
    refuse_links,
)
from pocketmagpie.tools import (
    ORIENTATION_FILTERS,
    main_picture,
    run_tool,
    still_filters,
    upright_still_input,
)

THUMBNAIL_PIXELS = 480
BT709_LIMITED = "range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709"


class ProxiesResult(State):
    made: int
    ready: int
    warnings: list[str]


def _clip_number(file: File) -> int:
    assert file.clip, f"{file.path} has no clip id. Fix: pmag scan"
    return int(file.clip[1:])


def clips(folder: Folder) -> list[File]:
    files = [file for file in library(folder).files if file.video and not file.missing]
    return sorted(files, key=_clip_number)


def kept_clips(folder: Folder) -> list[File]:
    left_out = project_settings(folder).exclude_clips
    return [file for file in clips(folder) if file.clip not in left_out]


def left_out_files(folder: Folder) -> set[str]:
    left_out = project_settings(folder).exclude_clips
    return {file.id for file in clips(folder) if file.clip in left_out}


def left_out_problem(folder: Folder, clip: str | None) -> str | None:
    if clip not in project_settings(folder).exclude_clips:
        return None
    return f"{clip} is left out. Fix: bring it back with pmag set exclude_clips=null"


def _source_fps(file: File) -> float:
    assert file.video
    return round(max(file.video.fps, file.video.nominal_fps), 3)


class ProxySetup(NamedTuple):
    presets: Presets
    settings: FolderSettings


def proxy_setup(folder: Folder) -> ProxySetup:
    settings = folder_settings(folder)
    return ProxySetup(presets(folder, settings), settings)


def proxy_fps(folder: Folder, file: File, loaded: Presets | None = None) -> float:
    return min(_source_fps(file), (loaded or presets(folder)).proxy.max_fps)


def keeps_every_frame(folder: Folder, file: File) -> bool:
    return proxy_fps(folder, file) >= _source_fps(file)


def proxy_size(
    folder: Folder, file: File, loaded: Presets | None = None
) -> tuple[int, int]:
    assert file.video
    found = loaded or presets(folder)
    long_edge = found.photo.long_edge if file.is_gif else found.proxy.long_edge
    return fit(file.video.width, file.video.height, long_edge)


def proxy_path(folder: Folder, file: File, setup: ProxySetup | None = None) -> Path:
    options = proxy_options(folder, file, setup)
    settings = fingerprint(options).removeprefix("b2:")[:12]
    return folder.analysis / "proxies" / f"{file.id}-{settings}.mp4"


def reads_original(file: File, final: bool) -> bool:
    return final and file.kind == "video" and not file.is_gif


def ready_proxy(folder: Folder, file: File) -> Path:
    path = proxy_path(folder, file)
    if not path.exists():
        raise UserError(f"{file.clip} has no proxy yet. Fix: pmag proxies")
    return path


def proxies_step(folder: Folder) -> Step:
    def inputs() -> dict[str, str]:
        files = clips(folder)
        return {str(file.clip): proxy_path(folder, file).stem for file in files}

    return Step("proxies", folder.analysis / "stamps", inputs)


class Progress(State):
    ready: int
    total: int
    working: bool


def progress(folder: Folder) -> Progress:
    files, setup = clips(folder), proxy_setup(folder)
    return Progress(
        ready=sum(proxy_path(folder, file, setup).exists() for file in files),
        total=len(files),
        working=is_locked(proxies_step(folder).lock),
    )


def make_proxies(folder: Folder) -> ProxiesResult:
    health.wait_for_room("making proxies", folder_settings(folder).health)

    def work() -> tuple[ProxiesResult, list[Path]]:
        health.require_room(folder_settings(folder).health)
        files = clips(folder)
        failed, errors, made = [], [], 0
        for file in files:
            if proxy_path(folder, file).exists():
                continue
            try:
                _make(folder, file)
                made += 1
            except UserError as error:
                failed.append(str(file.clip))
                errors.append(f"{file.clip} ({file.path}): {error}")
        if failed:
            raise UserError(
                f"No proxy for {and_joined(failed)}. {'; '.join(errors)}. Fix: fix the "
                "problem, or take the clip out of the folder, then: pmag scan"
            )
        result = ProxiesResult(
            made=made, ready=len(files), warnings=colour.warnings(folder, files, {})
        )
        return result, [proxy_path(folder, file) for file in files]

    return proxies_step(folder).run(work)


def thumbnail(folder: Folder, file: File) -> Path:
    if file.kind == "photo":
        return still(folder, file, 0)
    assert file.video
    path = folder.analysis / "thumbnails" / f"{proxy_path(folder, file).stem}.jpg"
    if path.exists():
        return path
    source = original(folder, file)
    colour.check_lut(folder, file)
    refuse_links(path)
    width, height = fit(file.video.width, file.video.height, THUMBNAIL_PIXELS)
    filters = f"zscale=w={width}:h={height},{colour.to_rgb(folder, file)},format=bgr24"
    raw = run_tool(
        "ffmpeg",
        *decoder(),
        *("-ss", f"{_thumbnail_moment(file):.6f}", "-i", source),
        *("-map", "0:V:0", "-frames:v", "1", "-vf", filters),
        *("-pix_fmt", "bgr24", "-f", "rawvideo"),
    )
    if not raw:
        raise UserError(f"{file.path} has no picture in the middle.")
    return _save_picture(raw, width, height, path)


def _thumbnail_moment(file: File) -> Seconds:
    assert file.video
    # ffmpeg finds no picture after the last one of a GIF starts, however long it is shown.
    return 0 if file.is_gif else file.video.duration / 2


def still(folder: Folder, file: File, at: float) -> Path:
    assert file.video
    proxy = ready_proxy(folder, file)
    last = max(0, file.video.duration - 0.2)
    at = 0.0 if file.kind == "photo" else round(min(max(0.0, at), last), 1)
    path = folder.analysis / "thumbnails" / f"{proxy.stem}-{at}.jpg"
    if path.exists():
        return path
    refuse_links(path)
    width, height = fit(file.video.width, file.video.height, THUMBNAIL_PIXELS)
    show = ["-frames:v", "1", "-vf", f"scale={width}:{height}"]
    show += ["-pix_fmt", "bgr24", "-f", "rawvideo"]
    raw = run_tool("ffmpeg", "-ss", f"{at:.1f}", "-i", proxy, *show)
    if not raw:
        raise UserError(f"{file.path} has no picture at {at} s.")
    return _save_picture(raw, width, height, path)


def _save_picture(raw: bytes, width: int, height: int, path: Path) -> Path:
    picture = np.frombuffer(raw, np.uint8).reshape(height, width, 3)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, prefix=".partial-", delete=False
    ) as new:
        new.write(cv2.imencode(".jpg", picture)[1].tobytes())
    Path(new.name).replace(path)
    return path


def _photo_filters(
    folder: Folder, file: File, turn: str, loaded: Presets | None = None
) -> str:
    assert file.video
    long_edge = (loaded or presets(folder)).photo.long_edge
    width, height = fit(file.video.width, file.video.height, long_edge)
    # With ffmpeg 8's zscale here, a turned JPEG's still had a black band down one side.
    return (
        f"{turn}sidedata=mode=delete:type=DISPLAYMATRIX,"
        f"scale={width}:{height}:flags=lanczos:out_color_matrix=bt709:out_range=tv,"
        f"setparams={BT709_LIMITED},setsar=1,format=yuv420p"
    )


def _photo_encoder(folder: Folder, loaded: Presets | None = None) -> list[str]:
    return ["-c:v", "libx264", "-crf", str((loaded or presets(folder)).photo.crf)]


def turn_filter(source: Path) -> str:
    facts = json.loads(run_tool("exiftool", "-j", "-Orientation#", source))[0]
    turn = ORIENTATION_FILTERS.get(int(facts.get("Orientation", 1)))
    return f"{turn}," if turn else ""


def proxy_options(
    folder: Folder, file: File, setup: ProxySetup | None = None
) -> list[str]:
    assert file.video
    loaded, settings = setup or proxy_setup(folder)
    if file.kind == "photo":
        # In the form that named photo proxies before HEIC grids were read, so that
        # these proxies, and what was worked out from them, are kept.
        filters = _photo_filters(folder, file, "", loaded)
        one_frame = ["-frames:v", "1", "-r", "1", "-an", "-vf", filters]
        return [*one_frame, *_photo_encoder(folder, loaded)]
    preset = loaded.proxy
    fps = proxy_fps(folder, file, loaded)
    width, height = proxy_size(folder, file, loaded)
    filters = (
        f"setpts=PTS-STARTPTS,fps={fps},"
        f"zscale=w={width}:h={height}:filter=lanczos,{colour.to_rgb(folder, file, settings)},"
        "zscale=m=709:r=limited,setsar=1,format=yuv420p"
    )
    keyframe_every = max(1, round(fps / 2))
    if file.is_gif:
        encoder = [*_photo_encoder(folder, loaded), "-g", str(keyframe_every)]
    else:
        encoder = h264(preset.bitrate_mbps, keyframe_every)
    return ["-map", "0:V:0", "-an", "-vf", filters, *encoder]


# On eight real clips, against the bitrate alone with x264's default preset: 57 to 69% less
# processor time. Calm clips take half the room and stay above 40 dB PSNR. Busy ones take up
# to 1.2 times the bitrate, which keeps them as sharp.
def _quick_and_small(bitrate_mbps: float) -> list[str]:
    if HARDWARE:
        return []
    most = 1.2 * bitrate_mbps
    limits = ["-maxrate", f"{most}M", "-bufsize", f"{2 * most}M"]
    return ["-preset", "veryfast", "-crf", "20", *limits]


def _make(folder: Folder, file: File) -> None:
    assert file.video
    colour.check_lut(folder, file)
    output = proxy_path(folder, file)
    refuse_links(output)
    output.parent.mkdir(exist_ok=True)
    source = original(folder, file)
    if file.kind == "photo":
        picture = main_picture(source)
        reading = upright_still_input(source, picture)
        filters = _photo_filters(folder, file, turn_filter(source))
        options = [*still_filters(picture, filters), "-frames:v", "1", "-r", "1", "-an"]
        options += _photo_encoder(folder)
    else:
        reading, options = decoder(), proxy_options(folder, file)
        if not file.is_gif:
            # `proxy_options` name the file, so these stay out and older proxies are kept.
            options += _quick_and_small(presets(folder).proxy.bitrate_mbps)
    run_tool(
        "ffmpeg",
        *reading,
        *("-i", source),
        *options,
        output=output,
        folder=folder.state,
        timeout=60 + 30 * file.video.duration,
        allow_stills=file.kind == "photo",
    )
