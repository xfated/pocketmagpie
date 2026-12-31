import math
import re
from decimal import ROUND_HALF_UP, Decimal
from itertools import pairwise
from pathlib import Path
from typing import Annotated, Any, Literal, cast, get_args

import regex
from pydantic import AfterValidator, Field

from pocketmagpie import tilt
from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    Colour,
    KeyedColour,
    MotionFps,
    colour_on_frames,
    covered_frames,
    effect,
    held_frames,
    layer_over_shot,
    refuse_blur_of_held_pictures,
    shown_frames,
)
from pocketmagpie.effects.glass import LIGHT
from pocketmagpie.effects.glass import over_shot as glass_over_shot
from pocketmagpie.keys import (
    EASES_LISTED,
    TURN,
    Ease,
    Key,
    Keyed,
    Settle,
    ease_rises,
    on_frames,
)
from pocketmagpie.layers import text as drawing
from pocketmagpie.order import Seed
from pocketmagpie.rolling import (
    ROLL_HELP,
    Roll,
    refuse_bad_roll,
    refuse_flicker,
    rolling_pieces,
    rolling_seconds,
    values_for,
)
from pocketmagpie.state import Seconds, UserError

Alignment = Literal["left", "middle", "right"]
Piece = Literal["all", "line", "word", "letter"]
OldEase = Literal["none", "power1", "power2", "power3", "power4"]
Order = Literal["forward", "backward", "random", "middle", "edges"]
Reveal = Literal["none", "up", "down", "left", "right"]
PlateFor = Literal["all", "line"]
Side = Literal["left", "right", "top", "bottom", "middle"]
Thousands = Literal["", ",", ".", " "]
NumberAs = Literal["plain", "clock"]
Part = Annotated[float, Field(ge=-2, le=2)]
Duration = Annotated[Seconds, Field(ge=0, le=60)]
Degrees = Annotated[float, Field(ge=-360, le=360)]
Blur = Annotated[float, Field(ge=0, le=0.1)]
Shutter = Annotated[float, Field(ge=0, le=1)]
Scale = Annotated[float, Field(ge=0, le=10)]
Tilt = Annotated[float | list[Key], TURN]
POSITION = Keyed(-2, 2)
KeyedPart = Annotated[float | list[Key], POSITION]
SPACING = Keyed(-0.5, 2)
LARGEST_NUMBER = 999_999_999_999
NUMBER = Keyed(-LARGEST_NUMBER, LARGEST_NUMBER)
Padding = Annotated[float, Field(ge=0, le=2)]
NUMBER_MARK = "{number}"
NO_BREAK_SPACE = "\u00a0"
SLACK = 1e-6
MOST_FONTS = 12
PAGE_SPACES = re.compile(
    "[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+"
)
INVISIBLE_CLUSTER = regex.compile(r"\p{Default_Ignorable_Code_Point}+")
GRAPHEME = regex.compile(r"\X")
# WCAG 2.3.1 allows at most three flashes in a second, so the tube blinks twice and stays on.
NEON_COMES_ON = ((0.18, 0.0), (0.3, 0.8), (0.55, 0.0), (0.7, 1.0), (1.0, 0.15))


def _some_words(words: str) -> str:
    if pieces_of(words, "letter") == 0:
        raise ValueError("words are only spaces or invisible characters")
    return words


def _page_frame(time: Seconds, fps: float) -> int:
    return math.floor(time * fps + 0.5)


def _drawable(name: str) -> str:
    try:
        drawing.font_face_source(name)
    except UserError as error:
        raise ValueError(str(error)) from None
    return name


Words = Annotated[
    str,
    Field(min_length=1, max_length=500, description="Use \\n for a new line."),
    AfterValidator(_some_words),
]
Font = Annotated[
    str,
    Field(description="From the font set or installed on this Mac: pmag fonts."),
    AfterValidator(_drawable),
]
Size = Annotated[float, Field(gt=0, le=1, description="Part of the video's height.")]
Wrap = Annotated[
    float, Field(gt=0, le=1, description="Widest line, part of the width.")
]
Align = Annotated[Alignment, Field(description="Of the lines.")]
Spacing = Annotated[
    float,
    Field(
        ge=SPACING.low, le=SPACING.high, description="Between letters, part of size."
    ),
]


def _split_as_the_page_does(words: str) -> list[str]:
    return [word for word in PAGE_SPACES.split(words) if word]


def _letters_of(word: str) -> list[str]:
    return [
        cluster
        for cluster in GRAPHEME.findall(word)
        if not INVISIBLE_CLUSTER.fullmatch(cluster)
    ]


def _piece_texts(words: str, piece: Piece) -> list[str]:
    lines = [_split_as_the_page_does(line) for line in words.split("\n")]
    every_word = [word for line in lines for word in line]
    return {
        "all": ["\n".join(" ".join(line) for line in lines)],
        "line": [" ".join(line) for line in lines],
        "word": every_word,
        "letter": [letter for word in every_word for letter in _letters_of(word)],
    }[piece]


def pieces_of(words: str, piece: Piece) -> int:
    return len(_piece_texts(words, piece))


