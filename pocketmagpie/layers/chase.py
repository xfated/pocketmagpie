import math
from collections.abc import Iterator, Sequence
from functools import cache
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.layers import cached_layer, drawn_once_while_held
from pocketmagpie.layers.chase_assets import Shape, assets, path_commands
from pocketmagpie.layers.chase_motion import (
    SMEAR_OF_DISTANCE,
    BirdNow,
    Body,
    CatNow,
    FeatherNow,
    Points,
    Puff,
)

VERSION = 3
SUBPIXEL_BITS = 4
CURVE_POINTS = 18
CIRCLE_POINTS = 32
FINEST_SUPERSAMPLING = 4
MOST_SUPERSAMPLED_PIXELS = 4_000_000

# Logo coordinates, to fit the contours in signoff.json.
LOGO_MIDDLE = (108, 110)
LOGO_SCALE = 0.72
NEAR_WING_ROOT, FAR_WING_ROOT = (100, 82), (116, 74)
LEAST_SPREAD = 0.16

# Cat units: measured on the reference drawings of chase.json's poses.
CAT_PIVOT = 50
SPINE_POINTS = 22
STRIPES_AT = (4, 8, 12)
PAW_HIGHEST_ON_GROUND = -5
FORE_LEG, HIND_LEG = (62, 10.5), (74, 16.0)

SHADOW_WIDTHS = 210, 90
SHADOW_HIGH, SHADOW_BELOW = 13, 0.5
SHADOW_GONE_AT_HEIGHT = 200
DUST_CIRCLES = 5
DUST_STRENGTH = 0.8
ROW_HIGH_UNITS = 7
ROW_KNOTS = 256
LEAST_TRAIL_UNITS = 9
TRAIL_STEP_UNITS = 1.5

Matrix = NDArray[np.float64]
Outline = NDArray[np.float64]
Picture = NDArray[np.uint8]
Affine = tuple[float, float, float, float, float, float]
Colour = tuple[int, int, int]
STILL: Affine = (1, 0, 0, 0, 1, 0)


class Stage(NamedTuple):
    ppu: float
    ground: tuple[float, float]
    way: int
    shadow: float
    light: Colour
    seed: int


class Frame(NamedTuple):
    cat: CatNow
    bird: BirdNow
    dust: tuple[Puff, ...]
    feather: FeatherNow | None
    scene: Affine


class Fill(NamedTuple):
    colour: str
    outline: Outline
    inside: tuple[Outline, ...] = ()


class Patch(NamedTuple):
    pixels: Picture
    left: int
    top: int


def _move(x: float, y: float) -> Matrix:
    return np.array([[1, 0, x], [0, 1, y], [0, 0, 1]], float)


def _scale(x: float, y: float) -> Matrix:
    return np.array([[x, 0, 0], [0, y, 0], [0, 0, 1]], float)


def _turn(degrees: float) -> Matrix:
    angle = math.radians(degrees)
    cos, sin = math.cos(angle), math.sin(angle)
    return np.array([[cos, -sin, 0], [sin, cos, 0], [0, 0, 1]], float)


def _placed(matrix: Matrix, outline: Outline) -> Outline:
    return np.asarray(outline @ matrix[:2, :2].T + matrix[:2, 2])


def _bezier(*corners: Outline) -> Outline:
    t = np.linspace(0, 1, CURVE_POINTS)[:, None]
    degree = len(corners) - 1
    return np.asarray(
        sum(
            math.comb(degree, n) * (1 - t) ** (degree - n) * t**n * corner
            for n, corner in enumerate(corners)
        )
    )


@cache
def _outline(path: str) -> Outline:
    points: list[Outline] = []
    for command, numbers in path_commands(path):
        if command == "Z":
            continue
        given = np.array(numbers, float).reshape(-1, 2)
        if command in "ML":
            points.append(given)
        else:
            points.append(_bezier(points[-1][-1], *given))
    return np.concatenate(points)


def _shapes(shapes: Sequence[Shape], matrix: Matrix) -> list[Fill]:
    return [Fill(s.colour, _placed(matrix, _outline(s.path))) for s in shapes]


