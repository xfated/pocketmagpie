import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal, NamedTuple, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    Discriminator,
    Field,
    GetJsonSchemaHandler,
    Tag,
    ValidationInfo,
    create_model,
    field_validator,
    model_validator,
)
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema

from pocketmagpie import colour as colours
from pocketmagpie import state
from pocketmagpie.keys import (
    FLOAT_NOISE,
    UNIT,
    Ease,
    Key,
    Keyed,
    check_key_order,
    check_within,
    expression,
    first_value,
    on_frames,
    sendcmd_prefix,
    sendcmd_script,
)
from pocketmagpie.pictures import pictures
from pocketmagpie.places import GIVEN_PLACE, PLACE_NAME
from pocketmagpie.pointed import PointedObject, SoftObject, ZoneOutline
from pocketmagpie.song import Beats, ExactTime
from pocketmagpie.state import Folder, Seconds, State, UserError, frame_at
from pocketmagpie.toolkit import Registry

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

    from pocketmagpie.framing import Box
    from pocketmagpie.transitions.base import Source

FINE_TIME_BASE = "settb=AVTB"
COLOUR_PATTERN = "^(black|white|#[0-9a-fA-F]{6})$"
Colour = Annotated[str, Field(pattern=COLOUR_PATTERN)]
LEVEL = Keyed(0, 255)
Fraction = state.Fraction
NAMED_COLOURS = {"black": "#000000", "white": "#ffffff"}
MOST_CELLS_ON_A_SIDE = 24
CellCount = Annotated[int, Field(ge=1, le=MOST_CELLS_ON_A_SIDE)]
KeyedFraction = Annotated[float | list[Key], UNIT]
Moving = float | list[Key]
LINE = Keyed(0, 0.5)
POSITION = Keyed(-0.5, 1.5)
SIZE = Keyed(0, 2)
TornDepth = Annotated[
    float, Field(ge=0, le=1, description="How deep the tear goes in and out.")
]
TornDetail = Annotated[
    float,
    Field(
        ge=0, le=1, description="How much finer structure: 0 is smooth, 1 is ragged."
    ),
]
RimWidth = Annotated[
    float,
    Field(
        ge=0,
        le=0.05,
        description="The usual width of the paler core that a tear lays bare, part of "
        "the height; it varies along the edge. 0 leaves it out.",
    ),
]
RimColour = Annotated[Colour, Field(description="The colour of the torn core.")]
# A quarter of the time of format=gbrp, for the same picture.
GRAY_TO_RGB = "mergeplanes=0x000000:gbrp"
LUMA_AS_GREY = "colorchannelmixer=" + ":".join(
    f"{out}{source}={weight}"
    for out in "rgb"
    for source, weight in zip("rgb", colours.LUMA, strict=True)
)


def colour_channels(colour: str) -> list[int]:
    hexed = NAMED_COLOURS.get(colour, colour).removeprefix("#")
    return [int(hexed[n : n + 2], 16) for n in (0, 2, 4)]


def blue_green_red(colour: Colour) -> tuple[int, int, int]:
    red, green, blue = colour_channels(colour)
    return blue, green, red


def flat_colour(colour: Colour) -> str:
    red, green, blue = colour_channels(colour)
    return f"lutrgb=r={red}:g={green}:b={blue}"


class ColourKey(State):
    at: ExactTime
    value: Colour
    ease: Ease | Literal["hold"] = "linear"


PLAIN_COLOUR, COLOUR_KEYS = "plain-colour", "colour-keys"
POINTED, ZONE_OUTLINE = "pointed-object", "zone-outline"
UNION_TAGS = frozenset(
    {PLAIN_COLOUR, COLOUR_KEYS, PLACE_NAME, GIVEN_PLACE, POINTED, ZONE_OUTLINE}
)


def _keyed_or_plain(value: Any) -> str:
    return COLOUR_KEYS if isinstance(value, list) else PLAIN_COLOUR


def _checked_keys(keys: list[ColourKey]) -> list[ColourKey]:
    check_key_order(keys)
    return keys


