from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from typing import Any, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.machine_budget import processors_of_this_machine
from pocketmagpie.notes import brief
from pocketmagpie.proxies import (
    kept_clips,
    proxy_path,
    proxy_setup,
    still,
    thumbnail_moment,
)
from pocketmagpie.scan import File
from pocketmagpie.state import ColourChoice, Folder, State, UserError, refuse_links

MEASURED_SIDE = 32
TINTED_SIDE = 216
PICTURES_A_CHOICE = 3
FEWEST_PICTURES_FOR_COLOURS = 3
FEWEST_CHOICES = 2

Degrees = int
Share = float
Rgb = NDArray[np.float64]
Picture = NDArray[Any]

# Measured on one frame of each of 17 real clips, at MEASURED_SIDE: warm 0.27 and cool 0.14
# of the pixels, 11 pictures lighter than 0.4, orange the strongest colour with 0.07, and
# 0.71 of the pixels quiet.
LEAST_WARM_AND_COOL: Share = 0.1
LIGHT_PICTURE = 0.4
COLOURED_CHROMA = 0.15
STRONG_CHROMA = 0.4
QUIET_CHROMA = 0.25
SMALLEST_BRIGHT_PART: Share = 0.02
LARGEST_BRIGHT_PART: Share = 0.25
LEAST_QUIET_OF_THE_REST: Share = 0.6

HUE_STEP: Degrees = 30
HUES = 360 // HUE_STEP
BRIGHT_HUES_WIDE = 2
KEPT_WHOLE_WITHIN: Degrees = 40
GREYED_FROM: Degrees = 60
HUE_WITHOUT_A_STRONG_COLOUR: Degrees = 30


class PictureColours(NamedTuple):
    warm: Share
    cool: Share
    lightness: float
    quiet: Share
    strong_by_hue: list[Share]
    coloured_by_hue: list[Share]


class Carried(NamedTuple):
    choices: list[ColourChoice]
    bright_hue: Degrees


class ChoiceRow(NamedTuple):
    choice: ColourChoice
    hue: Degrees
    files: list[File]


class OfferedChoice(State):
    choice: ColourChoice
    hue: Degrees
    clips: list[str]


class OfferedChoices(State):
    choices: list[OfferedChoice]


class Pixels(NamedTuple):
    rgb: Rgb
    chroma: Rgb
    hue: Rgb
    lightness: Rgb


def _pixels(picture: Picture) -> Pixels:
    rgb = picture.astype(np.float64) / 255
    red, green, blue = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    most = rgb.max(axis=-1)
    chroma = most - rgb.min(axis=-1)
    divisor = np.where(chroma == 0, 1, chroma)
    hue = np.select(
        [chroma == 0, most == red, most == green],
        [0, (green - blue) / divisor % 6, (blue - red) / divisor + 2],
        (red - green) / divisor + 4,
    )
    lightness = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    return Pixels(rgb, chroma, hue * 60, lightness)


