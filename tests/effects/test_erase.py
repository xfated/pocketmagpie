import json
import shutil
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from helpers import fails, ffmpeg, pmag, save_fake_cutouts, song_and_lengths
from test_steady import needs_vidstab

from pocketmagpie import plates
from pocketmagpie.cutouts import Of
from pocketmagpie.effects import check
from pocketmagpie.plates import _light_change, chroma_step
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.settling import median_of_seen
from pocketmagpie.state import FolderSettings, UserError, open_folder
from pocketmagpie.timing import FollowPoint
from pocketmagpie.tools import run_tool

FPS = 30
WIDTH, HEIGHT = 320, 240
TOP, BOX, STEP, WAITS = 100, 40, 4, 30
CROSSES, ARRIVES, HANDHELD, EMPTY_PLACE = "c001", "c002", "c003", "c004"
FLASHES, CUTS, PANS_LATER = "c005", "c006", "c007"
WALKED_WITH, WALKED_WITH_EMPTY = "c008", "c009"
AT = (0.5, 0.5)
PIXELS_THE_CODEC_SMEARS = 5
THING = {"at": AT, "grow": PIXELS_THE_CODEC_SMEARS / HEIGHT}
MOST_OFF = 6
MOST_OFF_WHEN_HELD = 10
GETS_CLOSER = [{"at": 0, "value": 1}, {"at": 1, "value": 1.3}]

ARRIVING = f"if(lt(N,{WAITS}),320,140)"


def filmed(path, box_left, shake="0", flash="0"):
    pattern = f"110+45*sin((X+{shake})/3)*cos(Y/4)+30*sin((X+{shake})*Y/900)"
    box = f"between(X,{box_left},{box_left}+{BOX - 1})*between(Y,{TOP},{TOP + BOX - 1})"
    look = (
        f"color=s={WIDTH}x{HEIGHT}:r={FPS}:d=3,format=gray,"
        f"geq=lum='if({flash},250,if({box},250,{pattern}))'"
    )
    ffmpeg("-f", "lavfi", "-i", look, *("-crf", "8", "-pix_fmt", "yuv420p"), path)


def swayed(frame):
    return round(40 + 14 * np.sin(frame / 7)), round(40 + 12 * np.cos(frame / 9))


def handheld(path, box_too):
    noise = np.random.default_rng(4).integers(30, 170, (80, 100), np.uint8)
    place = cv2.resize(noise, (WIDTH + 80, HEIGHT + 80), interpolation=cv2.INTER_CUBIC)
    pictures = []
    for frame in range(3 * FPS):
        seen = place.copy()
        if box_too:
            left = 40 + STEP * frame
            seen[40 + TOP : 40 + TOP + BOX, left : left + BOX] = 250
        across, down = swayed(frame)
        pictures.append(seen[down : down + HEIGHT, across : across + WIDTH])
    raw = path.with_suffix(".gray")
    raw.write_bytes(np.stack(pictures).tobytes())
    size = ("-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{WIDTH}x{HEIGHT}")
    ffmpeg(*size, "-r", FPS, "-i", raw, "-crf", 8, "-pix_fmt", "yuv420p", path)
    raw.unlink()


def crossing_a_swaying_picture(frame):
    found = np.zeros((HEIGHT, WIDTH), bool)
    across, down = swayed(frame)
    left, top = max(0, 40 + STEP * frame - across), 40 + TOP - down
    found[top : top + BOX, left : left + BOX] = True
    return found


def crossing(frame):
    return STEP * frame


def arriving(frame):
    return 320 if frame < WAITS else 140


def area_of(left):
    def matte(frame):
        found = np.zeros((HEIGHT, WIDTH), bool)
        found[TOP : TOP + BOX, left(frame) : left(frame) + BOX] = True
        return found

    return matte


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        filmed(made / "a_crosses.mp4", f"{STEP}*N")
        filmed(made / "b_arrives.mp4", ARRIVING)
        filmed(made / "c_handheld.mp4", f"{STEP}*N", shake="0.2*N")
        filmed(made / "d_empty.mp4", "320")
        filmed(made / "e_flashes.mp4", f"{STEP}*N", flash="between(N,43,46)")
        filmed(made / "f_cuts.mp4", f"{STEP}*N", flash="gte(N,50)")
        filmed(made / "g_pans.mp4", ARRIVING, shake="0.5*max(0,N-50)")
        handheld(made / "h_walks.mp4", box_too=True)
        handheld(made / "i_walks_empty.mp4", box_too=False)
        folder = open_folder(made)
        scan(folder)
        FolderSettings(presets={"draft": {"long_edge": 320}}).save(
            folder.state / "folder.json"
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)
            patch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
            song_and_lengths(folder)

    return shared_template("erase", build)


