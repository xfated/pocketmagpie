import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal

from pydantic import AwareDatetime, Field

from pocketmagpie.state import (
    AUDIO,
    PHOTO,
    RAW_PHOTO,
    Folder,
    Seconds,
    State,
    Step,
    UserError,
    fingerprint,
)
from pocketmagpie.tools import SIDEWAYS, run_tool, still_size

MB = 1024 * 1024
PROBE = (
    "stream=width,height,r_frame_rate,avg_frame_rate,start_time,duration,pix_fmt,"
    "color_primaries,color_transfer,color_space,sample_aspect_ratio,nb_frames"
    ":stream_side_data=rotation:format=format_name,start_time,duration"
)
# A GIF holds a delay for each picture and no frame rate, so ffprobe makes one up.
GIF_FPS_RANGE = (10, 60)
# How long ffmpeg shows a GIF picture that states no delay.
SHORTEST_GIF_SECONDS: Seconds = 0.1


class Video(State):
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    rotation: int
    fps: float = Field(gt=0)  # The average. The nominal rate isn't reliable.
    nominal_fps: float
    start: Seconds
    # Files can state a wrong duration; a longer one would fill the disk.
    duration: float = Field(gt=0, le=24 * 60 * 60)
    bit_depth: int
    primaries: str | None
    transfer: str | None
    matrix: str | None
    is_gif: bool = Field(default=False, exclude_if=lambda gif: not gif)

    @property
    def slow_motion(self) -> bool:
        return self.fps > 60 * 1.01


class File(State):
    id: str = Field(pattern="^[a-z0-9_]+$")  # Part of file names.
    path: str
    copies: list[str]
    missing: bool = False
    kind: Literal["video", "photo", "audio"]
    camera: str | None = None
    taken: AwareDatetime | None = None
    wall_time_from_file: bool = Field(default=False, exclude_if=lambda known: not known)
    clip: str | None = Field(default=None, pattern="^c[0-9]+$")
    video: Video | None = None

    @property
    def is_gif(self) -> bool:
        return bool(self.video and self.video.is_gif)


class Library(State):
    files: list[File]


class ScanResult(State):
    videos: int
    photos: int
    audio: int
    new: int
    missing: int
    slow_motion: int
    duplicates: list[str]
    unreadable: dict[str, str]


def library(folder: Folder) -> Library:
    path = folder.analysis / "library.json"
    return Library.load(path) if path.exists() else Library(files=[])


def scanned_videos(folder: Folder) -> int | None:
    if not (folder.analysis / "library.json").exists():
        return None
    return sum(
        file.kind == "video" and not file.missing for file in library(folder).files
    )


def scan_step(folder: Folder) -> Step:
    def inputs() -> dict[str, str]:
        files = []
        for path in folder.media_and_links()[0]:
            facts = path.stat()
            name = str(path.relative_to(folder.root))
            files.append([name, facts.st_size, facts.st_mtime_ns])
        return {"files": fingerprint(files)}

    return Step("scan", folder.analysis / "stamps", inputs)


def scan(folder: Folder) -> ScanResult:
    return scan_step(folder).run(lambda: _scan(folder))


def files_without_a_clip(folder: Folder) -> list[str]:
    readable = {
        path
        for file in library(folder).files
        if file.video and not file.missing
        for path in (file.path, *file.copies)
    }
    media, links = folder.media_and_links()
    names = {
        str(path.relative_to(folder.root))
        for path in (*media, *links)
        if path.suffix.lower() not in AUDIO
    }
    return sorted(names - readable)


def original(folder: Folder, file: File) -> Path:
    path = folder.root / file.path
    if path.is_symlink() or not path.resolve().is_relative_to(folder.root.resolve()):
        raise UserError(
            f"{file.path} is outside the folder, so it is not read. Fix: pmag scan"
        )
    if not path.is_file() or _file_id(path) != file.id:
        raise UserError(f"{file.path} changed since the last scan. Fix: pmag scan")
    return path


