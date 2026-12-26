import math
from collections.abc import Iterator, Sequence
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np

from pocketmagpie.effects.base import Colour, blue_green_red
from pocketmagpie.layers import cached_layer, crumple, even_up, smooth, text
from pocketmagpie.tools import run_tool

VERSION = 1
PAGE = Path(__file__).with_name("front_page.html")

# The page's own units, picked by eye on 1080x1920 stills of a front page.
MARGIN, GUTTER, COLUMN = 170, 60, 393
BODY_SIZE, LINE = 41, 54
NAME_BOX, NAME_SIZE = (110, 420), 330
INFO_BOX, INFO_SIZE = (606, 70), 52
HEADLINE_TOP, HEADLINE_LINE, HEADLINE_SIZE = 700, 290, 285
TITLE_HEIGHT, TITLE_SIZE = 170, 104
TITLE_COLUMNS = 3
CAPTION_HEIGHT, CAPTION_SIZE = 80, 40
SMALLEST_CAPTION_SIZE = 28
UNDER_HEADLINE = 30

# The text engine drew 3830x6000 pages; nothing larger has been tried.
LONGEST_SIDE = 6144
# The camera's and the print's numbers were picked by eye on 2.2 s renders of real clips.
TABLE_ROUND_THE_PAGE = 0.05
FEWEST_PIXELS_IN_A_SMALL_BLUR = 4
SHADOW_BLUR, SHADOW_FALL, SHADOW_DARKNESS = 0.008, 0.006, 0.55
WHOLE_PAGE_FILLS = 0.93
PRINTING = 0.08
CAMERA_LEAVES = PRINTING * 0.75
SHUTTER = 0.5
MOST_SUBSTEPS = 12
BLUR_STEP_PIXELS = 2
LEVEL_STEP = 2**-0.5
SMALL_PRINT_BELOW = 0.8
SMALLEST_DOTS_PIXELS = 3
PHOTO_EDGE = 0.08

type Rect = tuple[float, float, float, float]
type Point = tuple[float, float]


class Shape(NamedTuple):
    columns: int
    span: int
    sideways: bool


def _shape(aspect: float) -> Shape:
    if aspect > 1.2:
        return Shape(10, 4, True)
    return Shape(6, 2, False) if aspect < 0.9 else Shape(7, 3, False)


def _left(column: int) -> float:
    return MARGIN + column * (COLUMN + GUTTER)


def _wide(columns: int) -> float:
    return columns * COLUMN + (columns - 1) * GUTTER


class Words(NamedTuple):
    name: str
    headline: Sequence[str]
    line: Sequence[str]
    stories: Sequence[tuple[str, str]]
    captions: Sequence[str]


class Column(NamedTuple):
    number: int
    top: float
    bottom: float


class Layout(NamedTuple):
    width: float
    height: float
    photos: tuple[Rect, Rect]
    regions: tuple[list[Column], list[Column]]
    rules: list[Rect]


def layout(aspect: float, headlines: int) -> Layout:
    shape = _shape(aspect)
    columns, span = shape.columns, shape.span
    width = _wide(columns) + 2 * MARGIN
    photo_width = _wide(span)
    photo_height = photo_width / aspect
    block = photo_height + CAPTION_HEIGHT
    top = HEADLINE_TOP + HEADLINE_LINE * headlines + UNDER_HEADLINE
    bottom = top + (block + 900 if shape.sideways else 2 * block + GUTTER)
    last = columns - span
    first = (MARGIN, top, photo_width, photo_height)
    second = (_left(last), bottom - block, photo_width, photo_height)
    across = width - 2 * MARGIN
    rules: list[Rect] = [
        (MARGIN, 570, across, 10),
        (MARGIN, 590, across, 3),
        (MARGIN, 690, across, 4),
        (MARGIN, bottom + 30, across, 4),
    ]
    if shape.sideways:
        half = columns // 2
        upper = [Column(n, top, bottom) for n in range(span, half + 1)]
        upper += [
            Column(n, top, bottom - block - GUTTER) for n in range(half + 1, columns)
        ]
        lower = [Column(n, top + block + GUTTER, bottom) for n in range(span)]
        rules.append((MARGIN, top + block + GUTTER / 2, _wide(span), 4))
    else:
        upper = [Column(n, top, top + block) for n in range(span, columns)]
        lower = [Column(n, top + block + GUTTER, bottom) for n in range(last)]
        rules.append((MARGIN, top + block + GUTTER / 2, _wide(last), 4))
    height = bottom + MARGIN
    return Layout(width, height, (first, second), (upper, lower), rules)


