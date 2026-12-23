from collections.abc import Iterable, Iterator, Sequence
from itertools import chain, repeat
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.cutouts import (
    SavedCutouts,
    clip_file,
    clip_video,
    cut_out_hash,
    cutout_inputs,
    frame_at_or_before,
    guided_edge,
    load_saved,
    picture_frame,
    pictures_of,
    proxy_rate,
    resized,
    rounded,
    saved_cutouts,
    smooth_edged,
)
from pocketmagpie.effects.base import Fraction
from pocketmagpie.insets import Inset
from pocketmagpie.mattes.base import find, matte, refuse_pacing
from pocketmagpie.mattes.edge import crossing, shown_up_to
from pocketmagpie.pointed import PointedObject
from pocketmagpie.proxies import proxy_size, ready_proxy
from pocketmagpie.state import (
    Seconds,
    UserError,
    frame_at,
    refuse_links,
    short_fingerprint,
)
from pocketmagpie.tools import encode_frames
from pocketmagpie.transitions.base import Source, Window

MOST_PIECES = 24
EDGE_SMOOTH_SECONDS = 0.2
GUIDE_FRAMES_AT_A_TIME = 30

Side = Literal["left", "right", "up", "down"]
QUARTER_TURNS_TO_THE_LEFT: dict[Side, int] = {"left": 0, "up": 1, "right": 2, "down": 3}


class Piece(PointedObject):
    lands: Seconds = Field(
        ge=0,
        description="When the object snaps in, in seconds of the reel. A time before the inset starts counts as its start.",
    )


def _fixed_pieces(settings: dict[str, Any]) -> None:
    refuse_pacing(settings, "The subject matte lands its pieces at their own times")
    if "smooth" in settings and not settings.get("ahead"):
        raise ValueError(
            "smooth steadies only the edge that ahead draws, so without ahead it "
            "would change nothing. Fix: leave out smooth, or set ahead"
        )


def _unsupported(reason: str, freezable: bool) -> str:
    freezing = (
        ' or set "freeze": true to hold one frame of the clip' if freezable else ""
    )
    return (
        "subject needs an inset with no moves and, unless it is frozen, at "
        f"speed 1, forwards, without steady, but this one has {reason}. "
        f"Fix: leave out {reason}{freezing}"
    )


def _ahead_problem(settings: dict[str, Any], inset: Inset, fps: float) -> str | None:
    if inset.freeze:
        return (
            "ahead follows a passer-by, but in a frozen inset nothing moves. "
            'Fix: leave out "freeze", or leave out ahead'
        )
    if inset.flash:
        return (
            "ahead shows more than the object, which the inset's flash would paint. "
            "Fix: leave out flash, or leave out ahead"
        )
    for number, each in enumerate(settings["pieces"], 1):
        if frame_at(each["lands"], fps) > frame_at(inset.from_, fps):
            return (
                f"piece {number} lands after the inset starts, but ahead needs the "
                f"object from the start. Fix: set its lands to {inset.from_:g}"
            )
    return None


def _inset_problem(settings: dict[str, Any], inset: Inset, fps: float) -> str | None:
    for number, each in enumerate(settings["pieces"], 1):
        if frame_at(each["lands"], fps) >= frame_at(inset.to, fps):
            return (
                f"piece {number} lands at {each['lands']:g} s, which is not before "
                f"the inset's end ({inset.to:g} s). Fix: land it earlier, or end "
                "the inset later"
            )
    if settings.get("ahead") and (problem := _ahead_problem(settings, inset, fps)):
        return problem
    if inset.moves:
        return _unsupported("moves", False)
    if inset.freeze:
        return None
    freezable = not settings.get("ahead")
    if inset.speed != 1:
        return _unsupported(f"speed {inset.speed}", freezable)
    if inset.reverse:
        return _unsupported("reverse", freezable)
    if inset.steady is not None:
        return _unsupported("steady", freezable)
    return None


def _seek(source: Source) -> Seconds:
    # assemble imports the mattes package, so importing it at the top is circular.
    from pocketmagpie.assemble import begin

    return begin(source.clip_in, clip_video(source.folder, source.clip))


def _clip_range(
    on: Window, source: Source, lands: Seconds, rate: float
) -> tuple[Seconds, Seconds]:
    seek = _seek(source)
    if source.freeze:
        first = picture_frame(0, seek, rate, on.fps)
        return rounded(first / rate), rounded((first + 1) / rate)
    begins = frame_at(source.starts, on.fps)
    landing = max(frame_at(lands, on.fps), begins)
    landing_in_clip = seek + (landing - begins) / on.fps
    start = frame_at_or_before(landing_in_clip, rate) / rate
    return rounded(start), rounded(seek + source.frames / on.fps)


def _saved_paths(on: Window, source: Source, pieces: list[Piece]) -> list[Path]:
    found = []
    refusals = []
    rate = proxy_rate(source.folder, source.clip)
    for number, each in enumerate(pieces, 1):
        start, end = _clip_range(on, source, each.lands, rate)
        try:
            found.append(
                saved_cutouts(source.folder, source.clip, start, end, each.target)
            )
        except UserError as refusal:
            refusals.append(f"Piece {number}: {refusal}")
    if refusals:
        raise UserError("\n".join(refusals))
    return found


