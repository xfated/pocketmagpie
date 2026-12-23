import math
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie import colour as colours
from pocketmagpie.effects.base import (
    Fraction,
    RimColour,
    RimWidth,
    TornDepth,
    TornDetail,
    blue_green_red,
    looped_still,
)
from pocketmagpie.keys import (
    EASES_THAT_STAY_LISTED,
    FIRST_FREE_REGISTER,
    Ease,
    EaseThatStays,
)
from pocketmagpie.layers import paper as drawing
from pocketmagpie.layers import tear as torn
from pocketmagpie.order import Seed
from pocketmagpie.transitions.base import (
    Window,
    eased_to_the_end,
    frame_by_time,
    in_whole_frames,
    transition,
)

SHADOW_GROWS_FRAMES = 3
MOVED = FIRST_FREE_REGISTER


@transition(
    examples=[
        {},
        {"pieces": 1, "angle": 90},
        {"angle": 0, "y": 0.4, "turn": 0, "rim": 0.02, "ease": [0.5, 0, 0.8, 0.4]},
    ],
    length=0.6,
)
def tear(
    on: Window,
    pieces: Annotated[
        Literal[1, 2],
        Field(
            description="2: a ragged line splits the shot before and the halves part. "
            "1: the whole sheet leaves, its trailing edge torn."
        ),
    ] = 2,
    x: Annotated[
        Fraction,
        Field(description="With 2 pieces: the tear passes through x, from the left."),
    ] = 0.5,
    y: Annotated[
        Fraction,
        Field(description="With 2 pieces: the tear passes through y, from the top."),
    ] = 0.5,
    angle: Annotated[
        float,
        Field(
            ge=0,
            le=360,
            description="Degrees, clockwise, 0 to the right and 90 down. With 2 "
            "pieces the way the tear runs, and the halves part at right angles to it; "
            "with 1 the way the sheet leaves.",
        ),
    ] = 80,
    rough: TornDepth = 0.6,
    detail: TornDetail = 0.7,
    seed: Seed = 0,
    rim: RimWidth = 0.009,
    rim_colour: RimColour = "white",
    shadow: Annotated[
        Fraction, Field(description="How dark the soft shadow of each piece is.")
    ] = 0.6,
    ease: Annotated[
        EaseThatStays,
        Field(
            description=f"How the pieces speed up as they leave: {EASES_THAT_STAY_LISTED}"
        ),
    ] = [0.4, 0.0, 0.8, 0.6],  # noqa: B006
    turn: Annotated[
        float,
        Field(
            ge=0,
            le=20,
            description="Degrees that each piece turns while it leaves. 2 pieces "
            "open from one end of the tear.",
        ),
    ] = 5,
) -> str:
    """The shot before is a sheet of paper that tears and leaves, with the next shot under it. Place it with align."""
    made = torn.pieces_lowest_first(
        drawing.Rip(on.height, rough, detail, rim, seed),
        torn.Look(blue_green_red(rim_colour), shadow),
        torn.Screen(on.width, on.height, on.fps, on.cache),
        pieces,
        (x, y),
        angle,
        turn,
    )
    shots = [f"tear_shot{number}" for number in range(len(made))]
    split = "".join(f"[{name}]" for name in shots)
    chains = [f"[a]split={len(shots)}{split}"]
    layers = []
    progress = _progress(on, ease)
    for number, (piece, shot) in enumerate(zip(made, shots, strict=True)):
        chains += _sheet(on, piece, shot, progress, number)
        if piece.shadow:
            chains.append(_shadow(on, piece, progress, number))
            layers.append(
                (f"tear_shade{number}", _position(piece, progress, shadow=True))
            )
        layers.append((f"tear_piece{number}", _position(piece, progress, shadow=False)))
    under = "b"
    for number, (label, position) in enumerate(layers):
        out = "" if number == len(layers) - 1 else f"[tear_over{number}]"
        chains.append(
            f"[{under}][{label}]overlay={position}:eval=frame:format=gbrp{out}"
        )
        under = f"tear_over{number}"
    # fps after the graph drops the last frame: overlay gives it no duration.
    return f"{';'.join(chains)},{in_whole_frames(on.fps)}"


def _enlarged(size: tuple[int, int]) -> tuple[int, int]:
    width, height = size
    return width * torn.SHADOW_SHRINK, height * torn.SHADOW_SHRINK