@dataclass(frozen=True)
class _KeyedColourSchema:
    def __get_pydantic_json_schema__(
        self, schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        shown = handler(schema)
        shown.pop("oneOf", None)
        shown.pop("discriminator", None)
        return shown | {"type": "string", "pattern": COLOUR_PATTERN, "keyed": True}


KeyedColour = Annotated[
    Annotated[Colour, Tag(PLAIN_COLOUR)]
    | Annotated[
        Annotated[list[ColourKey], AfterValidator(_checked_keys)], Tag(COLOUR_KEYS)
    ],
    Discriminator(_keyed_or_plain),
    _KeyedColourSchema(),
]
KEYED_COLOUR_HELP = "black, white or #rrggbb, or keys of them."


def _channel_keys(colour: list[ColourKey], channel: int) -> list[Key]:
    return [
        Key(at=key.at, value=colour_channels(key.value)[channel], ease=key.ease)
        for key in colour
    ]


def channel_expressions(colour: str | list[ColourKey], fps: float) -> list[str]:
    if not isinstance(colour, list):
        return [str(level) for level in colour_channels(colour)]
    return [
        expression(_channel_keys(colour, channel), fps, LEVEL, variable="T")
        for channel in range(3)
    ]


def colour_on_frames(colour: list[ColourKey], fps: float, frames: range) -> list[str]:
    channels = [
        on_frames(_channel_keys(colour, channel), fps, LEVEL) for channel in range(3)
    ]
    return [
        "#" + "".join(f"{round(at(frame)):02x}" for at in channels) for frame in frames
    ]


def channels_on_frames(
    colour: str | list[ColourKey], fps: float, frames: range
) -> Callable[[int], list[int]]:
    if not isinstance(colour, list):
        return lambda _: colour_channels(colour)
    shown = colour_on_frames(colour, fps, frames)
    return lambda frame: colour_channels(shown[frame - frames.start])


def refuse_blur_of_held_pictures(motion_blur: float, motion_fps: int) -> None:
    if motion_blur and motion_fps:
        raise UserError(
            "motion_blur with motion_fps: held pictures have no movement to blur. "
            "Fix: leave one of them at 0"
        )


MotionFps = Annotated[
    int,
    Field(
        ge=0,
        le=60,
        description="Pictures a second that the motion shows, counted from the "
        "effect's start, each held until the next, for stepped motion; the last frame "
        "always shows its own. 0 moves on every frame. Colour keys of shape, path "
        "and trace are not held.",
    ),
]


type Stretch = tuple[Annotated[Seconds, Field(ge=0)], Annotated[Seconds, Field(ge=0)]]


class ObjectInShot(NamedTuple):
    made_from: object
    region: "Box"
    matte: Callable[[int], "NDArray[np.uint8] | None"]
    runs_off_the_frame: bool = False


Patch = tuple[float, float, float, float]
Scenery = Callable[[int], "NDArray[np.float64]"]


class Canvas(NamedTuple):
    width: int
    height: int
    fps: float
    start: Seconds
    end: Seconds
    cache: Path
    shot_first_frame: int
    shot_frames: int
    instance: str
    matte_of: Callable[[SoftObject], str] | None = None
    objects: Callable[[PointedObject | ZoneOutline], ObjectInShot] | None = None
    scenery: "Callable[[Patch | None], Scenery] | None" = None
    plate_of: Callable[[SoftObject, Stretch | None, range], str] | None = None
    whole_shot_from: int | None = None

    @property
    def shot(self) -> range:
        return range(self.shot_first_frame, self.shot_first_frame + self.shot_frames)


MadeBy = Literal["join", "pop"]


class Use(State):
    effect: str
    from_: Seconds = Field(alias="from", ge=0)
    to: Seconds
    settings: dict[str, Any]
    made_by: MadeBy | None = Field(default=None, exclude_if=lambda made: made is None)


EFFECTS = Registry("effect")


class BlendMode(NamedTuple):
    filter: str
    backdrop: str
    pixels: str = "gbrp"


BLEND_MODES = {
    "add": BlendMode("addition", "black"),
    "screen": BlendMode("screen", "black"),
    "multiply": BlendMode("multiply", "white"),
    # In 8 bits no grey leaves overlay and softlight unchanged; in floats #808080 does.
    "overlay": BlendMode("overlay", "#808080", "gbrpf32"),
    "soft-light": BlendMode("softlight", "#808080", "gbrpf32"),
    "lighten": BlendMode("lighten", "black"),
    "darken": BlendMode("darken", "white"),
    "difference": BlendMode("difference", "black"),
}
DIFFERENCE_VERSION = 2
DEFAULTS = {"mask": None, "blend": "normal", "object": None, "under_insets": False}
# blend copies all_opacity into the plane opacities only below 1, so a key to 1 needs them sent
# after it.
OPACITIES = ["all_opacity", "c0_opacity", "c1_opacity", "c2_opacity"]
type Blend = Literal[
    "normal",
    "add",
    "screen",
    "multiply",
    "overlay",
    "soft-light",
    "lighten",
    "darken",
    "difference",
]


class CellGrid(State):
    columns: CellCount = Field(description="Cells across.")
    rows: CellCount = Field(description="Cells down.")
    share: Annotated[float, Field(gt=0, le=1)] = Field(
        default=0.15,
        description="How much of a cell, 0 to 1, the matte must cover to turn all of "
        "it white.",
    )


class Cells(CellGrid):
    hold: float = Field(
        default=0.3,
        ge=0,
        le=2,
        description="Seconds a white cell stays white after the matte last covered "
        "it, so a cell at the edge does not blink. 0 turns it off.",
    )


# mattes and transitions import this module, so the functions below import them when called
class Mask(State):
    matte: str
    settings: dict[str, Any] = Field(default_factory=dict, validate_default=True)
    invert: bool = False
    soft: Fraction = Field(
        default=0,
        exclude_if=lambda soft: soft == 0,
        description="How soft the matte's edge is, as a part of the height of what the "
        "matte covers. 0 is sharp.",
    )
    cells: Cells | None = Field(
        default=None,
        exclude_if=lambda cells: cells is None,
        description="Round the matte to a grid of {columns, rows, share, hold}: a cell is all "
        "white once the matte covers that share of it, else black. invert comes after. "
        "The cells line up with the grid effect's of the same columns and rows.",
    )

    @model_validator(mode="after")
    def _refuse_soft_with_cells(self) -> Self:
        if self.cells and self.soft:
            raise ValueError(
                "soft would be lost when the matte is rounded to cells. "
                "Fix: leave soft out, or leave cells out"
            )
        return self

    @field_validator("matte")
    @classmethod
    def _known(cls, name: str) -> str:
        from pocketmagpie import mattes

        try:
            mattes.find(name)
        except UserError as error:
            raise ValueError(str(error)) from None
        return name

    @field_validator("settings")
    @classmethod
    def _checked(cls, settings: dict[str, Any], info: ValidationInfo) -> dict[str, Any]:
        from pocketmagpie import mattes

        name = info.data.get("matte")
        return mattes.check(name, settings, info.context) if name else settings


def _matte_of_effect(mask: Mask | None) -> Mask | None:
    from pocketmagpie import mattes

    if mask:
        mattes.refuse_outside_an_inset(mask.matte)
    return mask


class EffectObject(SoftObject):
    soft: Fraction = Field(
        default=0.002, description="The width of the edge, a part of the height."
    )
    invert: bool = False


OPTIONAL_OBJECT = (
    EffectObject | None,
    Field(
        None,
        description="{at, of, guess, also, without, every_frame, soft, grow, invert}: the effect "
        "shows only on this object of the shot, or with invert everywhere but on it, so "
        "that a title stands behind a person. It reads the cut-out that pmag cutouts "
        "saved and pmag check-cutout called good; a render without one prints the "
        "command. The effect must start and end inside one shot, outside its "
        "transitions. It works with mask and blend.",
    ),
)
EffectMask = Annotated[Mask | None, AfterValidator(_matte_of_effect)]


def effect[F: Callable[..., str]](
    *, examples: list[dict[str, Any]], version: int = 1, **extra: Any
) -> Callable[[F], F]:
    def add(make: F) -> F:
        EFFECTS.register(examples=examples, version=version, **extra)(make)
        registered = EFFECTS[make.__name__]
        takes_object = "object" in registered.settings.model_fields
        optional: dict[str, Any] = {} if takes_object else {"object": OPTIONAL_OBJECT}
        settings = create_model(
            make.__name__,
            __base__=registered.settings,
            mask=(
                EffectMask,
                Field(
                    None,
                    description="{matte, settings, invert, soft, cells}: the effect "
                    "shows only where a matte from `pmag transitions` is white, as the "
                    "matte opens over the effect's time. invert shows it where the matte "
                    "is black, soft blurs the matte's edge (a part of the frame's "
                    "height), and cells ({columns, rows, share, hold}) rounds it to "
                    "the cells of a grid.",
                ),
            ),
            blend=(
                Blend,
                Field(
                    "normal",
                    description="How what the effect draws joins the shot: normal; add "
                    "or screen to light it; multiply to darken it; overlay or soft-light "
                    "for contrast and a tint; lighten or darken to keep the lighter or "
                    "darker of the two; difference to invert it where the drawing is "
                    "bright. Every mode but normal shows only on effects that draw "
                    "something new (flat, paper, shape, path, trace, magpie, map, text, overlay, grid, "
                    "light_leak, flare, rain, gate, screen): on effects that change the shot (erase, blur, glitch, "
                    "rgb_split, zoom_blur, grain, flicker, tone, glow, rays, lens, "
                    "colour_map, mirror, pixelate, halftone, echo, step, tape) use "
                    "normal: the others change little, or tint the shot grey.",
                ),
            ),
            under_insets=(
                bool,
                Field(
                    False,
                    description="Draw the effect over the shots but under the insets, "
                    "except those with in_shot, so that a title stands behind a bridge "
                    "or a cut-out that an inset lays over the shot. Collages lie over it "
                    "too.",
                ),
            ),
            **optional,
        )

        def with_mask_and_blend(
            on: Canvas,
            *given: Any,
            mask: Mask | None = None,
            blend: Blend = "normal",
            object: EffectObject | None = None,
            under_insets: bool = False,
            **named: Any,
        ) -> str:
            def drawn(canvas: Canvas) -> str:
                return make(canvas, *given, **named)

            if takes_object:
                named["object"] = object
            reads_the_shot = registered.extra.get("reads_the_shot")
            if blend != "normal" and reads_the_shot and reads_the_shot(named):
                raise UserError(
                    f"blend {blend} would hide the shot from what reads it, such as "
                    "a histogram. Fix: leave blend at normal, or leave that part out"
                )
            chain_on_white = ""
            if blend == "difference":
                chain_on_white = drawn(on._replace(instance=f"{on.instance}_white"))
            return _joined(on, drawn(on), mask, blend, object, chain_on_white)

        EFFECTS[make.__name__] = registered._replace(
            settings=settings, make=with_mask_and_blend
        )
        return make

    return add


find = EFFECTS.find


def picture_of(name: str, settings: dict[str, Any]) -> str | None:
    if "picture" not in find(name).settings.model_fields:
        return None
    return str(settings["picture"])


def check(
    name: str,
    settings: dict[str, Any],
    *,
    beats: Beats | None = None,
    within: tuple[Seconds, Seconds, float] | None = None,
) -> dict[str, Any]:
    tool = find(name)
    valid = tool.settings.model_validate(settings, context=beats)
    found = valid.model_dump(mode="json")
    found = {k: v for k, v in found.items() if k not in DEFAULTS or DEFAULTS[k] != v}
    if within:
        check_within(found, *within)
    if refuse_clashing_settings := tool.extra.get("refuse_clashing_settings"):
        refuse_clashing_settings(found)
    if picture := picture_of(name, found):
        pictures.check(picture)
    return found


def matte_versions(uses: list[Use]) -> dict[str, str]:
    from pocketmagpie import mattes

    names = {use.settings["mask"]["matte"] for use in uses if use.settings.get("mask")}
    return mattes.used_versions(names)


def used_hashes(uses: list[Use]) -> dict[str, str]:
    named = (picture_of(use.effect, use.settings) for use in uses)
    versions = {f"effects/{use.effect}": str(find(use.effect).version) for use in uses}
    return (
        versions
        | matte_versions(uses)
        | pictures.hashes({name for name in named if name})
    )


def used_inputs(folder: Folder, uses: list[Use]) -> dict[str, str]:
    return {
        f"effects/{name}/inputs": found(folder)
        for name in {use.effect for use in uses}
        if (found := find(name).extra.get("inputs"))
    }


# ffmpeg 6.1 refuses a gblur sigma above 1024.
LARGEST_SIGMA = 1024


def soft_edge(soft: float, height: int) -> str:
    sigma = min(soft * height / 2, LARGEST_SIGMA)
    return f",gblur=sigma={sigma:.6f}" if soft else ""


def moved_edge(morphology: str, pixels: int) -> str:
    cross, square = 90, 255
    return ",".join(
        f"{morphology}=coordinates={square if step % 2 else cross}"
        for step in range(pixels)
    )


# swscale's area and neighbor scaling drift by levels and pixels at large ratios (ffmpeg
# 6.1), so pixelize takes the means and both scales stay near 1:1. pixelize takes blocks
# of at most 1024.
LARGEST_PIXELIZE_BLOCK = 1024
# Rounding in ffmpeg leaves a tile that is fully open a few levels below 255.
FULLY_OPEN_LEVEL = 250


def _held_white(frames: int) -> str:
    if not frames:
        return ""
    # lagfun multiplies the last picture by decay on each frame, so a white cell is
    # still at half or above for exactly this many frames.
    decay = 0.5 ** (1 / (frames + 0.5))
    return f",lagfun=decay={decay:.9f},lut=c0='if(gte(val,128),255,0)'"


def held_cell_frames(cells: Cells, fps: float) -> int:
    return round(cells.hold * fps)


def rounded_to_cells(cells: Cells, size: tuple[int, int], fps: float) -> str:
    width, height = size
    across = min(math.ceil(width / cells.columns), LARGEST_PIXELIZE_BLOCK)
    down = min(math.ceil(height / cells.rows), LARGEST_PIXELIZE_BLOCK)
    least_level = max(1, math.floor(cells.share * FULLY_OPEN_LEVEL))
    return (
        f",scale={cells.columns * across}:{cells.rows * down}:flags=neighbor"
        f",pixelize=w={across}:h={down}:mode=avg"
        f",lut=c0='if(gte(val,{least_level}),255,0)'"
        f"{_held_white(held_cell_frames(cells, fps))}"
        f",scale={width}:{height}:flags=neighbor"
    )


def drawn_matte(
    mask: Mask,
    size: tuple[int, int],
    fps: float,
    frames: int,
    cache: Path,
    source: "Source | None" = None,
    label: str = "matte",
) -> str:
    from pocketmagpie import mattes
    from pocketmagpie.transitions.base import Window

    found = mattes.find(mask.matte)
    drawn: str = found.make(
        Window(*size, fps, frames, cache, source=source, label=label),
        **dict(found.settings.model_validate(mask.settings)),
    )
    return drawn


def finished_matte(mask: Mask, size: tuple[int, int], fps: float) -> str:
    cells = rounded_to_cells(mask.cells, size, fps) if mask.cells else ""
    negated = ",negate" if mask.invert else ""
    return f"{soft_edge(mask.soft, size[1])},format=gray{cells}{negated}"


def matte_frames(
    mask: Mask,
    size: tuple[int, int],
    fps: float,
    frames: int,
    cache: Path,
    label: str = "matte",
    source: "Source | None" = None,
) -> str:
    drawn = drawn_matte(mask, size, fps, frames, cache, source, label)
    return f"{drawn}{finished_matte(mask, size, fps)}"


def _filled(colour: str) -> str:
    return f"drawbox=x=0:y=0:w=iw:h=ih:color={colour}:t=fill"


def blended(
    name: str,
    chain: str,
    blend: Blend,
    base: str,
    enabled: str = "",
    chain_on_white: str = "",
) -> str:
    if blend == "normal":
        return f"[{name}_draw]{chain},format=gbrp"
    if blend == "difference":
        return _soft_difference(name, chain, chain_on_white, base)
    mode = BLEND_MODES[blend]
    backdrop = _filled(mode.backdrop)
    joined = f"blend=all_mode={mode.filter}:shortest=1{enabled and f':{enabled}'}"
    if mode.pixels == "gbrp":
        return (
            f"[{name}_draw]{backdrop},{chain},format=gbrp[{name}_blend];"
            f"[{base}][{name}_blend]{joined}"
        )
    return (
        f"[{name}_draw]{backdrop},{chain},format={mode.pixels}[{name}_blend];"
        f"[{base}]format={mode.pixels}[{name}_under];"
        f"[{name}_under][{name}_blend]{joined},format=gbrp"
    )


def _soft_difference(name: str, chain: str, chain_on_white: str, base: str) -> str:
    # A plain difference takes a half covered pixel as |a*c - shot|, a dark line round
    # every edge. Drawn on black (B = a*c) and on white, white - black is what stays
    # uncovered, so the result is shot*(1-a) + |shot*a - B|.
    def joined(top: str, bottom: str, mode: str) -> str:
        return f"[{name}_{top}][{name}_{bottom}]blend=all_mode={mode}:shortest=1"

    return ";".join(
        [
            f"[{name}_draw]split=2[{name}_to_black][{name}_to_white]",
            (
                f"[{name}_to_black]{_filled('black')},{chain},format=gbrp,"
                f"split=2[{name}_black][{name}_black_again]"
            ),
            (
                f"[{name}_to_white]{_filled('white')},{chain_on_white},format=gbrp"
                f"[{name}_white]"
            ),
            f"{joined('white', 'black', 'subtract')}[{name}_uncovered]",
            f"[{base}]split=2[{name}_shot][{name}_shot_again]",
            (
                f"{joined('shot', 'uncovered', 'multiply')},"
                f"split=2[{name}_left][{name}_left_again]"
            ),
            f"{joined('shot_again', 'left', 'subtract')}[{name}_covered]",
            f"{joined('covered', 'black_again', 'difference')}[{name}_inverted]",
            joined("inverted", "left_again", "addition"),
        ]
    )


def _blend_only(on: Canvas, chain: str, blend: Blend, chain_on_white: str) -> str:
    name = on.instance
    drawn = blended(name, chain, blend, f"{name}_keep", chain_on_white=chain_on_white)
    return f"split=2[{name}_keep][{name}_draw];{drawn}"


def _shown_part(on: Canvas, first_frame: int) -> str:
    shown = shown_frames(on)
    start = shown.start - first_frame
    return (
        f"trim=start_frame={start}:end_frame={start + len(shown)},"
        f"{on_reel_time(on, shown)}"
    )


def _mask_on_reel(on: Canvas, mask: Mask) -> str:
    covered = covered_frames(on)
    return (
        f"{matte_frames(mask, (on.width, on.height), on.fps, len(covered), on.cache, on.instance)},"
        f"{_shown_part(on, covered.start)}"
    )


STAND_IN_HALF_WIDTH, STAND_IN_HALF_HEIGHT = 0.25, 0.2


def _stand_in_ellipse(on: Canvas, thing: SoftObject) -> str:
    x, y = thing.at
    across = f"(X/W-{x})/{STAND_IN_HALF_WIDTH}"
    down = f"(Y/H-{y})/{STAND_IN_HALF_HEIGHT}"
    ellipse = f"255*lte(hypot({across},{down}),1)"
    return (
        f"color=black:s={on.width}x{on.height}:r={on.fps},trim=end_frame=1,format=gray,"
        f"geq=lum='{ellipse}',{looped_still(on.fps)},trim=end_frame={on.shot_frames}"
    )


def _object_on_reel(on: Canvas, thing: EffectObject) -> str:
    drawn = on.matte_of(thing) if on.matte_of else _stand_in_ellipse(on, thing)
    inverted = ",negate" if thing.invert else ""
    return f"{drawn}{inverted},{_shown_part(on, on.shot_first_frame)}"


def _shown_where(on: Canvas, mask: Mask | None, thing: EffectObject | None) -> str:
    mattes = []
    if mask:
        mattes.append(_mask_on_reel(on, mask))
    if thing:
        mattes.append(_object_on_reel(on, thing))
    if len(mattes) == 1:
        return mattes[0]
    name = on.instance
    return (
        f"{mattes[0]}[{name}_mask];{mattes[1]}[{name}_object];"
        f"[{name}_mask][{name}_object]blend=all_mode=multiply"
    )


def _masked(
    on: Canvas, chain: str, matte: str, blend: Blend, chain_on_white: str
) -> str:
    name = on.instance
    copies = 2 if blend == "normal" else 3
    names = "".join(f"[{name}_{each}]" for each in ["keep", "draw", "base"][:copies])
    timed = (
        f"{blended(name, chain, blend, f'{name}_base', chain_on_white=chain_on_white)},"
        f"{_shown_part(on, on.shot_first_frame)}[{name}_timed]"
    )
    layer = f"[{name}_timed][{name}_matte]alphamerge,{just_before_each_frame(on)}[{name}_layer]"
    over = (
        f"[{name}_keep][{name}_layer]overlay=format=gbrp:eof_action=pass:repeatlast=0"
    )
    return f"split={copies}{names};{timed};{matte}[{name}_matte];{layer};{over}"


def behind_the_object(on: Canvas, chain: str, thing: SoftObject) -> str:
    everywhere_else = EffectObject.model_validate(thing.model_dump() | {"invert": True})
    matte = _object_on_reel(on, everywhere_else)
    return _masked(on, chain, matte, "normal", chain_on_white="")


def _joined(
    on: Canvas,
    chain: str,
    mask: Mask | None,
    blend: Blend,
    thing: EffectObject | None,
    chain_on_white: str,
) -> str:
    if not touches(on):
        return chain
    if mask or thing:
        where = _shown_where(on, mask, thing)
        return _masked(on, chain, where, blend, chain_on_white)
    if blend == "normal":
        return chain
    return _blend_only(on, chain, blend, chain_on_white)


def filters(use: Use, on: Canvas) -> str:
    found = find(use.effect)
    return str(found.make(on, **dict(found.settings.model_validate(use.settings))))


def frames_between(start: Seconds, end: Seconds, fps: float) -> range:
    return range(frame_at(start, fps), frame_at(end, fps))


def run_up_of(use: Use, fps: float) -> int | None:
    return _frames_by_trait("run_up", use, fps)


def frames_read_after(use: Use, fps: float) -> int:
    return _frames_by_trait("reads_after", use, fps) or 0


def _frames_by_trait(trait: str, use: Use, fps: float) -> int | None:
    tool = find(use.effect)
    counted = tool.extra.get(trait)
    if not counted:
        return 0
    frames: int | None = counted(tool.settings.model_validate(use.settings), fps)
    return frames


def no_part_begins_inside(settings: BaseModel, fps: float) -> None:
    return None


def needs_reel_time(use: Use) -> bool:
    traits = find(use.effect).extra
    return bool(traits.get("needs_reel_time") or traits.get("by_reel_frame"))


def covered_frames(on: Canvas) -> range:
    return frames_between(on.start, on.end, on.fps)


def held_frames(on: Canvas, motion_fps: int) -> list[int]:
    return held(covered_frames(on), on.fps, motion_fps)


def held(covered: range, fps: float, motion_fps: int) -> list[int]:
    if not 0 < motion_fps < fps or not covered:
        return list(covered)
    pictures_a_frame = motion_fps / fps
    held = [
        covered.start
        + math.ceil(
            math.floor(number * pictures_a_frame + FLOAT_NOISE) / pictures_a_frame
            - FLOAT_NOISE
        )
        for number in range(len(covered))
    ]
    return [*held[:-1], covered[-1]]


def touches(on: Canvas) -> bool:
    return bool(shown_frames(on))


def shown_at(frames: range, fps: float) -> str:
    first, stop = ((edge - 0.5) / fps for edge in (frames.start, frames.stop))
    return f"gte(t,{first:.6f})*lt(t,{stop:.6f})"


def enabled_on(frames: range, fps: float) -> str:
    return f"enable='{shown_at(frames, fps)}'"


def inside_on_reel(frames: range, fps: float) -> str:
    first, stop = frames.start - 0.5, frames.stop - 0.5
    return f"gte(T*{fps},{first})*lt(T*{fps},{stop})"


def overlap(one: range, other: range) -> range:
    first = max(one.start, other.start)
    return range(first, max(first, min(one.stop, other.stop)))


def _with_room(frames: range) -> range:
    return range(frames.start - 2, frames.stop + 2)


# ffmpeg 6.1 judges `enable` of a two-input filter at the time of the last frame read from
# any input, so it only saves time and the pixels themselves set the edges
def enabled_around(frames: range, fps: float) -> str:
    return enabled_on(_with_room(frames), fps)


def covered_near_the_shot(on: Canvas) -> range:
    return overlap(covered_frames(on), _with_room(on.shot))


def enabled_while_covered(on: Canvas) -> str:
    return enabled_on(covered_near_the_shot(on), on.fps)


def shown_frames(on: Canvas) -> range:
    return overlap(covered_frames(on), on.shot)


def rest_of(share: Moving) -> Moving:
    if isinstance(share, list):
        return [key.model_copy(update={"value": 1 - key.value}) for key in share]
    return 1 - share


def blend_sends_and_filter(
    on: Canvas, mode: str, strength: Moving, options: str = ""
) -> tuple[str, str]:
    name = f"blend@{on.instance}"
    sent = sendcmd_prefix(strength, on.fps, shown_frames(on), name, OPACITIES, UNIT)
    mix = f"{name}=all_mode={mode}:all_opacity={first_value(strength):.6f}{options}"
    return sent, mix


HELD_PICTURE = "loop=loop=-1:size=1"


def looped_still(fps: float) -> str:
    return f"{HELD_PICTURE},{FINE_TIME_BASE},setpts=N/({fps:.6f}*TB)"


STATED_SIZE = re.compile(r"crop=(\d+):(\d+):0:0")


def stating_its_size_for_the_memory_count(width: int, height: int) -> str:
    return f"crop={width}:{height}:0:0"


def on_reel_time(on: Canvas, shown: range) -> str:
    return f"{FINE_TIME_BASE},setpts=(N+{shown.start})/{on.fps}/TB"


def timed_as_in_the_whole_shot(chain: str, frames_before: int, fps: float) -> str:
    if not frames_before:
        return chain
    frames = f"round({frames_before}/{fps}/TB)"
    return f"setpts=PTS+{frames},{chain},setpts=PTS-{frames}"


def only_on_frames(on: Canvas, frames: range, name: str, chain: str) -> str:
    first, stop = frames.start - on.shot.start, frames.stop - on.shot.start
    spans = {
        "before": (0, first),
        "during": (first, stop),
        "after": (stop, len(on.shot)),
    }
    parts = {part: span for part, span in spans.items() if span[0] < span[1]}
    if list(parts) == ["during"]:
        return chain
    split = "".join(f"[{name}_{part}]" for part in parts)
    graph = [f"format=gbrp,split={len(parts)}{split}"]
    for part, (start, end) in parts.items():
        until = "" if part == "after" else f":end_frame={end}"
        trimmed = f"[{name}_{part}]trim=start_frame={start}{until}"
        if part != "during":
            graph.append(f"{trimmed}[{name}_{part}_done]")
            continue
        graph.append(f"{trimmed},{chain}[{name}_during_done]")
    done = "".join(f"[{name}_{part}_done]" for part in parts)
    # concat leaves the frame rate unset, and xfade and the encoder read it.
    rejoined = f"concat=n={len(parts)}:v=1:a=0,{on_reel_time(on, on.shot)}"
    graph.append(f"{done}{rejoined},fps={on.fps}:eof_action=pass")
    return ";".join(graph)


def just_before_each_frame(on: Canvas) -> str:
    return f"setpts=PTS-{0.01 / on.fps:.9f}/TB"


def over_the_shot(layer: str, label: str, mix: str) -> str:
    return f"null[shot];{layer}[{label}];[shot][{label}]{mix}"


def screened_plane(on: Canvas, size: tuple[int, int], pixels: str, label: str) -> str:
    width, height = size
    drawn = (
        f"color=c=black:s={width}x{height}:r={on.fps},format=gbrp"
        f",{on_reel_time(on, shown_frames(on))}"
        f",geq={pixels}"
        f",scale={on.width}:{on.height}:flags=bilinear"
        f",{just_before_each_frame(on)}"
    )
    enabled = enabled_while_covered(on)
    mix = f"blend=all_mode=screen:shortest=1:eof_action=pass:{enabled}"
    return over_the_shot(drawn, label, mix)


def screened_layer(on: Canvas, made: Path, label: str) -> str:
    enlarged = f",scale={on.width}:{on.height}:flags=bilinear"
    layer = layer_source(on, made, enlarged, pixels="gbrp")
    mix = "blend=all_mode=screen:eof_action=pass:repeatlast=0"
    return over_the_shot(layer, label, mix)


LAYER_MIX = "overlay=format=gbrp:eof_action=pass:repeatlast=0"


def tinted_on_reel(
    on: Canvas, label: str, colour: str | list[ColourKey], strength: Moving = 1
) -> str:
    shown = shown_frames(on)
    channels_on = channels_on_frames(colour, on.fps, shown)
    strength_on = on_frames(strength, on.fps, UNIT)

    def gains(frame: int) -> dict[str, float]:
        red, green, blue = (level / 255 for level in channels_on(frame))
        return {"rr": red, "gg": green, "bb": blue, "aa": strength_on(frame)}

    name = f"colorchannelmixer@{on.instance}_{label}"
    first = ":".join(f"{gain}={at:.6f}" for gain, at in gains(shown.start).items())
    script = sendcmd_script(shown, on.fps, name, gains)
    return f"lutrgb=r=255:g=255:b=255,sendcmd=c='{script}',{name}={first}"


def coloured_on_reel(on: Canvas, label: str, colour: str | list[ColourKey]) -> str:
    red_as_alpha = ",colorchannelmixer=aa=0:ar=1"
    if isinstance(colour, list):
        return f"{red_as_alpha},{tinted_on_reel(on, label, colour)}"
    red, green, blue = colour_channels(colour)
    return f"{red_as_alpha},lutrgb=r={red}:g={green}:b={blue}"


def layer_source(
    on: Canvas, made: Path, recolour: str = "", repeats: int = 0, pixels: str = "gbrap"
) -> str:
    shown, covered = shown_frames(on), covered_frames(on)
    start, stop = shown.start - covered.start, shown.stop - covered.start
    looped = f",loop=loop={repeats}:size=1" if repeats else ""
    return (
        f"{colours.movie_filter(made)}{looped},trim=start_frame={start}:end_frame={stop}"
        f",format={pixels},{on_reel_time(on, shown)}{recolour}"
        f",{just_before_each_frame(on)}"
    )


# geq works out its expression for every pixel, so sharp shapes are drawn on strips one pixel thin.
def _strip(on: Canvas, covers: str, size: str, frames: int) -> str:
    return (
        f"color=c=black:s={size}:r={on.fps},trim=end_frame={frames},format=gray"
        f",{on_reel_time(on, shown_frames(on))}"
        f",geq=lum='255*({covers})+0.5',scale={on.width}:{on.height}:flags=neighbor"
    )


class CrossedStrips(NamedTuple):
    across: str
    down: str


def crossed_strips_over_shot(
    on: Canvas, crossed: list[CrossedStrips], colour: str | list[ColourKey], label: str
) -> str:
    shown = shown_frames(on)
    if not shown:
        return "null"
    chains = ["null[shot]"]
    for number, (across, down) in enumerate(crossed):
        name = f"{label}{number}"
        chains += [
            f"{_strip(on, across, f'{on.width}x1', len(shown))}[{name}_across]",
            f"{_strip(on, down, f'1x{on.height}', len(shown))}[{name}_down]",
            f"[{name}_across][{name}_down]blend=all_mode=multiply[{name}]",
        ]
    matte = f"{label}0"
    for number in range(1, len(crossed)):
        joined = f"{label}_joined{number}"
        chains.append(f"[{matte}][{label}{number}]blend=all_mode=lighten[{joined}]")
        matte = joined
    red, green, blue = channel_expressions(colour, on.fps)
    chains += [
        (
            f"color=c=black:s=1x1:r={on.fps},trim=end_frame={len(shown)},format=gbrp"
            f",{on_reel_time(on, shown)},geq=r='{red}':g='{green}':b='{blue}'"
            f",scale={on.width}:{on.height}:flags=neighbor[{label}_colour]"
        ),
        f"[{label}_colour][{matte}]alphamerge,{just_before_each_frame(on)}[{label}_layer]",
        f"[shot][{label}_layer]{LAYER_MIX}",
    ]
    return ";".join(chains)


def layers_over_shot(
    on: Canvas, layers: list[tuple[Path, str, str]], repeats: int = 0
) -> str:
    sources = [
        f"{layer_source(on, made, recolour, repeats)}[{label}]"
        for made, label, recolour in layers
    ]
    labels = [label for _, label, _ in layers]
    return ";".join(["null[shot]", *sources, *overlaid("shot", labels)])


def overlaid(under: str, labels: list[str]) -> list[str]:
    chains = []
    for number, label in enumerate(labels, 1):
        out = "" if number == len(labels) else f"[{label}_over]"
        chains.append(f"[{under}][{label}]{LAYER_MIX}{out}")
        under = f"{label}_over"
    return chains


def layer_over_shot(
    on: Canvas, made: Path, label: str, recolour: str = "", repeats: int = 0
) -> str:
    return layers_over_shot(on, [(made, label, recolour)], repeats)
