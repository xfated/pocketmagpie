import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest
from helpers import fails, ffmpeg, pmag, save_fake_cutouts

from pocketmagpie.cutouts import Of, pictures_of
from pocketmagpie.plates import picture_at
from pocketmagpie.proxies import clips, make_proxies, proxy_fps, ready_proxy
from pocketmagpie.render import footage_of
from pocketmagpie.scan import scan
from pocketmagpie.state import FolderSettings, open_folder

FPS = 30
WIDTH, HEIGHT = 640, 480
CUT_OUT = 240, 320
TOP, LEFT, BOX = 80, 100, 40
AT, FRAME = 1.01, 30
STICKER = "--of", "things", "--at-point", "0.4,0.4"
STEP = 4
RED = 0, 0, 255


def matte(frame, rim=0):
    left = LEFT + STEP * (frame - FRAME)
    found = np.zeros(CUT_OUT, bool)
    found[TOP - rim : TOP + BOX + rim, left - rim : left + BOX + rim] = True
    return found


def most_blue(sticker):
    return sticker[sticker[..., 3] > 200][:, 0].max()


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        side = 2 * BOX
        moves = f"x='2*({LEFT}+{STEP}*(t*{FPS}-{FRAME}))':y={2 * TOP}"
        look = (
            f"color=blue:s={WIDTH}x{HEIGHT}:r={FPS}:d=2[back];"
            f"color=red:s={side}x{side}:r={FPS}:d=2[box];[back][box]overlay={moves}"
        )
        ffmpeg(
            *("-f", "lavfi", "-i", look, "-crf", "8", "-pix_fmt", "yuv444p"),
            made / "a.mp4",
        )
        folder = open_folder(made)
        scan(folder)
        FolderSettings(presets={"proxy": {"long_edge": 320}}).save(
            folder.state / "folder.json"
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)

    return shared_template("stickers", build)


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def cut_out(folder, matte_on=matte, good=True):
    save_fake_cutouts(
        folder,
        "c001",
        FRAME / FPS,
        (FRAME + 1) / FPS,
        Of.things,
        (0.4, 0.4),
        CUT_OUT,
        matte_on,
        good=good,
    )


def sticker(name="box", *more):
    made = pmag(
        *("pictures", "from-clip", "c001", "--at", str(AT), "--name", name),
        *STICKER,
        *more,
    )
    return cv2.imread(Path(made["file"]).expanduser(), cv2.IMREAD_UNCHANGED)


def test_a_sticker_is_the_thing_alone_at_the_size_of_the_original(folder):
    cut_out(folder)
    made = sticker("box", "--grow", "0")
    height, width, channels = made.shape
    assert channels == 4
    assert 0 <= height - 2 * BOX <= 6 and 0 <= width - 2 * BOX <= 6
    middle = made[6:-6, 6:-6]
    assert (middle[..., 3] == 255).all()
    assert abs(middle[..., :3].astype(int) - RED).max() < 40


@pytest.mark.parametrize(
    "rate, encode",
    [
        ("30000/1001", []),
        ("30", ["-vf", "select='mod(n,7)'", "-fps_mode", "vfr"]),
        ("30", ["-vf", "select='not(between(n,20,310))'", "-fps_mode", "vfr"]),
        ("30", ["-x264-params", "open-gop=1:keyint=40:bframes=4:b-adapt=0:scenecut=0"]),
        ("60", ["-vf", "setsar=4/3"]),
    ],
    ids=[
        "a rate with many decimals",
        "dropped frames",
        "a long gap",
        "open GOPs",
        "wide pixels",
    ],
)
def test_the_original_gives_the_same_frame_as_the_proxy(
    tmp_path, monkeypatch, rate, encode
):
    level = f"color=s=64x48:r={rate}:d=20,format=gray,geq=lum='30+mod(N*31,200)'"
    ffmpeg("-f", "lavfi", "-i", level, *encode, "-crf", "8", tmp_path / "a.mp4")
    folder = open_folder(tmp_path)
    scan(folder)
    FolderSettings(presets={"proxy": {"max_fps": 40}}).save(
        folder.state / "folder.json"
    )
    monkeypatch.setattr("pocketmagpie.presets.HARDWARE", False)
    make_proxies(folder)
    [file] = clips(folder)
    original, fps = footage_of(folder, file, True), proxy_fps(folder, file)
    shown = [
        picture.mean()
        for picture in pictures_of(ready_proxy(folder, file), (64, 48), 0, 9999, fps)
    ]
    for frame in (1, 2, 8, 38, 299, 300, 550, len(shown) - 1):
        assert abs(picture_at(original, fps, frame).mean() - shown[frame]) < 5


def test_a_refusal_names_the_flag_of_the_point(folder):
    typed = "from-clip", "c001", "--at", "1", "--name", "box", "--at-point", "7"
    assert "--at-point 7 is not a point" in fails("pictures", *typed)


def test_a_trimmed_sticker_loses_the_rim_of_background(folder):
    cut_out(folder, lambda frame: matte(frame, rim=1))
    assert most_blue(sticker("with_rim", "--grow", "0")) > 200
    assert most_blue(sticker("trimmed", "--grow", str(-2 / CUT_OUT[0]))) < 60


def test_without_a_good_cut_out_it_names_the_command_to_run(folder):
    command = "from-clip", "c001", "--at", str(AT), "--name", "box", *STICKER
    refused = fails("pictures", *command)
    assert "pmag cutouts c001 --start 1 --end 1.033" in refused
    assert "then run pmag pictures from-clip again" in refused
    cut_out(folder, good=False)
    assert "judged bad" in fails("pictures", *command)


def test_a_sticker_never_replaces_a_picture(folder):
    cut_out(folder)
    sticker()
    assert [row["name"] for row in pmag("pictures")["pictures"]] == ["box"]
    command = "from-clip", "c001", "--at", str(AT), *STICKER
    assert "already used" in fails("pictures", *command, "--name", "box")
    assert "not allowed" in fails("pictures", *command, "--name", "../box")


def test_a_time_after_the_clip_or_an_empty_cut_out_is_refused(folder):
    late = "from-clip", "c001", "--at", "9", "--name", "box", *STICKER
    assert "is 2.00 s long" in fails("pictures", *late)
    cut_out(folder, lambda frame: np.zeros(CUT_OUT, bool))
    empty = "from-clip", "c001", "--at", str(AT), "--name", "box", *STICKER
    assert "Nothing is left of the cut-out" in fails("pictures", *empty)
    assert pmag("pictures")["pictures"] == []
