from collections.abc import Iterator
from itertools import chain
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple, Self

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field, model_validator

from pocketmagpie import colour, timing
from pocketmagpie.cutouts import (
    SavedCutouts,
    Target,
    clip_video,
    cut_out_hash,
    cutout_inputs,
    frame_at_or_before,
    held_picture,
    load_saved,
    proxy_rate,
    resized,
    rounded,
    saved_cutouts,
    smooth_edged,
    span_of_picture,
    trimmed_and_soft,
)
from pocketmagpie.effects.base import Fraction
from pocketmagpie.insets import Inset
from pocketmagpie.mattes.base import find, matte, refuse_pacing
from pocketmagpie.mattes.edge import crossing, shown_up_to
from pocketmagpie.pointed import PointedObject
from pocketmagpie.state import (
    CutoutNotReady,
    Seconds,
    UserError,
    frame_at,
    refuse_links,
    short_fingerprint,
)
from pocketmagpie.steady import Steady
from pocketmagpie.timing import Playback
from pocketmagpie.tools import encode_frames
from pocketmagpie.transitions.base import Source, Window

MOST_PIECES = 48
EDGE_SMOOTH_SECONDS = 0.2

Side = Literal["left", "right", "up", "down"]
QUARTER_TURNS_TO_THE_LEFT: dict[Side, int] = {"left": 0, "up": 1, "right": 2, "down": 3}


class Piece(PointedObject):
    lands: Seconds = Field(
        ge=0,
        description="When the object snaps in, in seconds of the reel. A time before the inset starts counts as its start.",
    )
    until: Seconds | None = Field(
        default=None,
        exclude_if=lambda until: until is None,
        description="When it goes again, in seconds of the reel. Left out: it stays to the inset's end. List an object again, with a later lands, to bring it back. With the matte's cells, the cells of a piece that went stay white for their hold; hold 0 takes them at once.",
    )

    @model_validator(mode="after")
    def _goes_after_it_lands(self) -> Self:
        if self.until is not None and self.until <= self.lands:
            raise ValueError(
                f"until {self.until:g} must be after lands {self.lands:g}. "
                "Fix: a later until, or leave it out"
            )
        return self


def _fixed_pieces(settings: dict[str, Any]) -> None:
    refuse_pacing(settings, "The subject matte lands its pieces at their own times")
    if "smooth" in settings and not settings.get("ahead"):
        raise ValueError(
            "smooth steadies only the edge that ahead draws, so without ahead it "
            "would change nothing. Fix: leave out smooth, or set ahead"
        )


def _trims_its_edge(fine: bool, dilate: float, ahead: str | None) -> bool:
    return fine and not dilate and not ahead


def _edge_is_soft(settings: dict[str, Any]) -> bool:
    return _trims_its_edge(
        settings.get("fine", True), settings.get("dilate", 0), settings.get("ahead")
    )


def _unsupported(reason: str, freezable: bool) -> str:
    freezing = (
        ' or set "freeze": true to hold one frame of the clip' if freezable else ""
    )
    return (
        "subject needs an inset with no moves, and with no steady unless it holds "
        f"the camera still and ahead is left out, but this one has {reason}. "
        f"Fix: leave out {reason}{freezing}"
    )


