import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from helpers import (
    build_two_shots,
    fails,
    ffmpeg,
    look_at_every_clip,
    make_trip,
    pmag,
    save_fake_cutouts,
    skip_measuring_loudness,
    song_and_lengths,
)
from typer.testing import CliRunner

from pocketmagpie import colour, render, shape_follow, steady, timing, zones
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.colour import grade
from pocketmagpie.compose import BACKWARDS, played, prepare, seek
from pocketmagpie.cutouts import (
    Of,
    SavedCutouts,
    cut_out_size,
)
from pocketmagpie.framing import TrackPoint
from pocketmagpie.keys import Key
from pocketmagpie.pointed import PointedObject, SoftObject
from pocketmagpie.project import Look
from pocketmagpie.proxies import make_proxies
from pocketmagpie.recipes import _clip_rule
from pocketmagpie.scan import library, scan
from pocketmagpie.sheets import times_across
from pocketmagpie.shot_object import Shot, _shown_place, shot_of
from pocketmagpie.state import FolderSettings, open_folder
from pocketmagpie.timing import Playback
from pocketmagpie.tools import (
    ToolError,
    encode_frames,
    ffmpeg_filters,
    find_tool,
    run_tool,
)
from pocketmagpie.zones import Tones, Zone, Zoned

WIDE, HIGH, RATE = 320, 180, 30
PAN_STEP = 2
MARKER = 32
MARKER_CORNER_ON_FIRST_FRAME = (190, 70)
GREYED = {"saturation": -1}


def corners(left, top, side=MARKER):
    right, bottom = left + side, top + side
    return [
        (left / WIDE, top / HIGH),
        (right / WIDE, top / HIGH),
        (right / WIDE, bottom / HIGH),
        (left / WIDE, bottom / HIGH),
    ]


def marker_on(frame):
    return MARKER_CORNER_ON_FIRST_FRAME[
        0
    ] - PAN_STEP * frame, MARKER_CORNER_ON_FIRST_FRAME[1]


def a_zone(**more):
    return Zone.model_validate({"grade": GREYED} | more)


def a_shape(frame=0, follow="scene", **more):
    points = corners(*marker_on(frame))
    return {"points": points, "at": frame / RATE, "soft": 0, "follow": follow} | more


