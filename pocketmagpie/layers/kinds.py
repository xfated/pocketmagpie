import math
from collections.abc import Callable
from typing import NamedTuple, cast

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.layers.drawing import (
    Drawn,
    Patchwork,
    bloomed,
    kept_near,
    line_field,
    noise,
    outline_field,
    patches_over,
    pen_arrives,
    resized,
    swept,
)
from pocketmagpie.layers.planned import PLAN_LINES, Picture, Plane, Share, smooth_step
from pocketmagpie.layers.subject import Subject


class Tier(NamedTuple):
    reach: Share
    toned: Share
    line: float
    shortest: Share
    lines_done: Share
    tones: int


HAND_SHAKES = 2.2
ALL_ONE_TONE = 12
# Picked by eye on 1080x1920 travel footage.
TIERS = {
    "quick": Tier(0.2, 0.0, 1.7, 0.03, 0.7, 1),
    "medium": Tier(0.42, 0.3, 1.5, 0.026, 0.7, 2),
    "full": Tier(1.0, 1.0, 1.3, 0.016, 0.72, 3),
}


class Scene(NamedTuple):
    plan: Picture
    subject: Subject
    angles: Plane
    areas: Patchwork
    size: tuple[int, int]
    loose: Share
    tier: Tier
    line_colour: list[int]
    light_on_dark: bool
    chance: np.random.Generator

    def placed(self, plane: np.ndarray, way: int = cv2.INTER_LINEAR) -> Plane:
        return resized(plane, self.size, way)

    def flat(self) -> NDArray[np.float32]:
        return np.array(self.line_colour, np.float32)


def _tier_lines(on: Scene, width: float, shortest: float = 1) -> Plane:
    tier = on.tier
    return line_field(
        on.plan,
        on.angles,
        on.subject,
        width * tier.line,
        tier.reach,
        shortest * tier.shortest,
    )


def _moved[Of: np.ndarray](plane: Of, across: Plane, down: Plane) -> Of:
    height, width = plane.shape[:2]
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    return cast(
        Of,
        cv2.remap(
            plane, x + across, y + down, cv2.INTER_LINEAR, None, cv2.BORDER_REPLICATE
        ),
    )


def _shaken(on: Scene, plane: Plane, by: float, blob: float) -> Plane:
    size = plane.shape[1::-1]
    across, down = (by * noise(size, blob, on.chance) for _ in range(2))
    return _moved(plane, across, down)


def _calmer_lines_behind(
    on: Scene, width: float, shortest: float, behind: float
) -> Plane:
    calm = on._replace(plan=np.asarray(cv2.bilateralFilter(on.plan, 9, 45, 9)))
    height = on.plan.shape[0]
    outside = np.asarray(on.subject.mask < 0.5, np.uint8)
    beside = cv2.distanceTransform(outside, cv2.DIST_L2, 5) < 0.015 * height
    return np.where(
        beside,
        _tier_lines(on, width, shortest),
        _tier_lines(calm, 0.9 * width, behind * shortest),
    ).astype(np.float32)


def _lines(on: Scene, field: Plane, done: Share, firm: float, crisp: float) -> Drawn:
    field = _shaken(on, field, HAND_SHAKES * on.loose, 40)
    arrives = pen_arrives(field, on.angles, on.subject, 0, done, on.chance)
    drawn = on.placed(field, cv2.INTER_CUBIC)
    cover = np.clip(drawn * crisp + 0.35, 0, 1) * smooth_step(-0.8, -0.1, drawn) * firm
    return Drawn(on.flat(), cover, on.placed(arrives, cv2.INTER_NEAREST), 0.012)


