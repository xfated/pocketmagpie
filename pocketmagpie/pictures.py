import json
from pathlib import Path
from typing import Any, NamedTuple

from pocketmagpie.library import Library
from pocketmagpie.state import UserError, tilde
from pocketmagpie.tools import ToolError, run_tool

PICTURE_NAME = r"^[a-z0-9_-]{1,40}$"
PICTURE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
STILL_CODECS = {"png", "mjpeg", "webp"}
MOST_PICTURE_BYTES = 50 * 1024 * 1024
MOST_PICTURE_EDGE = 8192


class Size(NamedTuple):
    width: int
    height: int


def read_picture(path: Path) -> Size:
    unreadable = UserError(f"{path.name} can't be read as a picture")
    try:
        found = _probe(path, "stream=codec_name,width,height")
        if found["codec_name"] not in STILL_CODECS:
            raise UserError(f"{path.name} is not a still PNG, JPEG or WebP picture")
        size = Size(int(found["width"]), int(found["height"]))
        if max(size) > MOST_PICTURE_EDGE:
            raise UserError(
                f"{path.name} is too large (over {MOST_PICTURE_EDGE} pixels wide or "
                "high) for a picture"
            )
        if (
            int(
                _probe(path, "stream=nb_read_frames", "-count_frames")["nb_read_frames"]
            )
            != 1
        ):
            raise UserError(f"{path.name} is animated. Fix: use a single picture")
    except (ToolError, KeyError, ValueError, IndexError):
        raise unreadable from None
    return size


def _probe(path: Path, entries: str, *more: str) -> dict[str, Any]:
    text = run_tool(
        "ffprobe",
        *more,
        "-select_streams",
        "v",
        "-show_entries",
        entries,
        "-of",
        "json",
        path,
        stills=True,
    )
    [stream] = json.loads(text)["streams"]
    return dict(stream)


pictures = Library(
    kind="picture",
    folder_name="pictures",
    suffixes=PICTURE_SUFFIXES,
    most_bytes=MOST_PICTURE_BYTES,
    name_rule=PICTURE_NAME,
    name_help="letters, digits, _ or -",
    read=read_picture,
)


def list_pictures() -> list[dict[str, Any]]:
    return [
        {"name": name, "file": tilde(path), "width": size.width, "height": size.height}
        for name, path, size in pictures.entries()
    ]


def add_picture(source: Path, name: str | None) -> Path:
    return pictures.add(source, name)


def check_picture(name: str) -> Path:
    return pictures.check(name)


def picture_hashes(names: set[str]) -> dict[str, str]:
    return pictures.hashes(names)