def _roll_of(settings: dict[str, Any]) -> Roll | None:
    roll = settings.get("roll")
    return None if roll is None else Roll.model_validate(roll)


def _arriving_pieces(settings: dict[str, Any]) -> int:
    texts = _piece_texts(settings["words"], settings["piece"])
    roll = _roll_of(settings)
    return len(texts) if roll is None else len(rolling_pieces(roll, texts))


def _refuse_clashing_roll(settings: dict[str, Any]) -> None:
    roll = _roll_of(settings)
    if roll is None:
        return
    at_rest = {
        "from_x": 0,
        "from_y": 0,
        "from_scale": 1,
        "from_turn": 0,
        "from_blur": 0,
    }
    used = {
        "number": settings["number"] is not None,
        "curve": settings["curve"] != 0,
        "fonts": bool(settings["fonts"]),
        "one_at_a_time": settings["one_at_a_time"],
        "reveal_in": settings["reveal_in"] != "none",
        "in_time": settings["in_time"] > 0,
        "trail": settings["trail"] > 0,
        **{name: settings[name] != rest for name, rest in at_rest.items()},
        "keyed spacing": isinstance(settings["spacing"], list),
        **{name: bool(settings[name]) for name in drawing.TILTING},
    }
    if clashing := ", ".join(name for name, is_used in used.items() if is_used):
        raise UserError(
            f"roll can't be used with {clashing}. Fix: leave {clashing} out, or leave roll out"
        )
    if isinstance(roll.through, list) and settings["plate"] is not None:
        raise UserError(
            "A plate would not fit the wider values of a list. Fix: leave plate out"
        )
    refuse_bad_roll(
        roll, settings["piece"], _piece_texts(settings["words"], settings["piece"])
    )


def _refuse_clashing_reveal(settings: dict[str, Any]) -> None:
    for way, time, edge_movers in (
        (
            "reveal_in",
            "in_time",
            {"from_scale": 1, "from_turn": 0, "from_tilt_x": 0, "from_tilt_y": 0},
        ),
        (
            "reveal_out",
            "out_time",
            {"to_scale": 1, "to_turn": 0, "to_tilt_x": 0, "to_tilt_y": 0},
        ),
    ):
        if settings[way] == "none":
            continue
        if settings["curve"] != 0:
            raise UserError(f"{way} can't follow a curve. Fix: leave curve at 0")
        if settings[time] == 0:
            raise UserError(f"{way} needs {time}. Fix: set {time} above 0")
        for name, unmoved in edge_movers.items():
            if settings[name] != unmoved:
                raise UserError(
                    f"{way} cuts at the edge of the piece's box, which {name} would "
                    f"move. Fix: {way} or {name}, not both"
                )


def _refuse_clashing_hollow(settings: dict[str, Any]) -> None:
    if settings["fill"]:
        return
    if settings["outline"] == 0:
        raise UserError("fill false draws only the outline. Fix: set outline above 0")
    if settings["colour_to"] is not None:
        raise UserError(
            "fill false has no fill for colour_to. Fix: leave colour_to out"
        )


def _refuse_clashing_number(settings: dict[str, Any]) -> None:
    if settings["number"] is None:
        return
    if NUMBER_MARK not in settings["words"]:
        raise UserError(f"number replaces {NUMBER_MARK}. Fix: put it in the words")
    if settings["piece"] == "letter":
        raise UserError("number can't arrive letter by letter. Fix: another piece")
    if settings["curve"] != 0:
        raise UserError("number can't follow a curve. Fix: leave curve at 0")


def _refuse_clashing_glass(settings: dict[str, Any]) -> None:
    if settings["glass"] and settings["plate"] is not None:
        raise UserError(
            "A plate would hide the shot behind the glass. Fix: plate or glass, not both"
        )


def _refuse_clashing_pieces(settings: dict[str, Any]) -> None:
    times = settings["times"]
    pieces = _arriving_pieces(settings)
    has = "has" if _roll_of(settings) is None else "rolls"
    if times is not None:
        if len(times) != pieces:
            raise UserError(
                f"The text {has} {pieces} pieces and times has {len(times)} times. "
                "Fix: give one time for each piece"
            )
        if any(later <= earlier for earlier, later in pairwise(times)):
            raise UserError("times must be increasing, one after the other")
        if settings["gap"] != 0 or settings["order"] != "forward":
            raise UserError(
                "times replaces gap and order. Fix: leave gap at 0 and order at forward"
            )
    if settings["one_at_a_time"] and pieces == 1:
        raise UserError(
            "one_at_a_time has nothing to swap in a single piece. "
            "Fix: set piece to line, word or letter"
        )


def _refuse_clashing_neon(settings: dict[str, Any]) -> None:
    if settings["neon"] is None:
        return
    drawn_otherwise = {
        "glass": settings["glass"],
        "colour_to": settings["colour_to"] is not None,
        "outline": settings["outline"] > 0,
        "shadow": settings["shadow"] > 0,
        "depth": settings["depth"] > 0,
        "fill": not settings["fill"],
    }
    if clashing := [name for name, clashes in drawn_otherwise.items() if clashes]:
        raise UserError(
            "neon draws its own edge and glow, so it can't be used with "
            f"{', '.join(clashing)}. Fix: leave {', '.join(clashing)} out"
        )