def _ellipse(x: float, y: float, wide: float, high: float) -> Outline:
    angles = np.linspace(0, math.tau, CIRCLE_POINTS, endpoint=False)
    round_ = np.stack([np.cos(angles), np.sin(angles)], axis=1)
    return np.asarray(round_ * (wide / 2, high / 2) + (x, y))


def _tube(line: Outline, radii: Outline) -> list[Outline]:
    circles = [
        _ellipse(x, y, 2 * r, 2 * r) for (x, y), r in zip(line, radii, strict=True)
    ]
    sides = []
    for a, b, r, s in zip(line[:-1], line[1:], radii[:-1], radii[1:], strict=True):
        along = b - a
        length = math.hypot(*along)
        if length <= abs(r - s) + 1e-6:
            continue
        across = np.array([-along[1], along[0]]) / length
        sides.append(
            np.array([a + across * r, b + across * s, b - across * s, a - across * r])
        )
    return [*circles, *sides]


def _leg(root: Outline, paw: Outline, hind: bool) -> list[Outline]:
    reach, thick = HIND_LEG if hind else FORE_LEG
    along = paw - root
    length = max(math.hypot(*along), 1)
    bend = max(0, 1 - (length / reach) ** 2) * 22 + 4
    across = np.array([-along[1], along[0]]) / length
    knee = root + along * 0.48 + across * bend * (-1 if hind else 1)
    line = _bezier(root, knee + (knee - (root + paw) / 2) * 0.7, paw)
    t = np.linspace(0, 1, len(line))
    on_ground = paw[1] > PAW_HIGHEST_ON_GROUND - 1
    toe = paw + (5, -1) if on_ground else paw + along / length * 4
    radii = thick * (1 - t) ** 1.3 + 5.2
    return [*_tube(line, radii), _ellipse(toe[0], toe[1] - 0.5, 18, 11)]


def _legs(pose: Points, near: bool) -> list[Outline]:
    points = np.array(pose, float)
    points[8::2] = np.minimum(points[8::2], PAW_HIGHEST_ON_GROUND)
    hip, shoulder = points[0:2], points[2:4]
    fore = points[7:9] if near else points[9:11]
    hind = points[11:13] if near else points[13:15]
    aside = 0 if near else 5
    return [
        *_leg(shoulder + (aside - 2, 9), fore, hind=False),
        *_leg(hip + (aside + 4, 7), hind, hind=True),
    ]


def _tail(pose: Points, wag: float) -> tuple[Outline, Outline]:
    start = np.array(pose[0:2]) + (-12, -6)
    line = _bezier(start, start + (-44, -6), start + (-86, -22 + wag))
    t = np.linspace(0, 1, len(line))
    line[:, 1] += np.sin(t * 4.2 + wag * 0.05) * 7 * t
    return line, 7.5 - 2.2 * t


def _torso(pose: Points) -> tuple[list[Outline], Outline]:
    hip, shoulder = np.array(pose[0:2]), np.array(pose[2:4])
    arch, head = pose[4], np.array(pose[5:7])
    middle = (hip + shoulder) / 2 + (0, -arch * 1.7 + 3)
    t = np.linspace(0, 1, SPINE_POINTS)
    spine = np.asarray(
        (1 - t[:, None]) ** 2 * hip
        + 2 * t[:, None] * (1 - t[:, None]) * middle
        + t[:, None] ** 2 * shoulder
    )
    waist = np.sin(t * math.pi) ** 2 * np.where(t < 0.7, 1, 0.6)
    radii = 18.5 - 6 * waist + 1.5 * t
    neck = np.array([shoulder + (4, -2), (shoulder + head) / 2 + (0, 1), head])
    return [*_tube(spine, radii), *_tube(neck, np.array([17.5, 14, 13]))], spine


