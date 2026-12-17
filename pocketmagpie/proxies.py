import tempfile
from pathlib import Path

import cv2
import numpy as np

from pocketmagpie import colour
from pocketmagpie.outings import Outing, outing_folder
from pocketmagpie.presets import decoder, fit, h264, presets
from pocketmagpie.scan import File, library, original
from pocketmagpie.state import (
    Folder,
    State,
    Step,
    UserError,
    fingerprint,
    is_locked,
    refuse_links,
)
from pocketmagpie.tools import run_tool

THUMBNAIL_PIXELS = 480


class ProxiesResult(State):
    made: int
    ready: int
    warnings: list[str]


def clips(folder: Folder, outing: Outing) -> list[File]:
    found = {file.id: file for file in library(folder).files}
    files = [found[entry.id] for entry in outing.files if entry.id in found]
    return [file for file in files if file.video and not file.missing]


def proxy_fps(folder: Folder, file: File) -> float:
    assert file.video
    fastest = max(file.video.fps, file.video.nominal_fps)
    return min(round(fastest, 3), presets(folder).proxy.max_fps)


def proxy_path(folder: Folder, file: File) -> Path:
    settings = fingerprint(_options(folder, file)).removeprefix("b2:")[:12]
    return folder.state / "proxies" / f"{file.id}-{settings}.mp4"


def ready_proxy(folder: Folder, file: File) -> Path:
    path = proxy_path(folder, file)
    if not path.exists():
        raise UserError(f"{file.clip} has no proxy yet. Fix: pmag proxies")
    return path


def proxies_step(folder: Folder, outing: Outing) -> Step:
    def inputs() -> dict[str, str]:
        files = clips(folder, outing)
        return {str(file.clip): proxy_path(folder, file).stem for file in files}

    return Step("proxies", outing_folder(folder, outing) / "stamps", inputs)


class Progress(State):
    ready: int
    total: int
    working: bool


def progress(folder: Folder, outing: Outing) -> Progress:
    files = clips(folder, outing)
    return Progress(
        ready=sum(proxy_path(folder, file).exists() for file in files),
        total=len(files),
        working=is_locked(proxies_step(folder, outing).lock),
    )


def make_proxies(folder: Folder, outing: Outing) -> ProxiesResult:
    def work() -> tuple[ProxiesResult, list[Path]]:
        files = clips(folder, outing)
        failed, made = [], 0
        for file in files:
            if proxy_path(folder, file).exists():
                continue
            try:
                _make(folder, file)
                made += 1
            except UserError as error:
                failed.append(f"{file.clip} ({file.path}): {error}")
        if failed:
            raise UserError(
                f"No proxy for {'; '.join(failed)}. Fix the problem, or take the clip "
                "out with: pmag outings move <clip> ungrouped"
            )
        result = ProxiesResult(
            made=made, ready=len(files), warnings=colour.warnings(folder, files, {})
        )
        return result, [proxy_path(folder, file) for file in files]

    return proxies_step(folder, outing).run(work)


def thumbnail(folder: Folder, file: File) -> Path:
    assert file.video
    path = folder.state / "cache/thumbnails" / f"{proxy_path(folder, file).stem}.jpg"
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
        *("-ss", f"{file.video.duration / 2:.6f}", "-i", source),
        *("-map", "0:V:0", "-frames:v", "1", "-vf", filters),
        *("-pix_fmt", "bgr24", "-f", "rawvideo"),
    )
    if not raw:
        raise UserError(f"{file.path} has no picture in the middle.")
    return _save_picture(raw, width, height, path)


def still(folder: Folder, file: File, at: float) -> Path:
    assert file.video
    proxy = ready_proxy(folder, file)
    last = max(0, file.video.duration - 0.2)
    at = round(min(max(0.0, at), last), 1)
    path = folder.state / "cache/thumbnails" / f"{proxy.stem}-{at}.jpg"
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
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as new:
        new.write(cv2.imencode(".jpg", picture)[1].tobytes())
    Path(new.name).replace(path)
    return path


def _options(folder: Folder, file: File) -> list[str]:
    assert file.video
    preset = presets(folder).proxy
    fps = proxy_fps(folder, file)
    width, height = fit(file.video.width, file.video.height, preset.long_edge)
    filters = (
        f"setpts=PTS-STARTPTS,fps={fps},"
        f"zscale=w={width}:h={height}:filter=lanczos,{colour.to_rgb(folder, file)},"
        "zscale=m=709:r=limited,setsar=1,format=yuv420p"
    )
    encoder = h264(preset.bitrate_mbps, keyframe_every=max(1, round(fps / 2)))
    return ["-map", "0:V:0", "-an", "-vf", filters, *encoder]


def _make(folder: Folder, file: File) -> None:
    assert file.video
    colour.check_lut(folder, file)
    output = proxy_path(folder, file)
    refuse_links(output)
    output.parent.mkdir(exist_ok=True)
    run_tool(
        "ffmpeg",
        *decoder(),
        *("-i", original(folder, file)),
        *_options(folder, file),
        output=output,
        folder=folder.state,
        timeout=60 + 30 * file.video.duration,
    )
