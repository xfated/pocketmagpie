from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.cutouts import FORMAT_VERSION, Of, load_mattes, saved_cutouts
from pocketmagpie.effects.base import Fraction
from pocketmagpie.insets import Inset
from pocketmagpie.keys import frame_at
from pocketmagpie.mattes.base import find, matte, outside_an_inset, refuse_pacing
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    UserError,
    file_hash,
    fingerprint,
    folder_settings,
    refuse_links,
    short_fingerprint,
)
from pocketmagpie.tools import encode_gray_frames
from pocketmagpie.transitions.base import Source, Window

MOST_PIECES = 24
FROZEN_LOOK_SECONDS = 0.1


class Piece(State):
    at: tuple[Fraction, Fraction] = Field(
        description="A point on the object, as parts of the clip's picture: x from the left edge, y from the top. The same --at as `pmag cutouts`."
    )
    lands: Seconds = Field(
        ge=0,
        description="When the object snaps in, in seconds of the reel. A time before the inset starts counts as its start.",
    )
    of: Of = Field(
        default=Of.things,
        exclude_if=lambda of: of == Of.things,
        description="people: a person. things: any object, such as a tree or a car.",
    )


class Cutouts(NamedTuple):
    path: Path
    frames: NDArray[np.uint8]
    fps: float
    start: Seconds

    @property
    def first_present(self) -> int:
        return int(self.frames.any(axis=(1, 2)).argmax())


def _fixed_pieces(settings: dict[str, Any]) -> None:
    refuse_pacing(settings, "The subject matte lands its pieces at their own times")


def _inset_problem(settings: dict[str, Any], inset: Inset, fps: float) -> str | None:
    for number, each in enumerate(settings["pieces"], 1):
        if frame_at(each["lands"], fps) >= frame_at(inset.to, fps):
            return (
                f"piece {number} lands at {each['lands']:g} s, which is not before "
                f"the inset's end ({inset.to:g} s). Fix: land it earlier, or end "
                "the inset later"
            )
    playing = not inset.freeze
    unsupported = [
        (bool(inset.moves), "moves"),
        (playing and inset.speed != 1, f"speed {inset.speed}"),
        (playing and inset.reverse, "reverse"),
        (playing and inset.steady is not None, "steady"),
    ]
    for applies, reason in unsupported:
        if applies:
            freezing = (
                ' or set "freeze": true to hold one frame of the clip'
                if playing and reason != "moves"
                else ""
            )
            return (
                "subject needs an inset with no moves and, unless it is frozen, at "
                f"speed 1, forwards, without steady, but this one has {reason}. "
                f"Fix: leave out {reason}{freezing}"
            )
    return None


def _clip_range(on: Window, source: Source, lands: Seconds) -> tuple[Seconds, Seconds]:
    if source.freeze:
        return source.clip_in, source.clip_in + FROZEN_LOOK_SECONDS
    ends = source.starts + on.frames / on.fps
    first = max(lands, source.starts)
    return (
        round(source.clip_in + first - source.starts, 6),
        round(source.clip_in + ends - source.starts, 6),
    )


def _cutouts(on: Window, source: Source, pieces: list[Piece]) -> list[Cutouts]:
    found = []
    refusals = []
    for number, each in enumerate(pieces, 1):
        start, end = _clip_range(on, source, each.lands)
        try:
            path = saved_cutouts(
                source.folder, source.clip, start, end, each.of, each.at
            )
            found.append(Cutouts(path, *load_mattes(path)))
        except UserError as refusal:
            refusals.append(f"Piece {number}: {refusal}")
    if refusals:
        raise UserError("\n".join(refusals))
    return found


def _drawn(cut: Cutouts, number: int, size: tuple[int, int]) -> NDArray[np.uint8]:
    drawn = cut.frames[number]
    if drawn.shape != (size[1], size[0]):
        drawn = cv2.resize(drawn, size, interpolation=cv2.INTER_NEAREST)
    return np.asarray(drawn, np.uint8)


def _cut_out_number(on: Window, source: Source, cut: Cutouts, frame: int) -> int:
    if source.freeze:
        return cut.first_present
    into = max(0, frame / on.fps - source.starts)
    number = round((source.clip_in + into - cut.start) * cut.fps)
    return min(max(0, number), len(cut.frames) - 1)


def _frames(
    on: Window,
    source: Source,
    pieces: list[Piece],
    cuts: list[Cutouts],
    dilate: float,
) -> Iterator[bytes]:
    size = (on.width, on.height)
    first = frame_at(source.starts, on.fps)
    grown = None
    if dilate:
        edge = 2 * max(1, round(dilate * on.height)) + 1
        grown = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (edge, edge))
    for number in range(on.frames):
        frame = first + number
        union = np.zeros((on.height, on.width), np.uint8)
        for each, cut in zip(pieces, cuts, strict=True):
            if frame_at(each.lands, on.fps) <= frame:
                shown = _drawn(cut, _cut_out_number(on, source, cut, frame), size)
                union = np.maximum(union, shown)
        yield (union if grown is None else cv2.dilate(union, grown)).tobytes()


def _written(on: Window, source: Source, pieces: list[Piece], dilate: float) -> Path:
    cuts = _cutouts(on, source, pieces)
    made = short_fingerprint(
        [
            find("subject").version,
            [file_hash(cut.path) for cut in cuts],
            [each.model_dump(mode="json") for each in pieces],
            dilate,
            (on.width, on.height, on.fps, on.frames),
            (source.clip_in, source.freeze, source.starts),
        ],
        24,
    )
    output = on.cache / "mattes" / f"subject-{made}.mkv"
    if output.exists():
        return output
    refuse_links(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    frames = _frames(on, source, pieces, cuts, dilate)
    encode_gray_frames(frames, (on.width, on.height), on.fps, output)
    return output


def _cutout_inputs(folder: Folder) -> str:
    return fingerprint([FORMAT_VERSION, folder_settings(folder).cutouts.model_dump()])


@matte(
    settled=_fixed_pieces,
    for_inset=_inset_problem,
    inputs=_cutout_inputs,
    in_source=True,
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
            description="The objects of the inset's clip that snap in, each with its point `at`, the reel time it `lands`, and what it is `of`. Their cut-outs must be saved first with `pmag cutouts <clip> --start <s> --end <e> --of things --at x,y` (`--of people` for a person); a render without them refuses and prints the exact command for each piece.",
        ),
    ],
    dilate: Annotated[
        Fraction,
        Field(
            exclude_if=lambda grown: grown == 0,
            description="Grows every cut-out's edge, a part of the picture's height. 0 is as cut.",
        ),
    ] = 0,
) -> str:
    """Real objects cut out of the inset's own clip, which snap in one by one: a piece shows the inset where its object is, from the time it lands. White where the landed objects are, black elsewhere. Works only as an inset's matte, and the pace settings (ease, way, from, to) change nothing and are refused. A frozen inset (freeze) holds one frame so that nothing has to move with the objects."""
    if on.source is None:
        raise UserError(outside_an_inset("subject"))
    written = _written(on, on.source, pieces, dilate)
    return (
        f"{colour.movie_filter(written)},format=gray,"
        f"setpts=N/({on.fps}*TB),trim=end_frame={on.frames}"
    )