def refuse_clashing_settings(settings: dict[str, Any]) -> None:
    refuse_blur_of_held_pictures(settings["motion_blur"], settings["motion_fps"])
    _refuse_clashing_glass(settings)
    _refuse_clashing_neon(settings)
    _refuse_clashing_roll(settings)
    _refuse_clashing_reveal(settings)
    _refuse_clashing_hollow(settings)
    _refuse_clashing_number(settings)
    if settings["delay"] > 0 and settings["times"] is not None:
        raise UserError("times replaces delay. Fix: add the delay to each time")
    if settings["plate"] is not None and settings["curve"] != 0:
        raise UserError("A curve has no box for a plate. Fix: leave curve at 0")
    _refuse_clashing_pieces(settings)


# A guess that needs no font: most letters are narrower than this part of the size. CJK ones are 1,
# and the room left before the viewer covers them.
LETTER_WIDTH = 0.8
# The line-height of text.html.
LINE_HEIGHT = 1.2


def _text_and_piece_boxes_guessed_without_the_font(
    on: Canvas, settings: dict[str, Any]
) -> tuple[tuple[float, float], ...]:
    size = settings["size"] * on.height
    letter = size * (LETTER_WIDTH + max(0, _largest(settings["spacing"])))
    never_wraps = isinstance(settings["spacing"], list)
    widest = math.inf if never_wraps else settings["wrap"] * on.width
    lines = [_split_as_the_page_does(line) for line in settings["words"].split("\n")]
    longest_word = (
        max(len(_letters_of(word)) for line in lines for word in line) * letter
    )
    line_widths = [len(" ".join(line)) * letter for line in lines]
    wrapped = sum(max(1, math.ceil(width / widest)) for width in line_widths)
    width = max(longest_word, min(max(line_widths), widest))
    text_box = (width, wrapped * LINE_HEIGHT * size)
    piece_box = {
        "all": text_box,
        "line": (width, LINE_HEIGHT * size),
        "word": (longest_word, LINE_HEIGHT * size),
        "letter": (letter, LINE_HEIGHT * size),
    }[settings["piece"]]
    return text_box, piece_box


def _largest(value: float | list[Key]) -> float:
    return max(key.value for key in value) if isinstance(value, list) else value


def _widest_sine(degrees: float) -> float:
    return 1 if abs(degrees) >= 90 else math.sin(math.radians(abs(degrees)))


def _progress_reached(ease: Ease | OldEase) -> tuple[float, float]:
    return 0, 1 + ease.settle if isinstance(ease, Settle) else 1


def _shares_of_each_way_reached(
    settings: dict[str, Any],
) -> dict[str, tuple[float, float]]:
    low, high = _progress_reached(settings["ease"])
    coming = (1 - high, 1 - low)
    leaving = _leaving_ease(settings)
    gone = coming if leaving is None else _progress_reached(leaving)
    return {"from": coming, "to": gone}


def _refuse_passing_the_viewer(on: Canvas, settings: dict[str, Any]) -> None:
    moving = {"from": _arriving_time(settings), "to": settings["out_time"]}
    ways = [way for way, time in moving.items() if time]
    shares = _shares_of_each_way_reached(settings)
    furthest = {way: max(map(abs, shares[way])) for way in ways}
    scales = (
        1 + share * (settings[f"{way}_scale"] - 1)
        for way in ways
        for share in shares[way]
    )
    scale = max([1, *scales])
    own_x, own_y = (
        max(
            [0]
            + [
                _widest_sine(furthest[way] * settings[f"{way}_tilt_{axis}"])
                for way in ways
            ]
        )
        for axis in "xy"
    )
    move_x, move_y = (
        max([0, *(furthest[way] * abs(settings[f"{way}_{axis}"]) for way in ways)])
        for axis in "xy"
    )
    (width, height), (piece_width, piece_height) = (
        _text_and_piece_boxes_guessed_without_the_font(on, settings)
    )
    thickness = settings["depth"] * settings["size"] * on.height
    covered = covered_frames(on)
    tilt_x, tilt_y = (
        on_frames(settings[name], on.fps, TURN) for name in ("tilt_x", "tilt_y")
    )
    for frame in covered:
        turned = tilt.axes(tilt_x(frame), tilt_y(frame))
        across_sine, down_sine = abs(turned.right[2]), abs(turned.down[2])
        towards = (
            (width - piece_width + 2 * move_x * on.width) / 2 * across_sine
            + (height - piece_height + 2 * move_y * on.height) / 2 * down_sine
            + scale * piece_width / 2 * min(1, across_sine + own_y)
            + scale * piece_height / 2 * min(1, down_sine + own_x)
            + scale * thickness * max(0, -turned.normal[2])
        )
        tilt.refuse_near_viewer(
            towards,
            settings["perspective"] * on.height,
            "text",
            "a larger perspective, smaller words or a smaller tilt",
        )