def _lighter_first_try(on: Scene, drawn: Drawn, by: float) -> Drawn:
    width, height = on.size
    reach = by * height / PLAN_LINES
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    shift = [
        on.placed(noise(on.plan.shape[1::-1], 156, on.chance)) * reach for _ in range(2)
    ]
    moved = x + shift[0] + 0.5 * reach, y + shift[1] - 0.4 * reach
    cover = cv2.remap(drawn.cover, *moved, cv2.INTER_LINEAR)
    arrives = cv2.remap(drawn.arrives, *moved, cv2.INTER_NEAREST)
    return drawn._replace(
        cover=np.asarray(0.5 * cover, np.float32),
        arrives=np.asarray(np.maximum(arrives - 0.05, 0), np.float32),
    )


def _tones(on: Scene, grey: Plane) -> tuple[float, float]:
    inside = grey[on.subject.mask > 0.5]
    measured = [np.percentile(each, (2, 96)) for each in (grey, inside) if each.size]
    low = float(min(darkest for darkest, _ in measured))
    high = float(max(lightest for _, lightest in measured))
    return (low, high) if high - low > ALL_ONE_TONE else (0, 255)


def _lightness(on: Scene, soft: float) -> Plane:
    grey = cv2.cvtColor(on.plan, cv2.COLOR_RGB2LAB)[..., 0].astype(np.float32)
    grey = np.asarray(cv2.GaussianBlur(grey, (0, 0), soft), np.float32)
    low, high = _tones(on, grey)
    return np.asarray(np.clip((grey - low) / (high - low), 0, 1), np.float32)


def _left_empty(on: Scene, soft: float) -> Plane:
    light = _lightness(on, soft)
    return 1 - light if on.light_on_dark else light


def _tooth(on: Scene, coarse: float) -> Plane:
    fine = on.chance.normal(0, 1, on.size[::-1]).astype(np.float32)
    scale = on.size[1] / PLAN_LINES
    rough = cv2.GaussianBlur(fine, (0, 0), 0.5 * coarse * scale + 0.2)
    wide = cv2.GaussianBlur(fine, (0, 0), 1.4 * coarse * scale + 0.3)
    both = rough / float(rough.std()) + 0.7 * wide / float(wide.std())
    return np.asarray(both / float(both.std()), np.float32)


def _near(on: Scene) -> Plane:
    rough = min(0.05 * on.loose + 0.01, on.tier.toned)
    return kept_near(on.subject, on.tier.toned, rough, on.chance)


def first_sketch(on: Scene) -> list[Drawn]:
    field = line_field(on.plan, on.angles, on.subject, 1.9, 1, 0.045)
    firm = _lines(on, field, 1, 0.9, 0.45)
    paper = np.clip(0.8 + 0.3 * _tooth(on, 1), 0.15, 1.1)
    firm = firm._replace(cover=np.minimum(firm.cover * paper, 1))
    return [_lighter_first_try(on, firm, 8 * on.loose), firm]


def _streaks(on: Scene, slant: float) -> Plane:
    scale = on.size[1] / PLAN_LINES
    half = max(1, round(23 * scale))
    offset = np.round([half * math.cos(slant), half * math.sin(slant)]).astype(int)
    stroke = np.zeros((2 * half + 1, 2 * half + 1), np.float32)
    cv2.line(stroke, (half - offset).tolist(), (half + offset).tolist(), 1, 1)
    grain = on.chance.normal(0, 1, on.size[::-1]).astype(np.float32)
    fine = cv2.GaussianBlur(grain, (0, 0), max(0.3, 0.75 * scale))
    streaks = cv2.filter2D(fine, -1, stroke)
    return np.asarray(streaks / float(streaks.std()), np.float32)


def _trailing_off(on: Scene, streaks: Plane) -> Plane:
    toned = on.tier.toned
    if toned >= 1:
        return np.ones_like(streaks)
    subject = on.placed(on.subject.mask)
    if toned <= 0:
        return subject
    uneven = 0.03 * noise(on.plan.shape[1::-1], 90, on.chance)
    away = on.placed(on.subject.away + uneven) + 0.035 * streaks
    return np.maximum(smooth_step(toned, 0.45 * toned, away), subject)


