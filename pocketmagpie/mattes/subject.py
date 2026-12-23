from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Annotated, Any, Literal

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.cutouts import (
    SavedCutouts,
    clip_video,
    cut_out_hash,
    cutout_inputs,
    frame_at_or_before,
    load_saved,
    picture_frame,
    proxy_rate,
    resized,
    rounded,
    saved_cutouts,
    smooth_edged,
)
from pocketmagpie.effects.base import Fraction
from pocketmagpie.insets import Inset
from pocketmagpie.mattes.base import find, matte, refuse_pacing
from pocketmagpie.pointed import PointedObject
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
SEEN_LEVEL = 128
WHITE = 255

Side = Literal["left", "right", "up", "down"]


class Piece(PointedObject):
    lands: Seconds = Field(
        ge=0,
        description="When the object snaps in, in seconds of the reel. A time before the inset starts counts as its start.",
    )


def _fixed_pieces(settings: dict[str, Any]) -> None:
    refuse_pacing(settings, "The subject matte lands its pieces at their own times")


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
    if inset.speed != 1:
        return _unsupported(f"speed {inset.speed}", True)
    if inset.reverse:
        return _unsupported("reverse", True)
    if inset.steady is not None:
        return _unsupported("steady", True)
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


def _cut_out_number(on: Window, source: Source, cut: SavedCutouts, slot: int) -> int:
    if source.freeze:
        return 0
    seek = _seek(source) + source.skipped / on.fps
    shown = picture_frame(slot, seek, cut.fps, on.fps)
    return cut.number_of(shown)


def _union(
    mattes: Iterable[NDArray[np.uint8]], size: tuple[int, int]
) -> NDArray[np.uint8]:
    union = np.zeros((size[1], size[0]), np.uint8)
    for each in mattes:
        union = np.maximum(union, resized(each, size))
    return union


def _dilated(
    union: NDArray[np.uint8], grown: NDArray[np.uint8] | None
) -> NDArray[np.uint8]:
    if grown is None:
        return union
    return np.asarray(cv2.dilate(union, grown), np.uint8)


def _reached_from_the_left(matte: NDArray[np.uint8]) -> NDArray[np.uint8]:
    seen = matte >= SEEN_LEVEL
    rows = np.flatnonzero(seen.any(axis=1))
    if not len(rows):
        return matte
    height, width = matte.shape
    nearest = rows[np.abs(np.arange(height)[:, None] - rows).argmin(axis=1)]
    ends = width - seen[nearest, ::-1].argmax(axis=1)
    reached = np.where(np.arange(width) < ends[:, None], WHITE, 0)
    return np.maximum(matte, reached.astype(np.uint8))


def _reaching(matte: NDArray[np.uint8], side: Side) -> NDArray[np.uint8]:
    if side == "left":
        return _reached_from_the_left(matte)
    if side == "right":
        return _reached_from_the_left(matte[:, ::-1])[:, ::-1]
    if side == "up":
        return _reached_from_the_left(matte.T).T
    return _reached_from_the_left(matte[::-1].T).T[::-1]


def _frames_since_seen(cut: SavedCutouts, number: int) -> int | None:
    seen = np.flatnonzero(cut.present[: number + 1])
    return number - int(seen[-1]) if len(seen) else None


def _ahead_of(
    cuts: list[SavedCutouts],
    numbers: list[int],
    size: tuple[int, int],
    grown: NDArray[np.uint8] | None,
    side: Side,
) -> NDArray[np.uint8]:
    ages = [_frames_since_seen(*each) for each in zip(cuts, numbers, strict=True)]
    freshest = min((age for age in ages if age is not None), default=None)
    if freshest is None:
        return np.full((size[1], size[0]), WHITE, np.uint8)
    later = (cut.present[n:].any() for cut, n in zip(cuts, numbers, strict=True))
    if freshest and not any(later):
        return np.zeros((size[1], size[0]), np.uint8)
    last_seen = (
        cut.matte(number - freshest)
        for cut, number, age in zip(cuts, numbers, ages, strict=True)
        if age == freshest
    )
    return _reaching(_dilated(_union(last_seen, size), grown), side)


def _frames(
    on: Window,
    source: Source,
    pieces: list[Piece],
    cuts: list[SavedCutouts],
    dilate: float,
    ahead: Side | None,
    size: tuple[int, int],
) -> Iterator[bytes]:
    first = frame_at(source.starts, on.fps) + source.skipped
    grown = None
    if dilate:
        edge = 2 * max(1, round(dilate * on.height)) + 1
        grown = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (edge, edge)).astype(
            np.uint8
        )
    begins = frame_at(source.starts, on.fps)
    for slot in range(on.frames):
        numbers = [_cut_out_number(on, source, cut, slot) for cut in cuts]
        if ahead:
            whole = _ahead_of(cuts, numbers, size, grown, ahead)
        else:
            landed = (
                cut.matte(number)
                for each, cut, number in zip(pieces, cuts, numbers, strict=True)
                if _drawn_on(
                    first + slot,
                    max(frame_at(each.lands, on.fps), begins),
                    source.flash,
                )
            )
            whole = _dilated(_union(landed, size), grown)
        yield smooth_edged(whole).tobytes()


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
) -> Path:
    paths = _saved_paths(on, source, pieces)
    size = (on.width, on.height)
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
            *([ahead] if ahead else []),
        ],
        24,
    )
    output = on.cache / "mattes" / f"subject-{made}.mkv"
    if output.exists():
        return output
    refuse_links(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    cuts = [load_saved(path) for path in paths]
    frames = _frames(on, source, pieces, cuts, dilate, ahead, size)
    encode_frames(frames, size, on.fps, output)
    return output


@matte(
    version=3,
    settled=_fixed_pieces,
    for_inset=_inset_problem,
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
            description="Also shows everything on this side of the objects, the side they move towards: left, right, up or down. For a passer-by wipe: cut to the next shot, and lay over it an inset of the clip before with this matte, so the next shot appears behind the passer-by's trailing edge. All of the inset shows until the object is first seen, and none of it once it has gone. Every piece lands at the inset's start, and it is refused with freeze and with the inset's flash.",
        ),
    ] = None,
) -> str:
    """Real objects cut out of the inset's own clip, which snap in one by one: a piece shows the inset where its object is, from the time it lands. White where the landed objects are, black elsewhere. Works only as an inset's matte, and the pace settings (ease, way, from, to) change nothing and are refused. A frozen inset (freeze) holds one frame so that nothing has to move with the objects."""
    assert on.source
    written = _written(on, on.source, pieces, dilate, ahead)
    return (
        f"{colour.movie_filter(written)},format=gray,"
        f"setpts=N/({on.fps}*TB),trim=end_frame={on.frames}"
    )