@pytest.fixture
def folder(tmp_path, trip):
    folder = open_folder(shutil.copytree(trip, tmp_path / "Trip"))
    moving = dict.fromkeys((CROSSES, HANDHELD, FLASHES, CUTS), crossing)
    for clip, left in {**moving, ARRIVES: arriving, PANS_LATER: arriving}.items():
        save_fake_cutouts(
            folder, clip, 1, 2, Of.things, AT, (HEIGHT, WIDTH), area_of(left)
        )
    save_fake_cutouts(
        folder,
        WALKED_WITH,
        *(1, 2, Of.things, AT, (HEIGHT, WIDTH)),
        crossing_a_swaying_picture,
    )
    return folder


def build(clip, start=0, end=1, erased=THING, shot=None, **settings):
    use = {"effect": "erase", "from": start, "to": end}
    whole = {"clip": clip, "in": 1, "until": 1, **(shot or {})}
    effects = [use | {"settings": {"object": erased, **settings}}] if erased else []
    pmag("build", json.dumps({"clips": [whole], "effects": effects}))


def rendered(quality="--draft"):
    [video] = pmag("render", quality)["files"]
    raw = run_tool("ffmpeg", "-i", video, "-pix_fmt", "gray", "-f", "rawvideo")
    [stream] = json.loads(
        run_tool(
            "ffprobe", "-of", "json", "-show_streams", "-select_streams", "v", video
        )
    )["streams"]
    shape = -1, stream["height"], stream["width"]
    return np.frombuffer(raw, np.uint8).reshape(shape).astype(int)


def background(quality="--draft", shot=None):
    build(EMPTY_PLACE, erased=None, shot=shot)
    return rendered(quality)


def off(shown, clean):
    return np.percentile(abs(shown - clean), 99.9)


@pytest.mark.parametrize(
    "shot",
    [
        {},
        {"reverse": True, "grade": {"exposure": 0.4}},
        {"crops": {"reels_vertical": {"mode": "fit", "behind": "blur"}}},
        {"moves": [{"move": "frame", "settings": {"zoom": GETS_CLOSER}}]},
    ],
    ids=["plain", "reversed and graded", "on a blurred copy", "pushed in"],
)
def test_the_background_stands_where_the_object_was(folder, shot):
    clean = background(shot=shot)
    build(CROSSES, start=0.5, shot=shot)
    shown = rendered()
    assert off(shown[5], clean[5]) > 50
    assert all(off(shown[n], clean[n]) < MOST_OFF for n in (15, 20, 29))


def test_a_final_takes_the_background_from_the_original(folder):
    clean = background("--final")
    build(CROSSES)
    assert off(rendered("--final")[15], clean[15]) < MOST_OFF


def test_an_object_that_stays_needs_a_time_when_the_place_is_empty(folder):
    build(ARRIVES)
    said = fails("render", "--draft")
    assert "never seen in c002" in said
    assert "settings.empty" in said
    clean = background()
    build(ARRIVES, empty=[0, 0.9])
    assert off(rendered()[15], clean[15]) < MOST_OFF


@pytest.mark.parametrize("empty", [[2, 5], [0.9, 0.2]])
def test_an_empty_time_outside_the_clip_is_refused(folder, empty):
    build(ARRIVES, empty=empty)
    assert "c002 is 3.00 s long" in fails("render", "--draft")


@pytest.mark.parametrize(
    ("clip", "settings", "said"),
    [
        (HANDHELD, {}, "the camera moves in c003"),
        (CUTS, {}, "the picture is unlike the rest of the shot in c006"),
        (PANS_LATER, {"empty": [0, 0.9]}, "the camera moves in c007"),
    ],
    ids=["handheld", "a cut inside the clip", "moves after the empty time"],
)
def test_a_camera_that_does_not_stand_still_is_refused(folder, clip, settings, said):
    build(clip, **settings)
    assert said in fails("render", "--draft")


def test_the_blurred_copy_round_a_smaller_picture_loses_the_object_too(folder):
    for setting in ("fit_scale=0.8", "fit_round=0.6", "fit_soft=0.02"):
        pmag("set", f"framing.{setting}")
    shot = {"crops": {"reels_vertical": {"mode": "fit", "behind": "blur"}}}
    clean = background(shot=shot)
    build(CROSSES, shot=shot)
    shown = rendered()
    assert all(off(shown[n], clean[n]) < MOST_OFF for n in (0, 15, 29))