def pencil(on: Scene) -> list[Drawn]:
    tier = on.tier
    tooth = _tooth(on, 0.8)
    paper = np.clip(0.9 + 0.11 * tooth, 0.4, 1.1)
    pressed = np.clip(0.8 + 0.2 * noise(on.plan.shape[1::-1], 70, on.chance), 0.4, 1)
    field = _calmer_lines_behind(on, 0.6, 1, 1.7)
    firm = _lines(on, field, tier.lines_done, 0.9, 0.5)
    cover = np.minimum(firm.cover * paper * on.placed(pressed), 1)
    firm = firm._replace(cover=cover)
    found = [_lighter_first_try(on, firm, 8 * on.loose), firm]
    light = _left_empty(on._replace(plan=_in_flat_patches(on.plan, 8, 16)), 1.4)
    fainter_behind = 0.65 + 0.35 * on.placed(on.subject.mask)
    shades = ((0.86, -0.95, 0.36), (0.54, -0.78, 0.42), (0.27, -1.15, 0.55))
    for number, (lightest, slant, strength) in enumerate(shades[: max(2, tier.tones)]):
        starts = 0.28 + 0.12 * number
        arrives, _ = swept(on.areas, starts, 0.97, 7, [slant, slant + 0.1], on.chance)
        streaks = _streaks(on, slant)
        tone = on.placed(np.clip((lightest - light) / 0.42, 0, 1))
        tone = tone * _trailing_off(on, streaks)
        caught = 0.85 * streaks + 0.1 * tooth + 2.5 * (tone - 0.55)
        laid = 0.35 + 0.75 * smooth_step(-0.9, 0.9, caught)
        cover = np.clip(tone * strength * fainter_behind * laid * paper, 0, 1)
        found.append(Drawn(on.flat(), cover, on.placed(arrives), 0.015))
    return found


def charcoal(on: Scene) -> list[Drawn]:
    tier = on.tier
    field = _tier_lines(on, 1.9, 1.5)
    tooth = _tooth(on, 2.2)
    lines = _lines(on, field, tier.lines_done, 1, 0.22)
    lines = lines._replace(cover=np.clip(lines.cover * (1.05 + 0.25 * tooth), 0, 1))
    light = _left_empty(on, 6)
    near = _near(on)
    found = []
    sides = ((58, 0.75), (30, 0.7), (17, 0.7))[: tier.tones + 1]
    for number, (width, strength) in enumerate(sides):
        arrives, across = swept(
            on.areas, 0.12 + 0.2 * number, 0.95, width, [-0.7, 0.4, -1.1], on.chance
        )
        tone = np.clip((0.78 - 0.17 * number - light) * 1.7, 0, 1) * strength
        pressed = tone * (0.82 + 0.3 * smooth_step(0.75, 1, across)) * near
        cover = on.placed(pressed)
        caught_on_the_grain = smooth_step(-1.6, 1.2, tooth + 4 * (cover - 0.3))
        found.append(
            Drawn(
                on.flat(),
                np.clip(cover * 1.25, 0, 1) * caught_on_the_grain,
                on.placed(arrives),
                0.02,
            )
        )
    return [*found, lines]


def _in_flat_patches(picture: Picture, reach: float, alike: float) -> Picture:
    return np.asarray(cv2.pyrMeanShiftFiltering(picture, reach, alike), np.uint8)


def ink(on: Scene) -> list[Drawn]:
    tier = on.tier
    inside = on.subject.mask > 0.5
    calm = on._replace(plan=_in_flat_patches(on.plan, 10, 26))
    arrives, across = swept(on.areas, 0.45, 0.97, 15, [0.35, -0.5, 1.2], on.chance)
    dry = np.where(across < 0.12, 0.04, 0)
    black = 0.17 + 0.02 * tier.tones - dry - _left_empty(calm, 1.6)
    black = np.where(patches_over(inside & (black > 0), 0.0002), black, -0.3)
    filled = on.placed(cv2.GaussianBlur(black, (0, 0), 1), cv2.INTER_CUBIC)
    found = [
        _lines(on, _calmer_lines_behind(on, 1, 1, 2.2), tier.lines_done, 1, 1.6),
        Drawn(on.flat(), np.clip(filled * 22 + 0.3, 0, 1), on.placed(arrives), 0.01),
    ]
    return found if tier.toned == 0 else [*found, _hatched_behind(on, calm)]