def blocks(high, wide, seed, low=(0, 60, 60), top=(60, 220, 220)):
    random = np.random.default_rng(seed)
    small = random.integers(low, top, (high // 6 + 1, wide // 6 + 1, 3), np.uint8)
    return small.repeat(6, 0).repeat(6, 1)[:high, :wide]


def marker_picture():
    picture = np.zeros((MARKER, MARKER, 3), np.uint8)
    picture[:] = (220, 20, 20)
    picture[4:-4:8, 4:-4] = (250, 90, 40)
    picture[4:-4, 4:-4:8] = (180, 0, 0)
    return picture


def write_video(path, frames):
    raw = path.with_suffix(".raw")
    raw.write_bytes(b"".join(frame.tobytes() for frame in frames))
    size = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{WIDE}x{HIGH}"]
    ffmpeg(*size, "-r", RATE, "-i", raw, "-pix_fmt", "yuv420p", "-crf", 10, path)
    raw.unlink()


def pan_frames(frames=60):
    world = blocks(HIGH, WIDE + PAN_STEP * frames, 1)
    left, top = MARKER_CORNER_ON_FIRST_FRAME
    world[top : top + MARKER, left : left + MARKER] = marker_picture()
    for number in range(frames):
        yield world[:, number * PAN_STEP : number * PAN_STEP + WIDE]


def patch_frames(frames=60):
    ground = blocks(HIGH, WIDE, 2)
    for number in range(frames):
        picture = ground.copy()
        left = 60 + 2 * number
        picture[70 : 70 + 2 * MARKER, left : left + 2 * MARKER] = blocks(
            2 * MARKER, 2 * MARKER, 3, (150, 0, 0), (255, 90, 90)
        )
        yield picture


REEL_FPS = RATE // 2
FRAMES_PER_SLOT = RATE // REEL_FPS
SMALL = {
    "draft": {"long_edge": 320},
    "formats": {
        name: {"fps": REEL_FPS} for name in ("reels_vertical", "landscape_1080")
    },
}


@pytest.fixture(scope="module")
def moving(shared_template):
    def build(made):
        write_video(made / "pan.mp4", pan_frames())
        write_video(made / "patch.mp4", patch_frames())
        folder = open_folder(made)
        scan(folder)
        FolderSettings(presets=SMALL).save(folder.state / "folder.json")
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            patch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
            make_proxies(folder)
            song_and_lengths(folder)

    return shared_template("zones_moving", build)


@pytest.fixture
def project(tmp_path, moving):
    shutil.copytree(moving, tmp_path / "moving")
    return open_folder(tmp_path / "moving")


def file_of(folder, name):
    return next(file for file in library(folder).files if file.path == name)


def pan_cut(folder, monkeypatch, formats=None, **shot):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    if formats:
        pmag("set", f"formats={formats}")
    clip = file_of(folder, "pan.mp4").clip
    plan = [{"clip": clip, "in": 0, "until": 1} | shot]
    return pmag("build", json.dumps({"clips": plan}))


def rendered_frames(folder, name="reels_vertical"):
    cut = load_revision(folder)
    with pytest.MonkeyPatch.context() as patch:
        skip_measuring_loudness(patch)
        path, _ = render.render_cut(folder, cut, name, final=False)
    size = _size_of(path)
    raw = run_tool("ffmpeg", "-i", path, "-pix_fmt", "rgb24", "-f", "rawvideo")
    return np.frombuffer(raw, np.uint8).reshape(-1, size[1], size[0], 3).astype(int)


def _size_of(path):
    shown = run_tool(
        "ffprobe",
        *("-v", "error", "-select_streams", "v:0"),
        *("-show_entries", "stream=width,height", "-of", "csv=p=0", path),
    )
    return tuple(int(each) for each in shown.decode().strip().split(","))


def red_parts(pictures):
    red, green, blue = (pictures[..., n] for n in range(3))
    return (red > 130) & (green < 120) & (red - blue > 80)


def graded_parts(plain, zoned):
    return np.abs(zoned - plain).max(axis=-1) > 40


def assert_grades_the_marker(folder, monkeypatch, shot, name="reels_vertical"):
    zone = {"grade": GREYED, "shape": a_shape(shot.pop("drawn_on", 0))}
    pan_cut(folder, monkeypatch, **shot)
    plain = rendered_frames(folder, name)
    pmag("edit", "zones", 1, json.dumps([zone]))
    zoned = rendered_frames(folder, name)
    assert plain.shape == zoned.shape
    high, wide = plain.shape[1:3]
    across = 9 * 9 / 16 / 16 if name == "reels_vertical" else 1
    seen = 0
    for number in range(1, len(plain) - 1, 3):
        marker, changed = (
            red_parts(plain[number]),
            graded_parts(plain[number], zoned[number]),
        )
        if marker.sum() < 100:
            continue
        seen += 1
        apart = np.subtract(
            np.argwhere(changed).mean(0), np.argwhere(marker).mean(0)
        ) / (high, wide / across)
        assert np.abs(apart).max() < 0.01, (number, apart)
        assert (marker & changed).sum() / (marker | changed).sum() > 0.8, number
    assert seen > 2


def test_a_key_picks_light_and_hues_that_wrap_but_no_hue_in_grey():
    rgb = np.array([(0.9, 0.9, 0.9), (0.2, 0.2, 0.2), (0.8, 0.1, 0.1), (0.1, 0.8, 0.1)])
    assert zones.picked(rgb[:2], Tones(light=(0.6, 1))).tolist() == [1, 0]
    assert zones.picked(rgb, Tones(hue=(330, 30))).tolist() == [0, 0, 1, 0]
    assert zones.picked(rgb, Tones(saturation=(0.5, 1))).tolist() == [0, 0, 1, 1]
    near = zones.picked(np.array([(0.55, 0.55, 0.55)]), Tones(light=(0.6, 1)))
    assert 0 < near[0] < 1
    zone = a_zone(key={"light": (0.6, 1)})
    complement = a_zone(key={"light": (0.6, 1)}, invert=True)
    levels = np.linspace(0, 1, 11)[:, None].repeat(3, 1)
    together = zones.mask_of(levels, zone, 1) + zones.mask_of(levels, complement, 1)
    assert together == pytest.approx(1)


def colours_through(zoned, tmp_path, source, side=64):
    graph = (
        f"{source},format=gbrpf32le,{zoned.filters('', (side, side), 30)}format=rgb24"
    )
    raw = subprocess.run(
        [
            *(find_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", graph),
            *("-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"),
        ],
        check=True,
        capture_output=True,
    ).stdout
    return np.frombuffer(raw, np.uint8).reshape(side, side, 3) / 255


@pytest.mark.parametrize("invert", [False, True])
def test_the_picture_moves_towards_the_grade_by_the_mask(tmp_path, invert):
    zone = a_zone(
        grade={"exposure": -1, "warmth": 0.5},
        key={"light": (0.4, 1), "soft": 0.2},
        shape={"points": [(0, 0), (1, 0), (1, 1)], "at": 0},
        invert=invert,
    )
    window = np.arange(64, dtype=np.uint8)[None].repeat(64, 0) * 4
    mask = tmp_path / "mask.mkv"
    encode_frames([window.tobytes()], (64, 64), 30, mask)
    source = "color=c=0x9a7050:s=64x64:r=30,format=rgb24"
    stage = zones.stage(tmp_path / "cubes", zone, mask)
    picture = colours_through(Zoned(()), tmp_path, source)
    found = colours_through(Zoned((stage,)), tmp_path, source)
    share = zones.mask_of(picture, zone, window / 255)[..., None]
    wanted = picture + share * (grade(picture, zone.grade) - picture)
    assert found == pytest.approx(wanted, abs=2.5 / 255)
    assert (stage.outside == "") != invert


@pytest.mark.parametrize(
    "shot",
    [
        {},
        {"speed": 0.5},
        {"reverse": True},
        {"drawn_on": 20},
    ],
    ids=["speed 1", "half speed", "reversed", "drawn in the middle"],
)
def test_a_shape_stays_on_what_it_was_drawn_on_while_the_picture_pans(
    project, monkeypatch, shot
):
    assert_grades_the_marker(project, monkeypatch, shot, "reels_vertical")


@pytest.mark.parametrize("follow", ["scene", "inside", "none"])
def test_following_moves_with_the_picture_with_what_is_inside_or_not_at_all(
    project, follow
):
    file = file_of(project, "patch.mp4")
    zone = a_zone(
        shape={"points": corners(60, 70, 2 * MARKER), "at": 0, "follow": follow}
    )
    filmed = zones.Filmed(project, file, 0, 1, False)
    track = zones.following(filmed, zone.shape)
    window = zones.Window(zone.shape, None, filmed.size, track, None)
    centre = np.argwhere(window.at(25) > 127).mean(0)[1] / filmed.size[0]
    moved = 0 if follow != "inside" else 2 * 25 / WIDE
    assert centre == pytest.approx((60 + MARKER) / WIDE + moved, abs=0.01)
    if track:
        assert track.lost_share() == 0
        assert zones.following(filmed, zone.shape) == track


def smooth_noise(high, wide, seed, low, top):
    random = np.random.default_rng(seed)
    small = random.integers(low, top, (high // 8 + 2, wide // 8 + 2), np.uint8)
    grown = cv2.resize(small, (wide, high), interpolation=cv2.INTER_CUBIC)
    return cv2.GaussianBlur(grown, (0, 0), 1.5).astype(np.float32)


def sliding_patch_frames(step, frames=90):
    ground = smooth_noise(360, 640, 2, 60, 190)
    patch = smooth_noise(100, 100, 3, 20, 250)
    noise = np.random.default_rng(1)
    for number in range(frames):
        placed = np.float32([[1, 0, 120 + step * number], [0, 1, 130]])
        cover = cv2.warpAffine(np.ones_like(patch), placed, (640, 360))
        over = cv2.warpAffine(patch, placed, (640, 360))
        picture = ground * (1 - cover) + over + noise.normal(0, 2, ground.shape)
        yield np.clip(picture, 0, 255).astype(np.uint8)


@pytest.mark.parametrize("step", [0.5, 1])
def test_following_what_is_inside_does_not_lag_behind_it(tmp_path, step):
    raw = tmp_path / "slide.raw"
    raw.write_bytes(b"".join(each.tobytes() for each in sliding_patch_frames(step)))
    size = ["-f", "rawvideo", "-pix_fmt", "gray", "-s", "640x360", "-r", RATE]
    video = tmp_path / "slide.mp4"
    ffmpeg(*size, "-i", raw, "-pix_fmt", "yuv420p", "-crf", 18, video)
    footage = shape_follow.Footage(video, (640, 360), RATE, 0, 89)
    drawn = np.array([(120, 130), (220, 130), (220, 230), (120, 230)], float)
    track = shape_follow.follow(tmp_path / "cache", footage, 0, drawn)
    centre = drawn.mean(axis=0)[None]
    [found] = shape_follow.moved(centre, track.matrix(89)) - centre
    assert found == pytest.approx((89 * step, 0), abs=0.5)


def test_a_small_shape_is_followed_by_points_clear_of_its_edge():
    fine = np.random.default_rng(1).integers(0, 255, (120, 120), np.uint8)
    picture = cv2.GaussianBlur(fine, (0, 0), 1)
    drawn = np.array([(40, 40), (68, 40), (68, 68), (40, 68)], float)
    found = shape_follow._features(picture, drawn).reshape(-1, 2)
    assert len(found) >= shape_follow.FEWEST_GOOD
    clear = shape_follow.EDGE_PIXELS
    assert found.min() >= 40 + clear and found.max() <= 68 - clear


def test_a_wide_edge_is_drawn_small_and_looks_as_drawn_at_full_size(monkeypatch):
    size = (320, 180)
    points = np.array([(-30.0, 20), (200, 40), (330, 190), (90, 150)])
    sigma = 45.0
    pad = 150
    canvas = np.zeros((4 * (180 + 2 * pad), 4 * (320 + 2 * pad)), np.uint8)
    corners = np.round(((points + pad) * 4 - 0.5) * 16).astype(np.int32)
    cv2.fillPoly(canvas, [corners], 255, cv2.LINE_8, 4)
    small = cv2.resize(canvas, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    full = cv2.GaussianBlur(small.astype(np.float64), (0, 0), sigma)
    blurred = []
    blur = cv2.GaussianBlur

    def watched(picture, kernel, sigma, **more):
        blurred.append((picture.size, sigma))
        return blur(picture, kernel, sigma, **more)

    monkeypatch.setattr(cv2, "GaussianBlur", watched)
    found = zones._polygon(points, size, sigma) * 255
    assert found == pytest.approx(full[pad:-pad, pad:-pad], abs=1.5)
    [(pixels, used)] = blurred
    assert pixels < size[0] * size[1] / 4 and used < 2 * zones.SMALLEST_REDUCED_SIGMA


def test_following_counts_the_frames_where_it_lost_its_place(tmp_path):
    write_video(tmp_path / "flat.mp4", [np.full((HIGH, WIDE, 3), 90, np.uint8)] * 10)
    footage = shape_follow.Footage(tmp_path / "flat.mp4", (WIDE, HIGH), RATE, 0, 9)
    track = shape_follow.follow(tmp_path / "cache", footage, 4, None)
    assert track.lost_share() == 1
    assert track.matrix(9) == pytest.approx(np.eye(3))


def test_the_lost_share_counts_only_the_frames_that_are_shown():
    still = shape_follow.as_affine(np.eye(3))
    lost = [False] * 6 + [True] * 5
    track = shape_follow.Track(
        first=10, from_drawn_in_mask_pixels=[still] * 11, lost=lost
    )
    assert track.lost_share() == 0.5
    assert track.lost_share(lambda frame: frame < 16) == 0
    assert track.lost_share(lambda frame: frame >= 16) == 1


def test_a_zone_that_is_off_where_its_shape_is_lost_reports_none_lost(
    monkeypatch, tmp_path
):
    still = shape_follow.as_affine(np.eye(3))
    lost = [False] * 5 + [True] * 5
    track = shape_follow.Track(
        first=0, from_drawn_in_mask_pixels=[still] * 10, lost=lost
    )
    monkeypatch.setattr(zones, "following", lambda *_: track)
    filmed = SimpleNamespace(rate=10)
    shape = {"points": [[0, 0], [1, 0], [1, 1]], "at": 0}
    grade = {"exposure": 0.5}
    going = [{"at": 0.3, "value": 1}, {"at": 0.5, "value": 0}]
    whole = zones.Zone.model_validate({"shape": shape, "grade": grade})
    partly = zones.Zone.model_validate(
        {"shape": shape, "grade": grade, "amount": going}
    )
    assert zones.lost_share(filmed, whole) > 0.5
    assert zones.lost_share(filmed, partly) == 0


def test_a_shape_is_followed_to_every_frame_asked_for_far_outside_the_shot(project):
    filmed = zones.Filmed(project, file_of(project, "pan.mp4"), 1.6, 1.9, False)
    zone = a_zone(shape=a_shape(48))
    [stage] = zones.stages(filmed, [zone], [0], REEL_FPS)
    raw = run_tool("ffmpeg", "-i", stage.mask, "-pix_fmt", "gray", "-f", "rawvideo")
    mask = np.frombuffer(raw, np.uint8).reshape(filmed.size[::-1])
    centre = np.argwhere(mask > 127).mean(0)[1] / filmed.size[0]
    assert centre == pytest.approx((marker_on(0)[0] + MARKER / 2) / WIDE, abs=0.01)


def test_the_frame_a_shape_was_drawn_on_is_the_first_at_or_after_its_time(project):
    filmed = zones.Filmed(project, file_of(project, "pan.mp4"), 0, 1, False)
    assert [filmed.frame(n / RATE) for n in (10, 10.4, 10.6)] == [10, 11, 11]
    as_printed = [round(n / RATE, 3) for n in range(20)]
    assert [filmed.frame(time) for time in as_printed] == [*range(20)]


FASTER = [Key(at=0.2, value=1), Key(at=0.8, value=3)]


@pytest.mark.parametrize(
    ("rate", "began", "playback"),
    [
        (30, 1, Playback(1)),
        (30, 1, Playback(0.5)),
        (30, 1, Playback(2.5)),
        (30, 1, Playback(1, reverse=True)),
        (50, 0, Playback(FASTER)),
        (240, 0.371, Playback(2)),
        (50, 301 / 300, Playback(1, freeze=True)),
        (24, 61 / 60, Playback(1)),
        (24, 11 / 15, Playback(1.5)),
        (24, 61 / 60, Playback(1.5, reverse=True)),
    ],
)
@pytest.mark.parametrize("fps", [30, 24])
def test_a_mask_is_drawn_for_the_frame_that_ffmpeg_shows(
    tmp_path, rate, began, playback, fps
):
    numbered = tmp_path / "numbered.mov"
    pictures = f"color=s=32x32:r={rate}:d=4,format=gray,geq=lum='mod(N,256)'"
    ffmpeg(
        *("-f", "lavfi", "-i", pictures),
        *("-c:v", "png", "-pix_fmt", "gray", numbered),
    )
    span, footage = (3, 12), 2.0
    start = began + seek(playback, span, fps, footage)
    retimed = played(playback, span, fps) + "format=gray"
    if playback.reverse:
        retimed += f",{BACKWARDS}"
    raw = run_tool(
        "ffmpeg",
        *("-ss", f"{start:.6f}", "-i", numbered, "-vf", retimed),
        *("-frames:v", str(span[1]), "-pix_fmt", "gray", "-f", "rawvideo"),
    )
    shown = np.frombuffer(raw, np.uint8).reshape(-1, 32, 32)[:, 0, 0]
    wanted = [n % 256 for n in zones.clip_places(start, playback, span, fps, rate)]
    if playback.freeze:
        wanted *= span[1]
    if playback.reverse:
        wanted = wanted[::-1]
    assert np.round(shown).tolist() == pytest.approx(wanted, abs=0)


def test_a_track_between_two_frames_is_halfway_between_them():
    still, moved_on = (1, 0, 0, 0, 1, 0), (1, 0, 4, 0, 1, 2)
    track = shape_follow.Track(
        first=3, from_drawn_in_mask_pixels=[still, moved_on], lost=[False, False]
    )
    assert track.matrix(3.5)[:2, 2] == pytest.approx((2, 1))


def test_where_pictures_are_made_between_the_places_fall_between_frames():
    made = Playback(0.4, making_run_up=8)
    places = zones.clip_places(1, made, (0, 5), 24, 24)
    assert places == pytest.approx([24, 24.4, 24.8, 25.2, 25.6])
    filmed = zones.clip_places(1, made.as_filmed, (0, 5), 24, 24)
    assert filmed == zones.clip_places(1, Playback(0.4), (0, 5), 24, 24)
    assert all(isinstance(each, int) for each in filmed)


def test_a_cut_out_moves_by_even_steps_over_a_slowed_moving_object():
    squares = np.zeros((4, 40, 80), bool)
    for number, square in enumerate(squares):
        square[10:30, 10 + 5 * number : 30 + 5 * number] = True
    bits = np.stack([np.packbits(each) for each in squares])
    cut = SavedCutouts(bits, np.ones(4, bool), (40, 80), 24, 0)
    window = zones.Window(None, SoftObject(at=(0.5, 0.5), soft=0), (80, 40), None, cut)
    places = zones.clip_places(0, Playback(0.4, making_run_up=8), (0, 8), 24, 24)
    middles = [np.argwhere(window.at(place) > 127).mean(0)[1] for place in places]
    assert np.diff(middles) == pytest.approx([2] * 7, abs=0.6)


@pytest.mark.parametrize("reverse", [False, True])
def test_an_object_is_measured_on_the_frames_its_mask_is_drawn_for(reverse):
    out = timing.clip_time(FASTER, 38 / 24)
    clip = SimpleNamespace(in_=0, out=out, speed=FASTER, reverse=reverse, freeze=False)
    video = SimpleNamespace(start=0, duration=9, fps=50)
    shot = Shot(1, clip, SimpleNamespace(video=video), video, 0)
    measured = [_shown_place(shot, 50, slot, 24) for slot in range(38)]
    drawn = zones.clip_places(0, Playback(FASTER, reverse), (0, 38), 24, 50)
    assert measured == (drawn[::-1] if reverse else drawn)


def rendered_following(folder, zones_of_the_clip):
    head = load_revision(folder)
    name = f"{head.alternative}/r{head.revision:04}.json"
    saved = folder.artifacts / "edits" / name
    found = json.loads(saved.read_text())
    found["clips"][0]["track"] = [
        TrackPoint(at=n / 10, box=(0.6 - 0.2 * n / 10, 0.3, 0.1, 0.3)).model_dump()
        for n in range(11)
    ]
    found["clips"][0]["zones"] = zones_of_the_clip
    saved.write_text(json.dumps(found))
    return rendered_frames(folder)


def test_the_same_thing_is_graded_in_a_wide_and_in_a_followed_vertical_reel(
    project, monkeypatch
):
    assert_grades_the_marker(project, monkeypatch, {}, "landscape_1080")
    pan_cut(project, monkeypatch)
    plain = rendered_following(project, [])
    zoned = rendered_following(project, [{"grade": GREYED, "shape": a_shape()}])
    for number in (2, 7, 13):
        marker = red_parts(plain[number])
        changed = graded_parts(plain[number], zoned[number])
        assert (marker & changed).sum() / (marker | changed).sum() > 0.8, number


@pytest.mark.skipif(
    f" {steady.TRANSFORM_FILTER} " not in ffmpeg_filters(), reason="no vidstab"
)
def test_a_zone_holds_on_a_steadied_shot(project, monkeypatch):
    shot = {"steady": {"smoothing": 1, "edges": "zoom"}}
    assert_grades_the_marker(project, monkeypatch, shot)


def build_mix(folder, monkeypatch):
    then = {"transition": "mix", "length": 0.4}
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    pan, patch = (file_of(folder, n).clip for n in ("pan.mp4", "patch.mp4"))
    plan = [
        {"clip": pan, "in": 0, "until": 0.6, "then": then},
        {"clip": patch, "in": 0.5, "until": 1.2},
    ]
    pmag("build", json.dumps({"clips": plan}))


@pytest.mark.parametrize("making_of", [None, {"start": 0, "every": 0.2, "steps": True}])
def test_a_zone_comes_on_at_the_same_moment_in_a_steadied_slow_shot(
    project, monkeypatch, making_of
):
    keys = [{"at": 0.6, "value": 0}, {"at": 0.62, "value": 1}]
    darker = {"grade": {"exposure": -2}, "amount": keys}
    slow = {"in": 0.4, "speed": 0.4, "until": 1.3}

    def comes_on(steady):
        shot = slow | steady
        pan_cut(project, monkeypatch, "landscape_1080", **shot)
        plain = rendered_frames(project, "landscape_1080").mean(axis=(1, 2, 3))
        shown = {"making_of": making_of} if making_of else {}
        pan_cut(project, monkeypatch, "landscape_1080", zones=[darker], **shot, **shown)
        graded = rendered_frames(project, "landscape_1080").mean(axis=(1, 2, 3))
        return np.argmax(graded < plain * 0.8)

    steadied = comes_on({"steady": {"smoothing": 1, "edges": "zoom"}})
    assert 0 < steadied == comes_on({})


@pytest.mark.parametrize("longest", [60_000, 100])
def test_a_shot_played_from_the_start_of_its_file_is_trimmed_wherever_its_filters_are(
    tmp_path, monkeypatch, longest
):
    monkeypatch.setattr(render, "LONGEST_INLINE_FILTERS", longest)
    state = open_folder(tmp_path)
    filters = "fps=30:start_time=0," + "null," * 30 + "null"
    given = []

    def refusing_to_seek(*arguments):
        given.append(arguments)
        if "-ss" in arguments:
            raise ToolError("Output file is empty")

    sources = [(tmp_path / "a.mp4", "2.5", 1)]
    render._play(state, refusing_to_seek, sources, ["-filter_complex", filters])
    [found] = [
        each for each in map(str, given[-1]) if "null" in each or each.endswith("txt")
    ]
    text = found if "null" in found else Path(found).read_text()
    assert "trim=start=2.500000" in text


def test_a_zone_holds_through_the_mix_to_the_next_shot(project, monkeypatch):
    build_mix(project, monkeypatch)
    plain = rendered_frames(project, "landscape_1080")
    pmag("edit", "zones", 1, json.dumps([{"grade": GREYED, "shape": a_shape()}]))
    zoned = rendered_frames(project, "landscape_1080")
    assert len(plain) == len(zoned)
    scale = plain.shape[2] / WIDE
    changes = []
    for number in range(len(plain)):
        left, top = (
            round(edge * scale) for edge in marker_on(FRAMES_PER_SLOT * number)
        )
        side = int(MARKER * scale)
        inside = slice(top + 4, top + side - 4), slice(left + 4, left + side - 4)
        changes.append(np.abs(zoned[number] - plain[number])[inside].mean())
    assert min(changes[:6]) > 40
    assert 5 < changes[9] < changes[5]
    assert max(changes[12:]) < 2


def saved_cut_out(folder, start, end, at, matte, good=True):
    clip = file_of(folder, "pan.mp4").clip
    save_fake_cutouts(
        folder, clip, start, end, Of.things, at, matte.shape, lambda _: matte, good=good
    )


def test_an_object_zone_reads_its_cut_out_and_says_how_to_make_a_missing_one(
    project, monkeypatch
):
    pan_cut(project, monkeypatch)
    thing = {"grade": GREYED, "object": {"at": [0.6, 0.5], "soft": 0}}
    pmag("edit", "zones", 1, json.dumps([thing]))
    said = fails("render")
    clip = file_of(project, "pan.mp4").clip
    assert f"pmag cutouts {clip} --start 0 --end 1 --of things --at 0.6,0.5" in said
    size = cut_out_size(file_of(project, "pan.mp4").video)
    matte = np.zeros((size[1], size[0]), bool)
    matte[:, : size[0] // 2] = True
    saved_cut_out(project, 0, 1.0, (0.6, 0.5), matte, good=False)
    assert "was judged bad" in fails("render")
    saved_cut_out(project, 0, 1.0, (0.6, 0.5), matte)
    frame = rendered_frames(project, "landscape_1080")[5]
    coloured = np.ptp(frame, axis=-1)
    half = coloured.shape[1] // 2
    left, right = coloured[:, : half - 4].mean(), coloured[:, half + 4 :].mean()
    assert left < 8
    assert right > 60


def test_an_object_zone_and_no_other_cut_out_draws_on_a_photo_shot(
    project, monkeypatch
):
    picture = np.full((HIGH, WIDE, 3), (20, 60, 90), np.uint8)
    picture[:, : WIDE // 2] = (20, 60, 255)
    cv2.imwrite(str(project.root / "half.png"), picture)
    scan(project)
    make_proxies(project)
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    song_and_lengths(project)
    clip = file_of(project, "half.png").clip
    pmag("set", "formats=landscape_1080")
    pmag("build", json.dumps({"clips": [{"clip": clip, "in": 0, "until": 1}]}))
    thing = {"grade": GREYED, "object": {"at": [0.25, 0.5], "soft": 0}}
    pmag("edit", "zones", 1, json.dumps([thing]))
    assert f"pmag cutouts {clip} --start 0 --end 1" in fails("render")
    size = cut_out_size(file_of(project, "half.png").video)
    matte = np.zeros((size[1], size[0]), bool)
    matte[:, : size[0] // 2] = True
    save_fake_cutouts(
        project, clip, 0, 1, Of.things, (0.25, 0.5), matte.shape, lambda _: matte
    )
    coloured = np.ptp(rendered_frames(project, "landscape_1080")[5], axis=-1)
    half = coloured.shape[1] // 2
    assert coloured[:, : half - 8].mean() < 8
    assert coloured[:, half + 8 :].mean() > 40
    for effect, more in (("flat", {"colour": "white"}), ("erase", {})):
        settings = {"object": thing["object"]} | more
        use = {"effect": effect, "from": 0, "to": 1, "settings": settings}
        pmag("build", json.dumps({"effects": [use]}))
        assert "is a photo" in fails("render")


def test_without_zones_the_filters_and_the_fingerprint_are_as_before(
    project, monkeypatch
):
    pan_cut(project, monkeypatch)
    cut = load_revision(project)
    assert "zones" not in cut.fingerprinted()["clips"][0]
    assert "zones" not in render.render_inputs(project, cut)
    filters, _ = prepare(
        project,
        file_of(project, "pan.mp4"),
        (0, 0, 1, 1),
        (320, 180),
        30,
        Look(preset=None),
        False,
        Playback(1),
        (0, 30),
        None,
        grading="GRADE,",
    )
    assert filters == (
        "settb=AVTB,setpts=PTS/1+0.0001/TB,fps=30:start_time=0,"
        "crop=iw*1.000000:ih*1.000000:iw*0.000000:ih*0.000000,"
        f"zscale=w=320:h=180:filter=lanczos,{colour.FROM_709},GRADE,"
    )


def test_zones_are_built_edited_printed_and_cleared_by_a_swap(tmp_path, monkeypatch):
    folder = open_folder(make_trip(tmp_path, 192))
    make_proxies(folder)
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    build_two_shots(folder, monkeypatch)
    sky = {"name": "sky", "grade": {"warmth": -0.2}, "key": {"light": [0.6, 1]}}
    pmag("edit", "zones", 1, json.dumps([sky]))
    clip = load_revision(folder).clips[0]
    assert clip.pinned and clip.zones == [Zone.model_validate(sky)]
    printed = pmag("build")["clips"][0]["zones"]
    assert printed == [sky]
    pmag("build", json.dumps({"clips": pmag("build")["clips"]}))
    assert load_revision(folder).clips[0].zones == [Zone.model_validate(sky)]
    stamped = render.render_inputs(folder, load_revision(folder))
    assert stamped["zones"] == str(zones.ZONES_VERSION)
    assert stamped["zones/follow"] == str(shape_follow.FOLLOW_VERSION)
    pmag("edit", "zones", 1, "[]")
    assert load_revision(folder).clips[0].zones == []
    pmag("edit", "zones", 1, json.dumps([sky]))
    look_at_every_clip(folder)
    pmag("analyse")
    shot = pmag("shots")["shots"][0]["id"]
    pmag("edit", "swap", 1, shot)
    assert load_revision(folder).clips[0].zones == []


def test_zones_that_can_do_nothing_are_refused_with_a_fix(tmp_path, monkeypatch):
    folder = open_folder(make_trip(tmp_path, 192))
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    build_two_shots(folder, monkeypatch)
    key = {"light": [0.6, 1]}
    points = [[0, 0], [1, 0], [1, 1]]

    def refused(*given):
        said = fails("edit", "zones", 1, json.dumps(list(given)))
        assert "Fix:" in said
        return said

    warm = {"grade": {"warmth": 0.2}}
    assert "changes nothing" in refused({"grade": {}, "key": key})
    assert "pmag edit grade --clip" in refused(warm)
    assert "low below high" in refused(warm | {"key": {"light": [0.6, 0.6]}})
    assert "picks everything" in refused(warm | {"key": {}})
    assert "two different ends" in refused(warm | {"key": {"hue": [30, 30]}})
    late = warm | {"shape": {"points": points, "at": 99}}
    assert "shape.at is 99" in refused(late)
    refused(*[warm | {"key": key}] * 9)
    said = fails(
        "build",
        json.dumps(
            {"clips": [{"clip": "c001", "until": 0.5, "in": 0, "zones": [late]}]}
        ),
    )
    assert "Shot 1: zone 1: shape.at is 99" in said
    assert load_revision(folder).clips[0].zones == []


def amount_keys(*values, ends=(0, 1)):
    return [{"at": at, "value": value} for at, value in zip(ends, values, strict=True)]


def test_a_zone_that_changes_over_time_may_be_the_whole_picture(tmp_path, monkeypatch):
    folder = open_folder(make_trip(tmp_path, 192))
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    build_two_shots(folder, monkeypatch)
    warm = {"grade": {"warmth": 0.2}}

    def refused(zone):
        said = fails("edit", "zones", 1, json.dumps([zone]))
        assert "Fix:" in said
        return said

    fading = warm | {"amount": amount_keys(1, 0)}
    pmag("edit", "zones", 1, json.dumps([fading]))
    assert pmag("build")["clips"][0]["zones"] == [fading]
    assert "pmag edit grade --clip" in refused(warm | {"amount": 0.5})
    assert "pmag edit grade --clip" in refused(fading | {"invert": True})
    assert "never on" in refused(warm | {"amount": amount_keys(0, 0)})
    assert "out of order" in refused(warm | {"amount": amount_keys(1, 0, ends=(1, 0))})
    assert "after the end" in refused(
        warm | {"amount": amount_keys(1, 0, ends=(0, 99))}
    )
    late = zones.late_problem([Zone.model_validate(fading)], 0, photo=True)
    assert "a photo" in late and "Fix:" in late
    held = Zone.model_validate(warm | {"amount": amount_keys(1, 0, ends=(0, 5))})
    assert zones.late_problem([held], 5, photo=False) is None
    plain = a_zone(key={"light": [0.5, 1]})
    assert "zone 2" in zones.late_problem([plain, held], 4, photo=False)


@pytest.mark.parametrize("reverse", [False, True], ids=["forwards", "reversed"])
def test_two_zones_give_a_shot_a_different_grade_at_each_end(
    project, monkeypatch, reverse
):
    pan_cut(project, monkeypatch, formats="landscape_1080", reverse=reverse)
    plain = rendered_frames(project, "landscape_1080")
    leaving = {"grade": {"exposure": -2}, "amount": amount_keys(1, 0)}
    coming = {"grade": {"exposure": 1}, "amount": amount_keys(0, 1)}
    pmag("edit", "zones", 1, json.dumps([leaving, coming]))
    change = rendered_frames(project, "landscape_1080").mean((1, 2, 3))
    change -= plain.mean((1, 2, 3))
    start, end = (change[-1], change[0]) if reverse else (change[0], change[-1])
    assert start < -25 and end > 12


def test_amounts_multiply_and_a_zone_that_is_off_is_not_drawn(project):
    file = file_of(project, "pan.mp4")
    filmed = zones.Filmed(project, file, 0, 2, False)
    off_at_first = a_zone(
        key={"light": [0.5, 1]}, amount=amount_keys(0, 1, ends=(1, 2))
    )
    assert zones.stages(filmed, [off_at_first], [0.0, 15.0], 30) == ()
    [half] = zones.stages(filmed, [off_at_first], [45.0], 30)
    assert half.amount
    [always] = zones.stages(filmed, [off_at_first], [60.0], 30)
    assert always.amount is None
    assert zones.stages(filmed, [off_at_first], [60.0], 30, shown_by=[[0.0, 0.0]]) == ()
    [shown] = zones.stages(filmed, [off_at_first], [60.0], 30, mask_of_last=True)
    assert shown.amount is None
    on = a_zone(key={"light": [0.5, 1]})
    assert len(zones.stages(filmed, [off_at_first, on], [0.0], 30)) == 1


DETAIL_SIDE = 64


def detailed(tmp_path, zone, side=DETAIL_SIDE, mask=None):
    stripes = "geq=lum='if(lt(X,W/2),0,if(lt(mod(X,W/8),W/16),100,150))':cb=128:cr=128"
    source = f"color=s={side}x{side}:r=30,format=yuv444p,{stripes},format=rgb24"
    stages = (zones.stage(tmp_path / "cubes", zone, mask),) if zone else ()
    zoned = Zoned(stages).filters("", (side, side), 30)
    raw = subprocess.run(
        [
            *(find_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i"),
            f"{source},format=gbrpf32le,{zoned}format=rgb24",
            *("-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"),
        ],
        check=True,
        capture_output=True,
    ).stdout
    picture = np.frombuffer(raw, np.uint8).reshape(side, side, 3).astype(float)
    return picture[side // 2, :, 1]


def spread(row):
    stripes = row[len(row) * 5 // 8 : len(row) * 7 // 8]
    return stripes.max() - stripes.min()


def test_clarity_changes_the_contrast_of_details_and_leaves_black_black(tmp_path):
    plain = detailed(tmp_path, None)
    more = detailed(tmp_path, a_zone(grade={}, clarity=1))
    less = detailed(tmp_path, a_zone(grade={}, clarity=-1))
    assert spread(less) < 0.5 * spread(plain)
    assert spread(more) > 1.3 * spread(plain)
    assert more[: DETAIL_SIDE // 4].max() == less[: DETAIL_SIDE // 4].max() == 0


def test_clarity_looks_the_same_at_twice_the_size(tmp_path):
    zone = a_zone(grade={}, clarity=1)
    small = detailed(tmp_path, zone, 128)
    large = detailed(tmp_path, zone, 256).reshape(128, 2).mean(1)
    assert np.abs(small - large).mean() < 3


@pytest.mark.parametrize("invert", [False, True])
@pytest.mark.parametrize("key", [None, {"light": [0.2, 1], "soft": 0.02}])
def test_clarity_and_the_grade_stay_inside_the_mask(tmp_path, invert, key):
    left_third = np.zeros((DETAIL_SIDE, DETAIL_SIDE), np.uint8)
    left_third[:, : DETAIL_SIDE * 3 // 4] = 255
    mask = tmp_path / "mask.mkv"
    encode_frames([left_third.tobytes()], (DETAIL_SIDE, DETAIL_SIDE), 30, mask)
    plain = detailed(tmp_path, None)
    zone = a_zone(
        grade={"exposure": 1},
        clarity=1,
        shape={"points": [(0, 0), (1, 0), (1, 1)], "at": 0},
        key=key,
        invert=invert,
    )
    found = detailed(tmp_path, zone, mask=mask)
    outside = slice(DETAIL_SIDE * 3 // 4, None)
    inside = slice(DETAIL_SIDE // 2, DETAIL_SIDE * 3 // 4)
    graded, kept = (outside, inside) if invert else (inside, outside)
    assert np.abs(found[kept] - plain[kept]).max() <= 1
    assert found[graded].mean() > plain[graded].mean() + 20


GLOW_SIDE = 128
FAR_CORNER = (slice(-16, None), slice(-16, None))
PAST_THE_MASK = (slice(56, 72), slice(66, 72))


def glowing(tmp_path, zone, ground=0, light=255, amount=None):
    half = np.zeros((GLOW_SIDE, GLOW_SIDE), np.uint8)
    half[:, : GLOW_SIDE // 2] = 255
    mask = tmp_path / "half.mkv"
    encode_frames([half.tobytes()], (GLOW_SIDE, GLOW_SIDE), 30, mask)
    stages = ()
    if zone:
        stage = zones.stage(tmp_path / "cubes", zone, mask if zone.windowed else None)
        if amount is not None:
            video = zones.amount_video(tmp_path, [amount], 30)
            stage = stage._replace(amount=video)
        stages = (stage,)
    lamp = f"between(X,40,63)*between(Y,52,75)*{light - ground}+{ground}"
    source = (
        f"color=s={GLOW_SIDE}x{GLOW_SIDE}:r=30,format=gbrp,"
        f"geq=r='{lamp}':g='{lamp}':b='{lamp}'"
    )
    return colours_through(Zoned(stages), tmp_path, source, GLOW_SIDE) * 255


LEFT_HALF = {"points": [(0, 0), (0.5, 0), (0.5, 1), (0, 1)], "at": 0}


def test_bloom_spills_light_past_the_mask_and_keeps_white_and_far_black(tmp_path):
    plain = glowing(tmp_path, None)
    found = glowing(tmp_path, a_zone(grade={}, bloom=1, shape=LEFT_HALF))
    spilled = found - plain
    assert spilled[PAST_THE_MASK].min() > 8
    assert spilled[FAR_CORNER].max() == 0
    assert found[plain == 255].min() == 255
    inverted = a_zone(grade={}, bloom=1, shape=LEFT_HALF, invert=True)
    assert np.abs(glowing(tmp_path, inverted) - plain).max() <= 1


def test_a_dark_part_of_the_mask_gives_no_bloom(tmp_path):
    plain = glowing(tmp_path, None, ground=60, light=115)
    found = glowing(tmp_path, a_zone(grade={}, bloom=1), ground=60, light=115)
    assert np.abs(found - plain).max() <= 1


def test_the_amount_of_a_zone_scales_its_bloom(tmp_path):
    zone = a_zone(grade={}, bloom=1)
    plain = glowing(tmp_path, None)
    full = glowing(tmp_path, zone)
    half = glowing(tmp_path, zone, amount=0.5)
    assert np.abs(full - plain).max() > 20
    assert half == pytest.approx((plain + full) / 2, abs=2)


def test_a_zone_without_bloom_is_saved_and_drawn_as_before(tmp_path):
    keyed = {"key": {"light": [0.5, 1]}}
    off = a_zone(bloom=0, **keyed)
    assert off.model_dump() == a_zone(**keyed).model_dump()
    assert "bloom" not in off.model_dump()
    on = a_zone(bloom=0.5, **keyed)
    masks = [zones.stage(tmp_path, each, None, show_mask=True) for each in (on, off)]
    assert masks[0] == masks[1]
    gone = PointedObject(at=(0.5, 0.5))
    lost = a_zone(object=gone.model_dump(), bloom=0.5)
    [left] = zones.with_object_gone([lost], gone)
    assert not left.bloom


def test_a_zone_with_only_bloom_may_be_the_whole_picture(tmp_path, monkeypatch):
    folder = open_folder(make_trip(tmp_path, 192))
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    build_two_shots(folder, monkeypatch)
    pmag("edit", "zones", 1, json.dumps([{"bloom": 0.3}]))
    assert pmag("build")["clips"][0]["zones"] == [{"bloom": 0.3}]
    said = fails("edit", "zones", 1, json.dumps([{"bloom": 0.3, "invert": True}]))
    assert "Fix:" in said


def test_a_recipe_names_every_zone_as_staying_behind(tmp_path, monkeypatch):
    folder = open_folder(make_trip(tmp_path, 192))
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    build_two_shots(folder, monkeypatch)
    thing = {"name": "face", "grade": {"warmth": 0.2}, "object": {"at": [0.5, 0.5]}}
    greens = {"grade": {"saturation": -0.3}, "key": {"hue": [70, 160]}}
    pmag("edit", "zones", 1, json.dumps([thing, greens]))
    rule = _clip_rule(1, load_revision(folder).clips[0])
    assert rule.endswith("zones not carried over: face, zone 2")


def test_the_sheet_of_one_clip_has_a_row_for_each_mask_and_says_how_much_it_covers(
    project, monkeypatch
):
    pan_cut(project, monkeypatch, formats="landscape_1080")
    shape = a_shape(0, points=[(0, 0), (0.5, 0), (0.5, 1), (0, 1)], follow="none")
    half = {"name": "left", "grade": GREYED, "shape": shape}
    dark = {"grade": {"exposure": 1}, "key": {"light": [0.99, 1], "soft": 0.02}}
    pmag("edit", "zones", 1, json.dumps([half, dark]))
    made = pmag("contact-sheet", "--grade", "--clip", 1, "--count", 3)
    assert [z["name"] for z in made["zones"]] == ["left", ""]
    assert made["zones"][0]["cover"] == pytest.approx(0.5, abs=0.02)
    assert made["zones"][1]["cover"] < 0.05
    assert made["zones"][0]["lost"] is None
    assert len(made["times"]) == 3
    sheet = cv2.imread(made["file"])
    cell = 1200 // 3
    high = round((cell - 4) * 9 / 16 / 2) * 2 + 20
    assert sheet.shape[0] == 4 * high
    mask = sheet[high + 20 : 2 * high, : cell - 4]
    assert mask[:, :180].mean() > 240 and mask[:, 220:].mean() < 15
    assert "Fix: add --grade" in fails("contact-sheet", "--clip", 1)
    assert "Choose from: 1 to 1" in fails("contact-sheet", "--grade", "--clip", 2)
    assert "amounts" not in made["zones"][0]
    fading = dark | {"amount": amount_keys(0, 1)}
    pmag("edit", "zones", 1, json.dumps([half | {"amount": 0.5}, fading]))
    made = pmag("contact-sheet", "--grade", "--clip", 1, "--count", 3)
    assert made["zones"][0]["amounts"] == [0.5] * 3
    assert made["zones"][1]["amounts"] == pytest.approx(made["times"], abs=0.05)


def test_a_grade_sheet_outlives_its_files_and_zones_say_how_to_go_on_without_them(
    project, monkeypatch
):
    build_mix(project, monkeypatch)
    drawn = pmag("contact-sheet", "--grade")
    with monkeypatch.context() as files_gone:
        files_gone.setattr("pocketmagpie.sheets.clips", lambda folder: [])
        assert pmag("contact-sheet", "--grade") == drawn
    pmag("edit", "zones", 1, json.dumps([{"grade": GREYED, "key": {"light": [0, 1]}}]))
    monkeypatch.setattr("pocketmagpie.sheets.clips", lambda folder: [])
    assert "Fix: pmag assemble" in fails("contact-sheet", "--grade")


def test_a_missing_cut_out_holds_back_only_its_own_clip(project, monkeypatch):
    build_mix(project, monkeypatch)
    plain = pmag("contact-sheet", "--grade")
    assert plain["warnings"] == []
    grey_left = {"grade": GREYED, "object": {"at": [0.6, 0.5]}}
    pmag("edit", "zones", 1, json.dumps([grey_left]))
    pmag("edit", "zones", 2, json.dumps([{"grade": GREYED, "key": {"light": [0, 1]}}]))
    measured = pmag("scopes")["clips"]
    assert measured[0]["graded"] is None
    assert "pmag cutouts" in measured[0]["warning"]
    assert measured[0]["shot"]["saturation"] > 0
    assert measured[1]["warning"] is None
    assert measured[1]["graded"]["saturation"] < 0.02
    made = pmag("contact-sheet", "--grade")
    [warned] = made["warnings"]
    assert "Clip 1" in warned and "pmag cutouts" in warned
    incomplete = cv2.imread(made["file"]) * 1.0
    said = CliRunner().invoke(app, ["contact-sheet", "--grade"]).stdout
    assert "pmag cutouts" in said
    size = cut_out_size(file_of(project, "pan.mp4").video)
    saved_cut_out(project, 0, 0.6, (0.6, 0.5), np.ones((size[1], size[0]), bool))
    whole = pmag("contact-sheet", "--grade")
    assert whole["warnings"] == []
    assert np.abs(cv2.imread(whole["file"]) - incomplete).max() > 40


def marker_cut_out(folder):
    clip = load_revision(folder).clips[0]
    file = file_of(folder, "pan.mp4")
    wide, high = cut_out_size(file.video)
    scale = wide / WIDE
    side = round(MARKER * scale)

    def matte_on(frame):
        found = np.zeros((high, wide), bool)
        left, top = (round(edge * scale) for edge in marker_on(frame))
        found[top : top + side, max(left, 0) : max(left + side, 0)] = True
        return found

    end = clip.in_ + 1 / RATE if clip.freeze else clip.out
    save_fake_cutouts(
        folder,
        file.clip,
        clip.in_,
        end,
        Of.things,
        (0.6, 0.5),
        (high, wide),
        matte_on,
    )


ON_THE_MARKER = {"at": [0.6, 0.5], "soft": 0}
BEHIND_THE_MARKER = ON_THE_MARKER | {"invert": True}


def white_behind_the_marker(start=0, to=1, **settings):
    given = {"colour": "white", "object": BEHIND_THE_MARKER} | settings
    return {"effect": "flat", "from": start, "to": to, "settings": given}


SHOTS_FOR_A_CUT_OUT = {
    "speed 1": {},
    "half speed": {"speed": 0.5},
    "reversed": {"reverse": True},
    "frozen": {"freeze": True},
    "whole with bars": {
        "crops": {"reels_vertical": {"mode": "fit", "behind": "#808080"}}
    },
    "zoomed": {
        "moves": [
            {
                "move": "frame",
                "settings": {
                    "zoom": [{"at": 0, "value": 1}, {"at": 1, "value": 1.5}],
                    "rotation": 10,
                    "x": 0.6,
                },
            }
        ]
    },
}


HAS_VIDSTAB = f" {steady.TRANSFORM_FILTER} " in ffmpeg_filters()
if HAS_VIDSTAB:
    SHOTS_FOR_A_CUT_OUT["steadied"] = {"steady": {"smoothing": 1, "edges": "zoom"}}


def test_a_grade_sheet_shows_a_shot_frozen_on_the_last_picture(project, monkeypatch):
    def sheet_of_shot_frozen_at(seconds):
        pan_cut(project, monkeypatch, freeze=True, **{"in": seconds})
        return cv2.imread(pmag("contact-sheet", "--grade")["file"]) * 1.0

    last, same_picture = map(sheet_of_shot_frozen_at, (1.9667, 1.96))
    assert np.abs(last - same_picture).max() < 3


def test_a_sheet_seeks_a_frozen_shot_where_the_render_does():
    clip = SimpleNamespace(freeze=True, length=1)
    assert times_across(clip, 0.066667, 2) == [0.066667, 0.066667]


@pytest.mark.parametrize("held_at", [0.52, 1.96])
def test_a_frozen_shot_uses_the_cut_out_of_the_picture_that_it_shows(
    project, monkeypatch, held_at
):
    slow_reel = SMALL | {"formats": {name: {"fps": 10} for name in SMALL["formats"]}}
    FolderSettings(presets=slow_reel).save(project.state / "folder.json")
    pan_cut(project, monkeypatch, freeze=True, **{"in": held_at})
    picture = rendered_frames(project, "landscape_1080")[3]
    left = np.flatnonzero(red_parts(picture).any(axis=0))[0]
    shown = (MARKER_CORNER_ON_FIRST_FRAME[0] - left * WIDE / picture.shape[1]) / 2
    start, end = (round(edge / RATE, 6) for edge in (round(shown), round(shown) + 1))
    command = f"--start {start:.7g} --end {end:.7g} --of things --at 0.6,0.5"

    zone = {"grade": GREYED, "object": ON_THE_MARKER}
    pmag("edit", "zones", 1, json.dumps([zone]))
    assert command in fails("render")
    assert command in pmag("scopes")["clips"][0]["warning"]
    assert command in pmag("contact-sheet", "--grade")["warnings"][0]
    pmag("edit", "zones", 1, "[]")
    for use in (
        white_behind_the_marker(),
        {"effect": "erase", "settings": {"object": ON_THE_MARKER}},
    ):
        pmag("build", json.dumps({"effects": [use]}))
        assert command in fails("render")


@pytest.mark.parametrize("shot", SHOTS_FOR_A_CUT_OUT.values(), ids=SHOTS_FOR_A_CUT_OUT)
def test_an_effect_behind_an_object_leaves_just_the_object_showing(
    project, monkeypatch, shot
):
    pan_cut(project, monkeypatch, **shot)
    plain = rendered_frames(project)
    pmag("build", json.dumps({"effects": [white_behind_the_marker()]}))
    marker_cut_out(project)
    covered = rendered_frames(project)
    assert plain.shape == covered.shape
    seen = 0
    for number in range(1, len(plain) - 1, 3):
        marker, shown = red_parts(plain[number]), covered[number].min(axis=-1) < 200
        if marker.sum() < 100:
            continue
        seen += 1
        assert (marker & shown).sum() / (marker | shown).sum() > 0.75, number
        assert covered[number][:3].min() >= 250
        assert covered[number][-3:].min() >= 250
    assert seen > 2


def test_an_object_works_with_a_mask_a_blend_and_a_part_of_the_shot(
    project, monkeypatch
):
    pan_cut(project, monkeypatch)
    plain = rendered_frames(project, "landscape_1080")
    use = white_behind_the_marker(0.2, 0.6, blend="difference", mask={"matte": "wipe"})
    marker_cut_out(project)

    def changed_by(use):
        pmag("build", json.dumps({"effects": [use]}))
        return np.abs(rendered_frames(project, "landscape_1080") - plain).max(axis=-1)

    changed = changed_by(use)
    open_to_all = changed_by(use | {"settings": use["settings"] | {"object": None}})
    first, stop = round(0.2 * REEL_FPS), round(0.6 * REEL_FPS)
    assert changed[: first - 1].max() < 40 and changed[stop + 1 :].max() < 40
    for number in range(first + 1, stop - 1):
        marker = red_parts(plain[number])
        assert np.median(changed[number][marker]) < 10
        apart = np.abs(changed[number] - open_to_all[number])[~marker]
        assert np.median(apart) < 3
    assert np.median(open_to_all[stop - 2][marker]) > 60
    shares = [(changed[number] > 60).mean() for number in (first + 1, stop - 2)]
    assert shares[0] < 0.5 < shares[1]


def test_an_effect_on_an_object_shows_only_there(project, monkeypatch):
    pan_cut(project, monkeypatch)
    plain = rendered_frames(project, "landscape_1080")
    use = white_behind_the_marker(object=ON_THE_MARKER)
    pmag("build", json.dumps({"effects": [use]}))
    marker_cut_out(project)
    flashed = rendered_frames(project, "landscape_1080")
    for number in (2, 7, 12):
        marker, white = red_parts(plain[number]), flashed[number].min(axis=-1) > 230
        assert (marker & white).sum() / (marker | white).sum() > 0.75, number


def test_an_effect_behind_an_object_does_not_bleed_over_it_by_default(
    project, monkeypatch
):
    pan_cut(project, monkeypatch)
    plain = rendered_frames(project, "landscape_1080")
    behind = {"at": [0.6, 0.5], "invert": True}
    pmag("build", json.dumps({"effects": [white_behind_the_marker(object=behind)]}))
    marker_cut_out(project)
    covered = rendered_frames(project, "landscape_1080")
    for number in (2, 7, 12):
        marker = red_parts(plain[number]).astype(np.uint8)
        inside, deeper = (cv2.erode(marker, np.ones((n, n), np.uint8)) for n in (3, 5))
        changed = np.abs(covered[number].astype(int) - plain[number]).max(axis=-1)
        assert np.median(changed[inside > deeper]) < 5, number


def test_an_effect_behind_an_object_has_to_stay_inside_one_shot(project, monkeypatch):
    build_mix(project, monkeypatch)
    across = white_behind_the_marker(0, 0.7)
    said = fails("build", json.dumps({"effects": [across]}))
    assert "effect 1: flat: object needs the effect to stay inside one shot" in said
    assert "keep it from 0.000 to 0.400 s (shot 1)" in said
    inside = white_behind_the_marker(0, 0.4)
    pmag("build", json.dumps({"effects": [inside]}))
    clip = load_revision(project).clips[0]
    assert f"--start 0 --end {clip.out:g} --of things --at 0.6,0.5" in fails("render")
    clips = pmag("build")["clips"]
    clips[0]["until"] = 0.4
    moved = pmag("build", json.dumps({"clips": clips}))
    assert "object needs the effect to stay inside one shot" in moved["warnings"][0]
    assert "object needs the effect to stay inside one shot" in fails("render")


def test_new_cut_out_settings_make_a_draft_with_an_effect_behind_an_object_stale(
    project, monkeypatch
):
    pan_cut(project, monkeypatch)
    before = render.render_inputs(project, load_revision(project))
    assert not any(name.startswith("effects/object") for name in before)
    pmag("build", json.dumps({"effects": [white_behind_the_marker()]}))
    without = render.render_inputs(project, load_revision(project))
    pmag("set-folder", "cutouts.steady=0")
    assert without != render.render_inputs(project, load_revision(project))


@pytest.mark.parametrize(
    ("grow", "side"), [(-0.05, MARKER - 18), (0, MARKER), (0.05, MARKER + 18)]
)
def test_an_objects_edge_moves_outwards_and_inwards(grow, side):
    left, top = MARKER_CORNER_ON_FIRST_FRAME
    matte = np.zeros((HIGH, WIDE), np.uint8)
    matte[top : top + MARKER, left : left + MARKER] = 255
    thing = SoftObject(at=(0.6, 0.5), soft=0, grow=grow)
    cut_out = SimpleNamespace(matte_at=lambda _: matte)
    shown = zones.Window(None, thing, (WIDE, HIGH), None, cut_out).at(0)
    middle_row = shown[top + MARKER // 2] > 127
    assert np.count_nonzero(middle_row) == side


def clearly_in_and_out(marker):
    marker = marker.astype(np.uint8)
    inside = cv2.erode(marker, np.ones((5, 5), np.uint8)) > 0
    outside = cv2.dilate(marker, np.ones((9, 9), np.uint8)) == 0
    return inside, outside


def collage_behind_the_marker(cell_clip, to=1):
    cell = {"clip": cell_clip, "in": 0, "lands": 0}
    cell["box"] = {"width": 0.5, "height": 0.5}
    behind = ON_THE_MARKER
    return {"from": 0, "to": to, "background": "white", "cells": [cell]} | {
        "behind": behind
    }


def test_a_collage_behind_an_object_leaves_the_object_in_front(project, monkeypatch):
    pan_cut(project, monkeypatch)
    plain = rendered_frames(project, "landscape_1080")
    collage = collage_behind_the_marker(file_of(project, "pan.mp4").clip)
    pmag("build", json.dumps({"collages": [collage | {"behind": None}]}))
    covering = rendered_frames(project, "landscape_1080")
    pmag("build", json.dumps({"collages": [collage]}))
    marker_cut_out(project)
    behind = rendered_frames(project, "landscape_1080")
    for number in (2, 7, 12):
        inside, outside = clearly_in_and_out(red_parts(plain[number]))
        kept = np.abs(behind[number] - plain[number]).max(axis=-1)
        covered = np.abs(behind[number] - covering[number]).max(axis=-1)
        hidden = np.abs(covering[number] - plain[number]).max(axis=-1)
        assert np.median(hidden[inside]) > 60, number
        assert np.median(kept[inside]) < 10, number
        assert np.percentile(covered[outside], 99) < 12, number


def test_a_collage_behind_an_object_has_to_stay_inside_one_shot(project, monkeypatch):
    build_mix(project, monkeypatch)
    across = collage_behind_the_marker(file_of(project, "pan.mp4").clip, 0.7)
    said = fails("build", json.dumps({"collages": [across]}))
    assert "collage 1: behind needs the collage to stay inside one shot" in said
    assert "keep it from 0.000 to 0.400 s (shot 1)" in said
    pmag("build", json.dumps({"collages": [across | {"to": 0.4}]}))
    clip = load_revision(project).clips[0]
    assert f"--start 0 --end {clip.out:g} --of things --at 0.6,0.5" in fails("render")
    clips = pmag("build")["clips"]
    clips[0]["until"] = 0.3
    moved = pmag("build", json.dumps({"clips": clips}))
    assert "behind needs the collage to stay inside one shot" in moved["warnings"][0]
    assert "behind needs the collage to stay inside one shot" in fails("render")


def test_new_cut_out_settings_make_a_draft_with_a_collage_behind_an_object_stale(
    project, monkeypatch
):
    pan_cut(project, monkeypatch)
    collage = collage_behind_the_marker(file_of(project, "pan.mp4").clip)
    pmag("build", json.dumps({"collages": [collage]}))
    before = render.render_inputs(project, load_revision(project))
    pmag("set-folder", "cutouts.steady=0")
    assert before != render.render_inputs(project, load_revision(project))


FITTED = (
    {"width": 0.5},
    {"crops": {"landscape_1080": {"mode": "fit", "behind": "#808080"}}},
)


@pytest.mark.parametrize(
    ("box", "cell_more", "more"),
    [
        ({}, {}, {}),
        ({}, {}, {"grows": 0.1}),
        (*FITTED, {}),
    ],
)
def test_a_cell_can_show_only_an_object_of_its_clip_and_follows_it(
    project, monkeypatch, box, cell_more, more
):
    pan_cut(project, monkeypatch)
    clip = file_of(project, "pan.mp4").clip
    cell = {"clip": clip, "in": 0, "lands": 0} | cell_more
    cell["box"] = {"width": 1, "height": 1} | box
    collage = {"from": 0, "to": 1, "background": "white", "cells": [cell]} | more
    pmag("build", json.dumps({"collages": [collage]}))
    whole = rendered_frames(project, "landscape_1080")
    cell["object"] = {"at": [0.6, 0.5], "grow": 0}
    pmag("build", json.dumps({"collages": [collage]}))
    assert f"pmag cutouts {clip} --start 0" in fails("render")
    marker_cut_out(project)
    shaped = rendered_frames(project, "landscape_1080")
    for number in (2, 7, 12):
        inside, outside = clearly_in_and_out(red_parts(whole[number]))
        kept = np.abs(shaped[number] - whole[number]).max(axis=-1)
        assert np.median(kept[inside]) < 10, number
        left_over = np.count_nonzero(shaped[number][outside].min(axis=-1) < 245)
        assert left_over < 0.1 * np.count_nonzero(inside), number


@pytest.mark.parametrize("odd", [91, 133])
def test_a_thing_that_fills_a_cell_of_an_odd_size_reaches_its_edges(
    project, monkeypatch, odd
):
    pan_cut(project, monkeypatch)
    high, wide = rendered_frames(project, "landscape_1080").shape[1:3]
    file = file_of(project, "pan.mp4")
    cell = {"clip": file.clip, "in": 0, "lands": 0}
    centred_on_a_pixel = {"x": 0.5 + 0.5 / wide, "y": 0.5 + 0.5 / high}
    cell["box"] = {"width": odd / wide, "height": odd / high} | centred_on_a_pixel
    collage = {"from": 0, "to": 1, "background": "white", "cells": [cell]}
    pmag("build", json.dumps({"collages": [collage]}))
    whole = rendered_frames(project, "landscape_1080")
    cell["object"] = {"at": [0.5, 0.5], "grow": -0.02}
    pmag("build", json.dumps({"collages": [collage]}))
    size = cut_out_size(file.video)[::-1]
    filled = np.ones(size, bool)
    save_fake_cutouts(
        project, file.clip, 0, 1, Of.things, (0.5, 0.5), size, lambda _: filled
    )
    shaped = rendered_frames(project, "landscape_1080")
    assert np.abs(shaped[5] - whole[5]).max() < 25


def test_the_outline_in_a_slow_cell_waits_with_its_pictures(project, monkeypatch):
    pan_cut(project, monkeypatch, speed=0.2)
    clip = load_revision(project).clips[0]
    shot = shot_of(project, 1, clip, 0)
    in_a_cell = shot._replace(holds_its_pictures=True)

    def shown(each):
        return [_shown_place(each, RATE, slot, RATE) for slot in range(9)]

    assert any(place % 1 for place in shown(shot))
    assert not any(place % 1 for place in shown(in_a_cell))


@pytest.mark.parametrize(
    ("box", "warned"),
    [
        ({"x": 0.5, "y": 0.5, "width": 0.5, "height": 0.5}, True),
        ({"x": 0.1, "y": 0.1, "width": 0.1, "height": 0.1}, False),
    ],
)
def test_a_render_warns_of_a_cell_behind_the_object(project, monkeypatch, box, warned):
    pan_cut(project, monkeypatch)
    collage = collage_behind_the_marker(file_of(project, "pan.mp4").clip)
    collage["cells"][0]["box"] = box
    pmag("build", json.dumps({"collages": [collage]}))
    marker_cut_out(project)
    said = " ".join(pmag("render")["warnings"])
    assert (
        "Collage 1 in reels_vertical: the box of cell 1 runs behind the object" in said
    ) == warned
