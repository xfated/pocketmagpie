import json
import shutil

import numpy as np
import pytest
from helpers import fails, ffmpeg, pmag, save_fake_cutouts, song_and_lengths

from pocketmagpie.cutouts import Of
from pocketmagpie.effects import check
from pocketmagpie.plates import _light_change, _median_of_seen
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.state import FolderSettings, open_folder
from pocketmagpie.tools import run_tool

FPS = 30
WIDTH, HEIGHT = 320, 240
TOP, BOX, STEP, WAITS = 100, 40, 4, 30
CROSSES, ARRIVES, HANDHELD, EMPTY_PLACE = "c001", "c002", "c003", "c004"
AT = (0.5, 0.5)
PIXELS_THE_CODEC_SMEARS = 5
THING = {"at": AT, "grow": PIXELS_THE_CODEC_SMEARS / HEIGHT}
MOST_OFF = 6
GETS_CLOSER = [{"at": 0, "value": 1}, {"at": 1, "value": 1.3}]


def filmed(path, box_left, shake="0"):
    pattern = f"110+45*sin((X+{shake})/5)*cos(Y/7)+30*sin((X+{shake})*Y/900)"
    box = f"between(X,{box_left},{box_left}+{BOX - 1})*between(Y,{TOP},{TOP + BOX - 1})"
    look = (
        f"color=s={WIDTH}x{HEIGHT}:r={FPS}:d=3,format=gray,"
        f"geq=lum='if({box},250,{pattern})'"
    )
    ffmpeg("-f", "lavfi", "-i", look, *("-crf", "8", "-pix_fmt", "yuv420p"), path)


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
        filmed(made / "b_arrives.mp4", f"if(lt(N,{WAITS}),320,140)")
        filmed(made / "c_handheld.mp4", f"{STEP}*N", shake="0.2*N")
        filmed(made / "d_empty.mp4", "320")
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
    for clip, left in [(CROSSES, crossing), (HANDHELD, crossing), (ARRIVES, arriving)]:
        save_fake_cutouts(
            folder, clip, 1, 2, Of.things, AT, (HEIGHT, WIDTH), area_of(left)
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


def off(shown, clean):
    return np.percentile(abs(shown - clean), 99.9)


@pytest.mark.parametrize(
    "shot",
    [
        {},
        {"reverse": True, "grade": {"exposure": 0.4}},
        {"moves": [{"move": "frame", "settings": {"zoom": GETS_CLOSER}}]},
    ],
    ids=["plain", "reversed and graded", "pushed in"],
)
def test_the_background_stands_where_the_object_was(folder, shot):
    build(EMPTY_PLACE, erased=None, shot=shot)
    clean = rendered()
    build(CROSSES, start=0.5, shot=shot)
    shown = rendered()
    assert off(shown[5], clean[5]) > 50
    assert all(off(shown[n], clean[n]) < MOST_OFF for n in (15, 20, 29))


def test_a_final_takes_the_background_from_the_original(folder):
    build(EMPTY_PLACE, erased=None)
    clean = rendered("--final")
    build(CROSSES)
    assert off(rendered("--final")[15], clean[15]) < MOST_OFF


def test_an_object_that_stays_needs_a_time_when_the_place_is_empty(folder):
    build(ARRIVES)
    said = fails("render", "--draft")
    assert "never seen in c002" in said
    assert "settings.empty" in said
    build(EMPTY_PLACE, erased=None)
    clean = rendered()
    build(ARRIVES, empty=[0, 0.9])
    assert off(rendered()[15], clean[15]) < MOST_OFF


@pytest.mark.parametrize("empty", [[2, 5], [0.9, 0.2]])
def test_an_empty_time_outside_the_clip_is_refused(folder, empty):
    build(ARRIVES, empty=empty)
    assert "c002 is 3.00 s long" in fails("render", "--draft")


def test_a_moving_camera_is_refused(folder):
    build(HANDHELD)
    assert "the camera moves in c003" in fails("render", "--draft")


def test_a_steadied_shot_is_refused(folder):
    build(CROSSES, shot={"steady": {"smoothing": 1, "edges": "zoom"}})
    assert "take steady off the shot" in fails("render", "--draft")


def test_everything_but_the_object_is_not_erased():
    with pytest.raises(ValueError, match="everything but the object"):
        check("erase", {"object": {"at": AT, "invert": True}})


def test_amount_fades_the_object(folder):
    build(EMPTY_PLACE, erased=None)
    clean = rendered()
    build(CROSSES, erased=None)
    there = rendered()
    build(CROSSES, amount=0.5)
    middle = abs(there[15] - clean[15]) > 100
    share = (rendered()[15] - clean[15])[middle] / (there[15] - clean[15])[middle]
    assert np.median(share) == pytest.approx(0.5, abs=0.05)


def test_a_grade_of_the_object_does_not_mark_where_it_was(folder):
    grade = {"exposure": -1.5}
    build(EMPTY_PLACE, erased=None, shot={"grade": grade})
    clean = rendered()
    zone = {"object": {"at": AT}, "invert": True, "grade": grade}
    build(CROSSES, shot={"zones": [zone]})
    assert off(rendered()[15], clean[15]) < MOST_OFF


def test_light_that_changes_between_frames_is_evened_out():
    background = np.arange(3 * 128 * 128).reshape(3, 128, 128).astype(np.uint16) + 9000
    samples = np.stack([background, background + 700, background - 400])
    covered = np.zeros((3, 128, 128), bool)
    covered[0, :, :64], covered[2, :, 60:] = True, True
    lights = [_light_change(s, background, c) for s, c in zip(samples, covered)]
    found, unseen = _median_of_seen(samples, covered, np.stack(lights))
    assert (found == background).all()
    assert not unseen.any()