def _hatched_behind(on: Scene, calm: Scene) -> Drawn:
    arrives, across = swept(on.areas, 0.5, 0.97, 7.5, [-0.8, -0.7, -0.9], on.chance)
    dark = np.where(on.subject.mask > 0.5, 0, 0.42 - _left_empty(calm, 4))
    dark = np.where(patches_over(dark > 0, 0.003), dark, 0)
    fading = 1 - 0.6 * np.clip(on.subject.away / on.tier.toned, 0, 1)
    thick = np.clip(dark, 0, 0.3) * fading * _near(on)
    hatch = smooth_step(0, 0.12, thick - np.abs(across - 0.5)) * (thick > 0.02)
    cover = np.clip(on.placed(hatch, cv2.INTER_CUBIC), 0, 1)
    return Drawn(on.flat(), cover, on.placed(arrives), 0.01)


def _flat_colours(on: Scene) -> Picture:
    alike, vivid, lifted = 34, 1.55, 0.14
    calm = cv2.medianBlur(_in_flat_patches(on.plan, 12, alike), 9)
    lab = cv2.cvtColor(calm, cv2.COLOR_RGB2LAB).astype(np.float32)
    lab[..., 1:] = 128 + (lab[..., 1:] - 128) * vivid
    lab[..., 0] = lab[..., 0] * (1 - lifted) + 255 * lifted
    whole = np.clip(lab, 0, 255).astype(np.uint8)
    return np.asarray(cv2.cvtColor(whole, cv2.COLOR_LAB2RGB), np.uint8)


def marker(on: Scene) -> list[Drawn]:
    tier = on.tier
    colours = _flat_colours(on)
    near = _near(on)
    tip = {1: 34.0, 2: 28.0, 3: 24.0}[tier.tones]
    arrives, across = swept(on.areas, 0.15, 0.93, tip, [-0.42, -0.5, -0.36], on.chance)
    overlapping = smooth_step(0.86, 0.9, across)
    streaks = noise((on.plan.shape[1], on.plan.shape[0]), 3, on.chance) * 1.5
    shade = on.placed(1 - 0.16 * overlapping)[..., None]
    painted = cv2.resize(colours, on.size, interpolation=cv2.INTER_LINEAR)
    toned = np.clip(painted * shade + on.placed(streaks)[..., None], 0, 255)
    gaps = 1 - 0.9 * (across < 0.05) * (_lightness(on, 3) > 0.35)
    fill = Drawn(
        toned.astype(np.uint8), on.placed(near * gaps) * 0.94, on.placed(arrives), 0.01
    )
    field = _tier_lines(on, 1.3, 1.3)
    return [fill, _lines(on, field, tier.lines_done, 1, 1.4)]


def _first_load(on: Scene, light: Plane) -> Plane:
    size = light.shape[1::-1]
    pools = 0.07 * noise(size, 60, on.chance) + 0.03 * noise(size, 16, on.chance)
    return np.asarray(0.9 - 0.36 * smooth_step(0.7, 1, light) + pools, np.float32)


def _shadow_load(on: Scene, light: Plane) -> Plane:
    return np.asarray(0.85 * smooth_step(0.72, 0.45, light), np.float32)


class Wash(NamedTuple):
    patches: tuple[float, float]
    smooth: int
    soft: float
    vivid: float
    lifted: float
    tones: int
    bleeds: Share
    load: Callable[[Scene, Plane], Plane]


WASHES = (
    Wash((16, 44), 11, 1.6, 1.5, 0.16, 4, 1, _first_load),
    Wash((9, 30), 5, 0.9, 1.6, 0, 5, 0.4, _shadow_load),
)