@needs_vidstab
@pytest.mark.parametrize(
    ("quality", "more"),
    [
        ("--draft", {}),
        ("--final", {"moves": [{"move": "frame", "settings": {"zoom": GETS_CLOSER}}]}),
    ],
    ids=["draft", "final, pushed in"],
)
def test_a_held_shot_loses_the_object_too(folder, quality, more):
    shot = {"steady": {"hold": 1.5, "enlarge": 1.2}, **more}
    build(WALKED_WITH_EMPTY, erased=None, shot=shot)
    clean = rendered(quality)
    build(WALKED_WITH, start=0.5, shot=shot)
    shown = rendered(quality)
    assert off(shown[5], clean[5]) > 50
    assert all(off(shown[n], clean[n]) < MOST_OFF_WHEN_HELD for n in (15, 20, 29))


@needs_vidstab
def test_a_held_shot_can_take_its_background_from_an_empty_time(folder):
    shot = {"steady": {"hold": 1.5, "enlarge": 1.2}}
    build(WALKED_WITH_EMPTY, erased=None, shot=shot)
    clean = rendered()
    build(WALKED_WITH, shot=shot, empty=[2.4, 3])
    assert off(rendered()[15], clean[15]) < MOST_OFF_WHEN_HELD


def test_a_steadied_shot_is_refused(folder):
    build(CROSSES, shot={"steady": {"smoothing": 1, "edges": "zoom"}})
    assert '"hold": seconds of the clip' in fails("render", "--draft")


def test_everything_but_the_object_is_not_erased():
    with pytest.raises(ValueError, match="everything but the object"):
        check("erase", {"object": {"at": AT, "invert": True}})


def test_amount_fades_the_object(folder):
    clean = background()
    build(CROSSES, erased=None)
    there = rendered()
    build(CROSSES, amount=0.5)
    middle = abs(there[15] - clean[15]) > 100
    share = (rendered()[15] - clean[15])[middle] / (there[15] - clean[15])[middle]
    assert np.median(share) == pytest.approx(0.5, abs=0.05)


def test_a_grade_of_the_object_does_not_mark_where_it_was(folder):
    grade = {"exposure": -1.5}
    clean = background(shot={"grade": grade})
    zone = {"object": {"at": AT}, "invert": True, "grade": grade}
    build(CROSSES, shot={"zones": [zone]})
    assert off(rendered()[15], clean[15]) < MOST_OFF


def test_light_that_changes_between_frames_is_evened_out():
    background = np.arange(3 * 128 * 128).reshape(3, 128, 128).astype(np.uint16) + 9000
    samples = np.stack([background, background + 700, background - 400])
    covered = np.zeros((3, 128, 128), bool)
    covered[0, :, :64], covered[2, :, 60:] = True, True
    lights = [_light_change(s, background, c) for s, c in zip(samples, covered)]
    found, unseen = median_of_seen(samples, covered, np.stack(lights))
    assert (found == background).all()
    assert not unseen.any()


def test_a_moving_frame_and_a_moving_zone_stay_in_time(folder, monkeypatch):
    path = tuple(FollowPoint(at=n / 4, left=0.05 + n / 8, top=0) for n in range(5))
    monkeypatch.setattr("pocketmagpie.render.followed", lambda *_: path)
    corners = [[0, 0], [0.4, 0], [0.4, 1], [0, 1]]
    shape = {"points": corners, "at": 1, "soft": 0.4, "follow": "none"}
    shot = {"zones": [{"shape": shape, "grade": {"exposure": -1}}]}
    clean = background(shot=shot)
    build(CROSSES, shot=shot)
    shown = rendered()
    assert all(off(shown[n], clean[n]) < MOST_OFF for n in range(30))


def test_a_flash_in_the_shot_is_no_moving_camera(folder):
    clean = background()
    build(FLASHES)
    assert off(rendered()[20], clean[20]) < MOST_OFF


def scene(seed):
    noise = np.random.default_rng(seed).integers(0, 256, (24, 32), np.uint8)
    return cv2.resize(noise, (WIDTH, HEIGHT), interpolation=cv2.INTER_NEAREST) // 2 + 40


def grain(strength):
    drawn = np.random.default_rng(3).normal(120, strength, (11, HEIGHT, WIDTH))
    return drawn.clip(0, 255).astype(np.uint8)


def views_of(monkeypatch, pictures, covered_part=lambda frame: 0):
    filmed = SimpleNamespace(file=SimpleNamespace(clip="c001"), rate=FPS)

    def covers(frame, further=0):
        found = np.zeros((HEIGHT, WIDTH), bool)
        found[:, : round(covered_part(frame) * WIDTH)] = True
        return found

    monkeypatch.setattr(
        plates,
        "_grays",
        lambda *_: np.stack([plates._without_grain(each) for each in pictures]),
    )
    frames = list(range(len(pictures)))
    return plates._lined_up(filmed, SimpleNamespace(covers=covers), frames, None)


