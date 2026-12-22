from typing import NamedTuple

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
    patchwork,
    pen_arrives,
    swept,
)
from pocketmagpie.layers.planned import Picture, Plane, Share, smooth_step
from pocketmagpie.layers.subject import Subject


class Tier(NamedTuple):
    reach: Share
    toned: Share
    line: float
    shortest: Share
    lines_done: Share
    tones: int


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
    names: NDArray[np.int32]
    size: tuple[int, int]
    loose: Share
    tier: Tier
    line_colour: list[int]
    chance: np.random.Generator

    @property
    def lit(self) -> bool:
        return sum(self.line_colour) > 3 * 127

    def placed(self, plane: np.ndarray, way: int = cv2.INTER_LINEAR) -> Plane:
        return np.asarray(
            cv2.resize(plane.astype(np.float32), self.size, interpolation=way),
            np.float32,
        )

    def areas(self) -> Patchwork:
        return patchwork(self.names, self.subject)

    def flat(self) -> NDArray[np.float32]:
        return np.array(self.line_colour, np.float32)


def _lines(on: Scene, field: Plane, done: Share, firm: float, crisp: float) -> Drawn:
    arrives = pen_arrives(field, on.angles, on.subject, 0, done, on.chance)
    drawn = on.placed(field, cv2.INTER_CUBIC)
    cover = np.clip(drawn * crisp + 0.35, 0, 1) * smooth_step(-0.8, -0.1, drawn) * firm
    return Drawn(on.flat(), cover, on.placed(arrives, cv2.INTER_NEAREST), 0.012)


def _lighter_first_try(on: Scene, drawn: Drawn, by: float) -> Drawn:
    width, height = on.size
    reach = by * height / 960
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    shift = [on.placed(noise((96, 160), 26, on.chance)) * reach for _ in range(2)]
    moved = x + shift[0] + 0.5 * reach, y + shift[1] - 0.4 * reach
    cover = cv2.remap(drawn.cover, *moved, cv2.INTER_LINEAR)
    arrives = cv2.remap(drawn.arrives, *moved, cv2.INTER_NEAREST)
    return drawn._replace(
        cover=np.asarray(0.5 * cover, np.float32),
        arrives=np.asarray(np.maximum(arrives - 0.05, 0), np.float32),
    )


def _lightness(on: Scene, soft: float) -> Plane:
    grey = cv2.cvtColor(on.plan, cv2.COLOR_RGB2LAB)[..., 0]
    grey = cv2.GaussianBlur(grey, (0, 0), soft).astype(np.float32)
    low, high = np.percentile(grey, (2, 96))
    light = np.clip((grey - low) / max(float(high - low), 1), 0, 1)
    return np.asarray(1 - light if on.lit else light, np.float32)


def _tooth(on: Scene, coarse: float) -> Plane:
    fine = on.chance.normal(0, 1, on.size[::-1]).astype(np.float32)
    scale = on.size[1] / 960
    rough = cv2.GaussianBlur(fine, (0, 0), 0.5 * coarse * scale + 0.2)
    wide = cv2.GaussianBlur(fine, (0, 0), 1.4 * coarse * scale + 0.3)
    both = rough / float(rough.std()) + 0.7 * wide / float(wide.std())
    return np.asarray(both / float(both.std()), np.float32)


def _near(on: Scene) -> Plane:
    rough = min(0.05 * on.loose + 0.01, on.tier.toned)
    return kept_near(on.subject, on.tier.toned, rough, on.chance)


def first_sketch(on: Scene) -> list[Drawn]:
    field = line_field(on.plan, on.angles, on.subject, 1.9, 1, 0.045)
    firm = _lines(on, field, 1, 0.85, 0.45)
    tooth = np.clip(0.8 + 0.3 * _tooth(on, 1), 0.15, 1.1)
    firm = firm._replace(cover=np.minimum(firm.cover * tooth, 1))
    return [_lighter_first_try(on, firm, 9 * on.loose), firm]


