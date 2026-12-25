import re
import weakref
from pathlib import Path

import numpy as np
import pytest
from contracts.checks import rgb_frames
from helpers import fails, pmag, save_fake_cutouts
from test_steady import build, shaking, shot, traces
from test_steady import folder as shaking_folder
from test_transitions import folder, trip, two_shots
from test_vet import places

from pocketmagpie import recipe_apply, render
from pocketmagpie.assemble import load_revision
from pocketmagpie.cutouts import Of, cut_out_size
from pocketmagpie.layers import aperture
from pocketmagpie.proxies import clips
from pocketmagpie.state import UserError
from pocketmagpie.steady import check_ready
from pocketmagpie.tools import encode_frames
from pocketmagpie.transitions import Then, Window, graph

__all__ = ["folder", "shaking", "shaking_folder", "trip"]

FPS = 30
WIDTH, HEIGHT = 90, 160
FRAMES = 12
RED, BLUE, WHITE = "red", "blue", "white"


def disc(x=0.5, y=0.45, radius=0.18, size=(WIDTH, HEIGHT)):
    width, height = size
    down, across = np.mgrid[0:height, 0:width]
    far = np.hypot(across + 0.5 - x * width, down + 0.5 - y * height)
    return far < radius * width


def balloon():
    shape = disc(y=0.35, radius=0.3)
    shape[65:100, 44:46] = True
    shape[98:112, 37:53] = True
    return shape


def seen_by(cache: Path, masks):
    def video(side, thing):
        video.sides.append(side)
        path = cache / f"object-{len(video.sides)}.mkv"
        height, width = masks[0].shape
        pictures = ((mask * np.uint8(255)).tobytes() for mask in masks)
        encode_frames(pictures, (width, height), FPS, path)
        return path

    video.sides = []
    return video


def joined(cache, shape=None, before=RED, after=BLUE, size=(WIDTH, HEIGHT), **settings):
    width, height = size
    shape = disc(size=size) if shape is None else shape
    cache.mkdir(exist_ok=True)
    objects = seen_by(cache, [shape] * FRAMES)
    on = Window(width, height, FPS, FRAMES, cache, objects=objects)
    settings = {"object": {"at": [0.5, 0.45]}} | settings
    drawn = graph(Then(transition="through", length=0.4, settings=settings), on)
    chains = [
        f"color=c={colour}:s={width}x{height}:r={FPS},format=gbrp,"
        f"trim=end_frame={FRAMES}[{name}]"
        for name, colour in (("a", before), ("b", after))
    ]
    command = ["-filter_complex", f"{';'.join(chains)};{drawn}[out]", "-map", "[out]"]
    return rgb_frames(command, width, height).astype(int), objects.sides


def blue(frames):
    return (frames[..., 2] > 140) & (frames[..., 0] < 110)


def planned(shape, neck=0.12, rim=0.02, size=None, **more):
    masks = [shape] * FRAMES
    along = [(number / (FRAMES - 1)) ** 2 for number in range(FRAMES)]
    return aperture.opening(masks, along, FPS, rim=rim, neck=neck, **more)


def test_the_window_opens_at_the_object_and_nowhere_else(tmp_path):
    frames, sides = joined(tmp_path)
    assert sides == ["a"]
    assert len(frames) == FRAMES
    assert (np.abs(frames[0] - (254, 0, 0)) <= 3).all()
    early = blue(frames[5])
    rows, columns = np.nonzero(early)
    assert abs(columns.mean() - WIDTH * 0.5) < 3
    assert abs(rows.mean() - HEIGHT * 0.45) < 5
    assert not early[0].any() and not early[-1].any()
    assert not early[:, 0].any() and not early[:, -1].any()


def test_the_last_frame_is_the_next_shot(tmp_path):
    frames, _ = joined(tmp_path)
    assert (np.abs(frames[-1] - (0, 0, 254)) <= 3).all()


def test_no_black_shows_at_the_borders_of_an_object_near_the_left_edge(tmp_path):
    at_the_edge = disc(x=0.2, radius=0.18)
    frames, _ = joined(tmp_path, at_the_edge, before=WHITE, after=WHITE)
    assert frames.min() > 250
    opening = planned(at_the_edge)
    for zoom, (x, y) in zip(opening.zooms, opening.fixed, strict=True):
        assert zoom >= 1 and 0 <= x <= 1 and 0 <= y <= 1


@pytest.mark.parametrize(
    "shape", [disc(), disc(x=0.2, y=0.8), balloon()], ids=["disc", "low", "balloon"]
)
def test_the_picture_inside_covers_the_window_on_every_frame(shape):
    opening = planned(shape, x=0.1, y=0.9)
    for alpha, (left, top, wide, high) in zip(
        opening.alphas, opening.boxes, strict=True
    ):
        uncovered = alpha.copy()
        uncovered[max(top, 0) : top + high, max(left, 0) : left + wide] = 0
        assert not uncovered.any()
        assert wide <= WIDTH and high <= HEIGHT
    assert opening.boxes[-1] == (0, 0, WIDTH, HEIGHT)
    assert (opening.alphas[-1] == 255).all()


