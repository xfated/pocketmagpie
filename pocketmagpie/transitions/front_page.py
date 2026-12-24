from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, NamedTuple

import numpy as np
from pydantic import AfterValidator, Field

from pocketmagpie import colour as colours
from pocketmagpie.effects.base import Colour, Fraction, colour_channels
from pocketmagpie.effects.halftone import (
    DotPitch,
    Print,
    SmoothShare,
    print_filters,
)
from pocketmagpie.effects.text import Font
from pocketmagpie.layers import front_page as drawing
from pocketmagpie.layers import text
from pocketmagpie.layers.noise import DEEPEST
from pocketmagpie.layers.planes import Grid, Wanted, in_step, planes
from pocketmagpie.layers.warp import OVERSAMPLED
from pocketmagpie.order import Seed
from pocketmagpie.state import State
from pocketmagpie.transitions.base import (
    Window,
    eased_weights,
    in_whole_frames,
    transition,
)

# Levels of 255 added at contrast 1, picked by eye on real clips.
LIFT = 70

OneLine = Annotated[str, Field(max_length=80, pattern=r"\S")]


class Story(State):
    title: Annotated[
        str, Field(max_length=80, description="Over the story; empty for none.")
    ] = ""
    text: Annotated[
        str,
        Field(
            min_length=1,
            max_length=3000,
            pattern=r"\S",
            description="The story, a new line for a new paragraph. It runs on "
            "through its columns and starts again when it is too short.",
        ),
    ]


def _needed(name: str, example: str) -> AfterValidator:
    def given[T](value: T) -> T:
        if not value:
            raise ValueError(f"front_page needs {name}. Fix: give {name}, {example}")
        return value

    return AfterValidator(given)


@transition(
    examples=[
        {
            "name": "The Daily Sun",
            "headline": ["Over the hill,", "there was the sea"],
            "line": ["Australia", "Spring edition", "One sunny day"],
            "stories": [
                {"title": "A good day to run", "text": "Spring came to the coast."},
                {"title": "Sea found", "text": "It had been there all along."},
            ],
            "captions": ["Up the hill.", "The far side."],
        },
        {
            "name": "The Post",
            "headline": ["Found"],
            "stories": [{"text": "Nothing else happened."}],
            "turn": 0,
            "crumple": 0,
            "hold": 0.3,
        },
    ],
    length=2.2,
    draws_text=True,
)
def front_page(
    on: Window,
    name: Annotated[
        str,
        _needed("name", 'the newspaper\'s: "The Daily Sun"'),
        Field(
            max_length=60,
            validate_default=True,
            description="The newspaper's name, across the top.",
        ),
    ] = "",
    headline: Annotated[
        tuple[OneLine, ...],
        _needed("headline", 'one or two lines: ["Over the hill"]'),
        Field(
            max_length=2,
            validate_default=True,
            description="One or two lines, each as wide as it fits.",
        ),
    ] = (),
    stories: Annotated[
        tuple[Story, ...],
        _needed("stories", 'one to four: [{"title": "...", "text": "..."}]'),
        Field(
            max_length=4,
            validate_default=True,
            description="One to four stories of {title, text}, the first under the "
            "headline.",
        ),
    ] = (),
    line: Annotated[
        tuple[OneLine, ...],
        Field(
            max_length=3,
            description="Up to three short texts under the name, such as a place "
            "and a date.",
        ),
    ] = (),
    captions: Annotated[
        tuple[OneLine, ...],
        Field(
            max_length=2,
            description="Under the photo of the shot before and under that of the "
            "next shot.",
        ),
    ] = (),
    font: Annotated[
        Font,
        Field(
            validate_default=True,
            description="Of the name, headline and titles: pmag fonts.",
        ),
    ] = "Playfair Display Black",
    body_font: Annotated[
        Font,
        Field(
            validate_default=True,
            description="Of the stories and captions: pmag fonts.",
        ),
    ] = "Playfair Display",
    ink: Annotated[
        Colour, Field(description="Colour of the words and of the dots of the photos.")
    ] = "#221f1c",
    paper: Annotated[Colour, Field(description="Colour of the sheet.")] = "#e9e2d2",
    table: Annotated[
        Colour, Field(description="Colour of what the page lies on.")
    ] = "#28282a",
    crumple: Annotated[
        Fraction, Field(description="How crumpled the sheet is; 0 is flat.")
    ] = 0.35,
    turn: Annotated[
        float,
        Field(
            ge=-15,
            le=15,
            description="Degrees the page is turned when seen whole, clockwise.",
        ),
    ] = -3,
    hold: Annotated[
        float,
        Field(
            ge=0,
            le=0.6,
            description="Part of the window in which the whole page stays.",
        ),
    ] = 0.15,
    dots: DotPitch = 0.006,
    grey: SmoothShare = 0.4,
    contrast: Annotated[
        Fraction,
        Field(
            description="How much the lights and darks of the photos are pushed "
            "apart and lifted for print; 0 prints the shots as they are."
        ),
    ] = 0.25,
    seed: Seed = 0,
) -> str:
    """The shot becomes a printed photo on the front page of a newspaper, the view pulls back to the whole page and dives into another photo on it, which becomes the next shot. Both shots play on in their photos. Place it with align."""
    frame = drawing.Frame(on.width, on.height, on.fps, on.frames)
    made = drawing.layout(on.width / on.height, len(headline))
    laid = drawing.plan(frame, made, turn, hold)
    words = drawing.Words(
        name,
        headline,
        line,
        [(each.title, each.text) for each in stories],
        captions,
    )
    pages = on.cache / "pages"
    html = drawing.page(words, made, laid.scale, laid.size, (font, body_font), on.fps)
    files = text.set_font_files([font, body_font])
    still = text.drawn_page(html, files, on.fps, 1, pages, "front-page")
    look = drawing.Sheet(ink, paper, table, crumple, seed)
    layer = drawing.moving_page(laid, look, still, pages)
    printed = Print(size=dots, ink=ink, paper=paper, grey=grey)
    return _graph(on, laid, printed, contrast, layer)