def _in_steps(light: Plane, steps: int) -> Plane:
    whole = np.floor(light * steps)
    return np.asarray(
        (whole + smooth_step(0.32, 0.68, light * steps - whole)) / steps, np.float32
    )


def _washed_colours(on: Scene, wash: Wash) -> tuple[Picture, Plane]:
    flat = cv2.medianBlur(_in_flat_patches(on.plan, *wash.patches), wash.smooth)
    lab = cv2.cvtColor(flat, cv2.COLOR_RGB2LAB).astype(np.float32)
    low, high = _tones(on, lab[..., 0])
    spread = high - low
    light = _in_steps(np.clip((lab[..., 0] - low) / spread, 0, 1), wash.tones)
    lab[..., 0] = (low + light * spread) * (1 - wash.lifted) + 255 * wash.lifted
    lab[..., 1:] = 128 + (lab[..., 1:] - 128) * wash.vivid
    whole = np.clip(lab, 0, 255).astype(np.uint8)
    colours = cv2.GaussianBlur(
        cv2.cvtColor(whole, cv2.COLOR_LAB2RGB), (0, 0), wash.soft
    )
    return np.asarray(colours, np.uint8), light


def _wet(on: Scene) -> tuple[Plane, Plane]:
    toned, mask = on.tier.toned, on.subject.mask
    if not 0 < toned < 1:
        everywhere = np.ones_like(mask)
        return (everywhere if toned else mask), everywhere
    size = mask.shape[1::-1]
    ragged = 0.045 * noise(size, 170, on.chance) + 0.012 * noise(size, 22, on.chance)
    edge = smooth_step(toned + 0.012, toned - 0.012, on.subject.away + ragged)
    thinned = 0.35 + 0.65 * smooth_step(1.1 * toned, 0.1 * toned, on.subject.away)
    return np.maximum(edge, mask), np.maximum(thinned, mask)


def watercolour(on: Scene) -> list[Drawn]:
    size = on.plan.shape[1::-1]
    bleed = [noise(size, 30, on.chance) * 3 * on.loose for _ in range(2)]
    wet, strength = _wet(on)
    wet = _moved(wet, bleed[1], bleed[0])
    dried_edge = 0.8 * np.clip(wet - cv2.GaussianBlur(wet, (0, 0), 5), 0, 1)
    found = []
    for number, wash in enumerate(WASHES):
        colours, light = _washed_colours(on, wash)
        across, down = (wash.bleeds * each for each in bleed)
        colours, light = _moved(colours, across, down), _moved(light, across, down)
        load = wash.load(on, light)
        settled = np.clip(cv2.GaussianBlur(light, (0, 0), 4) - light, 0, 0.2)
        cover = np.clip(load + settled + dried_edge, 0, 0.97) * wet * strength
        grain = 1 + 0.08 * _tooth(on, 1.6)
        arrives = bloomed(on.areas, 0.12 + 0.34 * number, 0.92, on.chance)
        painted = cv2.resize(colours, on.size, interpolation=cv2.INTER_CUBIC)
        found.append(
            Drawn(
                np.asarray(painted, np.uint8),
                np.clip(on.placed(cover) * grain, 0, 1),
                on.placed(arrives),
                0.07,
            )
        )
    field = _calmer_lines_behind(on, 0.8, 1.5, 3)
    return [*found, _lines(on, field, 0.6, 0.6, 0.5)]


def outline(on: Scene) -> list[Drawn]:
    tier, width = on.tier, 4.5
    field = outline_field(on.subject, width)
    inner = line_field(on.plan, on.angles, on.subject, 1.5, 0, 1.5 * tier.shortest)
    field = np.maximum(field, inner)
    return [_lines(on, field, 0.94, 1, 1.4)]


KINDS = {
    "ink": ink,
    "watercolour": watercolour,
    "pencil": pencil,
    "charcoal": charcoal,
    "marker": marker,
    "outline": outline,
}
