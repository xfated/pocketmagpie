import json
import shutil
import struct

import cv2
import numpy as np
import pytest
from heic import needs_heic_grids, write_heic
from helpers import ffmpeg, pmag
from typer.testing import CliRunner

from pocketmagpie import zones
from pocketmagpie.cli import app
from pocketmagpie.scan import scan
from pocketmagpie.state import open_folder
from pocketmagpie.tools import run_tool

WIDE, HIGH, FRAMES, BOX = 160, 90, 20, 8
NTSC = "30000/1001"
VIDEO, JPEG, PNG = "walk.mp4", "day/IMG_1.jpg", "day/IMG_1.png"
WARMER = {"grade": {"warmth": 0.6, "exposure": 0.3}}
GREYED = {"saturation": -1}


def rgb_profile():
    text = b"desc\0\0\0\0" + struct.pack(">I", 5) + b"test\0" + bytes(78)
    table = struct.pack(">I4sII", 1, b"desc", 144, len(text))
    header = struct.pack(
        ">I4sI4s4s4s12s4s",
        144 + len(text),
        b"",
        0x02400000,
        b"mntr",
        b"RGB ",
        b"XYZ ",
        bytes(12),
        b"acsp",
    )
    return header.ljust(128, b"\0") + table + text


def moving_box():
    inside = f"between(X,{BOX}*N,{BOX}*N+{BOX - 1})"
    paint = ":".join(
        f"{channel}='if({inside},{box},90)'"
        for channel, box in zip("rgb", (220, 40, 30), strict=True)
    )
    return f"color=s={WIDE}x{HIGH}:r={NTSC}:d=1,format=gbrp,geq={paint}"


def make_folder(made):
    sound = ["-f", "lavfi", "-i", "sine=d=1", "-c:a", "aac"]
    ffmpeg(
        *("-f", "lavfi", "-i", moving_box(), *sound),
        *("-frames:v", FRAMES, "-pix_fmt", "yuv420p", "-crf", 8, "-shortest"),
        *("-metadata", "location=+12.3456+065.4321/"),
        *("-metadata", "creation_time=2024-03-02T10:20:30Z"),
        made / VIDEO,
    )
    day = made / "day"
    day.mkdir()
    stored = np.zeros((64, 96, 3), np.uint8)
    stored[:, :48] = (40, 80, 200)
    stored[:, 48:] = (200, 120, 60)
    cv2.imwrite(str(made / JPEG), stored)
    profile = day / "p.icc"
    profile.write_bytes(rgb_profile())
    run_tool(
        "exiftool",
        "-overwrite_original",
        "-Orientation#=6",
        f"-icc_profile<={profile}",
        "-DateTimeOriginal=2024:03:02 10:20:30",
        "-OffsetTimeOriginal=+08:00",
        "-GPSLatitude=12.3456",
        "-GPSLongitude=65.4321",
        "-Artist=someone",
        "-XMP:City=somewhere",
        made / JPEG,
    )
    profile.unlink()
    cv2.imwrite(str(made / PNG), stored)
    scan(open_folder(made))
    pmag("proxies")


@pytest.fixture
def folder(shared_template, tmp_path):
    template = shared_template("file-grades", make_folder)
    made = tmp_path / "trip"
    shutil.copytree(template, made)
    return open_folder(made)


@pytest.fixture
def clip(folder):
    listed = pmag("grades", "list")["files"]
    names = {each["path"]: each["clip"] for each in listed}
    return lambda path: names[path]


def graded(entries):
    return pmag("grades", "set", json.dumps(entries))


def fails(*args):
    result = CliRunner().invoke(app, [*map(str, args), "--json"])
    assert result.exit_code != 0, result.stdout
    return " ".join(result.stderr.split())


def everything(folder):
    return {
        path.relative_to(folder.root).as_posix(): path.read_bytes()
        for path in folder.root.rglob("*")
        if path.is_file()
        and not path.relative_to(folder.root).as_posix().startswith(".pocketmagpie/")
    }