def _proxy_frame(on: Window, source: Source, rate: float, slot: int) -> int:
    if source.freeze:
        return picture_frame(0, _seek(source), rate, on.fps)
    seek = _seek(source) + source.skipped / on.fps
    return picture_frame(slot, seek, rate, on.fps)


def _cut_out_number(on: Window, source: Source, cut: SavedCutouts, slot: int) -> int:
    if source.freeze:
        return 0
    return cut.number_of(_proxy_frame(on, source, cut.fps, slot))


class Guide(NamedTuple):
    proxy: Path
    size: tuple[int, int]
    rate: float

    def fingerprinted(self) -> list[Any]:
        stat = self.proxy.stat()
        return [self.proxy.name, stat.st_size, stat.st_mtime_ns]

    def pictures(self, numbers: Sequence[int]) -> Iterator[NDArray[np.uint8] | None]:
        end = numbers[-1] + 1
        decoded = chain.from_iterable(
            pictures_of(
                self.proxy,
                self.size,
                first,
                min(GUIDE_FRAMES_AT_A_TIME, end - first),
                self.rate,
            )
            for first in range(numbers[0], end, GUIDE_FRAMES_AT_A_TIME)
        )
        at, picture = numbers[0] - 1, None
        for number in numbers:
            while at < number:
                at, picture = at + 1, next(decoded, picture)
            yield picture


def _guide(source: Source) -> Guide:
    file = clip_file(source.folder, source.clip)
    return Guide(
        ready_proxy(source.folder, file),
        proxy_size(source.folder, file),
        proxy_rate(source.folder, source.clip),
    )


def _grown_union(
    mattes: Iterable[NDArray[np.uint8]],
    size: tuple[int, int],
    kernel: NDArray[np.uint8] | None,
) -> NDArray[np.uint8]:
    union = np.zeros((size[1], size[0]), np.uint8)
    for each in mattes:
        union = np.maximum(union, resized(each, size))
    return union if kernel is None else np.asarray(cv2.dilate(union, kernel), np.uint8)


def _grown_pixels(on: Window, dilate: float) -> int:
    return max(1, round(dilate * on.height)) if dilate else 0


def _scaled(matte: NDArray[np.uint8], size: tuple[int, int]) -> NDArray[np.uint8]:
    if matte.shape == (size[1], size[0]):
        return matte
    return np.asarray(cv2.resize(matte, size, interpolation=cv2.INTER_LINEAR), np.uint8)


def _landed_frames(
    on: Window,
    source: Source,
    pieces: list[Piece],
    cuts: list[SavedCutouts],
    dilate: float,
    size: tuple[int, int],
    guide: Guide | None,
) -> Iterator[bytes]:
    first = frame_at(source.starts, on.fps) + source.skipped
    kernel = None
    if dilate:
        edge = 2 * _grown_pixels(on, dilate) + 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (edge, edge)).astype(
            np.uint8
        )
    begins = frame_at(source.starts, on.fps)
    work_size = guide.size if guide else size
    pictures: Iterator[NDArray[np.uint8] | None] = repeat(None, on.frames)
    numbers = [0] * on.frames
    if guide:
        numbers = [
            _proxy_frame(on, source, guide.rate, slot) for slot in range(on.frames)
        ]
        pictures = guide.pictures(numbers)
    drawn_for, drawn = None, b""
    for slot, picture in enumerate(pictures):
        landed = [
            (index, _cut_out_number(on, source, cut, slot))
            for index, (each, cut) in enumerate(zip(pieces, cuts, strict=True))
            if _drawn_on(
                first + slot,
                max(frame_at(each.lands, on.fps), begins),
                source.flash,
            )
        ]
        if (numbers[slot], landed) != drawn_for:
            mattes = (cuts[index].matte(number) for index, number in landed)
            edged = smooth_edged(_grown_union(mattes, work_size, kernel))
            if picture is not None:
                edged = guided_edge(edged, picture)
            drawn_for, drawn = (numbers[slot], landed), _scaled(edged, size).tobytes()
        yield drawn


def _ahead_frames(
    on: Window,
    source: Source,
    cuts: list[SavedCutouts],
    dilate: float,
    side: Side,
    smooth: Seconds,
    size: tuple[int, int],
) -> Iterator[bytes]:
    turns = QUARTER_TURNS_TO_THE_LEFT[side]
    turned_shape = size if turns % 2 else size[::-1]
    crossings = [crossing(cut, turns, smooth) for cut in cuts]
    for slot in range(on.frames):
        numbers = [_cut_out_number(on, source, cut, slot) for cut in cuts]
        turned = shown_up_to(
            crossings, numbers, turned_shape, _grown_pixels(on, dilate)
        )
        yield np.rot90(turned, -turns).tobytes()