def _still(on: Window, path: Path, pixels: str) -> str:
    return (
        f"{colours.movie_filter(path)},format={pixels},{looped_still(on.fps)},"
        f"trim=end_frame={on.frames}"
    )


def _sheet(
    on: Window, piece: torn.Piece, shot: str, progress: str, number: int
) -> list[str]:
    chains = []
    picture = shot
    if any(piece.extended):
        left, top, right, bottom = piece.extended
        chains.append(
            f"[{picture}]pad=w={piece.width}:h={piece.height}:x={left}:y={top},"
            f"fillborders=left={left}:right={right}:top={top}:bottom={bottom}"
            f":mode=mirror[tear_wide{number}]"
        )
        picture = f"tear_wide{number}"
    if piece.rim:
        chains.append(f"{_still(on, piece.rim, 'gbrap')}[tear_rim{number}]")
        chains.append(
            f"[{picture}][tear_rim{number}]overlay=format=gbrp[tear_face{number}]"
        )
        picture = f"tear_face{number}"
    chains.append(f"{_still(on, piece.alpha, 'gray')}[tear_mask{number}]")
    turned = _turned(piece, progress, (piece.width, piece.height))
    chains.append(
        f"[{picture}][tear_mask{number}]alphamerge{turned}[tear_piece{number}]"
    )
    return chains


def _shadow(on: Window, piece: torn.Piece, progress: str, number: int) -> str:
    assert piece.shadow
    turned = _turned(piece, progress, piece.shadow_pixels)
    width, height = _enlarged(_turned_size(piece, piece.shadow_pixels))
    return (
        f"{_still(on, piece.shadow, 'gbrap')}{turned},scale={width}:{height}:flags=bilinear,format=gbrap,"
        f"fade=t=in:s=0:n={SHADOW_GROWS_FRAMES}:alpha=1[tear_shade{number}]"
    )


def _progress(on: Window, ease: Ease) -> str:
    steps = max(on.frames - 1, 1)
    return eased_to_the_end(ease, f"min(1,max(0,{frame_by_time(on.fps)}/{steps}))")


def _turned_size(piece: torn.Piece, size: tuple[int, int]) -> tuple[int, int]:
    width, height = size
    if not piece.turn:
        return size

    def grown(side: int, other: int) -> int:
        angle = min(abs(piece.turn), math.atan2(other, side))
        reach = side * math.cos(angle) + other * math.sin(angle)
        return side + 2 * math.ceil((reach - side) / 2) + 2

    return grown(width, height), grown(height, width)


def _turned(piece: torn.Piece, progress: str, size: tuple[int, int]) -> str:
    if not piece.turn:
        return ""
    width, height = _turned_size(piece, size)
    angle = f"st({MOVED},{progress});{piece.turn:.6f}*ld({MOVED})"
    return f",rotate=a='{angle}':ow={width}:oh={height}:c=black@0"


def _position(piece: torn.Piece, progress: str, *, shadow: bool) -> str:
    left, top = piece.left, piece.top
    width, height = _turned_size(piece, (piece.width, piece.height))
    centre = left + piece.width / 2, top + piece.height / 2
    if shadow:
        small = piece.shadow_pixels
        full = _enlarged(small)
        centre = (
            left - piece.margin + full[0] / 2 + piece.fall[0],
            top - piece.margin + full[1] / 2 + piece.fall[1],
        )
        width, height = _enlarged(_turned_size(piece, small))
    left_at, top_at = centre[0] - width / 2, centre[1] - height / 2
    moved = f"ld({MOVED})"
    x = f"st({MOVED},{progress});{left_at:.6f}+({piece.travel[0]:.6f})*{moved}"
    y = f"st({MOVED},{progress});{top_at:.6f}+({piece.travel[1]:.6f})*{moved}"
    if piece.turn:
        angle = f"{piece.turn:.6f}*{moved}"
        qx = piece.pivot[0] - (left + piece.width / 2)
        qy = piece.pivot[1] - (top + piece.height / 2)
        x += f"+(1-cos({angle}))*({qx:.6f})+sin({angle})*({qy:.6f})"
        y += f"+(1-cos({angle}))*({qy:.6f})-sin({angle})*({qx:.6f})"
    return f"x='{x}':y='{y}'"