def _cat_fills(cat: CatNow, matrix: Matrix) -> list[Fill]:
    looks = assets().cat

    def filled(colour: str, outlines: list[Outline]) -> list[Fill]:
        return [Fill(colour, _placed(matrix, each)) for each in outlines]

    def legs(colour: str, near: bool) -> list[Fill]:
        poses = [cat.pose, *cat.ghosts]
        return filled(colour, [each for p in poses for each in _legs(p, near)])

    line, radii = _tail(cat.pose, cat.wag)
    torso, spine = _torso(cat.pose)
    body = filled("orange", torso)
    inside = tuple(fill.outline for fill in body)
    stripes = []
    for n in STRIPES_AT:
        along = spine[n + 1] - spine[n - 1]
        slope = math.degrees(math.atan2(along[1], along[0]))
        [stripe] = _shapes([looks.stripe], matrix @ _move(*spine[n]) @ _turn(slope))
        stripes.append(stripe._replace(inside=inside))
    head = matrix @ _move(*cat.pose[5:7]) @ _turn(cat.tilt)
    face = [*looks.far_ear, *looks.head, *looks.ear]
    face += [*looks.muzzle, *looks.eye, *looks.nose]
    return [
        *legs("deep", near=False),
        *filled("orange", _tube(line, radii)),
        *filled("cream", _tube(line[-6:], radii[-6:] + 0.3)),
        *body,
        *stripes,
        *legs("orange", near=True),
        *_shapes(face, head),
    ]


def _bird_fills(bird: BirdNow, matrix: Matrix) -> list[Fill]:
    # Deferred: signoff imports compose, which imports the effects and so this module.
    from pocketmagpie.signoff import shapes

    looks = assets().magpie
    body = shapes().bird[0]
    lean = looks.lean
    logo = (
        matrix
        @ _scale(LOGO_SCALE, LOGO_SCALE)
        @ _turn(lean)
        @ _move(-LOGO_MIDDLE[0], -LOGO_MIDDLE[1])
    )

    def wing(flap: float, far: bool) -> list[Fill]:
        spread = flap
        if abs(flap) <= LEAST_SPREAD:
            spread = math.copysign(LEAST_SPREAD, flap or 1)
        root = FAR_WING_ROOT if far else NEAR_WING_ROOT
        opened = logo @ _move(*root) @ _turn(-lean * 0.6) @ _scale(1.08, -spread * 1.1)
        parts = [looks.wing, looks.white] + ([] if far else [looks.blue])
        return _shapes(parts, opened)

    flaps = [*bird.ghosts, bird.flap]
    return [
        *(fill for flap in flaps for fill in wing(flap * 0.85 + 0.12, far=True)),
        *_shapes([looks.belly], logo),
        Fill("ink", _placed(logo, body)),
        *_shapes([looks.eye], logo),
        *(fill for flap in flaps for fill in wing(flap, far=False)),
    ]


def _rgb(colour: str, light: Colour) -> Colour:
    text = assets().colours[colour]
    red, green, blue = (
        round(int(text[i : i + 2], 16) * light[n] / 255)
        for n, i in enumerate((1, 3, 5))
    )
    return red, green, blue


def _fill(
    drawn: Picture,
    outline: Outline,
    origin: Outline,
    fine: int,
    value: int | tuple[int, ...],
) -> None:
    corners = (outline - origin) * fine - 0.5
    exact = np.round(corners * 2**SUBPIXEL_BITS).astype(np.int32)
    cv2.fillPoly(drawn, [exact], value, cv2.LINE_8, SUBPIXEL_BITS)


def _painted(fills: list[Fill], light: Colour, window: tuple[int, ...]) -> Patch | None:
    """Premultiplied RGBA of the fills, as far as they lie inside the window."""
    everything = np.concatenate([fill.outline for fill in fills])
    low = np.maximum(np.floor(everything.min(0)) - 1, window[:2]).astype(int)
    high = np.minimum(np.ceil(everything.max(0)) + 1, window[2:]).astype(int)
    if (high <= low).any():
        return None
    width, height = high - low
    fine = FINEST_SUPERSAMPLING
    while fine > 1 and width * height * fine**2 > MOST_SUPERSAMPLED_PIXELS:
        fine -= 1
    size = (height * fine, width * fine)
    drawn = np.zeros((*size, 4), np.uint8)
    masks: dict[int, Picture] = {}
    for colour, outline, inside in fills:
        value = (*_rgb(colour, light), 255)
        if not inside:
            _fill(drawn, outline, low, fine, value)
            continue
        if id(inside) not in masks:
            mask = np.zeros(size, np.uint8)
            for each in inside:
                _fill(mask, each, low, fine, 255)
            masks[id(inside)] = mask
        clipped = np.zeros(size, np.uint8)
        _fill(clipped, outline, low, fine, 255)
        drawn[(clipped & masks[id(inside)]) > 0] = value
    small = cv2.resize(drawn, (int(width), int(height)), interpolation=cv2.INTER_AREA)
    return Patch(np.asarray(small, np.uint8), int(low[0]), int(low[1]))


