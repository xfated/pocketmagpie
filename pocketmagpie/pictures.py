import json
from pathlib import Path
from typing import Any, NamedTuple

from pocketmagpie.library import Library, name_rule
from pocketmagpie.state import UserError, refuse_links, tilde
from pocketmagpie.tools import ToolError, run_tool, still_format

PICTURE_NAME = name_rule("a-z0-9_-")
PICTURE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".heic", ".heif"}
STORED_SUFFIX = ".png"
MOST_PICTURE_BYTES = 50 * 1024 * 1024
MOST_PICTURE_EDGE = 8192


class Size(NamedTuple):
    width: int
    height: int


class Probed(NamedTuple):
    format_name: str
    size: Size


def _checked(path: Path) -> Probed:
    if _is_animated_png(path):
        raise UserError(
            f"{path.name} is an animated PNG, not one still picture. "
            "Fix: use a PNG, JPEG, WebP or HEIC file with one picture"
        )
    try:
        probed = _probe(path)
    except (ToolError, KeyError, ValueError, IndexError):
        probed = None
    if probed is None:
        raise UserError(
            f"{path.name} can't be read as one still picture. "
            "Fix: use a PNG, JPEG, WebP or HEIC file"
        )
    if max(probed.size) > MOST_PICTURE_EDGE:
        raise UserError(
            f"{path.name} is too large (over {MOST_PICTURE_EDGE} pixels wide or "
            "high) for a picture"
        )
    return probed


def read_picture(path: Path) -> Size:
    return _checked(path).size


def _is_animated_png(path: Path) -> bool:
    # ffmpeg's png_pipe reads only the first frame of an animation, so the animation
    # control chunk, which comes before the image data, is looked for here.
    with path.open("rb") as file:
        if file.read(8) != b"\x89PNG\r\n\x1a\n":
            return False
        while header := file.read(8):
            if len(header) < 8:
                return False
            length, kind = int.from_bytes(header[:4], "big"), header[4:]
            if kind == b"acTL":
                return True
            if kind == b"IDAT":
                return False
            file.seek(length + 4, 1)
    return False


def _probe(path: Path) -> Probed:
    format_name = still_format(path)
    if format_name is None:
        raise ToolError(f"{path.name} is not a picture format")
    text = run_tool(
        "ffprobe",
        *("-f", format_name),
        "-select_streams",
        "v",
        "-show_entries",
        "stream=width,height",
        "-of",
        "json",
        path,
        allow_stills=True,
    )
    [stream] = json.loads(text)["streams"]
    return Probed(format_name, Size(int(stream["width"]), int(stream["height"])))


def store_as_png(source: Path, target: Path) -> None:
    refuse_links(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    checked = _checked(source).format_name
    try:
        run_tool(
            "ffmpeg",
            *("-f", checked),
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
    except ValueError:
        raise UserError(
            f"{target.parent} is or is inside a link. Fix: remove the link, so that "
            "~/.pocketmagpie is a normal folder"
        ) from None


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