def _shared(region: list[Column], stories: int) -> list[list[Column]]:
    half = math.ceil(len(region) / 2)
    return [region] if stories == 1 else [region[:half], region[half:]]


def _placed_stories(
    regions: tuple[list[Column], list[Column]], stories: int
) -> list[list[Column]]:
    upper, lower = regions
    if stories == 1:
        return [upper + lower]
    above = 1 if stories == 2 else 2
    return _shared(upper, above) + _shared(lower, stories - above)


def _story(words: tuple[str, str], columns: list[Column]) -> dict[str, object]:
    title, body = words
    first = columns[0]
    most = min(TITLE_COLUMNS, max(2, len(columns) - 1))
    titled = [
        column
        for offset, column in enumerate(columns[:most])
        if column.number == first.number + offset and column.top == first.top
    ]
    under = TITLE_HEIGHT if title else 0
    segments = [
        (_left(each.number), top, COLUMN, each.bottom - top)
        for each in columns
        for top in [each.top + (under if each in titled else 0)]
    ]
    box = (_left(first.number), first.top, _wide(len(titled)), under - 20)
    heading = {"box": box, "words": title, "size": TITLE_SIZE} if title else None
    return {"title": heading, "text": body, "segments": segments}


def _settings(words: Words, made: Layout, scale: float) -> dict[str, object]:
    across = made.width - 2 * MARGIN
    fitted = [
        {
            "box": (MARGIN, NAME_BOX[0], across, NAME_BOX[1]),
            "words": words.name,
            "size": NAME_SIZE,
        }
    ]
    fitted += [
        {
            "box": (
                MARGIN,
                HEADLINE_TOP + HEADLINE_LINE * number,
                across,
                HEADLINE_LINE,
            ),
            "words": each,
            "size": HEADLINE_SIZE,
        }
        for number, each in enumerate(words.headline)
    ]
    placed = _placed_stories(made.regions, len(words.stories))
    captions = [
        {
            "box": (left, top + height + 14, width, CAPTION_HEIGHT - 14),
            "words": caption,
            "size": CAPTION_SIZE,
            "least": SMALLEST_CAPTION_SIZE,
        }
        for caption, (left, top, width, height) in zip(
            words.captions, made.photos, strict=False
        )
    ]
    return {
        "scale": scale,
        "page": (made.width, made.height),
        "body_size": BODY_SIZE,
        "line": LINE,
        "rules": made.rules,
        "fitted": fitted,
        "info": {
            "box": (MARGIN, INFO_BOX[0], across, INFO_BOX[1]),
            "words": list(words.line),
            "size": INFO_SIZE,
        },
        "stories": [
            _story(each, columns)
            for each, columns in zip(words.stories, placed, strict=True)
        ],
        "captions": captions,
    }


def page(
    words: Words,
    made: Layout,
    scale: float,
    size: tuple[int, int],
    fonts: tuple[str, str],
    fps: float,
) -> str:
    faces = [
        text.font_face(family, font)
        for family, font in zip(("heading", "body"), fonts, strict=True)
    ]
    values = {
        "FONTFACES": "\n".join(faces),
        "WIDTH": str(size[0]),
        "HEIGHT": str(size[1]),
        "FPS": f"{fps:.6f}",
        "DURATION": f"{1 / fps:.6f}",
        "SETTINGS": text.script_safe(_settings(words, made, scale)),
    }
    return text.filled_template(PAGE.read_text(), values)


class Frame(NamedTuple):
    width: int
    height: int
    fps: float
    frames: int