def _over(under: Picture, top: Picture) -> Picture:
    """Both premultiplied."""
    showing = 255 - top[..., 3:].astype(np.uint16)
    below = (under.astype(np.uint16) * showing + 127) // 255
    return np.asarray(np.minimum(top + below, 255), np.uint8)


def _overlap(page: Picture, patch: Patch) -> tuple[Picture, Picture] | None:
    high, wide = page.shape[:2]
    rows, columns = patch.pixels.shape[:2]
    left, top = max(patch.left, 0), max(patch.top, 0)
    right = min(patch.left + columns, wide)
    bottom = min(patch.top + rows, high)
    if right <= left or bottom <= top:
        return None
    return (
        page[top:bottom, left:right],
        patch.pixels[
            top - patch.top : bottom - patch.top,
            left - patch.left : right - patch.left,
        ],
    )


def _put(page: Picture, patch: Patch | None, strength: float = 1) -> None:
    if patch is None or not (found := _overlap(page, patch)):
        return
    under, top = found
    if strength < 1:
        top = np.asarray(np.rint(top * strength), np.uint8)
    under[...] = _over(under, top)


@cache
def _row_knots(seed: int) -> NDArray[np.float64]:
    return np.random.default_rng([seed, 1]).random(ROW_KNOTS) ** 1.7


def smeared(patch: Patch, back: Outline, stage: Stage, ground: float) -> Patch:
    """Dry-brush trails: every row is dragged back by its own length, with hard ends."""
    length = math.hypot(*back)
    if length < LEAST_TRAIL_UNITS * stage.ppu:
        return patch
    source = patch.pixels
    high, wide = source.shape[:2]
    way = back / length
    reach = np.round(way * length).astype(int)
    grown = np.abs(reach)
    out = np.zeros((high + grown[1], wide + grown[0], 4), np.uint8)
    start = np.where(reach < 0, grown, 0)
    rows = (np.arange(high) + patch.top - ground) / (ROW_HIGH_UNITS * stage.ppu)
    knots = _row_knots(stage.seed)
    lengths = np.interp(rows, np.arange(ROW_KNOTS), knots, period=ROW_KNOTS)
    solid = source[..., 3] > 127
    step = max(1, round(TRAIL_STEP_UNITS * stage.ppu))
    for k in range(int(length), 0, -step):
        kept = solid & (lengths * length >= k)[:, None]
        x, y = start + np.round(way * k).astype(int)
        np.copyto(out[y : y + high, x : x + wide], source, where=kept[..., None])
    x, y = start
    own = out[y : y + high, x : x + wide]
    own[...] = _over(own, source)
    return Patch(out, patch.left - int(start[0]), patch.top - int(start[1]))


def _world(stage: Stage, scene: Affine) -> Matrix:
    """From cat units, y down from the ground, to pixels of the picture."""
    camera = np.array([*scene, 0, 0, 1], float).reshape(3, 3)
    across = stage.way * stage.ppu
    return np.asarray(camera @ _move(*stage.ground) @ _scale(across, stage.ppu))


def _actor(world: Matrix, body: Body, size: float) -> Matrix:
    pivot = CAT_PIVOT * size
    long = 1 + body.stretch
    return np.asarray(
        world
        @ _move(body.x, -body.height)
        @ _scale(body.facing, 1)
        @ _move(0, -pivot)
        @ _turn(body.turn)
        @ _scale(long, long**-0.7)
        @ _move(0, pivot)
        @ _scale(size, size)
    )


