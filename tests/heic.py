"""HEIC files laid out like an iPhone's, which no ffmpeg can write: the picture is a grid
of HEVC tiles, a small picture is stored before it, and it is turned by an `irot` box.
The boxes are those of ISO/IEC 23008-12."""

import struct
import subprocess
import tempfile
from pathlib import Path

import pytest

from pocketmagpie.tools import required_tools

TILE = 64
VPS, SPS, PPS = 32, 33, 34
GRID, SMALL, FIRST_TILE = 1, 2, 3
SMALL_HVCC, TILE_HVCC, TILE_SIZE, PICTURE_SIZE, TURN = 1, 2, 3, 4, 5


def _box(kind: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I", 8 + len(body)) + kind + body


def _full_box(kind: bytes, *parts: bytes, version: int = 0) -> bytes:
    return _box(kind, struct.pack(">I", version << 24), *parts)


def _nal_type(unit: bytes) -> int:
    return (unit[0] >> 1) & 0x3F


def _encoded(picture: str, columns: int, rows: int) -> list[bytes]:
    ffmpeg = required_tools("ffmpeg")["ffmpeg"]
    stream = subprocess.run(
        [ffmpeg, "-v", "error",
         *("-f", "lavfi", "-i", f"{picture},untile={columns}x{rows}"),
         *("-frames:v", str(columns * rows), "-c:v", "libx265", "-pix_fmt", "yuv420p"),
         *("-x265-params", "log-level=error:keyint=1:info=0", "-f", "hevc", "-")],
        check=True, capture_output=True,
    ).stdout  # fmt: skip
    return [unit.rstrip(b"\0") for unit in stream.split(b"\0\0\1")[1:]]


def _pictures(units: list[bytes]) -> list[bytes]:
    return [struct.pack(">I", len(u)) + u for u in units if _nal_type(u) < VPS]


def _hvcc(units: list[bytes]) -> bytes:
    sets = [next(u for u in units if _nal_type(u) == kind) for kind in (VPS, SPS, PPS)]
    profile = sets[1].replace(b"\0\0\3", b"\0\0")[3:15]
    rest = struct.pack(">HBBBBHBB", 0xF000, 0xFC, 0xFD, 0xF8, 0xF8, 0, 0x0F, len(sets))
    arrays = [
        bytes([0x80 | _nal_type(u)]) + struct.pack(">HH", 1, len(u)) + u for u in sets
    ]
    return _box(b"hvcC", bytes([1]), profile, rest, *arrays)


def _size(width: int, height: int) -> bytes:
    return _full_box(b"ispe", struct.pack(">II", width, height))


def _associations(associated: dict[int, list[int]]) -> bytes:
    entries = [
        struct.pack(">HB", item, len(numbers)) + bytes(0x80 | n for n in numbers)
        for item, numbers in sorted(associated.items())
    ]
    return _full_box(b"ipma", struct.pack(">I", len(entries)), *entries)


def _item_infos(items: list[int]) -> bytes:
    infos = [
        _full_box(b"infe", struct.pack(">HH", item, 0), b"grid\0" if item == GRID else b"hvc1\0", version=2)
        for item in items
    ]  # fmt: skip
    return _full_box(b"iinf", struct.pack(">H", len(infos)), *infos)


def _locations(stored: dict[int, bytes], start: int, grid: bytes) -> bytes:
    places = [struct.pack(">HHHHII", GRID, 1, 0, 1, 0, len(grid))] if grid else []
    for item, data in stored.items():
        places.append(struct.pack(">HHHHII", item, 0, 0, 1, start, len(data)))
        start += len(data)
    return _full_box(b"iloc", b"\x44\0", struct.pack(">H", len(places)), *places, version=1)  # fmt: skip


def write_heic(
    path: Path, picture: str, columns: int, rows: int, irot: int = 0
) -> None:
    """`picture` is a lavfi source of columns × rows tiles of 64 pixels. With one tile there
    is no grid. `irot` counts quarter turns anticlockwise."""
    small, tiles = (
        _encoded("color=red:s=64x64:d=1", 1, 1),
        _encoded(picture, columns, rows),
    )
    stored = dict(enumerate(_pictures(small) + _pictures(tiles), start=SMALL))
    tile_ids = list(stored)[1:]
    gridded = len(tile_ids) > 1
    primary = GRID if gridded else FIRST_TILE
    width, height = columns * TILE, rows * TILE
    grid = struct.pack(">BBBBHH", 0, 0, rows - 1, columns - 1, width, height) if gridded else b""  # fmt: skip
    associated = {SMALL: [SMALL_HVCC, TILE_SIZE]} | {t: [TILE_HVCC, TILE_SIZE] for t in tile_ids}  # fmt: skip
    associated[primary] = [*associated.get(primary, [PICTURE_SIZE]), TURN]
    turn = _box(b"irot", bytes([irot]))
    sizes = _size(TILE, TILE), _size(width, height)
    found = _box(b"ipco", _hvcc(small), _hvcc(tiles), *sizes, turn)
    tiled = struct.pack(">HH", GRID, len(tile_ids))
    tiled += b"".join(struct.pack(">H", t) for t in tile_ids)

    def meta(start: int) -> bytes:
        return _full_box(
            b"meta",
            _full_box(b"hdlr", bytes(4), b"pict", bytes(13)),
            _full_box(b"pitm", struct.pack(">H", primary)),
            _locations(stored, start, grid),
            _item_infos(sorted(associated)),
            *([_full_box(b"iref", _box(b"dimg", tiled)), _box(b"idat", grid)] if gridded else []),
            _box(b"iprp", found, _associations(associated)),
        )  # fmt: skip

    ftyp = _box(b"ftyp", b"heic", bytes(4), b"mif1heic")
    mdat_start = len(ftyp) + len(meta(0)) + 8
    path.write_bytes(ftyp + meta(mdat_start) + _box(b"mdat", *stored.values()))


def _reads_heic_grids() -> bool:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "grid.heic")
        try:
            write_heic(path, "color=gray:s=128x64:d=1", 2, 1)
        except subprocess.CalledProcessError:
            return False
        ffprobe = required_tools("ffprobe")["ffprobe"]
        shown = subprocess.run(
            [ffprobe, "-v", "error", "-show_stream_groups", path],
            check=False, capture_output=True, text=True,
        )  # fmt: skip
    return "Tile Grid" in shown.stdout


needs_heic_grids = pytest.mark.skipif(
    not _reads_heic_grids(), reason="ffmpeg reads HEIF tile grids from version 7.1"
)
