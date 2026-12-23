import math
from pathlib import Path
from typing import NamedTuple

from pocketmagpie.presets import fit
from pocketmagpie.proxies import THUMBNAIL_PIXELS
from pocketmagpie.scan import Video, read_video
from pocketmagpie.state import Folder, UserError, refuse_links, short_fingerprint
from pocketmagpie.tools import run_tool


class Film(NamedTuple):
    across: int
    down: int
    width: int
    height: int

    @property
    def frames(self) -> int:
        return self.across * self.down


FILM = Film(across=10, down=6, width=160, height=90)


def film_facts() -> dict[str, int]:
    return FILM._asdict()


def _video(path: Path) -> Video:
    video = read_video(path)
    if video is None:
        raise UserError(f"{path.name} has no picture.")
    return video


def sheet_count(video: Video) -> int:
    return math.ceil(round(video.duration * video.fps) / FILM.frames)


def _cached(folder: Folder, source: Path, *parts: object) -> Path:
    facts = source.stat()
    key = short_fingerprint(
        [str(source), facts.st_mtime_ns, facts.st_size, *map(str, parts)]
    )
    return folder.state / "cache/film" / f"{key}.jpg"


def _picture(folder: Folder, source: Path, at: float, filters: str, path: Path) -> None:
    refuse_links(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    run_tool(
        "ffmpeg",
        *("-ss", f"{at:.6f}", "-i", source),
        *("-map", "0:V:0", "-frames:v", "1", "-update", "1"),
        # JPEG holds full range colour, and ffmpeg's encoder refuses the video's.
        *("-vf", f"{filters},scale=out_range=pc,format=yuvj420p"),
        output=path,
        folder=folder.state,
    )


def frame_sheet(folder: Folder, source: Path, number: int) -> Path | None:
    path = _cached(folder, source, FILM, number)
    if path.is_file():
        return path
    video = _video(source)
    if not 0 <= number < sheet_count(video):
        return None
    size = f"{FILM.width}:{FILM.height}"
    filters = (
        f"scale={size}:force_original_aspect_ratio=decrease,"
        f"pad={size}:(ow-iw)/2:(oh-ih)/2,setsar=1,tile={FILM.across}x{FILM.down}"
    )
    # Half a frame early, so that rounding never skips the sheet's first frame.
    start = max(0, (number * FILM.frames - 0.5) / video.fps)
    _picture(folder, source, start, filters, path)
    return path


def poster(folder: Folder, source: Path) -> Path:
    path = _cached(folder, source, THUMBNAIL_PIXELS)
    if path.is_file():
        return path
    video = _video(source)
    width, height = fit(video.width, video.height, THUMBNAIL_PIXELS)
    middle = round(video.duration * video.fps) // 2
    # Half a frame early, because a seek past the only frame gives no picture.
    at = max(0, (middle - 0.5) / video.fps)
    _picture(folder, source, at, f"scale={width}:{height}", path)
    return path
