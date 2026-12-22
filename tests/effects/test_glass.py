import os
import subprocess

import cv2
import numpy as np
import pytest
from helpers import PRORES_4444

from pocketmagpie import effects
from pocketmagpie.effects import text as text_effect
from pocketmagpie.layers import text as drawing
from pocketmagpie.state import UserError
from pocketmagpie.tools import find_tool

FPS = 30
WIDTH, HEIGHT = 96, 128
FRAMES = 6
LETTER_LEFT, LETTER_RIGHT = 24, 72
LETTER_TOP, LETTER_BOTTOM = 40, 88
MIDDLE = 64
WORDS = {"words": "I", "font": "DejaVu Sans", "size": 0.5, "colour": "white"}
BARE = {
    "glass": True,
    "glass_frost": 0,
    "glass_bend": 0,
    "glass_shine": 0,
    "glass_tint": 0,
    "glass_edge": 0.2,
}


def block(left=LETTER_LEFT, right=LETTER_RIGHT, colour=(255, 255, 255), alpha=255):
    picture = np.zeros((HEIGHT, WIDTH, 4), np.uint8)
    picture[LETTER_TOP:LETTER_BOTTOM, left:right] = (*colour, alpha)
    return picture


@pytest.fixture
def letters(monkeypatch, drawn):
    shown = {"picture": lambda frame, width, height: block()}

    def draw(work, fps, engine):
        page = (work / "index.html").read_text()
        width, height, seconds = (
            float(page.split(f'data-{name}="')[1].split('"')[0])
            for name in ["width", "height", "duration"]
        )
        frames = round(seconds * float(fps))
        drawn.append((int(width), int(height), frames))
        raw = b"".join(
            shown["picture"](n, int(width), int(height)).tobytes()
            for n in range(frames)
        )
        command = [find_tool("ffmpeg"), "-v", "error", "-f", "rawvideo"]
        command += ["-pix_fmt", "rgba", "-s", f"{int(width)}x{int(height)}"]
        command += ["-r", str(fps), "-i", "-", *PRORES_4444, str(work / "layer.mov")]
        subprocess.run(command, input=raw, check=True)

    monkeypatch.setattr(drawing, "_render", draw)
    return lambda picture: shown.update(picture=picture)


def canvas(cache, start=0, frames=FRAMES, shot=(0, FRAMES), size=(WIDTH, HEIGHT)):
    end = start + frames
    return effects.Canvas(*size, FPS, start / FPS, end / FPS, cache, *shot, "effect1")


def filter_of(on, **settings):
    tool = effects.EFFECTS["text"]
    checked = tool.settings.model_validate({**WORDS, **settings})
    return tool.make(on, **dict(checked))


def grey(width=WIDTH, height=HEIGHT, level=100):
    return np.full((height, width, 3), level, np.uint8)


def striped(width=WIDTH, height=HEIGHT, at=36, wide=4):
    shot = grey(width, height)
    shot[:, at : at + wide] = 250
    return shot