class Sheet(NamedTuple):
    ink: Colour
    paper: Colour
    table: Colour
    crumple: float
    seed: int


class View(NamedTuple):
    x: float
    y: float
    zoom: float
    degrees: float

    def screen_to_page(self, frame: Frame) -> np.ndarray:
        turn = math.radians(self.degrees)
        cos, sin = math.cos(turn) / self.zoom, math.sin(turn) / self.zoom
        half_x, half_y = frame.width / 2, frame.height / 2
        return np.array(
            [
                [cos, sin, self.x - cos * half_x - sin * half_y],
                [-sin, cos, self.y + sin * half_x - cos * half_y],
                [0, 0, 1],
            ]
        )


class Plan(NamedTuple):
    frame: Frame
    size: tuple[int, int]
    margin: int
    photos: tuple[Rect, Rect]
    turn: float
    hold: float
    scale: float

    @property
    def canvas(self) -> tuple[int, int]:
        width, height = self.size
        return width + 2 * self.margin, height + 2 * self.margin


def scale_of(frame: Frame, made: Layout) -> float:
    photo_fills_the_frame = frame.width / made.photos[0][2]
    return min(photo_fills_the_frame, LONGEST_SIDE / max(made.width, made.height))


def plan(frame: Frame, made: Layout, turn: float, hold: float) -> Plan:
    scale = scale_of(frame, made)
    size = even_up(made.width * scale), even_up(made.height * scale)
    margin = round(TABLE_ROUND_THE_PAGE * size[1])
    first, second = (
        (
            margin + round(left * scale),
            margin + round(top * scale),
            round(width * scale),
            round(height * scale),
        )
        for left, top, width, height in made.photos
    )
    return Plan(frame, size, margin, (first, second), turn, hold, scale)


def whole_page(laid: Plan) -> View:
    width, height = laid.size
    turn = math.radians(abs(laid.turn))
    turned_width = width * math.cos(turn) + height * math.sin(turn)
    turned_height = height * math.cos(turn) + width * math.sin(turn)
    zoom = WHOLE_PAGE_FILLS * min(
        laid.frame.width / turned_width, laid.frame.height / turned_height
    )
    across, down = laid.canvas
    return View(across / 2, down / 2, zoom, laid.turn)


def on_photo(laid: Plan, photo: int) -> View:
    left, top, width, height = laid.photos[photo]
    zoom = max(laid.frame.width / width, laid.frame.height / height)
    return View(left + width / 2, top + height / 2, zoom, 0)


def view_at(laid: Plan, frame: float) -> View:
    along = frame / max(1, laid.frame.frames - 1)
    leaving = (1 - laid.hold) / 2
    if along < 0.5:
        photo, part = 0, smooth(CAMERA_LEAVES, leaving, along)
    else:
        photo, part = 1, smooth(CAMERA_LEAVES, leaving, 1 - along)
    close, whole = on_photo(laid, photo), whole_page(laid)
    return _between(close, whole, float(part))


def _between(close: View, whole: View, part: float) -> View:
    zoom = close.zoom ** (1 - part) * whole.zoom**part
    went = _moved_as_much_as_the_view_grew(zoom, close.zoom, whole.zoom)
    return View(
        close.x + (whole.x - close.x) * went,
        close.y + (whole.y - close.y) * went,
        zoom,
        whole.degrees * part,
    )


def _moved_as_much_as_the_view_grew(zoom: float, close: float, whole: float) -> float:
    return (1 / zoom - 1 / close) / (1 / whole - 1 / close)


def printing_frames(frame: Frame) -> int:
    return max(1, round(PRINTING * (frame.frames - 1)))


def photo_zoom(laid: Plan, view: View) -> float:
    return view.zoom * laid.photos[0][2] / laid.frame.width


def small_print(laid: Plan) -> tuple[int, int]:
    part = min(1.0, 2 * photo_zoom(laid, whole_page(laid)))
    return even_up(laid.frame.width * part), even_up(laid.frame.height * part)


def dots_would_shimmer(laid: Plan, dots: float) -> bool:
    on_screen = dots * laid.frame.height * photo_zoom(laid, whole_page(laid))
    return on_screen < SMALLEST_DOTS_PIXELS


