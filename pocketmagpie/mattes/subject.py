from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Annotated, Any

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.cutout_checks import verdicts
from pocketmagpie.cutouts import (
    FORMAT_VERSION,
    Of,
    SavedCutouts,
    Target,
    clip_video,
    frame_at_or_before,
    load_saved,
    picture_frame,
    proxy_rate,
    rounded,
    saved_cutouts,
)
from pocketmagpie.effects.base import Fraction
from pocketmagpie.insets import Inset
from pocketmagpie.keys import frame_at
from pocketmagpie.mattes.base import find, matte, refuse_pacing
from pocketmagpie.sam import Guess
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
    guess: Guess = Field(
        default=Guess.best,
        exclude_if=lambda guess: guess == Guess.best,
        description="Only for things with cutouts.engine sam: which of the model's guesses of what is at `at` to keep. best: its top score. largest: the one that covers most of the picture, for a point that gives only a part. The same --guess as `pmag cutouts`.",
    )
    also: tuple[tuple[Fraction, Fraction], ...] = Field(
        default=(),
        exclude_if=lambda points: not points,
        description="Only for things with cutouts.engine sam: more points of the first frame that belong to the object too, for a cut-out that missed a part. The same --also as `pmag cutouts`.",
    )
    without: tuple[tuple[Fraction, Fraction], ...] = Field(
        default=(),
        exclude_if=lambda points: not points,
        description="Only for things with cutouts.engine sam: points of the first frame that do not belong to the object. The same --without as `pmag cutouts`.",
    )

    @property
    def target(self) -> Target:
        return Target(self.of, self.at, self.guess, self.also, self.without)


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


def _inset_problem(settings: dict[str, Any], inset: Inset, fps: float) -> str | None:
    for number, each in enumerate(settings["pieces"], 1):
        if frame_at(each["lands"], fps) >= frame_at(inset.to, fps):
            return (
                f"piece {number} lands at {each['lands']:g} s, which is not before "
                f"the inset's end ({inset.to:g} s). Fix: land it earlier, or end "
                "the inset later"
            )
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


def _drawn(shown: NDArray[np.uint8], size: tuple[int, int]) -> NDArray[np.uint8]:
    if shown.shape == (size[1], size[0]):
        return shown
    return np.asarray(
        cv2.resize(shown, size, interpolation=cv2.INTER_NEAREST), np.uint8
    )


def _cut_out_number(on: Window, source: Source, cut: SavedCutouts, slot: int) -> int:
    if source.freeze:
        return 0
    seek = _seek(source) + source.skipped / on.fps
    shown = picture_frame(slot, seek, cut.fps, on.fps)
    number = shown - round(cut.start * cut.fps)
    return min(max(0, number), len(cut.present) - 1)


def _frames(
    on: Window,
    source: Source,
    pieces: list[Piece],
    cuts: list[SavedCutouts],
    dilate: float,
    size: tuple[int, int],
) -> Iterator[bytes]:
    first = frame_at(source.starts, on.fps) + source.skipped
    grown = None
    if dilate:
        edge = 2 * max(1, round(dilate * on.height)) + 1
        grown = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (edge, edge))
    for slot in range(on.frames):
        union = np.zeros((size[1], size[0]), np.uint8)
        for each, cut in zip(pieces, cuts, strict=True):
            if frame_at(each.lands, on.fps) <= first + slot:
                number = _cut_out_number(on, source, cut, slot)
                union = np.maximum(union, _drawn(cut.matte(number), size))
        yield (union if grown is None else cv2.dilate(union, grown)).tobytes()


@cache
def _hashed(path: Path, modified: int, size: int) -> str:
    return file_hash(path)


def _cut_out_hash(path: Path) -> str:
    found = path.stat()
    return _hashed(path, found.st_mtime_ns, found.st_size)


def _written(on: Window, source: Source, pieces: list[Piece], dilate: float) -> Path:
    paths = _saved_paths(on, source, pieces)
    size = (on.width, on.height)
    made = short_fingerprint(
        [
            find("subject").version,
            [_cut_out_hash(path) for path in paths],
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
        ],
        24,
    )
    output = on.cache / "mattes" / f"subject-{made}.mkv"
    if output.exists():
        return output
    refuse_links(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    cuts = [load_saved(path) for path in paths]
    frames = _frames(on, source, pieces, cuts, dilate, size)
    encode_gray_frames(frames, size, on.fps, output)
    return output


def _cutout_inputs(folder: Folder) -> str:
    settings = folder_settings(folder).cutouts.model_dump()
    return fingerprint([FORMAT_VERSION, settings, verdicts(folder)])


@matte(
    settled=_fixed_pieces,
    for_inset=_inset_problem,
    inputs=_cutout_inputs,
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
    assert on.source
    written = _written(on, on.source, pieces, dilate)
    return (
        f"{colour.movie_filter(written)},format=gray,"
        f"setpts=N/({on.fps}*TB),trim=end_frame={on.frames}"
    )