def pencil(on: Scene) -> list[Drawn]:
    tier = on.tier
    field = line_field(
        on.plan, on.angles, on.subject, 0.85 * tier.line, tier.reach, tier.shortest
    )
    firm = _lines(on, field, tier.lines_done, 0.92, 0.45)
    tooth = np.clip(0.8 + 0.3 * _tooth(on, 1), 0.15, 1.1)
    firm = firm._replace(cover=np.minimum(firm.cover * tooth, 1))
    light = _lightness(on, 5)
    near = _near(on)
    found = [_lighter_first_try(on, firm, 7 * on.loose), firm]
    width = 8.5
    for number, darkest in enumerate((0.5, 0.34, 0.18)[: tier.tones]):
        slant = (-0.95, -0.75, -1.2)[number]
        arrives, across = swept(
            on.areas(), 0.3 + 0.08 * number, 0.97, width, [slant], on.chance
        )
        thick = np.clip(1.1 * (darkest + 0.1 - light) / 0.5, 0, 0.34)
        hatch = smooth_step(0, 0.14, thick - np.abs(across - 0.5)) * (light < darkest)
        cover = np.minimum(on.placed(hatch * near) * tooth * 0.62, 1)
        found.append(Drawn(on.flat(), cover, on.placed(arrives), 0.012))
    return found


def ink(on: Scene) -> list[Drawn]:
    tier = on.tier
    field = line_field(
        on.plan, on.angles, on.subject, 1.15 * tier.line, tier.reach, tier.shortest
    )
    light = _lightness(on, 2.2)
    black = 0.17 + 0.02 * tier.tones
    arrives, across = swept(on.areas(), 0.45, 0.97, 15, [0.35, -0.5, 1.2], on.chance)
    dry = np.where(across < 0.12, 0.06, 0)
    filled = on.placed(
        np.minimum(black - dry - light, _near(on) - 0.5), cv2.INTER_CUBIC
    )
    return [
        _lines(on, field, tier.lines_done, 1, 1.6),
        Drawn(on.flat(), np.clip(filled * 22 + 0.3, 0, 1), on.placed(arrives), 0.01),
    ]


def charcoal(on: Scene) -> list[Drawn]:
    tier = on.tier
    field = line_field(
        on.plan, on.angles, on.subject, 1.9 * tier.line, tier.reach, 1.5 * tier.shortest
    )
    tooth = _tooth(on, 2.2)
    lines = _lines(on, field, tier.lines_done, 1, 0.22)
    lines = lines._replace(cover=np.clip(lines.cover * (1.05 + 0.25 * tooth), 0, 1))
    light = _lightness(on, 6)
    near = _near(on)
    found = []
    for number, (width, strength) in enumerate(((58, 0.75), (30, 0.7), (17, 0.7))):
        if number > tier.tones:
            break
        arrives, across = swept(
            on.areas(), 0.12 + 0.2 * number, 0.95, width, [-0.7, 0.4, -1.1], on.chance
        )
        tone = np.clip((0.78 - 0.17 * number - light) * 1.7, 0, 1) * strength
        pressed = tone * (0.82 + 0.3 * smooth_step(0.75, 1, across)) * near
        cover = on.placed(pressed)
        # Charcoal's side only touches the top of the paper's grain.
        caught = smooth_step(-1.6, 1.2, tooth + 4 * (cover - 0.3))
        found.append(
            Drawn(
                on.flat(),
                np.clip(cover * 1.25, 0, 1) * caught,
                on.placed(arrives),
                0.02,
            )
        )
    return [*found, lines]


def _flat_colours(on: Scene, levels: float, vivid: float, lifted: float) -> Picture:
    calm = cv2.pyrMeanShiftFiltering(
        cv2.cvtColor(on.plan, cv2.COLOR_RGB2BGR), 12, levels
    )
    lab = cv2.cvtColor(cv2.medianBlur(calm, 9), cv2.COLOR_BGR2LAB).astype(np.float32)
    lab[..., 1:] = 128 + (lab[..., 1:] - 128) * vivid
    lab[..., 0] = lab[..., 0] * (1 - lifted) + 255 * lifted
    whole = np.clip(lab, 0, 255).astype(np.uint8)
    return np.asarray(cv2.cvtColor(whole, cv2.COLOR_LAB2RGB), np.uint8)


