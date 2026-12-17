import json
from pathlib import Path
from typing import Any, NamedTuple

from pocketmagpie.library import Library, name_rule
from pocketmagpie.state import UserError, refuse_links, tilde
from pocketmagpie.tools import STILL_FORMATS, ToolError, run_tool

PICTURE_NAME = name_rule("a-z0-9_-")
PICTURE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
STORED_SUFFIX = ".png"
MOST_PICTURE_BYTES = 50 * 1024 * 1024
MOST_PICTURE_EDGE = 8192


class Size(NamedTuple):
    width: int
    height: int


class Probed(NamedTuple):
    format_name: str
    size: Size


def read_picture(path: Path) -> Size:
    try:
        probed = _probe(path)
    except (ToolError, KeyError, ValueError, IndexError):
        probed = None
    if probed is None or probed.format_name not in STILL_FORMATS.split(","):
        raise UserError(
            f"{path.name} can't be read as one still picture. "
            "Fix: use a PNG, JPEG or WebP file"
        )
    if max(probed.size) > MOST_PICTURE_EDGE:
        raise UserError(
            f"{path.name} is too large (over {MOST_PICTURE_EDGE} pixels wide or "
            "high) for a picture"
        )
    return probed.size


def _probe(path: Path) -> Probed:
    text = run_tool(
        "ffprobe",
        "-select_streams",
        "v",
        "-show_entries",
        "stream=width,height:format=format_name",
        "-of",
        "json",
        path,
        allow_stills=True,
    )
    found = json.loads(text)
    [stream] = found["streams"]
    size = Size(int(stream["width"]), int(stream["height"]))
    return Probed(found["format"]["format_name"], size)


def store_as_png(source: Path, target: Path) -> None:
    refuse_links(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    run_tool(
        "ffmpeg",
        "-i",
        source,
        "-frames:v",
        "1",
        "-vf",
        "format=rgba",
        output=target,
        folder=target.parent,
        allow_stills=True,
    )


pictures = Library(
    kind="picture",
    folder_name="pictures",
    suffixes=PICTURE_SUFFIXES,
    most_bytes=MOST_PICTURE_BYTES,
    name_rule=PICTURE_NAME,
    name_help="letters, digits, _ or -",
    read_facts=read_picture,
    store=store_as_png,
    stored_suffix=STORED_SUFFIX,
)


def list_pictures() -> list[dict[str, Any]]:
    return [
        {"name": name, "file": tilde(path), "width": size.width, "height": size.height}
        for name, path, size in pictures.entries()
    ]