def frames_of(video, wide=WIDE, high=HIGH):
    raw = run_tool("ffmpeg", "-i", video, "-f", "rawvideo", "-pix_fmt", "bgr24")
    return np.frombuffer(raw, np.uint8).reshape(-1, high, wide, 3).astype(int)


def probed(video):
    show = "stream=codec_type,width,height,avg_frame_rate,nb_frames,duration"
    text = run_tool(
        "ffprobe",
        *("-show_entries", f"{show}:format_tags", "-of", "json"),
        video,
    )
    return json.loads(text)


def tags(path):
    return json.loads(run_tool("exiftool", "-j", "-G1", path))[0]


def test_set_changes_nothing_if_any_entry_is_wrong_and_takes_empty_and_null(
    folder, clip
):
    video, photo = clip(VIDEO), clip(JPEG)
    late = {
        "grade": GREYED,
        "shape": {"points": [[0, 0], [1, 0], [1, 1]], "at": 1},
    }
    said = fails(
        *("grades", "set"),
        json.dumps(
            {
                video: WARMER,
                photo: {"zones": [late]},
                clip(PNG): {"grade": {"warmth": 9}},
                "c999": {},
            }
        ),
    )
    assert all(word in said for word in ("shape.at", "warmth", "c999", "Fix:"))
    assert pmag("grades", "list")["undecided"] == sorted([video, photo, clip(PNG)])

    graded({video: WARMER, photo: {}})
    listed = {each["clip"]: each for each in pmag("grades", "list")["files"]}
    assert listed[photo]["decided"] and listed[photo]["grade"] == {}
    assert listed[video]["grade"] == WARMER["grade"]

    assert graded({photo: None})["forgotten"] == [photo]
    assert photo in pmag("grades", "list")["undecided"]


def test_export_writes_only_decided_files_and_leaves_originals_alone(folder, clip):
    graded({clip(JPEG): WARMER})
    before = everything(folder)
    done = pmag("grades", "export")
    after = everything(folder)
    assert sorted(done["undecided"]) == sorted([clip(VIDEO), clip(PNG)])
    assert after.keys() - before.keys() == {"Exports/Graded/day/IMG_1-jpg.jpg"}
    assert {name: after[name] for name in before} == before


def test_a_video_copy_keeps_size_rate_length_and_sound_and_loses_the_location(
    folder, clip
):
    graded({clip(VIDEO): WARMER})
    copy = pmag("grades", "export")["made"][clip(VIDEO)]
    original, made = probed(folder.root / VIDEO), probed(copy)
    streams = {each["codec_type"]: each for each in made["streams"]}
    [picture, *_] = original["streams"]
    for name in ("width", "height", "avg_frame_rate", "nb_frames"):
        assert streams["video"][name] == picture[name], name
    length = float(picture["duration"])
    assert float(streams["audio"]["duration"]) == pytest.approx(length, abs=0.03)
    assert made["format"]["tags"]["creation_time"].startswith("2024-03-02T10:20:30")
    assert "location" not in json.dumps(made["format"]["tags"])
    assert not [name for name in tags(copy) if "GPS" in name or "Location" in name]