def margin_round(size: tuple[int, int]) -> int:
    return even_up(PHOTO_EDGE * min(size))


def uses_small_print(laid: Plan, view: View) -> bool:
    small = small_print(laid)[0] / laid.frame.width
    return photo_zoom(laid, view) < SMALL_PRINT_BELOW * small


def drawn_ink(still: Path, size: tuple[int, int]) -> np.ndarray:
    raw = run_tool(
        "ffmpeg",
        *("-i", still),
        *("-vf", "alphaextract", "-frames:v", "1"),
        *("-f", "rawvideo", "-pix_fmt", "gray"),
    )
    return np.frombuffer(raw, np.uint8).reshape(size[1], size[0])


def _shading(laid: Plan, seed: int) -> np.ndarray:
    width, height = laid.size
    seen_height = laid.frame.height / whole_page(laid).zoom
    half = crumple.shading(
        (width // 2, height // 2), max(1, round(seen_height / 2)), seed
    )
    return cv2.resize(half, laid.size, interpolation=cv2.INTER_LINEAR)


def _inked(look: Sheet, ink: np.ndarray) -> np.ndarray:
    covered = np.arange(256, dtype=np.float32)[:, None] / 255
    paper, dark = (
        np.array(blue_green_red(colour), np.float32)
        for colour in (look.paper, look.ink)
    )
    table = np.rint(paper + (dark - paper) * covered).astype(np.uint8)
    return cv2.LUT(cv2.merge([ink] * 3), table[:, None])


def _printed_sheet(laid: Plan, look: Sheet, ink: np.ndarray) -> np.ndarray:
    sheet = _inked(look, ink)
    light = None
    if look.crumple:
        levels = look.crumple * crumple.LEVELS * _shading(laid, look.seed)
        light = np.rint(levels).astype(np.int16)
        sheet = cv2.add(sheet, cv2.merge([light] * 3), dtype=cv2.CV_8U)
    sheet = cv2.cvtColor(sheet, cv2.COLOR_BGR2BGRA)
    for left, top, width, height in laid.photos:
        hole = (
            slice(top - laid.margin, top - laid.margin + height),
            slice(left - laid.margin, left - laid.margin + width),
        )
        sheet[hole] = 0
        if light is not None:
            sheet[hole] = _light_on_the_photo(light[hole])
    return sheet


def _light_on_the_photo(light: np.ndarray) -> np.ndarray:
    white = np.clip(light, 0, 255).astype(np.uint8)
    cover = np.clip(np.abs(light), 0, 255).astype(np.uint8)
    return cv2.merge([white, white, white, cover])


def _blurred_small(shade: np.ndarray, sigma: float) -> np.ndarray:
    times = max(1, int(sigma / FEWEST_PIXELS_IN_A_SMALL_BLUR))
    height, width = shade.shape
    small = cv2.resize(
        shade, (width // times, height // times), interpolation=cv2.INTER_AREA
    )
    soft = cv2.GaussianBlur(small, (0, 0), sigma / times)
    return cv2.resize(soft, (width, height), interpolation=cv2.INTER_LINEAR)


def _on_the_table(laid: Plan, look: Sheet, sheet: np.ndarray) -> np.ndarray:
    width, height = laid.canvas
    margin = laid.margin
    table = (*blue_green_red(look.table), 255)
    canvas = np.full((height, width, 4), table, np.uint8)
    shade = np.zeros((height, width), np.uint8)
    fall = round(SHADOW_FALL * height)
    shade[margin + fall : -margin + fall, margin + fall : -margin + fall] = 255
    soft = _blurred_small(shade, SHADOW_BLUR * height)
    canvas[..., :3] = cv2.multiply(
        canvas[..., :3],
        cv2.merge([255 - cv2.convertScaleAbs(soft, alpha=SHADOW_DARKNESS)] * 3),
        scale=1 / 255,
    )
    canvas[margin:-margin, margin:-margin] = sheet
    return canvas


class _Levels:
    def __init__(self, laid: Plan, canvas: np.ndarray) -> None:
        whole = whole_page(laid).zoom
        scales = {1.0, min(1.0, whole)}
        scale = LEVEL_STEP
        while scale > whole:
            scales.add(scale)
            scale *= LEVEL_STEP
        self.pictures = [
            cv2.resize(
                canvas,
                None,
                fx=each,
                fy=each,
                interpolation=cv2.INTER_AREA,
            )
            if each < 1
            else canvas
            for each in sorted(scales)
        ]
        self.full = canvas.shape

    def seen(
        self, laid: Plan, view: View, table: tuple[int, ...], sharp: bool
    ) -> np.ndarray:
        tall, wide = self.full[:2]
        picture = next(
            (
                each
                for each in self.pictures
                if each.shape[1] >= wide * view.zoom * (1 - 1e-3)
            ),
            self.pictures[-1],
        )
        across, down = picture.shape[1] / wide, picture.shape[0] / tall
        to_picture = np.array(
            [[across, 0, -0.5], [0, down, -0.5], [0, 0, 1]], np.float64
        )
        from_index = np.array([[1, 0, 0.5], [0, 1, 0.5], [0, 0, 1]], np.float64)
        matrix = to_picture @ view.screen_to_page(laid.frame) @ from_index
        return cv2.warpAffine(
            picture,
            matrix[:2],
            (laid.frame.width, laid.frame.height),
            flags=(cv2.INTER_CUBIC if sharp else cv2.INTER_LINEAR)
            | cv2.WARP_INVERSE_MAP,
            borderValue=table,
        )


def _substeps(laid: Plan, first: View, last: View) -> int:
    width, height = laid.frame.width, laid.frame.height
    corners = np.array(
        [[0, width, 0, width], [0, 0, height, height], [1, 1, 1, 1]], np.float64
    )
    moved = np.linalg.solve(
        last.screen_to_page(laid.frame), first.screen_to_page(laid.frame) @ corners
    )
    furthest = float(np.hypot(*(moved - corners)[:2]).max())
    if furthest < 1:
        return 1
    return min(MOST_SUBSTEPS, math.ceil(furthest / BLUR_STEP_PIXELS) + 1)


# ffmpeg 6 takes 16 off a premultiplied overlay of full-range RGB.
def _straight(total: np.ndarray, views: int) -> np.ndarray:
    averaged = cv2.convertScaleAbs(total, alpha=1 / views)
    alpha = averaged[..., 3]
    colour = cv2.divide(averaged[..., :3], cv2.merge([alpha] * 3), scale=255)
    return np.dstack([colour, alpha])


def _moving_page(laid: Plan, look: Sheet, still: Path) -> Iterator[bytes]:
    sheet = _printed_sheet(laid, look, drawn_ink(still, laid.size))
    levels = _Levels(laid, _on_the_table(laid, look, sheet))
    table = (*blue_green_red(look.table), 255)

    @lru_cache(maxsize=1)
    def seen(views: tuple[View, ...]) -> bytes:
        sharp = len(views) == 1
        total = np.zeros((laid.frame.height, laid.frame.width, 4), np.uint16)
        for view in views:
            seen_once = levels.seen(laid, view, table, sharp)
            cv2.add(total, seen_once, total, dtype=cv2.CV_16U)
        return _straight(total, len(views)).tobytes()

    for frame in range(laid.frame.frames):
        first, last = (view_at(laid, frame + side * SHUTTER / 2) for side in (-1, 1))
        steps = _substeps(laid, first, last)
        offsets = np.linspace(-0.5, 0.5, steps) if steps > 1 else [0.0]
        yield seen(tuple(view_at(laid, frame + float(at) * SHUTTER) for at in offsets))


def moving_page(laid: Plan, look: Sheet, still: Path, folder: Path) -> Path:
    return cached_layer(
        "front-page-moving",
        [VERSION, still.name, list(laid), list(look)],
        _moving_page(laid, look, still),
        (laid.frame.width, laid.frame.height),
        laid.frame.fps,
        folder,
        "bgra",
    )