def _ahead_problem(settings: dict[str, Any], inset: Inset, fps: float) -> str | None:
    if inset.freeze:
        return (
            "ahead follows a passer-by, but in a frozen inset nothing moves. "
            'Fix: leave out "freeze", or leave out ahead'
        )
    if inset.reverse:
        return (
            "ahead follows a passer-by the way they walk in the clip, which reverse "
            "turns around. Fix: leave out reverse, or leave out ahead"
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
        if "until" in each:
            return (
                f"piece {number} goes at {each['until']:g} s, but ahead shows the "
                "object to the end. Fix: leave out until, or leave out ahead"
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
        lands = max(frame_at(each["lands"], fps), frame_at(inset.from_, fps))
        if "until" in each and frame_at(each["until"], fps) <= lands:
            return (
                f"piece {number} goes at {each['until']:g} s, which is not after it "
                "lands. Fix: a later until, or leave it out"
            )
    if settings.get("ahead") and (problem := _ahead_problem(settings, inset, fps)):
        return problem
    if inset.moves:
        return _unsupported("moves", False)
    if isinstance(inset.steady, Steady) or (inset.steady and settings.get("ahead")):
        return _unsupported("steady", not settings.get("ahead"))
    return None


def _seek(source: Source) -> Seconds:
    # assemble imports the mattes package, so importing it at the top is circular.
    from pocketmagpie.assemble import begin

    return begin(source.clip_in, clip_video(source.folder, source.clip))


def _plays_as_filmed(playback: Playback) -> bool:
    return playback.speed == 1 and not playback.reverse


def _places_shown(
    source: Source, span: tuple[int, int], rate: float, fps: float
) -> list[float]:
    # zones imports the effects package, which imports this one.
    from pocketmagpie.zones import clip_places

    speed, reverse = source.playback.speed, source.playback.reverse
    offset = timing.seek(speed, *span, fps, reverse, source.footage)
    read_from = max(0, _seek(source) + offset)
    in_clip_order = clip_places(read_from, source.playback, span, fps, rate)
    return in_clip_order[::-1] if reverse else in_clip_order


def _places_shown_however_split(
    source: Source, landing: int, rate: float, fps: float
) -> list[float]:
    whole = _places_shown(source, (0, source.frames), rate, fps)[landing:]
    # A piece that starts in the middle of an inset seeks anew and can start one frame later.
    each_alone = (
        _places_shown(source, (slot, 1), rate, fps)
        for slot in range(landing, source.frames)
    )
    return [*whole, *chain.from_iterable(each_alone)]


def _clip_range(
    on: Window, source: Source, lands: Seconds, rate: float
) -> tuple[Seconds, Seconds]:
    seek = _seek(source)
    if source.freeze:
        video = clip_video(source.folder, source.clip)
        return span_of_picture(held_picture(video, seek, rate, on.fps), rate)
    begins = frame_at(source.starts, on.fps)
    landing = max(frame_at(lands, on.fps), begins)
    if not _plays_as_filmed(source.playback):
        filmed = source._replace(playback=source.playback.as_filmed)
        shown = _places_shown_however_split(filmed, landing - begins, rate, on.fps)
        return rounded(min(shown) / rate), rounded((max(shown) + 1) / rate)
    landing_in_clip = seek + (landing - begins) / on.fps
    start = frame_at_or_before(landing_in_clip, rate) / rate
    return rounded(start), rounded(seek + source.frames / on.fps)


class _Cutout(NamedTuple):
    target: Target
    number: int
    lands: Seconds


def _one_for_each_object(pieces: list[Piece]) -> list[_Cutout]:
    found: list[_Cutout] = []
    for number, each in enumerate(pieces, 1):
        for place, cutout in enumerate(found):
            if cutout.target == each.target:
                found[place] = cutout._replace(lands=min(cutout.lands, each.lands))
                break
        else:
            found.append(_Cutout(each.target, number, each.lands))
    return found


def saved_paths(on: Window, source: Source, pieces: list[Piece]) -> list[Path]:
    found: list[tuple[Target, Path]] = []
    refusals: list[UserError] = []
    rate = proxy_rate(source.folder, source.clip)
    for target, number, lands in _one_for_each_object(pieces):
        start, end = _clip_range(on, source, lands, rate)
        try:
            path = saved_cutouts(source.folder, source.clip, start, end, target)
            found.append((target, path))
        except UserError as refusal:
            refusals.append(type(refusal)(f"Piece {number}: {refusal}"))
    if refusals:
        not_ready = all(isinstance(each, CutoutNotReady) for each in refusals)
        joined = CutoutNotReady if not_ready else UserError
        raise joined("\n".join(map(str, refusals)))
    return [
        next(path for target, path in found if target == each.target) for each in pieces
    ]


def load_each_once(paths: list[Path]) -> list[SavedCutouts]:
    loaded = {path: load_saved(path) for path in dict.fromkeys(paths)}
    return [loaded[path] for path in paths]


def cut_out_places(on: Window, source: Source, cut: SavedCutouts) -> list[float]:
    if source.freeze:
        return [0] * on.frames
    span = (source.skipped, on.frames)
    return [
        cut.number_of(shown) for shown in _places_shown(source, span, cut.fps, on.fps)
    ]


def _grown_union(
    mattes: list[NDArray[np.uint8]],
    size: tuple[int, int],
    dilate: float,
) -> NDArray[np.uint8]:
    union = np.zeros((size[1], size[0]), np.uint8)
    for each in mattes:
        union = np.maximum(union, each)
    return dilated(union, dilate)


def dilated(matte: NDArray[np.uint8], dilate: float) -> NDArray[np.uint8]:
    if not dilate:
        return matte
    edge = 2 * _grown_pixels(matte.shape[0], dilate) + 1
    disc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (edge, edge))
    return np.asarray(cv2.dilate(matte, disc.astype(np.uint8)), np.uint8)


def _trimmed_by_piece(
    drawn: NDArray[np.uint8], landed: list[NDArray[np.uint8]]
) -> NDArray[np.uint8]:
    trimmed = np.zeros_like(drawn)
    for piece in landed:
        own_part = np.where(smooth_edged(piece) > 0, trimmed_and_soft(drawn, piece), 0)
        trimmed = np.maximum(trimmed, own_part.astype(np.uint8))
    return trimmed


def _grown_pixels(height: int, dilate: float) -> int:
    return max(1, round(dilate * height)) if dilate else 0


def _landed_frames(
    on: Window,
    source: Source,
    pieces: list[Piece],
    cuts: list[SavedCutouts],
    dilate: float,
    size: tuple[int, int],
    fine: bool,
) -> Iterator[bytes]:
    first = frame_at(source.starts, on.fps) + source.skipped
    begins = frame_at(source.starts, on.fps)
    numbers = [cut_out_places(on, source, cut) for cut in cuts]
    for slot in range(on.frames):
        landed = [
            resized(cut.matte(shown[slot]), size)
            for each, cut, shown in zip(pieces, cuts, numbers, strict=True)
            if _drawn_on(
                first + slot,
                max(frame_at(each.lands, on.fps), begins),
                _gone_on(each, on.fps),
                source.flash,
            )
        ]
        drawn = smooth_edged(_grown_union(landed, size, dilate))
        yield (_trimmed_by_piece(drawn, landed) if fine else drawn).tobytes()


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
    for numbers in zip(*(cut_out_places(on, source, cut) for cut in cuts), strict=True):
        turned = shown_up_to(
            crossings, list(numbers), turned_shape, _grown_pixels(on.height, dilate)
        )
        yield np.rot90(turned, -turns).tobytes()


def _gone_on(piece: Piece, fps: float) -> int | None:
    return None if piece.until is None else frame_at(piece.until, fps)


def shown_on(piece: Piece, frame: int, begins: int, fps: float) -> bool:
    lands = max(frame_at(piece.lands, fps), begins)
    return _drawn_on(frame, lands, _gone_on(piece, fps), None)


def _drawn_on(frame: int, landing: int, gone: int | None, flash: int | None) -> bool:
    if gone is not None and frame >= gone:
        return False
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
    fine = _trims_its_edge(fine, dilate, ahead)
    paths = saved_paths(on, source, pieces)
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
            *(
                []
                if _plays_as_filmed(source.playback)
                else [repr(source.playback), source.footage]
            ),
            *([ahead, smooth] if ahead else []),
            fine,
        ],
        24,
    )
    output = on.cache / "mattes" / f"subject-{made}.mkv"
    if output.exists():
        return output
    refuse_links(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    cuts = load_each_once(paths)
    frames = (
        _ahead_frames(on, source, cuts, dilate, ahead, smooth, size)
        if ahead
        else _landed_frames(on, source, pieces, cuts, dilate, size, fine)
    )
    encode_frames(frames, size, on.fps, output)
    return output


@matte(
    version=12,
    settled=_fixed_pieces,
    for_inset=_inset_problem,
    inset_only="it cuts objects out of the inset's own clip",
    cut_from_the_inset=True,
    lands_pieces=landings,
    edge_is_soft=_edge_is_soft,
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
            description="The objects of the inset's clip that snap in, each with its point `at`, the reel time it `lands`, optionally `until` it goes again, and what it is `of`; pieces with the same `lands` snap in as one, and one object needs one cut-out however often it is listed. Their cut-outs must be saved first with `pmag cutouts <clip> --start <s> --end <e> --of things --at x,y` (`--of people` for a person); a render without them refuses and prints the exact command for each piece.",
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
            exclude_if=lambda trimmed: trimmed,
            description="The edge is trimmed by a hair and softened, and its pixels take the colour of the solid part beside them, so that no rim of the old background shows. Parts too thin to trim keep their width. false keeps the plain cut-out edge, for example for water and smoke. With dilate or ahead the edge is always the plain one, and with the inset's fill or flash, or a soft matte or a soft within, its colours stay as they are.",
        ),
    ] = True,
) -> str:
    """Real objects cut out of the inset's own clip, which snap in one by one: a piece shows the inset where its object is, from the time it lands to the inset's end, or to the frame before until. White where the landed objects are, black elsewhere. Works only as an inset's matte, and the pace settings (ease, way, from, to) change nothing and are refused. A frozen inset (freeze) holds one frame so that nothing has to move with the objects."""
    assert on.source
    written = _written(on, on.source, pieces, dilate, ahead, smooth, fine)
    return (
        f"{colour.movie_filter(written)},format=gray,"
        f"setpts=N/({on.fps}*TB),trim=end_frame={on.frames}"
    )