def test_a_copy_looks_like_the_after_picture_of_the_sheet(folder, clip):
    graded({clip(VIDEO): WARMER, clip(JPEG): WARMER})
    made = pmag("grades", "export")["made"]
    for name, copy in (
        (clip(VIDEO), frames_of(made[clip(VIDEO)])[FRAMES // 2]),
        (clip(JPEG), cv2.imread(made[clip(JPEG)]).astype(int)),
    ):
        [sheet] = pmag("grades", "sheet", name)["files"]
        picture = cv2.imread(sheet).astype(int)
        cell = (len(picture) - 40) // 2
        after = picture[-cell:]
        high, wide = copy.shape[:2]
        scale = cell / max(high, wide)
        shown = round(wide * scale), round(high * scale)
        left, top = [(cell - edge) // 2 for edge in shown]
        left += (picture.shape[1] - cell) // 2
        inside = after[top : top + shown[1], left : left + shown[0]]
        flat = cv2.resize(copy.astype(np.uint8), shown).astype(int)
        for share in (0.2, 0.8):
            x, y = int(shown[0] * share), int(shown[1] * share)
            spot = np.s_[y - 5 : y + 5, x - 5 : x + 5]
            assert inside[spot].mean((0, 1)) == pytest.approx(
                flat[spot].mean((0, 1)), abs=5
            ), name


def test_a_moving_mask_is_not_a_frame_late_at_29_97_fps(folder, clip, monkeypatch):
    def over_the_box(window, frame):
        wide, high = window.size
        found = np.zeros((high, wide), np.uint8)
        found[:, BOX * frame : BOX * (frame + 1)] = 255
        return found

    monkeypatch.setattr(zones.Window, "at", over_the_box)
    shape = {"points": [[0, 0], [1, 0], [1, 1]], "at": 0, "follow": "none"}
    zone = {"grade": GREYED, "shape": shape}
    graded({clip(VIDEO): {"zones": [zone]}})
    copy = pmag("grades", "export")["made"][clip(VIDEO)]
    for number, frame in enumerate(frames_of(copy)):
        box = frame[HIGH // 2, BOX * number + 2 : BOX * number + BOX - 2]
        assert np.ptp(box, axis=-1).max() < 25, f"frame {number} is still coloured"


def test_a_jpeg_copy_is_upright_and_keeps_only_the_profile_and_capture_date(
    folder, clip
):
    graded({clip(JPEG): {}})
    copy = pmag("grades", "export")["made"][clip(JPEG)]
    pixels = cv2.imread(copy, cv2.IMREAD_UNCHANGED | cv2.IMREAD_IGNORE_ORIENTATION)
    assert pixels.shape[:2] == (96, 64)
    assert pixels[20, 32] == pytest.approx((40, 80, 200), abs=4)
    assert pixels[76, 32] == pytest.approx((200, 120, 60), abs=4)
    found = tags(copy)
    assert found["ExifIFD:DateTimeOriginal"] == "2024:03:02 10:20:30"
    assert found["ICC-header:ColorSpaceData"].strip() == "RGB"
    own_structure = ("File", "ICC", "Composite", "System", "ExifTool", "SourceFile")
    others = {
        name
        for name in found
        if not name.startswith(own_structure) and name.split(":")[0] not in ("JFIF",)
    }
    required_by_exif = {
        "IFD0:XResolution",
        "IFD0:YResolution",
        "IFD0:ResolutionUnit",
        "IFD0:YCbCrPositioning",
        "ExifIFD:ExifVersion",
        "ExifIFD:ComponentsConfiguration",
        "ExifIFD:FlashpixVersion",
        "ExifIFD:ColorSpace",
    }
    assert others - required_by_exif == {"ExifIFD:DateTimeOriginal"}


def test_photos_that_would_share_a_name_keep_their_extension(folder, clip):
    graded({clip(PNG): {}, clip(JPEG): {}})
    made = pmag("grades", "export")["made"]
    assert made[clip(JPEG)].endswith("Exports/Graded/day/IMG_1-jpg.jpg")
    assert made[clip(PNG)].endswith("Exports/Graded/day/IMG_1-png.jpg")
    assert cv2.imread(made[clip(PNG)]).shape == (64, 96, 3)


@needs_heic_grids
def test_a_heic_photo_is_copied_upright(tmp_path):
    strip = "color=gray:s=128x64:d=1,drawbox=w=32:h=64:color=blue:t=fill"
    write_heic(tmp_path / "a.heic", strip, 2, 1, quarter_turns_left=3)
    scan(open_folder(tmp_path))
    pmag("proxies")
    graded({"c001": {"grade": {"contrast": 0.1}}})
    pixels = cv2.imread(pmag("grades", "export")["made"]["c001"]).astype(int)
    assert pixels.shape[:2] == (128, 64)
    blue = pixels[..., 0] - pixels[..., 2] > 100
    assert blue[:28].all() and not blue[36:].any()


def test_a_rerun_skips_replaces_our_copy_and_leaves_the_users_file(folder, clip):
    photo, png = clip(JPEG), clip(PNG)
    graded({photo: {}, png: {}})
    theirs = folder.root / "Exports/Graded/day/IMG_1-png.jpg"
    theirs.parent.mkdir(parents=True)
    theirs.write_bytes(b"theirs")
    first = pmag("grades", "export")
    assert list(first["made"]) == [photo]
    assert "Fix:" in first["not_ours"][png]
    assert theirs.read_bytes() == b"theirs"

    again = pmag("grades", "export")
    assert (again["made"], again["current"]) == ({}, [photo])

    graded({photo: WARMER})
    states = {each["clip"]: each["copy"] for each in pmag("grades", "list")["files"]}
    assert (states[photo], states[png]) == ("old", "none")
    copy = folder.root / "Exports/Graded/day/IMG_1-jpg.jpg"
    plain = copy.read_bytes()
    assert list(pmag("grades", "export")["made"]) == [photo]
    assert copy.read_bytes() != plain

    copy.write_bytes(b"edited by the user")
    graded({photo: {}})
    last = pmag("grades", "export")
    assert photo in last["not_ours"] and not last["made"]
    assert copy.read_bytes() == b"edited by the user"


def test_one_broken_file_does_not_stop_the_rest(folder, clip):
    graded({clip(VIDEO): {}, clip(JPEG): {}, clip(PNG): {}})
    (folder.root / VIDEO).write_bytes(b"not a video")
    done = pmag("grades", "export")
    assert "Fix:" in done["failed"][clip(VIDEO)]
    assert sorted(done["made"]) == sorted([clip(JPEG), clip(PNG)])


def test_a_dry_run_says_what_it_would_make_and_writes_nothing(folder, clip):
    graded({clip(VIDEO): {}, clip(JPEG): {}})
    state = sorted(folder.root.rglob("*"))
    plan = pmag("grades", "export", "--dry-run")
    assert sorted(plan["to_make"]) == sorted([clip(VIDEO), clip(JPEG)])
    assert plan["undecided"] == [clip(PNG)]
    assert plan["video_seconds"] == pytest.approx(FRAMES * 1001 / 30000, abs=0.01)
    assert plan["estimated_mb"] >= 0
    assert plan["place"] == str(folder.root / "Exports/Graded")
    assert sorted(folder.root.rglob("*")) == state


def test_sheets_and_scopes_need_no_cut_and_leave_one_alone(folder, clip):
    head = folder.state / "project/edits/head.json"
    head.parent.mkdir(parents=True, exist_ok=True)
    head.write_text("a cut that no command here may read")
    zone = {"name": "left", "grade": GREYED, "key": {"light": [0, 0.9]}}
    graded({clip(VIDEO): {"zones": [zone]}, clip(JPEG): {"zones": [zone]}})
    cut = sorted(head.parent.rglob("*"))

    assert len(pmag("grades", "sheet")["files"]) == 1
    assert len(pmag("grades", "sheet", "--before")["files"]) == 1
    for path, times in ((VIDEO, 3), (JPEG, 1)):
        big = pmag("grades", "sheet", "--clip", clip(path), "--count", 3)
        assert len(big["times"]) == times
        assert big["zones"][0]["cover"] > 0.5
    measured = pmag("grades", "scopes")
    assert [each["clip"] for each in measured["clips"]] == sorted(
        [clip(VIDEO), clip(JPEG), clip(PNG)]
    )
    spot = pmag("grades", "scopes", clip(JPEG), "--at", "0.5,0.25")
    assert spot["clips"][0]["point"]["rgb"]

    assert sorted(head.parent.rglob("*")) == cut
    assert head.read_text() == "a cut that no command here may read"