def measure_colours(picture: Picture) -> PictureColours:
    pixels = _pixels(picture)
    chroma, hue = pixels.chroma, pixels.hue
    coloured = chroma >= COLOURED_CHROMA
    steps = (hue // HUE_STEP).astype(int) % HUES

    def by_hue(chosen: NDArray[np.bool_]) -> list[Share]:
        counts = np.bincount(steps[chosen], minlength=HUES)
        return [count / hue.size for count in counts.tolist()]

    return PictureColours(
        warm=float(np.mean(coloured & ((hue < 65) | (hue >= 340)))),
        cool=float(np.mean(coloured & (hue >= 170) & (hue < 260))),
        lightness=float(np.mean(pixels.lightness)),
        quiet=float(np.mean(chroma < QUIET_CHROMA)),
        strong_by_hue=by_hue(chroma >= STRONG_CHROMA),
        coloured_by_hue=by_hue(coloured),
    )


def _mean_of(
    pictures: list[PictureColours], value: Callable[[PictureColours], float]
) -> float:
    return sum(map(value, pictures)) / (len(pictures) or 1)


def _part_from(picture: PictureColours, first: int) -> Share:
    wide = range(first, first + BRIGHT_HUES_WIDE)
    return sum(picture.strong_by_hue[step % HUES] for step in wide)


def _share_of_part(pictures: list[PictureColours], first: int) -> Share:
    return _mean_of(pictures, lambda picture: _part_from(picture, first))


def _brightest_colour(pictures: list[PictureColours]) -> tuple[Degrees, Share]:
    parts = [
        (
            (first * HUE_STEP + BRIGHT_HUES_WIDE * HUE_STEP // 2) % 360,
            _share_of_part(pictures, first),
        )
        for first in range(HUES)
    ]
    return max(parts, key=lambda found: found[1])


def colours_carried(pictures: list[PictureColours]) -> Carried:
    bright_hue, bright_part = _brightest_colour(pictures)
    light = sum(picture.lightness >= LIGHT_PICTURE for picture in pictures)
    quiet = _mean_of(pictures, lambda picture: picture.quiet)
    carries = {
        ColourChoice.warm_and_cool: all(
            _mean_of(pictures, value) >= LEAST_WARM_AND_COOL
            for value in (lambda each: each.warm, lambda each: each.cool)
        ),
        ColourChoice.soft_and_pale: light > len(pictures) / 2,
        ColourChoice.one_bright_colour: (
            SMALLEST_BRIGHT_PART <= bright_part <= LARGEST_BRIGHT_PART
            and quiet / (1 - bright_part) >= LEAST_QUIET_OF_THE_REST
        ),
    }
    return Carried(
        [choice for choice, fits in carries.items() if fits],
        bright_hue if bright_part else HUE_WITHOUT_A_STRONG_COLOUR,
    )


def choices_to_offer(
    carried: Carried, picture_count: int, saved: ColourChoice
) -> list[ColourChoice]:
    worth_asking = (
        picture_count >= FEWEST_PICTURES_FOR_COLOURS
        and len(carried.choices) >= FEWEST_CHOICES
    )
    if not worth_asking and saved == ColourChoice.claude_picks:
        return []
    return [
        choice
        for choice in ColourChoice
        if choice != ColourChoice.claude_picks
        and (choice == saved or choice in carried.choices)
    ]


def _hue_distance[Hue: (float, Rgb)](one: Hue, other: float) -> Hue:
    return abs((one - other + 540) % 360 - 180)


def _how_well_it_carries(
    choice: ColourChoice, bright_hue: Degrees
) -> Callable[[PictureColours], float]:
    bright_from = (bright_hue // HUE_STEP - BRIGHT_HUES_WIDE // 2) % HUES

    def as_the_one_bright_colour(picture: PictureColours) -> float:
        kept = greyed = 0.0
        for step, share in enumerate(picture.coloured_by_hue):
            away = _hue_distance((step + 0.5) * HUE_STEP, bright_hue)
            if away < KEPT_WHOLE_WITHIN:
                kept += share
            elif away >= GREYED_FROM:
                greyed += share
        if kept > LARGEST_BRIGHT_PART:
            return 1 - kept
        small_bright_part = _part_from(picture, bright_from) >= SMALLEST_BRIGHT_PART
        return (2 if small_bright_part else 1) + greyed

    match choice:
        case ColourChoice.warm_and_cool:
            return lambda p: p.warm + p.cool + 2 * min(p.warm, p.cool)
        case ColourChoice.soft_and_pale:
            return lambda picture: picture.lightness
        case _:
            return as_the_one_bright_colour


def _picture_that_shows_every_choice_best(
    choices: list[ColourChoice], pictures: list[PictureColours], bright_hue: Degrees
) -> int:
    shares = []
    for choice in choices:
        scores = list(map(_how_well_it_carries(choice, bright_hue), pictures))
        best = max(scores) or 1
        shares.append([score / best for score in scores])
    weakest = [min(of_picture) for of_picture in zip(*shares)]
    return weakest.index(max(weakest))


def pictures_of_choices(
    choices: list[ColourChoice], pictures: list[PictureColours], bright_hue: Degrees
) -> list[list[int]]:
    if not pictures or not choices:
        return [[] for _ in choices]
    in_every = _picture_that_shows_every_choice_best(choices, pictures, bright_hue)
    others = [at for at in range(len(pictures)) if at != in_every]
    taken: set[int] = set()
    shown: dict[ColourChoice, list[int]] = {}
    most_particular_first = [
        ColourChoice.one_bright_colour,
        ColourChoice.warm_and_cool,
        ColourChoice.soft_and_pale,
    ]
    for choice in (each for each in most_particular_first if each in choices):
        scores = list(map(_how_well_it_carries(choice, bright_hue), pictures))
        ranked = sorted(others, key=lambda at: (at in taken, -scores[at]))
        best = sorted(ranked[: PICTURES_A_CHOICE - 1])
        taken.update(best)
        shown[choice] = [in_every, *best]
    return [shown[choice] for choice in choices]


def _between_0_and_1(value: Rgb) -> Rgb:
    return np.clip(value, 0, 1)


def _has_skin_hue(pixels: Pixels) -> NDArray[np.bool_]:
    return (pixels.hue >= 5) & (pixels.hue <= 45) & (pixels.chroma >= 0.06)


def _is_like_skin(pixels: Pixels) -> NDArray[np.bool_]:
    return (
        _has_skin_hue(pixels)
        & (pixels.chroma >= 0.08)
        & (pixels.chroma <= 0.45)
        & (pixels.lightness >= 0.25)
    )


def _warm_light_cool_shade(pixels: Pixels, _: Degrees) -> Rgb:
    lean = 3 * (pixels.rgb[..., 0] - pixels.rgb[..., 2]) + (pixels.lightness - 0.55)
    warmth = _between_0_and_1(lean)
    coolness = np.where(_has_skin_hue(pixels), 0, _between_0_and_1(-2.5 * lean))
    warmed = warmth[..., None] * (0.05, 0.01, -0.06)
    cooled = coolness[..., None] * (-0.13, 0.01, 0.1)
    return pixels.rgb + np.where(lean[..., None] >= 0, warmed, cooled)


def _soft_and_pale(pixels: Pixels, _: Degrees) -> Rgb:
    return 0.18 + 0.8 * (pixels.rgb + 0.12 * (pixels.lightness[..., None] - pixels.rgb))


def _one_bright_colour(pixels: Pixels, bright_hue: Degrees) -> Rgb:
    kept = _between_0_and_1((60 - _hue_distance(pixels.hue, bright_hue)) / 20)
    quieted = np.where(_is_like_skin(pixels), 0.3, 0.85) * (1 - kept)
    strength = (1 - quieted) * (1 + 0.1 * kept)
    lightness = pixels.lightness[..., None]
    return lightness + (pixels.rgb - lightness) * strength[..., None]


TINTS = {
    ColourChoice.warm_and_cool: _warm_light_cool_shade,
    ColourChoice.soft_and_pale: _soft_and_pale,
    ColourChoice.one_bright_colour: _one_bright_colour,
}


def tint(choice: ColourChoice, picture: Picture, bright_hue: Degrees) -> Picture:
    tinted = TINTS[choice](_pixels(picture), bright_hue)
    rounded: Picture = np.rint(np.clip(tinted * 255, 0, 255)).astype(np.uint8)
    return rounded


def _middle_still(folder: Folder, file: File) -> Picture:
    path = still(folder, file, thumbnail_moment(file))
    refuse_links(path)
    picture = cv2.imread(str(path))
    if picture is None:
        raise UserError(f"{path} is no picture. Fix: delete it and try again")
    return picture[..., ::-1]


def _measured(folder: Folder, file: File) -> PictureColours:
    size = (MEASURED_SIDE, MEASURED_SIDE)
    picture = _middle_still(folder, file)
    return measure_colours(cv2.resize(picture, size, interpolation=cv2.INTER_AREA))


def colour_choices(folder: Folder) -> list[ChoiceRow]:
    setup = proxy_setup(folder)
    files = [
        file for file in kept_clips(folder) if proxy_path(folder, file, setup).exists()
    ]
    contexts = [copy_context() for _ in files]
    with ThreadPoolExecutor(processors_of_this_machine()) as threads:
        pictures = list(
            threads.map(
                lambda context, file: context.run(_measured, folder, file),
                contexts,
                files,
            )
        )
    carried = colours_carried(pictures)
    choices = choices_to_offer(carried, len(pictures), brief(folder).colours)
    shown = pictures_of_choices(choices, pictures, carried.bright_hue)
    return [
        ChoiceRow(choice, carried.bright_hue, [files[at] for at in row])
        for choice, row in zip(choices, shown)
    ]


def offered_choices(folder: Folder) -> OfferedChoices:
    return OfferedChoices(
        choices=[
            OfferedChoice(
                choice=row.choice,
                hue=row.hue,
                clips=[str(file.clip) for file in row.files],
            )
            for row in colour_choices(folder)
        ]
    )


def tinted_picture(
    folder: Folder, file: File, choice: ColourChoice, hue: Degrees
) -> bytes:
    picture = _middle_still(folder, file)
    height, width = picture.shape[:2]
    side = min(height, width)
    top, left = (height - side) // 2, (width - side) // 2
    square = cv2.resize(
        picture[top : top + side, left : left + side],
        (TINTED_SIDE, TINTED_SIDE),
        interpolation=cv2.INTER_AREA,
    )
    return cv2.imencode(".jpg", tint(choice, square, hue)[..., ::-1])[1].tobytes()