def _refuse_bad_plate_timing(settings: dict[str, Any], available: Seconds) -> None:
    needed = sum(settings[name] for name in ("plate_delay", "plate_in", "plate_out"))
    if settings["plate"] is not None and needed > available + SLACK:
        raise UserError(
            f"plate_delay, plate_in and plate_out need {needed:.2f} s, and the effect has "
            f"{available:.2f} s. Fix: make the effect longer, or these times shorter"
        )


def _refuse_neon_that_never_stays_lit(
    settings: dict[str, Any], available: Seconds
) -> None:
    out_time, delay = settings["out_time"], settings["delay"]
    leaves = available - (out_time + delay if out_time > 0 else 0)
    needed = delay + settings["neon_start"]
    if settings["neon"] is not None and needed > leaves + SLACK:
        raise UserError(
            f"The neon stays lit only after delay and neon_start, {needed:.2f} s, and "
            f"the words are whole for {leaves:.2f} s. Fix: make the effect longer, or "
            "neon_start shorter"
        )


def _arriving_time(settings: dict[str, Any]) -> Seconds:
    if roll := _roll_of(settings):
        return rolling_seconds(roll)
    return float(settings["in_time"] + settings["trail"])


def _refuse_bad_timing(settings: dict[str, Any], fps: float, frames: int) -> None:
    roll = _roll_of(settings)
    if roll:
        refuse_flicker(roll, min(fps, settings["motion_fps"] or fps))
    pieces = _arriving_pieces(settings)
    arrivals = _starts(settings, pieces)
    arriving, out_time = _arriving_time(settings), settings["out_time"]
    parts_of_arriving = "in_time + trail" if settings["trail"] else "in_time"
    if roll:
        parts_of_arriving = "roll"
    if settings["one_at_a_time"]:
        for n, (earlier, later) in enumerate(pairwise(arrivals)):
            whole_frames = _page_frame(later, fps) - _page_frame(earlier, fps)
            if whole_frames < 1 or later - earlier < arriving + out_time - SLACK:
                raise UserError(
                    f"With one_at_a_time each piece must arrive and leave before the "
                    f"next: the step from arrival {n + 1} to {n + 2} is "
                    f"{later - earlier:.2f} s, and it needs {parts_of_arriving} + "
                    f"out_time ({arriving + out_time:.2f} s) and at least one frame. "
                    f"Fix: a longer step, or shorter {parts_of_arriving} and out_time"
                )
    delays = settings["delay"] * (2 if out_time > 0 else 1)
    needed = delays + arrivals[-1] + arriving + out_time
    available = (frames - 1) / fps
    _refuse_bad_plate_timing(settings, available)
    _refuse_neon_that_never_stays_lit(settings, available)
    if needed > available + SLACK:
        raise UserError(
            f"The text is too long for its time: its {pieces} pieces need "
            f"{needed:.2f} s from the last arrival, delay, {parts_of_arriving} and "
            "out_time, and the "
            f"effect has {available:.2f} s. Fix: make the effect longer, or these "
            "times shorter"
        )


def pieces_have_time(settings: dict[str, Any], fps: float, frames: int) -> bool:
    try:
        _refuse_bad_timing(settings, fps, frames)
    except UserError:
        return False
    return True


DRAWN_AS_OLD_EASE: dict[str, str] = {
    **{old: old for old in get_args(OldEase)},
    "linear": "none",
    "cubic-out": "power2",
}


def _page_ease(ease: Ease | OldEase) -> str | list[float]:
    if isinstance(ease, str) and ease in DRAWN_AS_OLD_EASE:
        return DRAWN_AS_OLD_EASE[ease]
    return ease_rises(cast(Ease, ease))


def _leaving_ease(settings: dict[str, Any]) -> Ease | OldEase | None:
    if settings["out_ease"] is None and isinstance(settings["ease"], Settle):
        return "cubic-in"
    return cast(Ease | OldEase | None, settings["out_ease"])


def _with_page_eases(settings: dict[str, Any]) -> dict[str, Any]:
    leaving = _leaving_ease(settings)
    page = {
        **settings,
        "ease": _page_ease(settings["ease"]),
        "out_ease": None if leaving is None else _page_ease(leaving),
    }
    if isinstance(settings["ease"], Settle):
        page["fade_in_without_swing"] = True
    if isinstance(leaving, Settle):
        page["fade_out_without_swing"] = True
    return page


def _starts(settings: dict[str, Any], pieces: int) -> list[float]:
    if settings["times"] is not None:
        return list(settings["times"])
    return [n * settings["gap"] for n in range(pieces)]


def _rounded(value: float, decimals: int) -> Decimal:
    without_float_noise = Decimal(str(round(value, 9)))
    return without_float_noise.quantize(Decimal(1).scaleb(-decimals), ROUND_HALF_UP)


def _padded(whole: int, digits: int, thousands: Thousands) -> str:
    between = NO_BREAK_SPACE if thousands == " " else thousands
    return re.sub(r"(?<=\d)(?=(?:\d{3})+$)", between, str(whole).zfill(digits))