def test_light_that_changes_is_no_moving_camera(monkeypatch):
    lights = [0.8, 0.9, 1, 1.1, 1.2, 1.3, 1.4]
    pictures = [(scene(1) * light).astype(np.uint8) for light in lights]
    assert views_of(monkeypatch, pictures).background == list(range(7))


def test_light_from_one_side_is_no_moving_camera(monkeypatch):
    soft = cv2.GaussianBlur(scene(1), (0, 0), 5)
    side = np.linspace(0, 0.2, WIDTH)
    pictures = [(soft * (1 + side * n / 6) + 2 * n).astype(np.uint8) for n in range(7)]
    assert views_of(monkeypatch, pictures).background == list(range(7))


def test_grain_on_a_plain_wall_is_no_moving_camera(monkeypatch):
    assert views_of(monkeypatch, grain(4)).background == list(range(11))


def test_a_pan_over_a_soft_background_is_a_moving_camera(monkeypatch):
    soft = cv2.GaussianBlur(scene(1), (0, 0), 5)
    pictures = [np.roll(soft, frame, axis=1) for frame in range(6)]
    with pytest.raises(UserError, match="the camera moves in c001"):
        views_of(monkeypatch, pictures)


def test_an_object_that_ends_in_front_of_everything_is_no_cut(monkeypatch):
    pictures = [scene(1).copy() for _ in range(9)]
    pictures[8][:, : round(0.95 * WIDTH)] = 250

    def covered_part(frame):
        return 0.95 if frame == 8 else 0

    found = views_of(monkeypatch, pictures, covered_part)
    assert found.background == list(range(8))


@pytest.mark.parametrize(
    ("pixels", "turned", "step"),
    [
        ("yuv420p", True, (2, 2)),
        ("yuv422p10le", False, (2, 1)),
        ("yuv422p10le", True, (1, 1)),
        ("yuv444p10le", False, (1, 1)),
    ],
)
def test_crops_land_on_the_pixels_of_the_shot(tmp_path, pixels, turned, step):
    video = tmp_path / "video.mkv"
    small = ("-f", "lavfi", "-i", "color=s=16x16:d=0.1")
    ffmpeg(*small, "-c:v", "ffv1", "-pix_fmt", pixels, video)
    assert chroma_step(video, turned) == step


def camera_that_moved(moved):
    camera = object.__new__(plates._HeldCamera)
    camera._size, camera._enlarge = (WIDTH, HEIGHT), 1.0
    camera._moves = {0: np.array(moved)}
    return camera


def test_a_mask_and_a_larger_picture_move_by_the_same_share():
    camera = camera_that_moved([[1, 0, 9.4], [0, 1, -5.7]])

    def shares_across(times):
        wide, high = WIDTH * times, HEIGHT * times
        across = np.tile(np.arange(wide) * 60000 / wide, (high, 1)).astype(np.uint16)
        held = camera.as_held(across, 0, (wide, high))
        return held[high // 2, :: wide // 8][2:6] / 60000

    assert shares_across(4) == pytest.approx(shares_across(1), abs=1.1 / WIDTH)


@pytest.mark.parametrize(
    "moved",
    [
        [[0.999, 0.02, 9.4], [-0.02, 0.999, -5.7]],
        [[1, 0, 0.4], [0, 1, 0.4]],
        [[1, 0, -0.4], [0, 1, -0.4]],
    ],
    ids=["turned and shifted", "half a pixel in", "half a pixel out"],
)
def test_no_black_from_beyond_the_picture_counts_as_seen(moved):
    camera = camera_that_moved(moved)
    cut_object = plates._CutObject(None, (WIDTH, HEIGHT), 0, camera)
    size = 4 * WIDTH, 4 * HEIGHT
    white = np.full(size[::-1], 65535, np.uint16)
    held = camera.as_held(white, 0, size, flags=cv2.INTER_CUBIC)
    beyond = cut_object.beyond_the_picture(0).astype(np.uint8)
    seen = cv2.resize(beyond, size, interpolation=cv2.INTER_NEAREST) == 0
    assert (held[seen] == 65535).all()
    assert seen.mean() > 0.85


HELD_LATE = {"steady": {"hold": 1.5, "enlarge": 1.2}}


@pytest.mark.parametrize(
    ("sees_the_shot", "advice"),
    [(False, "hold a moment closer to it"), (True, "choose another empty")],
    ids=["the shot", "empty"],
)
def test_a_place_the_held_camera_never_sees_is_refused(
    folder, monkeypatch, sees_the_shot, advice
):
    build(WALKED_WITH, shot=HELD_LATE, empty=[0, 0.9])
    monkeypatch.setattr(
        plates._HeldCamera, "sees", lambda _, frame: sees_the_shot and frame >= 30
    )
    assert advice in fails("render", "--draft")