def rendered(filter_text, shot, first=0, frames=FRAMES):
    height, width = shot.shape[:2]
    command = [find_tool("ffmpeg"), "-v", "error", "-f", "rawvideo"]
    command += ["-pix_fmt", "rgb24", "-s", f"{width}x{height}", "-r", str(FPS)]
    command += ["-i", "-", "-vf"]
    command += [f"format=gbrp,setpts=PTS+{first}/{FPS}/TB,{filter_text}"]
    command += ["-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    fed = shot.tobytes() * frames
    raw = subprocess.run(command, input=fed, check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(frames, height, width, 3).astype(int)


def seen(cache, shot=None, **settings):
    shot = grey() if shot is None else shot
    return rendered(filter_of(canvas(cache), **settings), shot)[0]


def test_without_glass_the_page_and_the_filter_are_as_before(tmp_path, drawn):
    on = canvas(tmp_path)
    page = text_effect.layer_settings(
        dict(effects.EFFECTS["text"].settings.model_validate(WORDS)), on
    )
    assert not [name for name in page if name.startswith("glass")]
    filter_text = filter_of(on)
    [made] = tmp_path.glob("text-*.mov")
    assert filter_text == effects.base.layer_over_shot(on, made, "text")
    assert not list(tmp_path.glob("glass-*"))


def test_glass_reaches_neither_the_page_nor_the_still_layer(
    tmp_path, monkeypatch, drawn
):
    pages = []
    real = drawing.page
    monkeypatch.setattr(
        drawing, "page", lambda *given: pages.append(given[0]) or real(*given)
    )
    settings = dict(
        effects.EFFECTS["text"].settings.model_validate(
            {**WORDS, "glass": True, "shadow": 0.5}
        )
    )
    text_effect.still_layer(settings, (WIDTH, HEIGHT), FPS, FRAMES, tmp_path)
    [page] = pages
    assert not [name for name in page if name.startswith("glass")]
    assert page["shadow"] == 0


def test_the_shot_outside_the_letters_is_unchanged(tmp_path, letters):
    shot = striped()
    out = seen(tmp_path, shot, glass=True, glass_frost=0.05)
    outside = np.ones((HEIGHT, WIDTH), bool)
    outside[LETTER_TOP - 1 : LETTER_BOTTOM + 1, LETTER_LEFT - 1 : LETTER_RIGHT + 1] = 0
    assert (out[outside] == shot[outside]).all()
    assert (out[~outside] != shot[~outside]).any()


@pytest.mark.parametrize("shot_frames", [(0, 5), (5, 5)])
def test_glass_covers_exactly_the_frames_of_its_effect_across_a_cut(
    tmp_path, letters, shot_frames
):
    first, frames = shot_frames
    on = canvas(tmp_path, start=3, frames=4, shot=shot_frames)
    out = rendered(filter_of(on, **BARE | {"glass_tint": 1}), grey(), first, frames)
    for n, picture in zip(range(first, first + frames), out, strict=True):
        assert (picture[MIDDLE, WIDTH // 2, 0] > 240) == (3 <= n < 7), n


def test_bend_moves_the_shot_near_an_edge_and_not_in_the_flat_middle(tmp_path, letters):
    shot = striped(at=28)
    shot[:, 46:50] = 250
    still = seen(tmp_path, shot, **BARE)
    bent = seen(tmp_path, shot, **BARE | {"glass_bend": 0.1})
    assert np.abs(still - shot.astype(int)).mean() < 2
    assert np.abs(bent - still)[MIDDLE, LETTER_LEFT : LETTER_LEFT + 10].max() > 60
    assert np.abs(bent - still)[MIDDLE, 40:56].max() <= 2


def test_frost_blurs_the_shot_inside_the_letters_only(tmp_path, letters):
    shot = striped(at=46)
    shot[:, 8:12] = 250
    out = seen(tmp_path, shot, **BARE | {"glass_frost": 0.06})
    assert out[MIDDLE, 48, 0] < 200 < out[20, 48, 0]
    assert out[MIDDLE, 10, 0] == 250


def edge_levels(picture):
    across = picture[MIDDLE, :, 0]
    return across[LETTER_LEFT : LETTER_LEFT + 6].mean(), across[
        LETTER_RIGHT - 6 : LETTER_RIGHT
    ].mean()


def test_the_light_brightens_the_edges_it_comes_to(tmp_path, letters):
    lit = BARE | {"glass_shine": 1}
    left, right = edge_levels(seen(tmp_path, **lit, glass_light=180))
    assert left > right + 4
    left, right = edge_levels(seen(tmp_path, **lit, glass_light=0))
    assert right > left + 4


def test_keys_of_the_light_move_the_shine_round(tmp_path, letters):
    keys = [{"at": 0, "value": 180}, {"at": 5 / FPS, "value": 0}]
    moving = filter_of(canvas(tmp_path), **BARE | {"glass_shine": 1}, glass_light=keys)
    out = rendered(moving, grey())
    first_left, first_right = edge_levels(out[0])
    last_left, last_right = edge_levels(out[-1])
    assert first_left > first_right + 4
    assert last_right > last_left + 4


def test_motion_fps_holds_the_light_with_the_rest(tmp_path, letters):
    keys = [{"at": 0, "value": 180}, {"at": 5 / FPS, "value": 0}]
    lit = BARE | {"glass_shine": 1}
    held = filter_of(canvas(tmp_path), **lit, glass_light=keys, motion_fps=10)
    out = rendered(held, grey())
    assert (out[0] == out[2]).all() and (out[2] != out[3]).any()


def test_the_tint_takes_the_colour_of_the_text(tmp_path, letters):
    letters(lambda *_: block(colour=(255, 0, 0)))
    out = seen(tmp_path, **BARE | {"glass_tint": 0.5})
    red, green, blue = out[MIDDLE, 48]
    assert red == pytest.approx(178, abs=4)
    assert green == blue == pytest.approx(50, abs=4)


def test_a_half_faded_letter_shows_half_the_glass_and_no_shadow_through_it(
    tmp_path, letters
):
    letters(lambda *_: block(alpha=128))
    out = seen(tmp_path, **BARE | {"glass_tint": 1}, shadow=1, shadow_blur=0.05)
    assert out[MIDDLE, 48, 0] == pytest.approx((100 + 255) / 2, abs=4)


def test_the_shadow_falls_outside_the_letters_only(tmp_path, letters):
    clear = seen(tmp_path, **BARE)
    shadowed = seen(tmp_path, **BARE, shadow=1, shadow_y=0.05, shadow_blur=0)
    assert shadowed[LETTER_BOTTOM + 3, 48, 0] < 5
    assert shadowed[LETTER_TOP - 3, 48, 0] == 100
    inside = slice(LETTER_TOP, LETTER_BOTTOM), slice(LETTER_LEFT, LETTER_RIGHT)
    assert (shadowed[inside] == clear[inside]).all()


def test_the_fringe_parts_the_colours_at_the_edge(tmp_path, letters):
    shot = striped(at=28)
    bent = BARE | {"glass_bend": 0.3}
    apart = seen(tmp_path, shot, **bent, glass_fringe=0.3)
    together = seen(tmp_path, shot, **bent, glass_fringe=0)
    edge = MIDDLE, slice(LETTER_LEFT, LETTER_LEFT + 12)
    assert np.ptp(apart[edge], axis=-1).max() > 50
    assert np.ptp(together[edge], axis=-1).max() <= 2
    assert np.ptp(apart[MIDDLE, 46:50], axis=-1).max() <= 2


def test_red_shifts_least_and_blue_most(tmp_path, letters):
    ramp = grey()
    ramp[:] = (2 * np.arange(WIDTH))[None, :, None]
    out = seen(tmp_path, ramp, **BARE | {"glass_bend": 0.4}, glass_fringe=0.3)
    red, green, blue = out[MIDDLE, LETTER_LEFT + 2]
    assert red + 3 < green < blue - 3


def test_the_lit_side_and_the_one_opposite_are_brighter_than_those_between(
    tmp_path, letters
):
    out = seen(tmp_path, **BARE | {"glass_shine": 1}, glass_light=180)[..., 0]
    left, right = edge_levels(np.dstack([out] * 3))
    top = out[LETTER_TOP : LETTER_TOP + 6, 40:56].mean()
    bottom = out[LETTER_BOTTOM - 6 : LETTER_BOTTOM, 40:56].mean()
    assert min(left, right) > max(top, bottom) + 10


def test_a_half_faded_letter_bends_less(tmp_path, letters):
    ramp = grey()
    ramp[:] = (2 * np.arange(WIDTH))[None, :, None]
    edge = MIDDLE, slice(LETTER_LEFT, LETTER_LEFT + 6), 1

    def moved(alpha):
        letters(lambda *_: block(alpha=alpha))
        out = seen(tmp_path / str(alpha), ramp, **BARE | {"glass_bend": 0.4})
        return np.abs(out - ramp.astype(int))[edge].sum()

    assert moved(128) < 0.35 * moved(255)


def test_the_rim_of_a_soft_edged_letter_lies_where_it_is_half_covered(
    tmp_path, letters
):
    def soft(*_):
        picture = block()
        ramp = np.linspace(0, 255, 14)[1:-1].astype(np.uint8)
        picture[LETTER_TOP:LETTER_BOTTOM, LETTER_LEFT : LETTER_LEFT + 12, 3] = ramp
        return picture

    letters(soft)
    lit = seen(tmp_path / "lit", **BARE | {"glass_shine": 1}, glass_light=180)
    bare = seen(tmp_path / "bare", **BARE)
    brightened = (lit - bare)[MIDDLE, LETTER_LEFT : LETTER_LEFT + 16, 0]
    assert brightened.argmax() >= 5 and brightened.max() > 40


def test_a_letter_one_pixel_thin_is_glass_without_speckle(tmp_path, letters):
    letters(lambda *_: block(left=48, right=49))
    out = seen(tmp_path, glass=True)
    assert (out[:, :47] == 100).all() and (out[:, 50:] == 100).all()
    along = out[LETTER_TOP + 8 : LETTER_BOTTOM - 8, 48]
    assert (along != 100).any()
    assert np.ptp(along, axis=0).max() <= 2


def test_a_change_of_the_glass_does_not_draw_the_text_again(tmp_path, letters, drawn):
    filter_of(canvas(tmp_path), glass=True, glass_light=0)
    filter_of(canvas(tmp_path), glass=True, glass_light=90, glass_shine=0.5)
    assert len(list(tmp_path.glob("glass-shape-*"))) == 1
    changed = {"glass_frost": 0.02, "glass_bend": 0.2, "glass_fringe": 0}
    filter_of(canvas(tmp_path), glass=True, glass_edge=0.2, glass_tint=0.5, **changed)
    assert len(drawn) == 1
    assert len(list(tmp_path.glob("glass-shape-*"))) == 2
    assert len(list(tmp_path.glob("glass-paint-*"))) == 3


def test_glass_looks_the_same_at_twice_the_size(tmp_path, letters):
    def scaled(frame, width, height):
        return block().repeat(height // HEIGHT, 0).repeat(width // WIDTH, 1)

    letters(scaled)
    look = {"glass": True, "glass_bend": 0.1, "glass_edge": 0.2, "glass_frost": 0.02}
    small = seen(tmp_path, striped(), **look)
    on = canvas(tmp_path, size=(2 * WIDTH, 2 * HEIGHT))
    shot = striped(2 * WIDTH, 2 * HEIGHT, at=72, wide=8)
    large = rendered(filter_of(on, **look), shot)[0]
    halved = large.reshape(HEIGHT, 2, WIDTH, 2, 3).mean(axis=(1, 3))
    assert np.abs(halved - small).mean() < 1.5


def test_the_shot_bends_further_than_127_pixels(tmp_path, letters):
    width, height = 640, 512

    def wide(*_):
        picture = np.zeros((height, width, 4), np.uint8)
        picture[56:456, 40:600] = 255
        return picture

    letters(wide)
    shot = np.zeros((height, width, 3), np.uint8)
    shot[:] = (np.arange(width) // 4)[None, :, None]
    on = canvas(tmp_path, size=(width, height))
    settings = BARE | {"size": 1, "glass_bend": 1, "glass_edge": 0.3}
    out = rendered(filter_of(on, **settings), shot)[0]
    shift = (out[256, 42, 0] - shot[256, 42, 0]) * 4
    assert shift > 160


def test_frames_before_a_letter_arrives_are_the_shot(tmp_path, letters):
    letters(lambda frame, *_: block(alpha=255 if frame > 2 else 0))
    out = rendered(filter_of(canvas(tmp_path), glass=True), striped())
    assert (out[0] == striped()).all()
    assert (out[-1] != striped()).any()


def test_a_letter_partly_outside_the_frame_is_still_glass(tmp_path, letters):
    letters(lambda *_: block(left=0, right=30))
    out = seen(tmp_path, **BARE | {"glass_tint": 1, "glass_bend": 0.5})
    assert out[MIDDLE, 0, 0] > 250 and out[MIDDLE, 60, 0] == 100


def test_glass_works_with_a_mask_and_an_object(tmp_path, letters):
    half = f"color=white:s={WIDTH}x{HEIGHT}:r={FPS},format=gray,geq=lum='255*lt(Y,{MIDDLE})'"
    on = canvas(tmp_path)._replace(matte_of=lambda _: half)
    wipe = {"matte": "wipe", "settings": {"angle": 0}}
    masked = filter_of(
        on, **BARE | {"glass_tint": 1}, object={"at": [0.5, 0.5]}, mask=wipe
    )
    out = rendered(masked, grey())[-1]
    assert out[MIDDLE - 10, 48, 0] > 240
    assert out[MIDDLE + 10, 48, 0] == 100


def test_two_glass_texts_work_in_one_reel(tmp_path, letters):
    first = filter_of(canvas(tmp_path, frames=2), **BARE | {"glass_tint": 1})
    on = canvas(tmp_path, start=4, frames=2)._replace(instance="effect2")
    wipe = {"matte": "wipe", "settings": {"angle": 0}}
    second = filter_of(on, **BARE | {"glass_tint": 0.5}, mask=wipe, blend="screen")
    out = rendered(f"{first},{second}", grey())
    levels = out[:, MIDDLE, 48, 0]
    assert levels[0] > 250 and (levels[2:4] == 100).all() and levels[5] > 150


def test_a_filter_that_needs_a_frame_rate_can_follow(tmp_path, letters):
    on = canvas(tmp_path, start=2, frames=2)
    graph = f"color=s={WIDTH}x{HEIGHT}:r={FPS},trim=end_frame={FRAMES},format=gbrp,"
    graph += f"{filter_of(on, glass=True)},settb=AVTB[a];"
    graph += f"color=s={WIDTH}x{HEIGHT}:r={FPS},trim=end_frame={FRAMES},format=gbrp,"
    graph += "settb=AVTB[b];[a][b]xfade=duration=0.1:offset=0.05"
    command = [find_tool("ffmpeg"), "-v", "error", "-filter_complex", graph]
    subprocess.run([*command, "-f", "null", "-"], check=True)


def test_a_fading_letter_that_touches_a_fuller_one_is_still_glass(tmp_path, letters):
    faded_right = slice(62, 72)

    def lit_edge(case, gap):
        def pair(*_):
            picture = block(left=14, right=40 - gap, alpha=255)
            picture[..., 3] += block(left=40, right=72, alpha=100)[..., 3]
            return picture

        letters(pair)
        cache = tmp_path / case
        lit = seen(cache / "lit", **BARE | {"glass_shine": 1}, glass_light=0)
        return (lit - seen(cache / "bare", **BARE))[MIDDLE, faded_right, 0]

    apart = lit_edge("apart", 6)
    assert apart.max() > 15
    assert np.abs(lit_edge("touching", 0) - apart).max() <= 3


FINE = 8


def stroked(width, height, *strokes):
    fine = np.zeros((height * FINE, width * FINE), np.uint8)
    for points, thickness in strokes:
        path = np.rint(np.asarray(points) * FINE).astype(np.int32)
        cv2.polylines(fine, [path], False, 255, round(thickness * FINE))
    picture = np.full((height, width, 4), 255, np.uint8)
    picture[..., 3] = cv2.resize(fine, (width, height), interpolation=cv2.INTER_AREA)
    return picture


def diagonal():
    return np.linspace((20.3, 30.1), (75.7, 101.4), 200)


def circle():
    turns = np.linspace(0, 2 * np.pi, 400)
    return np.stack([48.3 + 29.7 * np.cos(turns), 64.6 + 29.7 * np.sin(turns)], axis=1)


@pytest.mark.parametrize("path", [diagonal, circle])
@pytest.mark.parametrize("thickness", [1, 2])
def test_the_rim_of_a_thin_stroke_does_not_break_into_dashes(
    tmp_path, letters, path, thickness
):
    letters(lambda *_: stroked(WIDTH, HEIGHT, (path(), thickness)))
    out = seen(tmp_path, glass=True)
    change = np.abs(out - 100).max(axis=-1)
    along = [
        change[int(y) - 1 : int(y) + 2, int(x) - 1 : int(x) + 2].max()
        for x, y in path()[2:-2]
    ]
    assert min(along) > 30


@pytest.mark.parametrize("stem", [0.02, 0.09])
def test_small_text_looks_the_same_in_a_draft_as_in_a_final(tmp_path, letters, stem):
    size = 0.05

    def strokes(frame, width, height):
        em = size * height
        turns = np.linspace(0, 2 * np.pi, 200)
        ring = np.stack([np.cos(turns), np.sin(turns)], axis=1) * 0.3 * em
        middle = np.array((width / 2, height / 2))
        upright = np.array([(0, -0.35), (0, 0.35)]) * em
        slanted = np.array([(-0.2, 0.35), (0.2, -0.35)]) * em
        return stroked(
            width,
            height,
            (middle + ring, stem * em),
            (middle + upright + (0.6 * em, 0), stem * em),
            (middle + slanted - (0.6 * em, 0), stem * em),
        )

    def total_change(width, height):
        letters(strokes)
        on = canvas(tmp_path / str(width), frames=1, shot=(0, 1), size=(width, height))
        filter_text = filter_of(on, glass=True, size=size)
        out = rendered(filter_text, grey(width, height), frames=1)[0]
        return np.abs(out - 100).sum() * (1080 / width) ** 2

    assert total_change(540, 960) / total_change(1080, 1920) == pytest.approx(
        1, abs=0.15
    )


def test_saturation_1_leaves_the_shot_in_the_letters_as_it_is(tmp_path, letters):
    shot = grey()
    shot[:] = (180, 90, 60)
    inside = MIDDLE, 48
    plain = filter_of(canvas(tmp_path), **BARE, glass_saturation=1)
    assert "colorchannelmixer" not in plain
    assert np.abs(rendered(plain, shot)[0] - shot.astype(int)).max() <= 1
    assert np.ptp(seen(tmp_path, shot, **BARE)[inside]) > 125
    assert np.ptp(seen(tmp_path, shot, **BARE, glass_saturation=0)[inside]) <= 1


@pytest.mark.parametrize(("start", "frames"), [(0, 3), (3, 4), (7, 3), (0, 10)])
def test_the_frames_of_the_shot_outside_the_effect_are_kept_to_the_bit(
    tmp_path, letters, start, frames
):
    shot = np.random.default_rng(0).integers(0, 256, (HEIGHT, WIDTH, 3), np.uint8)
    on = canvas(tmp_path, start=start + 90, frames=frames, shot=(90, 10))
    out = rendered(filter_of(on, **BARE | {"glass_tint": 1}), shot, 90, frames=10)
    for n, picture in enumerate(out):
        if start <= n < start + frames:
            assert picture[MIDDLE, 48, 0] > 240, n
        else:
            assert (picture == shot).all(), n


def peak_memory_of_ffmpeg(filter_text, frames):
    source = f"testsrc2=s=640x360:r={FPS}:d={frames / FPS},format=gbrp"
    command = [find_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", source]
    command += ["-vf", filter_text, "-f", "null", "-"]
    with subprocess.Popen(command) as process:
        _, status, used = os.wait4(process.pid, 0)
        process.returncode = os.waitstatus_to_exitcode(status)
    assert process.returncode == 0
    return used.ru_maxrss


def test_a_late_glass_text_does_not_hold_the_shot_before_it(tmp_path, letters):
    letters(lambda _, width, height: np.full((height, width, 4), 255, np.uint8))

    def peak(start):
        on = canvas(
            tmp_path / str(start),
            start=start,
            frames=3,
            shot=(0, 180),
            size=(640, 360),
        )
        return peak_memory_of_ffmpeg(filter_of(on, glass=True), 180)

    assert peak(150) < 1.3 * peak(0)


def test_glass_with_a_plate_is_refused(drawn, tmp_path):
    with pytest.raises(UserError, match="Fix: "):
        filter_of(canvas(tmp_path), glass=True, plate="black")
    assert drawn == []