def _scan(folder: Folder) -> tuple[ScanResult, list[Path]]:
    known = {file.id: file for file in library(folder).files}
    paths: dict[str, list[str]] = {}
    media, links = folder.media_and_links()
    unreadable = {str(path.relative_to(folder.root)): "link, skipped" for path in links}
    with ThreadPoolExecutor() as pool:
        ids = {path: pool.submit(_file_id, path) for path in media}
        for path, hashing in ids.items():
            name = str(path.relative_to(folder.root))
            try:
                paths.setdefault(hashing.result(), []).append(name)
            except OSError as error:
                unreadable[name] = str(error.strerror)
        new = {
            file_id: pool.submit(_read, folder, file_id, same[0])
            for file_id, same in paths.items()
            if file_id not in known or _unread_photo(known[file_id])
        }
    for file_id, reading in new.items():
        try:
            known[file_id] = reading.result()
        except UserError as error:
            unreadable |= dict.fromkeys(paths[file_id], str(error))
    for file in known.values():
        here = paths.get(file.id, [])
        file.missing = not here
        if here and file.path not in here:
            file.path = here[0]
        file.copies = [path for path in here if path != file.path]
    files = sorted(known.values(), key=lambda file: file.path)
    _name_clips(files)
    saved = folder.analysis / "library.json"
    Library(files=files).save(saved)

    present = [file for file in files if not file.missing]
    result = ScanResult(
        videos=sum(file.kind == "video" for file in present),
        photos=sum(file.kind == "photo" for file in present),
        audio=sum(file.kind == "audio" for file in present),
        new=sum(file_id in known for file_id in new),
        missing=len(files) - len(present),
        slow_motion=sum(bool(f.video and f.video.slow_motion) for f in present),
        duplicates=[path for file in present for path in file.copies],
        unreadable=unreadable,
    )
    return result, [saved]


def _unread_photo(file: File) -> bool:
    return (
        file.kind == "photo"
        and file.video is None
        and Path(file.path).suffix.lower() not in RAW_PHOTO
    )