def test_a_basket_below_a_thin_neck_stays_the_objects(tmp_path):
    kept = planned(balloon()).alphas[5]
    whole = planned(balloon(), neck=0).alphas[5]
    zoom = planned(balloon()).zooms[5]
    fixed = planned(balloon()).fixed[5]

    def shown_at(x, y):
        across = fixed[0] * WIDTH + (x - fixed[0] * WIDTH) * zoom
        down = fixed[1] * HEIGHT + (y - fixed[1] * HEIGHT) * zoom
        return round(down), round(across)

    basket = shown_at(45, 105)
    assert kept[basket] == 0
    assert whole[basket] > 0


def test_the_way_out_mirrors_the_way_in(tmp_path):
    going_in, _ = joined(tmp_path, before=RED, after=BLUE)
    going_out, sides = joined(tmp_path, before=BLUE, after=RED, way="out")
    assert sides == ["b"]
    assert np.abs(going_out[::-1] - going_in).max() <= 3


def test_a_light_tints_the_picture_while_it_is_small_and_not_at_the_end(tmp_path):
    light = {"colour": "#804000", "amount": 1}
    frames, _ = joined(tmp_path, after=WHITE, light=light, appears=0)
    middle = frames[4, round(HEIGHT * 0.45), WIDTH // 2]
    assert middle[0] > middle[1] > middle[2]
    assert middle[0] < 160
    assert (frames[-1] >= 251).all()


def test_a_larger_frame_opens_the_same_window(tmp_path):
    small, _ = joined(tmp_path / "small", size=(360, 640), appears=0)
    large, _ = joined(tmp_path / "large", size=(720, 1280), appears=0)
    for frame in (4, 8):
        shrunk = blue(large[frame]).reshape(640, 2, 360, 2).mean(axis=(1, 3))
        assert np.abs(shrunk - blue(small[frame])).mean() < 0.02


@pytest.mark.parametrize(
    ("shape", "why"),
    [
        (np.zeros((HEIGHT, WIDTH), bool), "is not on"),
        (np.ones((HEIGHT, WIDTH), bool), "edge"),
        (disc(radius=0.015), "too small"),
    ],
    ids=["absent", "all-over", "tiny"],
)
def test_an_object_that_cannot_be_flown_into_is_refused_with_a_fix(
    tmp_path, shape, why
):
    with pytest.raises(UserError, match=f"(?s){why}.*Fix: "):
        joined(tmp_path, shape)


def test_a_missing_cut_out_is_named_and_a_saved_one_opens_the_window(
    folder, monkeypatch
):
    through = {
        "transition": "through",
        "length": 0.2,
        "settings": {"object": {"at": [0.5, 0.5]}},
    }
    two_shots(folder, monkeypatch, through)
    file = next(each for each in clips(folder) if each.clip == "c001")
    said = fails("render", "--draft")
    assert f"pmag cutouts {file.clip} --start 1.4 --end 1.6" in said
    assert "--at 0.5,0.5" in said
    width, height = cut_out_size(file.video)
    shape = disc(y=0.5, radius=0.3, size=(width, height))
    save_fake_cutouts(
        folder,
        file.clip,
        1.4,
        1.6,
        Of.things,
        (0.5, 0.5),
        shape.shape,
        lambda _: shape,
    )
    frames = pmag("frames", "--edit", "--start", 0.4, "--end", 0.6, "--count", 4)
    assert frames


THROUGH = {
    "transition": "through",
    "length": 0.2,
    "settings": {"object": {"at": [0.5, 0.5]}},
}
OUT_OF_THE_NEXT = THROUGH | {"settings": THROUGH["settings"] | {"way": "out"}}


def shaking_shots(join=THROUGH, steadied=()):
    plan = [shot(1, then=join), shot(2.4, 1.4)]
    for number in steadied:
        plan[number] |= {"steady": {"smoothing": 1, "edges": "black"}}
    build(plan)


def asked_cut_out(folder):
    said = fails("render", "--draft")
    clip, start, end = re.search(
        r"cutouts (\S+) --start (\S+) --end (\S+)", said
    ).groups()
    return clip, float(start), float(end)


def save_the_asked_cut_out(folder):
    clip, start, end = asked_cut_out(folder)
    file = next(each for each in clips(folder) if each.clip == clip)
    width, height = cut_out_size(file.video)
    shape = disc(y=0.5, radius=0.15, size=(width, height))
    at = (0.5, 0.5)
    save_fake_cutouts(
        folder, clip, start, end, Of.things, at, shape.shape, lambda _: shape
    )


def has_vidstab():
    try:
        check_ready()
    except (UserError, OSError):
        return False
    return True


needs_vidstab = pytest.mark.skipif(
    not has_vidstab(), reason="this ffmpeg has no vidstabdetect or vidstabtransform"
)


@needs_vidstab
def test_a_steadied_shot_is_measured_before_its_object_is_drawn(shaking_folder):
    shaking_shots(OUT_OF_THE_NEXT, steadied=[1])
    save_the_asked_cut_out(shaking_folder)
    for trace in traces(shaking_folder):
        trace.unlink()
    assert pmag("render", "--draft")["files"]


@needs_vidstab
def test_a_steadied_shot_cuts_the_object_from_the_joins_own_footage(shaking_folder):
    shaking_shots()
    plain = asked_cut_out(shaking_folder)
    shaking_shots(steadied=[0])
    assert asked_cut_out(shaking_folder) == plain


def test_a_missing_cut_out_says_which_frame_at_is_a_point_on(folder, monkeypatch):
    two_shots(folder, monkeypatch, THROUGH)
    assert "object.at is a point on the object at that --start" in fails(
        "render", "--draft"
    )


def test_new_cut_out_settings_make_a_draft_through_an_object_stale(folder, monkeypatch):
    two_shots(folder, monkeypatch, THROUGH)
    save_the_asked_cut_out(folder)
    before = render.render_inputs(folder, load_revision(folder))
    vetted_before = {name: each.fingerprint for name, each in places(folder).items()}
    pmag("set-folder", "cutouts.follow=0.5")
    assert render.render_inputs(folder, load_revision(folder)) != before
    after = {name: each.fingerprint for name, each in places(folder).items()}
    assert after != vetted_before


def test_cut_out_settings_leave_a_join_with_no_object_alone(folder, monkeypatch):
    two_shots(folder, monkeypatch, {"transition": "mix", "length": 0.2})
    before = render.render_inputs(folder, load_revision(folder))
    vetted_before = {name: each.fingerprint for name, each in places(folder).items()}
    pmag("set-folder", "cutouts.follow=0.5")
    assert render.render_inputs(folder, load_revision(folder)) == before
    after = {name: each.fingerprint for name, each in places(folder).items()}
    assert after == vetted_before


def drifting(number, missing=()):
    shape = disc(x=0.4 + number / WIDTH, radius=0.25)
    if number in missing:
        shape[:, int(WIDTH * 0.4 + number + WIDTH * 0.25 * 0.65) :] = False
    return shape


def background_of(opening):
    return [
        (1 - zoom) * x * WIDTH
        for zoom, (x, _) in zip(opening.zooms, opening.fixed, strict=True)
    ]


def test_one_bad_frame_of_the_cut_out_does_not_shake_the_background():
    along = [0.7] * FRAMES
    kept = {"rim": 0.01, "neck": 0}
    clean = aperture.opening([drifting(n) for n in range(FRAMES)], along, FPS, **kept)
    bad = [drifting(n, missing={6}) for n in range(FRAMES)]
    dirty = aperture.opening(bad, along, FPS, **kept)
    raw_jump = aperture._middle(drifting(6))[0] - aperture._middle(bad[6])[0]
    shake = np.abs(np.subtract(background_of(dirty), background_of(clean))).max()
    assert shake < 0.25 * raw_jump * clean.zooms[6]


def test_a_steady_motion_is_followed_exactly_also_at_both_ends():
    middles = [(3.0 + 2.5 * n, 40.0 - n) for n in range(FRAMES)]
    assert np.allclose(aperture._on_a_line_through_neighbours(middles, FPS), middles)


def test_a_cached_join_does_not_work_out_the_opening_again(tmp_path, monkeypatch):
    first, _ = joined(tmp_path)
    monkeypatch.setattr(aperture, "opening", None)
    again, _ = joined(tmp_path)
    assert (first == again).all()


def test_only_the_fields_within_reach_are_held(monkeypatch):
    held = []

    class Counted(np.ndarray):
        def __array_finalize__(self, made_from):
            held.append(weakref.ref(self))

    measured = aperture._signed_distance
    most = 0

    def counted(shape):
        nonlocal most
        field = measured(shape).view(Counted)
        most = max(most, sum(each() is not None for each in held))
        return field

    monkeypatch.setattr(aperture, "_signed_distance", counted)
    frames = 40
    along = [number / (frames - 1) for number in range(frames)]
    aperture.opening([disc()] * frames, along, FPS, rim=0.01, neck=0)
    assert most < 12


def test_a_recipe_does_not_bring_the_object_of_an_old_clip():
    then = Then(transition="through", length=0.5, settings={"object": {"at": [0, 0]}})
    kept, [dropped] = recipe_apply._lay_thens({30: then}, [(0, 30), (30, 60)], FPS)
    assert not kept
    assert "new object" in dropped.why


def test_a_speck_left_of_the_object_is_refused_as_not_on_the_picture():
    speck = np.zeros((HEIGHT, WIDTH), bool)
    speck[40, 40:42] = True
    with pytest.raises(UserError, match="not on the picture"):
        aperture.opening([disc(), speck], [0, 1], FPS, rim=0, neck=0.12)
