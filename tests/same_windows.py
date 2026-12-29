import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

import numpy as np
from helpers import pmag
from numpy.typing import NDArray

from pocketmagpie import collage, render
from pocketmagpie.assemble import load_revision
from pocketmagpie.keys import on_frames
from pocketmagpie.state import frame_at, open_folder
from pocketmagpie.tools import run_tool

WINDOW_AT_LEAST_DB = 50
FRAME_AT_LEAST_DB = 55
PIXELS_ROUND_A_WINDOW = 2
LOSSLESS_SHOT = ["-c:v", "libx264", "-qp", "0", "-preset", "ultrafast", "-bf", "0"]


class Drawing(NamedTuple):
    brightness: NDArray[np.uint8]
    colour: NDArray[np.uint8]
    windows: list["Window"]
    cells: int


class Window(NamedTuple):
    name: str
    frame: int
    left: int
    top: int
    right: int
    bottom: int


def lossless_shots(patch) -> None:
    as_cells_are_made = render.Shoot._encode

    def encoded(shoot, times_the_frame: float | None = None) -> list[str]:
        if times_the_frame is None:
            return LOSSLESS_SHOT
        return as_cells_are_made(shoot, times_the_frame)

    patch.setattr(render.Shoot, "_encode", encoded)


def as_films(patch) -> None:
    patch.setattr(collage, "is_one_picture", lambda shown, cell, fps: False)


def drawn(root: Path, into: Path, edit: str, patch, *, draw_as=None) -> Drawing:
    copy = shutil.copytree(root, into)
    with patch.context() as during:
        lossless_shots(during)
        if draw_as:
            draw_as(during)
        folder = open_folder(copy)
        pmag("build", edit)
        [video] = pmag("render", "--draft")["files"]
        width, height = _size(Path(video))
        raw = run_tool(
            "ffmpeg",
            *("-i", Path(video), "-fps_mode", "passthrough"),
            *("-pix_fmt", "yuv420p", "-f", "rawvideo"),
        )
        frames = np.frombuffer(raw, np.uint8).reshape(-1, height * 3 // 2, width)
        cut = load_revision(folder)
    return Drawing(
        frames[:, :height],
        frames[:, height:],
        list(_windows(cut, (width, height), len(frames))),
        sum(len(each.cells) for each in cut.collages),
    )


def _size(video: Path) -> tuple[int, int]:
    stated = run_tool(
        "ffprobe",
        *("-select_streams", "v", "-show_entries", "stream=width,height"),
        *("-of", "csv=p=0", video),
    )
    width, height = stated.decode().strip().split(",")
    return int(width), int(height)


def _windows(cut, size, frames: int, fps: float = 30) -> Iterator[Window]:
    width, height = size
    for number, each in enumerate(cut.collages):
        for place, cell in enumerate(each.cells):
            first = frame_at(cell.lands, fps)
            stop = frame_at(collage.ends(each, cell), fps)
            box = collage.cell_pixels(each, cell, size)
            scale = on_frames(collage.scale_of(each, cell), fps, collage.SCALE)
            across, down = each.around[0] * width, each.around[1] * height
            for frame in range(max(0, first - 1), min(stop + 1, frames)):
                now = scale(min(max(frame, first), stop - 1))
                wide, high = collage.turned_bounds(box.width, box.height, cell.turn)
                x = across + (box.left + box.width / 2 - across) * now
                y = down + (box.top + box.height / 2 - down) * now
                reach_x = wide * now / 2 + PIXELS_ROUND_A_WINDOW
                reach_y = high * now / 2 + PIXELS_ROUND_A_WINDOW
                left, right = max(0, int(x - reach_x)), min(width, int(x + reach_x) + 1)
                top, bottom = (
                    max(0, int(y - reach_y)),
                    min(height, int(y + reach_y) + 1),
                )
                if right - left >= 2 and bottom - top >= 2:
                    name = f"collage {number + 1} cell {place + 1}"
                    yield Window(name, frame, left, top, right, bottom)


def decibels(one: NDArray[np.uint8], other: NDArray[np.uint8]) -> float:
    squared = np.mean((one.astype(np.float32) - other.astype(np.float32)) ** 2)
    return float(10 * np.log10(255**2 / squared)) if squared else float("inf")


def _colour_of(drawing: Drawing, window: Window) -> NDArray[np.uint8]:
    _, rows, width = drawing.colour.shape
    planes = drawing.colour[window.frame].reshape(2, rows, width // 2)
    return planes[
        :,
        window.top // 2 : (window.bottom + 1) // 2,
        window.left // 2 : (window.right + 1) // 2,
    ]


def _brightness_of(drawing: Drawing, window: Window) -> NDArray[np.uint8]:
    frame = drawing.brightness[window.frame]
    return frame[window.top : window.bottom, window.left : window.right]


class Closeness(NamedTuple):
    window_brightness: float
    window_colour: float
    frame: float


def closeness(main: Drawing, new: Drawing) -> Closeness:
    assert main.brightness.shape == new.brightness.shape, "the frame count changed"
    worst: dict[str, tuple[float, str]] = {}

    def keep(kind: str, found: float, where: str) -> None:
        if kind not in worst or found < worst[kind][0]:
            worst[kind] = found, where

    for window in main.windows:
        where = f"{window.name}, frame {window.frame}"
        found = decibels(_brightness_of(main, window), _brightness_of(new, window))
        keep("window brightness", found, where)
        found = decibels(_colour_of(main, window), _colour_of(new, window))
        keep("window colour", found, where)
    for number in range(len(main.brightness)):
        found = decibels(main.brightness[number], new.brightness[number])
        keep("frame", found, f"frame {number}")
    limits = {
        "window brightness": WINDOW_AT_LEAST_DB,
        "window colour": WINDOW_AT_LEAST_DB,
        "frame": FRAME_AT_LEAST_DB,
    }
    missed = [
        f"{kind}: {worst[kind][0]:.1f} dB, under {least}, in {worst[kind][1]}"
        for kind, least in limits.items()
        if worst[kind][0] < least
    ]
    assert not missed, "; ".join(missed)
    return Closeness(*(worst[kind][0] for kind in limits))


def assert_every_window_compared(drawing: Drawing) -> None:
    seen = {window.name for window in drawing.windows}
    assert len(seen) == drawing.cells, "a window was never compared"


def assert_same_windows(folder, edit: str, patch, into: Path) -> Closeness:
    main = drawn(folder.root, into / "main", edit, patch, draw_as=as_films)
    new = drawn(folder.root, into / "new", edit, patch)
    assert_every_window_compared(main)
    return closeness(main, new)