def _animal(
    page: Picture,
    stage: Stage,
    world: Matrix,
    fills: list[Fill],
    body: Body,
    moved: tuple[float, float],
) -> None:
    back = world[:2, :2] @ (-moved[0], moved[1]) * (body.smear * SMEAR_OF_DISTANCE)
    trail = math.ceil(math.hypot(*back)) + 2
    height, width = page.shape[:2]
    reachable = (-trail, -trail, width + trail, height + trail)
    if patch := _painted(fills, stage.light, reachable):
        ground = float(_placed(world, np.zeros((1, 2)))[0, 1])
        _put(page, smeared(patch, back, stage, ground))


def _shadows(page: Picture, stage: Stage, world: Matrix, frame: Frame) -> None:
    window = (0, 0, page.shape[1], page.shape[0])
    for body, width in zip(
        (frame.cat.body, frame.bird.body), SHADOW_WIDTHS, strict=True
    ):
        height = max(0.0, body.height / SHADOW_GONE_AT_HEIGHT)
        strength = stage.shadow * max(0.0, 1 - height)
        if strength <= 0 or height >= 1:
            continue
        wide = width * (1 - 0.3 * height)
        flat = _ellipse(body.x, SHADOW_BELOW, wide, SHADOW_HIGH)
        fills = [Fill("ink", _placed(world, flat))]
        _put(page, _painted(fills, stage.light, window), strength)


def _dust_fills(puff: Puff, world: Matrix, seed: int) -> list[Fill]:
    chance = np.random.default_rng([seed, 2, puff.number])
    size = puff.strength * DUST_STRENGTH
    spread = 1 - (1 - puff.age) ** 3
    swell = (1 - puff.age) ** 0.7 * min(1, puff.age * 5 + 0.4)
    fills = []
    for _ in range(DUST_CIRCLES):
        angle = chance.random() * 2.4 + 2.0
        away = (18 + 46 * chance.random()) * size * spread
        radius = (9 + 13 * chance.random()) * size * swell
        x = puff.x + away * math.cos(angle) * 1.4
        y = -6 - away * abs(math.sin(angle)) * 0.55
        ball = _ellipse(x, y, 2 * radius, 2 * radius)
        fills.append(Fill("cream", _placed(world, ball)))
    return fills


def picture(frame: Frame, stage: Stage, size: tuple[int, int]) -> Picture:
    width, height = size
    page = np.zeros((height, width, 4), np.uint8)
    window = (0, 0, width, height)
    world = _world(stage, frame.scene)
    _shadows(page, stage, world, frame)
    extras = [
        fill for puff in frame.dust for fill in _dust_fills(puff, world, stage.seed)
    ]
    if feather := frame.feather:
        lost = world @ _move(feather.x, -feather.height) @ _turn(feather.turn)
        extras += _shapes(assets().feather, lost)
    if extras:
        _put(page, _painted(extras, stage.light, window))
    bird = _actor(world, frame.bird.body, assets().magpie.size)
    _animal(
        page,
        stage,
        world,
        _bird_fills(frame.bird, bird),
        frame.bird.body,
        frame.bird.moved,
    )
    cat = _actor(world, frame.cat.body, 1)
    _animal(
        page,
        stage,
        world,
        _cat_fills(frame.cat, cat),
        frame.cat.body,
        frame.cat.moved,
    )
    return page


def straight_alpha(premultiplied: Picture) -> Picture:
    """ffmpeg's premultiplied overlay darkens planar RGB by 16, so the layer is straight."""
    found = premultiplied.copy()
    soft = (found[..., 3] > 0) & (found[..., 3] < 255)
    alpha = found[soft][:, 3:].astype(np.uint32)
    colour = (found[soft][:, :3] * np.uint32(255) + alpha // 2) // alpha
    found[soft, :3] = np.minimum(colour, 255)
    return found


def _pictures(
    stage: Stage, frames: list[Frame], size: tuple[int, int]
) -> Iterator[bytes]:
    return drawn_once_while_held(
        frames, lambda frame: straight_alpha(picture(frame, stage, size))
    )


def layer(
    stage: Stage, frames: list[Frame], size: tuple[int, int], fps: float, cache: Path
) -> Path:
    return cached_layer(
        "chase",
        [assets().model_dump(), stage, frames, size, fps, VERSION],
        _pictures(stage, frames, size),
        size,
        fps,
        cache,
        "rgba",
    )