def _pushed_apart(contrast: float) -> str:
    level = f"clip((val-128)*{1 + contrast:.6f}+128+{LIFT * contrast:.6f},0,255)"
    return f"lutrgb=r='{level}':g='{level}':b='{level}'"


class _Picture(NamedTuple):
    size: tuple[int, int]
    edge: int
    printed: Print

    @property
    def padded(self) -> tuple[int, int]:
        width, height = self.size
        return width + 2 * self.edge, height + 2 * self.edge


def _pictures(on: Window, laid: drawing.Plan, printed: Print) -> list[_Picture]:
    small = printed
    if drawing.dots_would_shimmer(laid, printed.size):
        small = printed.model_copy(update={"grey": 1})
    return [
        _Picture(size, drawing.margin_round(size), made)
        for size, made in (
            ((on.width, on.height), printed),
            (drawing.small_print(laid), small),
        )
    ]


def _prints(
    on: Window, pictures: list[_Picture], contrast: float, shot: str
) -> list[str]:
    copies = "".join(f"[{shot}_to_print{number}]" for number in range(len(pictures)))
    chains = [f"[{shot}]{in_step(on)},split={1 + len(pictures)}[{shot}_plain]{copies}"]
    for number, picture in enumerate(pictures):
        width, height = picture.size
        made = print_filters(
            picture.printed,
            picture.size,
            height,
            on.fps,
            on.cache,
            f"{shot}{number}",
        )
        wide, high = picture.padded
        red, green, blue = colour_channels(picture.printed.paper)
        chains.append(
            f"[{shot}_to_print{number}]scale={width}:{height}:flags=area,format=gbrp,"
            f"{_pushed_apart(contrast)},{made},"
            f"pad={wide}:{high}:{picture.edge}:{picture.edge}"
            f":color=0x{red:02x}{green:02x}{blue:02x}[{shot}_print{number}]"
        )
    return chains


class _Atlas:
    def __init__(self, pictures: list[_Picture]) -> None:
        self.pictures = pictures
        self.width = 2 * pictures[0].padded[0]
        self.height = sum(each.padded[1] for each in pictures)
        self.levels = DEEPEST // max(self.width, self.height)

    def chains(self) -> list[str]:
        rows = []
        for number in range(len(self.pictures)):
            rows.append(
                f"[a_print{number}][b_print{number}]hstack,"
                f"pad={self.width}:ih[row{number}]"
            )
        stacked = "".join(f"[row{number}]" for number in range(len(self.pictures)))
        return [*rows, f"{stacked}vstack=inputs={len(self.pictures)}[atlas]"]

    def pointing(
        self, laid: drawing.Plan, grid: Grid, frame: int
    ) -> Sequence[np.ndarray]:
        view = drawing.view_at(laid, frame)
        screen = np.stack([grid.x, grid.y, np.ones_like(grid.x)])
        page_x, page_y, _ = np.tensordot(
            view.screen_to_page(laid.frame), screen, axes=1
        )
        parts = []
        apart = []
        for left, top, width, height in laid.photos:
            x, y = (page_x - left) / width, (page_y - top) / height
            parts.append((x, y))
            apart.append(np.maximum(np.abs(x - 0.5), np.abs(y - 0.5)))
        second = apart[1] < apart[0]
        x = np.where(second, parts[1][0], parts[0][0])
        y = np.where(second, parts[1][1], parts[0][1])
        number = int(drawing.uses_small_print(laid, view))
        picture = self.pictures[number]
        (width, height), (wide, high) = picture.size, picture.padded
        above = sum(each.padded[1] for each in self.pictures[:number])
        across = np.clip(x * width + picture.edge - 0.5, 0, wide - 1) + second * wide
        down = np.clip(y * height + picture.edge - 0.5, 0, high - 1) + above
        return [across * self.levels, down * self.levels]


def _graph(
    on: Window, laid: drawing.Plan, printed: Print, contrast: float, layer: Path
) -> str:
    pictures = _pictures(on, laid, printed)
    atlas = _Atlas(pictures)
    pixels = f"lut=c0='val/{atlas.levels}'"
    wanted = [Wanted(f"page_{axis}", OVERSAMPLED, pixels) for axis in "xy"]
    made_from = [list(laid), [(each.size, each.edge) for each in pictures]]
    printing = drawing.printing_frames(laid.frame)
    last = on.frames - 1

    def draw(grid: Grid, frame: int) -> Sequence[np.ndarray]:
        return atlas.pointing(laid, grid, frame)

    def weights(first: int, end: int) -> str:
        return f"{eased_weights(on, 'linear', first, end, on.frames)},{in_step(on)}"

    return ";".join(
        [
            *_prints(on, pictures, contrast, "a"),
            *_prints(on, pictures, contrast, "b"),
            *atlas.chains(),
            *planes(on, "front_page", made_from, wanted, draw),
            (
                "[atlas][page_x][page_y]remap=format=color,"
                f"scale={on.width}:{on.height}:flags=area,format=gbrp[photos]"
            ),
            f"{colours.movie_filter(layer)},format=gbrap,{in_step(on)}[page]",
            "[photos][page]overlay=format=gbrp,format=gbrp[paged]",
            f"{weights(0, printing)}[printing]",
            "[a_plain][paged][printing]maskedmerge[begun]",
            f"{weights(last - printing, last)}[leaving]",
            f"[begun][b_plain][leaving]maskedmerge,{in_whole_frames(on.fps)}",
        ]
    )