def marker(on: Scene) -> list[Drawn]:
    tier = on.tier
    colours = _flat_colours(on, 34, 1.55, 0.14)
    near = _near(on)
    tip = {1: 34.0, 2: 28.0, 3: 24.0}[tier.tones]
    arrives, across = swept(
        on.areas(), 0.15, 0.93, tip, [-0.42, -0.5, -0.36], on.chance
    )
    # Marker ink is see-through, so strokes are darker where they overlap.
    twice = smooth_step(0.86, 0.9, across)
    streaks = noise((on.plan.shape[1], on.plan.shape[0]), 3, on.chance) * 1.5
    shade = on.placed(1 - 0.16 * twice)[..., None]
    painted = cv2.resize(colours, on.size, interpolation=cv2.INTER_LINEAR)
    toned = np.clip(painted * shade + on.placed(streaks)[..., None], 0, 255)
    gaps = 1 - 0.9 * (across < 0.05) * (_lightness(on, 3) > 0.35)
    fill = Drawn(
        toned.astype(np.uint8), on.placed(near * gaps) * 0.94, on.placed(arrives), 0.01
    )
    field = line_field(
        on.plan, on.angles, on.subject, 1.3 * tier.line, tier.reach, 1.3 * tier.shortest
    )
    return [fill, _lines(on, field, tier.lines_done, 1, 1.4)]


def watercolour(on: Scene) -> list[Drawn]:
    tier = on.tier
    height, width = on.plan.shape[:2]
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    bleed = [noise((width, height), 34, on.chance) * 5 * on.loose for _ in range(2)]
    near = _near(on)
    found = []
    for number, (soft, vivid, strength) in enumerate(((9, 1.7, 0.8), (3, 1.8, 0.85))):
        flat = _flat_colours(on, 30, vivid, 0.10 - 0.08 * number)
        soaked = cv2.GaussianBlur(flat, (0, 0), soft)
        colours = cv2.remap(
            soaked, x + bleed[0], y + bleed[1], cv2.INTER_LINEAR, None, 1
        )
        light = _lightness(on, 1.5 * soft)
        load = np.clip(1.3 - light * 0.6, 0, 1) if number == 0 else 1 - light
        reach = near if number == 0 else near * smooth_step(0.35, 0.65, 1 - light)
        wet = np.asarray(
            cv2.remap(reach, x + bleed[1], y + bleed[0], cv2.INTER_LINEAR, None, 1)
        )
        # Pigment gathers where a wash dries last, at its edge.
        rim = np.clip(wet - cv2.GaussianBlur(wet, (0, 0), 5), 0, 1) * 1.3
        pools = 0.10 * noise((width, height), 46, on.chance)
        cover = np.clip((load * strength + rim + pools) * wet, 0, 0.96)
        arrives = bloomed(on.areas(), 0.12 + 0.34 * number, 0.97, on.chance)
        grain = 1 + 0.07 * _tooth(on, 1.6)
        painted = cv2.resize(colours, on.size, interpolation=cv2.INTER_LINEAR)
        found.append(
            Drawn(
                np.asarray(painted, np.uint8),
                on.placed(cover) * grain,
                on.placed(arrives),
                0.07,
            )
        )
    field = line_field(
        on.plan, on.angles, on.subject, tier.line, tier.reach, 1.2 * tier.shortest
    )
    return [*found, _lines(on, field, 0.6, 0.62, 0.5)]


def outline(on: Scene) -> list[Drawn]:
    tier, width = on.tier, 4.5
    field = outline_field(on.subject, width)
    inner = line_field(
        on.plan, on.angles, on.subject, 1.5, tier.toned, 1.5 * tier.shortest
    )
    field = np.maximum(field, inner)
    return [_lines(on, field, 0.94, 1, 1.4)]


KINDS = {
    "pencil": pencil,
    "ink": ink,
    "charcoal": charcoal,
    "marker": marker,
    "watercolour": watercolour,
    "outline": outline,
}