def _drawn_on(frame: int, landing: int, flash: int | None) -> bool:
    return landing <= frame and (flash is None or frame < landing + flash)


def landings(settings: dict[str, Any], starts: Seconds, fps: float) -> list[int]:
    begins = frame_at(starts, fps)
    found = {
        max(frame_at(each["lands"], fps) - begins, 0) for each in settings["pieces"]
    }
    return sorted(found)


def _written(
    on: Window,
    source: Source,
    pieces: list[Piece],
    dilate: float,
    ahead: Side | None,
    smooth: Seconds,
    fine: bool,
) -> Path:
    paths = _saved_paths(on, source, pieces)
    size = (on.width, on.height)
    guide = _guide(source) if fine and not dilate and not ahead else None
    drawn_size = size
    if guide and guide.size[1] > on.height:
        drawn_size = guide.size
    made = short_fingerprint(
        [
            find("subject").version,
            [cut_out_hash(path) for path in paths],
            [each.model_dump(mode="json") for each in pieces],
            dilate,
            (size, on.fps, on.frames),
            (
                source.clip_in,
                source.freeze,
                source.starts,
                source.frames,
                source.skipped,
            ),
            *([source.flash] if source.flash else []),
            *([ahead, smooth] if ahead else []),
            fine,
            guide.fingerprinted() if guide else None,
        ],
        24,
    )
    output = on.cache / "mattes" / f"subject-{made}.mkv"
    if output.exists():
        return output
    refuse_links(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    cuts = [load_saved(path) for path in paths]
    frames = (
        _ahead_frames(on, source, cuts, dilate, ahead, smooth, size)
        if ahead
        else _landed_frames(on, source, pieces, cuts, dilate, drawn_size, guide)
    )
    encode_frames(frames, drawn_size, on.fps, output)
    return output


@matte(
    version=4,
    settled=_fixed_pieces,
    for_inset=_inset_problem,
    inset_only="it cuts objects out of the inset's own clip",
    cut_from_the_inset=True,
    inputs=cutout_inputs,
    examples=[
        {"pieces": [{"at": [0.3, 0.5], "lands": 1}]},
        {
            "pieces": [
                {"at": [0.2, 0.55], "lands": 1},
                {"at": [0.8, 0.6], "lands": 1.5, "of": "people"},
            ],
            "dilate": 0.01,
        },
    ],
)
def subject(
    on: Window,
    pieces: Annotated[
        list[Piece],
        Field(
            min_length=1,
            max_length=MOST_PIECES,
            description="The objects of the inset's clip that snap in, each with its point `at`, the reel time it `lands`, and what it is `of`; pieces with the same `lands` snap in as one. Their cut-outs must be saved first with `pmag cutouts <clip> --start <s> --end <e> --of things --at x,y` (`--of people` for a person); a render without them refuses and prints the exact command for each piece.",
        ),
    ],
    dilate: Annotated[
        Fraction,
        Field(
            exclude_if=lambda grown: grown == 0,
            description="Grows every cut-out's edge, a part of the picture's height. 0 is as cut.",
        ),
    ] = 0,
    ahead: Annotated[
        Side | None,
        Field(
            exclude_if=lambda side: side is None,
            description="Also shows everything on this side of the objects, the side they move towards: left, right, up or down. For a passer-by wipe: cut to the next shot, and lay over it an inset of the clip before with this matte, so the next shot appears behind the passer-by's trailing edge. All of the inset shows until the object is first seen, and none of it once it has gone. Each object's edge is drawn steadily, one place for each row, and only ever moves that way. Every piece lands at the inset's start, and it is refused with freeze and with the inset's flash.",
        ),
    ] = None,
    smooth: Annotated[
        Seconds,
        Field(
            ge=0,
            le=1,
            exclude_if=lambda seconds: seconds == EDGE_SMOOTH_SECONDS,
            description="Only with ahead: the time over which the edge is steadied, in seconds. An even walk keeps its place at any value, while the shake of the cut-out's edge goes. 0 follows the edge of each frame as it is cut.",
        ),
    ] = EDGE_SMOOTH_SECONDS,
    fine: Annotated[
        bool,
        Field(
            exclude_if=lambda followed: followed,
            description="The edge follows the clip's own picture, by colour, within a few pixels of the cut-out's edge, so that no rim of the old background shows. false keeps the plain cut-out edge, for example where the object and what is behind it have nearly the same colour. With dilate or ahead the edge is always the plain one.",
        ),
    ] = True,
) -> str:
    """Real objects cut out of the inset's own clip, which snap in one by one: a piece shows the inset where its object is, from the time it lands. White where the landed objects are, black elsewhere. Works only as an inset's matte, and the pace settings (ease, way, from, to) change nothing and are refused. A frozen inset (freeze) holds one frame so that nothing has to move with the objects."""
    assert on.source
    written = _written(on, on.source, pieces, dilate, ahead, smooth, fine)
    return (
        f"{colour.movie_filter(written)},format=gray,"
        f"setpts=N/({on.fps}*TB),trim=end_frame={on.frames}"
    )