def _clock(whole_seconds: int, digits: int) -> str:
    minutes, seconds = divmod(whole_seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{str(hours).zfill(digits)}:{minutes:02d}:{seconds:02d}"
    return f"{str(minutes).zfill(digits)}:{seconds:02d}"


def _written(value: float, settings: dict[str, Any]) -> str:
    rounded = _rounded(value, settings["decimals"])
    sign = "-" if rounded < 0 else ""
    whole, _, fraction = f"{abs(rounded):f}".partition(".")
    if settings["number_as"] == "clock":
        shown = _clock(int(whole), settings["digits"])
    else:
        shown = _padded(int(whole), settings["digits"], settings["thousands"])
    return sign + shown + (f".{fraction}" if fraction else "")


def _on_covered_frames(
    value: float | list[Key], bounds: Keyed, on: Canvas
) -> list[float]:
    at = on_frames(value, on.fps, bounds)
    return [at(frame) for frame in covered_frames(on)]


def _neon_light(settings: dict[str, Any], seconds: Seconds) -> float:
    since = seconds - settings["delay"] + SLACK
    if since < 0:
        return 0
    if since >= settings["neon_start"]:
        return 1
    share = since / settings["neon_start"]
    return next(light for until, light in NEON_COMES_ON if share < until)


def _for_the_page(settings: dict[str, Any]) -> dict[str, Any]:
    page = {
        name: value
        for name, value in settings.items()
        if not name.startswith("glass") and name != "roll"
    }
    if settings["glass"]:
        page["shadow"] = 0
    if roll := _roll_of(settings):
        texts = _piece_texts(settings["words"], settings["piece"])
        page["roll"] = roll.model_dump(mode="json")
        page["rolling"] = rolling_pieces(roll, texts)
        page["values"] = values_for(roll, texts, settings["seed"])
    return page


def layer_settings(settings: dict[str, Any], on: Canvas) -> dict[str, Any]:
    covered = covered_frames(on)
    made = _for_the_page(settings)
    del made["number"]
    keyed = {
        "x": POSITION,
        "y": POSITION,
        "spacing": SPACING,
        "tilt_x": TURN,
        "tilt_y": TURN,
    }
    for name, bounds in keyed.items():
        if isinstance(settings[name], list):
            made[name] = _on_covered_frames(settings[name], bounds, on)
    if isinstance(settings["colour"], list):
        made["colour"] = colour_on_frames(settings["colour"], on.fps, covered)
    if settings["neon"]:
        made["neon_lights"] = [
            _neon_light(settings, frame / on.fps) for frame in range(len(covered))
        ]
    if settings["number"] is not None:
        counted = _on_covered_frames(settings["number"], NUMBER, on)
        made["numbers"] = [_written(value, settings) for value in counted]
    if settings["motion_fps"]:
        held = held_frames(on, settings["motion_fps"])
        made["held"] = [frame - covered.start for frame in held]
    return _with_page_eases(made)


def layer_without_keys(
    settings: dict[str, Any],
    size: tuple[int, int],
    fps: float,
    frames: int,
    cache: Path,
) -> Path:
    _refuse_bad_timing(settings, fps, frames)
    page = _with_page_eases(_for_the_page(settings))
    return drawing.layer(page, size, fps, frames, cache)


@effect(
    examples=[
        {"words": "Hello", "font": "Helvetica", "size": 0.08, "colour": "white"},
        {
            "words": "Slow down",
            "font": "Helvetica",
            "size": 0.08,
            "colour": "white",
            "piece": "word",
            "gap": 0.1,
            "in_time": 0.15,
            "from_y": 0.04,
        },
        {
            "words": "SHUFFLE",
            "font": "Helvetica",
            "size": 0.08,
            "colour": "white",
            "piece": "letter",
            "gap": 0.02,
            "in_time": 0.1,
            "order": "random",
            "seed": 3,
            "from_scale": 1.6,
        },
        {
            "words": "ARCH",
            "font": "Helvetica",
            "size": 0.1,
            "colour": "#ffd400",
            "piece": "letter",
            "gap": 0.03,
            "in_time": 0.1,
            "curve": 120,
            "outline": 0.04,
            "shadow": 0.6,
        },
        {
            "words": "SWING",
            "font": "Helvetica",
            "size": 0.1,
            "colour": "white",
            "tilt_y": 18,
            "depth": 0.3,
        },
        {
            "words": "OPEN",
            "font": "Helvetica",
            "size": 0.1,
            "colour": "white",
            "neon": "#ff2d78",
            "neon_start": 0.3,
        },
        {
            "words": "The end",
            "font": "Helvetica",
            "size": 0.07,
            "colour": "white",
            "y": 0.3,
            "in_time": 0.1,
            "out_time": 0.1,
            "from_y": 0.03,
            "to_y": -0.03,
        },
        {
            "words": "2026",
            "font": "Helvetica",
            "size": 0.1,
            "colour": "white",
            "piece": "letter",
            "roll": {"through": "digits", "count": 2, "each": 0.07, "land": 0.14},
        },
    ],
    draws=True,
    refuse_clashing_settings=refuse_clashing_settings,
)
def text(
    on: Canvas,
    words: Words,
    font: Font,
    size: Size,
    colour: Annotated[KeyedColour, Field(description=KEYED_COLOUR_HELP)],
    colour_to: Annotated[
        Colour | None,
        Field(
            description="A second colour: the fill runs from colour to this one "
            "across each piece (across each letter with a curve, and across the whole "
            "text with piece all). A keyed colour is the first stop. An outline is "
            "drawn over the fill, so it covers the fill's inner half: keep it thin."
        ),
    ] = None,
    gradient_angle: Annotated[
        Degrees,
        Field(
            description="CSS degrees of the gradient: 180 runs from colour at the "
            "top to colour_to at the bottom, 90 from the left to the right."
        ),
    ] = 180,
    fonts: Annotated[
        tuple[Annotated[str, AfterValidator(_drawable)], ...],
        Field(
            max_length=MOST_FONTS,
            description="Other fonts (pmag fonts): the text swaps through "
            "font and then these, one every font_every seconds, from the effect's start.",
        ),
    ] = (),
    font_every: Annotated[
        float, Field(gt=0, le=10, description="Seconds each font stays, with fonts.")
    ] = 0.1,
    x: Annotated[
        KeyedPart, Field(description="Middle of the text, part of the width.")
    ] = 0.5,
    y: Annotated[
        KeyedPart, Field(description="Middle of the text, part of the height.")
    ] = 0.5,
    wrap: Wrap = 0.9,
    align: Align = "middle",
    angle: Annotated[
        Degrees,
        Field(
            description="Degrees, clockwise, in the plane of the video. With a tilt "
            "it turns the tilted words afterwards."
        ),
    ] = 0,
    tilt_x: Annotated[
        Tilt,
        Field(
            description="Degrees the words turn round the level axis through their "
            "middle: positive leans the top away."
        ),
    ] = 0,
    tilt_y: Annotated[
        Tilt,
        Field(
            description="Degrees the words turn round the upright axis through their "
            "middle: positive brings the left edge nearer."
        ),
    ] = 0,
    perspective: Annotated[
        tilt.ViewerDistance,
        Field(
            description="The viewer's distance from the video in its heights, for "
            "tilt and depth. Smaller is stronger."
        ),
    ] = 1.5,
    depth: Annotated[
        float,
        Field(
            ge=0,
            le=1,
            description="Thickness of the letters, part of size. The sides show "
            "where the words are tilted, and faintly where they are off the middle "
            "of the video: straight on in the middle they are hidden.",
        ),
    ] = 0,
    depth_colour: Annotated[
        Colour | None,
        Field(
            description="Of the sides. Left out, a darker shade of colour, or of "
            "outline_colour where fill is false, and a lighter one where that is "
            "black or nearly."
        ),
    ] = None,
    curve: Annotated[
        Degrees,
        Field(
            description="Degrees of a circle that each line spans: 0 is straight, "
            "positive bows the middle up like an arch."
        ),
    ] = 0,
    spacing: Annotated[
        float | list[Key],
        SPACING,
        Field(
            description="Between letters, part of size. While keyed, lines break "
            "only at \\n and the text stays centred as it spreads."
        ),
    ] = 0,
    outline: Annotated[
        float, Field(ge=0, le=0.3, description="Width, part of size.")
    ] = 0,
    outline_colour: Annotated[Colour, Field(description="Of the outline.")] = "black",
    shadow: Annotated[
        float, Field(ge=0, le=1, description="Strength: 0 is none, 1 is solid.")
    ] = 0,
    shadow_x: Annotated[
        float, Field(ge=-0.2, le=0.2, description="Part of the height.")
    ] = 0,
    shadow_y: Annotated[
        float, Field(ge=-0.2, le=0.2, description="Part of the height.")
    ] = 0.02,
    shadow_blur: Annotated[
        Blur, Field(description="Of the shadow, part of the height.")
    ] = 0.01,
    shadow_colour: Annotated[Colour, Field(description="Of the shadow.")] = "black",
    piece: Annotated[
        Piece,
        Field(
            description="What arrives and leaves as one. A letter is what the "
            "browser counts as one character, so an emoji with a skin tone is one "
            "letter. Letters of joined scripts such as Arabic are drawn in their "
            "separate forms."
        ),
    ] = "all",
    gap: Annotated[Duration, Field(description="Seconds between pieces.")] = 0,
    times: Annotated[
        list[Duration] | None,
        Field(
            description="Seconds after the effect starts when each piece arrives, in "
            "reading order, one time per piece, increasing. Replaces gap and order, "
            "and the pieces leave together at the end."
        ),
    ] = None,
    one_at_a_time: Annotated[
        bool,
        Field(
            description="Each piece shows alone at the text's spot and leaves as the "
            "next one arrives. The last stays to the end. Needs a piece other than "
            "all, and each step between pieces at least in_time + out_time."
        ),
    ] = False,
    order: Annotated[
        Order,
        Field(
            description="Which piece arrives first: forward in reading order, "
            "backward from the last, random (see seed), middle from the centre "
            "outwards, edges from both ends inwards. They leave in the same order."
        ),
    ] = "forward",
    seed: Seed = 0,
    in_time: Annotated[
        Duration, Field(description="Seconds for a piece to arrive.")
    ] = 0,
    out_time: Annotated[
        Duration, Field(description="Seconds for a piece to leave.")
    ] = 0,
    fade: Annotated[bool, Field(description="Fade while arriving and leaving.")] = True,
    from_x: Annotated[
        Part, Field(description="Arrive from here, part of the width.")
    ] = 0,
    from_y: Annotated[
        Part, Field(description="Arrive from here, part of the height.")
    ] = 0,
    to_x: Annotated[Part, Field(description="Leave to here, part of the width.")] = 0,
    to_y: Annotated[Part, Field(description="Leave to here, part of the height.")] = 0,
    from_scale: Annotated[
        Scale,
        Field(
            description="Arrive at this size, 1 is its own. Each piece scales round "
            "its own middle: above 1 words or letters run into each other, below 1 "
            "the gaps between them open. With piece all the title scales as one."
        ),
    ] = 1,
    to_scale: Annotated[
        Scale,
        Field(
            description="Leave at this size, 1 is its own. Pieces scale as with from_scale."
        ),
    ] = 1,
    from_turn: Annotated[
        Degrees, Field(description="Arrive turning from here, degrees clockwise.")
    ] = 0,
    to_turn: Annotated[
        Degrees, Field(description="Leave turning to here, degrees clockwise.")
    ] = 0,
    from_tilt_x: Annotated[
        Degrees,
        Field(
            description="Each piece arrives tipping from here round its own level "
            "axis, signs as tilt_x: letters flip in. Not with reveal_in."
        ),
    ] = 0,
    from_tilt_y: Annotated[
        Degrees,
        Field(
            description="Each piece arrives swinging from here round its own upright "
            "axis, signs as tilt_y. Not with reveal_in."
        ),
    ] = 0,
    to_tilt_x: Annotated[
        Degrees,
        Field(
            description="Leave tipping to here, as from_tilt_x. Not with reveal_out."
        ),
    ] = 0,
    to_tilt_y: Annotated[
        Degrees,
        Field(
            description="Leave swinging to here, as from_tilt_y. Not with reveal_out."
        ),
    ] = 0,
    from_blur: Annotated[
        Blur, Field(description="Arrive from this blur, part of the height.")
    ] = 0,
    to_blur: Annotated[
        Blur, Field(description="Leave to this blur, part of the height.")
    ] = 0,
    ease: Annotated[
        Ease | OldEase,
        Field(
            description=f"How a piece arrives: {EASES_LISTED} It leaves with the "
            "mirror, or as out_ease says. The old none and power1 to power4 still "
            "work."
        ),
    ] = "cubic-out",
    out_ease: Annotated[
        Ease | OldEase | None,
        Field(
            description="How a piece leaves, as the progress of leaving: cubic-in "
            "starts slow and ends fast. Takes what ease takes. Left out, the mirror "
            "of ease, and cubic-in after an ease that settles."
        ),
    ] = None,
    trail: Annotated[
        Duration,
        Field(
            description="Seconds by which a piece's size, turn, tilt and blur start "
            "and end after its position as it arrives, so they follow through."
        ),
    ] = 0,
    reveal_in: Annotated[
        Reveal,
        Field(
            description="The way a piece moves as it comes out from behind the edge "
            "of its own box over in_time: up rises from below. fade false gives the "
            "clean masked look. Not with from_scale or from_turn."
        ),
    ] = "none",
    reveal_out: Annotated[
        Reveal,
        Field(
            description="The way a piece moves as it goes behind the edge of its own "
            "box over out_time. fade false gives the clean masked look. Not with "
            "to_scale or to_turn."
        ),
    ] = "none",
    fill: Annotated[
        bool,
        Field(
            description="false draws only the outline, outline wide in total, and "
            "the video shows through the letters."
        ),
    ] = True,
    delay: Annotated[
        Duration,
        Field(
            description="Seconds after the effect starts before the first piece. "
            "With out_time the words are gone this long before the effect ends."
        ),
    ] = 0,
    plate: Annotated[
        Colour | None,
        Field(
            description="A box of this colour behind the words that fits them. It "
            "moves and turns with x, y and angle, not with the pieces."
        ),
    ] = None,
    plate_for: Annotated[
        PlateFor, Field(description="One plate, or one for each \\n line.")
    ] = "all",
    plate_opacity: Annotated[float, Field(ge=0, le=1, description="1 is solid.")] = 1,
    plate_x: Annotated[
        Padding, Field(description="Room left and right of the words, part of size.")
    ] = 0.4,
    plate_y: Annotated[
        Padding, Field(description="Room above and below the words, part of size.")
    ] = 0.2,
    plate_corner: Annotated[
        Padding, Field(description="Radius of the corners, part of size.")
    ] = 0,
    plate_height: Annotated[
        float,
        Field(
            ge=0.01,
            le=1,
            description="The part of the plate that is drawn, from its bottom: 0.4 "
            "is a highlighter, 0.08 an underline.",
        ),
    ] = 1,
    plate_delay: Annotated[
        Duration,
        Field(
            description="Seconds after the effect starts before the plate starts to "
            "wipe on, so it can come after the words are read."
        ),
    ] = 0,
    plate_in: Annotated[
        Duration,
        Field(description="Seconds the plate takes to wipe on, with ease."),
    ] = 0,
    plate_out: Annotated[
        Duration,
        Field(description="Seconds the plate takes to wipe off at the effect's end."),
    ] = 0,
    plate_from: Annotated[
        Side,
        Field(
            description="Where the plate wipes on from: it leaves the same way it "
            "came. middle grows to the left and the right."
        ),
    ] = "left",
    number: Annotated[
        float | list[Key] | None,
        NUMBER,
        Field(description="Written in the place of {number} in the words."),
    ] = None,
    decimals: Annotated[
        int, Field(ge=0, le=3, description="Of the number, rounded half up.")
    ] = 0,
    thousands: Annotated[
        Thousands, Field(description="Between each three digits of the number.")
    ] = "",
    digits: Annotated[
        int, Field(ge=1, le=12, description="At least this many, padded with zeros.")
    ] = 1,
    number_as: Annotated[
        NumberAs,
        Field(description="clock shows seconds as m:ss, or h:mm:ss from an hour."),
    ] = "plain",
    motion_fps: MotionFps = 0,
    motion_blur: Annotated[
        Shutter,
        Field(
            description="Blurs each piece along its own movement: from_x, from_y, "
            "to_x, to_y, reveals and keyed x and y. The part of a frame that the "
            "shutter is open: 0.5 is as on a film camera. A slanted movement blurs "
            "softer, in both of the piece's directions. Not with motion_fps."
        ),
    ] = 0,
    glass: Annotated[
        bool,
        Field(
            description="The letters are glass: the shot shows through them, bent "
            "at their rounded edges, with light on them. Any shadow falls round "
            "them only. Not with plate."
        ),
    ] = False,
    glass_frost: Annotated[
        float,
        Field(
            ge=0,
            le=0.3,
            description="How soft the shot looks through the glass, part of size: "
            "0 is sharp, 0.022 is soft.",
        ),
    ] = 0.004,
    glass_bend: Annotated[
        float,
        Field(
            ge=0,
            le=1,
            description="The largest shift of the shot, part of size, where the glass "
            "edge is steepest.",
        ),
    ] = 0.5,
    glass_fringe: Annotated[
        float,
        Field(
            ge=0,
            le=0.3,
            description="Coloured fringe at the edges: how much less red and more "
            "blue shift than green, as a share of the bend.",
        ),
    ] = 0.09,
    glass_edge: Annotated[
        float,
        Field(ge=0.01, le=0.3, description="Width of the rounded edge, part of size."),
    ] = 0.125,
    glass_shine: Annotated[
        float,
        Field(
            ge=0,
            le=1,
            description="Strength of the light on the edges, and of the shade between.",
        ),
    ] = 1,
    glass_light: Annotated[
        float | list[Key],
        LIGHT,
        Field(
            description="Degrees, clockwise from the right, that the light comes "
            "from: -90 is above. The edge facing it and the one opposite catch it. "
            "Keys move the shine round the letters."
        ),
    ] = -150,
    glass_saturation: Annotated[
        float,
        Field(
            ge=0,
            le=2,
            description="Strength of the colours seen through the glass: 1 leaves "
            "them as they are, 0 is grey.",
        ),
    ] = 1.18,
    glass_tint: Annotated[
        float,
        Field(
            ge=0,
            le=1,
            description="How much of the text's own colours (colour, colour_to, "
            "outline) lies on the glass.",
        ),
    ] = 0.05,
    neon: Annotated[
        Colour | None,
        Field(
            description="The letters are a lit neon tube of this colour: colour is the "
            "hot middle of the tube, so keep it white or nearly, and this is its edge "
            "and its glow. Not with glass, colour_to, outline, shadow, depth or fill "
            "false."
        ),
    ] = None,
    neon_edge: Annotated[
        float,
        Field(
            ge=0,
            le=0.1,
            description="Width of the coloured edge, part of size. Thinner for thin "
            "letters.",
        ),
    ] = 0.016,
    neon_glow: Annotated[
        float,
        Field(ge=0, le=2, description="How far the light spreads round the letters."),
    ] = 1,
    neon_start: Annotated[
        Seconds,
        Field(
            ge=0,
            le=3,
            description="Seconds in which the tube blinks twice before it stays lit, "
            "counted from delay. Until then the letters are dark glass. 0 is lit at once.",
        ),
    ] = 0.7,
    roll: Annotated[
        Roll | None, Field(exclude_if=lambda roll: roll is None, description=ROLL_HELP)
    ] = None,
) -> str:
    """Words over the video, whole or as lines, words or letters that arrive and leave one by one."""
    settings = {**locals()}
    del settings["on"]
    refuse_clashing_settings(settings)
    _refuse_bad_timing(settings, on.fps, len(covered_frames(on)))
    _refuse_passing_the_viewer(on, settings)
    shown = shown_frames(on)
    if not shown:
        return "null"
    covered = covered_frames(on)
    made = drawing.layer(
        layer_settings(settings, on),
        (on.width, on.height),
        on.fps,
        len(covered),
        on.cache,
    )
    if glass:
        return glass_over_shot(on, made, settings)
    return layer_over_shot(on, made, "text")