def _file_id(path: Path) -> str:
    size = path.stat().st_size
    digest = hashlib.blake2b(str(size).encode(), digest_size=6)
    with path.open("rb") as file:
        for start in (0, size // 2, max(0, size - MB)):
            file.seek(start)
            digest.update(file.read(MB))
    return "f_" + digest.hexdigest()


def _name_clips(files: list[File]) -> None:
    last = max((int(file.clip[1:]) for file in files if file.clip), default=0)
    unnamed = [file for file in files if file.video and not file.clip]
    unnamed.sort(key=lambda file: (file.taken is None, file.taken or 0, file.path))
    for number, file in enumerate(unnamed, last + 1):
        file.clip = f"c{number:03}"


def _read(folder: Folder, file_id: str, name: str) -> File:
    path = folder.root / name
    suffix = path.suffix.lower()
    if suffix in AUDIO:
        return File(id=file_id, path=name, copies=[], kind="audio")
    tags = ["-Make", "-Model", "-CreationDate", "-CreateDate"]
    tags += ["-DateTimeOriginal", "-OffsetTimeOriginal", "-Orientation#"]
    facts = json.loads(run_tool("exiftool", "-j", *tags, path))[0]
    video = (
        None
        if suffix in RAW_PHOTO
        else read_photo(path, facts.get("Orientation", 1))
        if suffix in PHOTO
        else read_video(path)
    )
    camera = f"{facts.get('Make', '')} {facts.get('Model', '')}".lower()
    is_photo = suffix in PHOTO
    return File(
        id=file_id,
        path=name,
        copies=[],
        kind="photo" if is_photo else "video" if video else "audio",
        camera=re.sub(r"[^a-z0-9]+", "-", camera).strip("-") or None,
        taken=_taken(facts, is_photo),
        wall_time_from_file=is_photo or bool(_stated_local_time(facts)),
        video=video,
    )


def _stated_local_time(facts: dict[str, Any]) -> str | None:
    return facts.get("CreationDate") or facts.get("DateTimeOriginal")


def _taken(facts: dict[str, Any], is_photo: bool) -> datetime | None:
    """Videos store `CreateDate` in UTC, and photos in local time."""
    local = _stated_local_time(facts)
    text = str(local or facts.get("CreateDate") or "").removesuffix(" DST")
    if is_photo:
        text += str(facts.get("OffsetTimeOriginal", ""))
    try:
        taken = datetime.fromisoformat(text[:10].replace(":", "-") + text[10:])
        if taken.tzinfo:
            return taken
        return taken.replace(tzinfo=None if local or is_photo else UTC).astimezone()
    except (ValueError, OverflowError):  # Missing, all zeros or impossible.
        return None


def read_video(path: Path) -> Video | None:
    show = ["-select_streams", "V:0", "-show_entries", PROBE, "-of", "json"]
    probed = json.loads(run_tool("ffprobe", *show, path))
    if not probed["streams"]:
        return None
    stream = probed["streams"][0]
    is_gif = probed["format"].get("format_name") == "gif"
    if is_gif and "nb_frames" in stream:
        stream |= _gif_timing(stream)
    sides = stream.get("side_data_list", [])
    rotation = next((int(s["rotation"]) for s in sides if "rotation" in s), 0)
    file_start = float(probed["format"].get("start_time", 0))
    depth = re.search(r"p0?(\d\d)", stream.get("pix_fmt", ""))
    try:
        width, height = stream["width"], stream["height"]
        pixel = stream.get("sample_aspect_ratio", "1:1").replace(":", "/")
        if pixel not in ("0/1", "1/1"):  # Some older cameras have wide pixels.
            width = round(width * Fraction(pixel))
        if rotation % 180:
            width, height = height, width
        return Video(
            width=width,
            height=height,
            rotation=rotation,
            fps=float(Fraction(stream["avg_frame_rate"])),
            nominal_fps=float(Fraction(stream["r_frame_rate"])),
            start=float(stream.get("start_time", 0)) - file_start,
            duration=float(stream.get("duration") or probed["format"]["duration"]),
            bit_depth=int(depth[1]) if depth else 8,
            primaries=stream.get("color_primaries"),
            transfer=stream.get("color_transfer"),
            matrix=stream.get("color_space"),
            is_gif=is_gif,
        )
    except (KeyError, ValueError, ZeroDivisionError):
        raise UserError("its size, length or frame rate is missing or wrong") from None


def _gif_timing(stream: dict[str, Any]) -> dict[str, str]:
    slowest, fastest = GIF_FPS_RANGE

    def usable(rate: str) -> str:
        fps = Fraction(0 if rate == "0/0" else rate)
        return str(min(max(fps, slowest), fastest))

    duration = max(float(stream.get("duration", 0)), SHORTEST_GIF_SECONDS)
    return {
        "avg_frame_rate": usable(stream["avg_frame_rate"]),
        "r_frame_rate": usable(stream["r_frame_rate"]),
        "duration": str(duration),
    }


def moving_video(file: File) -> Video:
    if file.kind == "photo":
        raise UserError(
            f"{file.clip} is a photo, so it has no moving picture or sound. "
            "Fix: pick a video clip"
        )
    return clip_video(file)


def clip_video(file: File) -> Video:
    if not file.video:
        raise UserError(f"{file.clip} could not be read. Fix: pmag scan")
    return file.video


def read_photo(path: Path, orientation: int) -> Video:
    width, height = still_size(path)
    if orientation in SIDEWAYS:
        width, height = height, width
    return Video(
        width=width,
        height=height,
        rotation=0,
        fps=1,
        nominal_fps=1,
        start=0,
        duration=1,
        bit_depth=8,
        primaries="bt709",
        transfer="bt709",
        matrix="bt709",
    )
