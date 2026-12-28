import json
import shutil
import struct
import threading
from pathlib import Path

import cv2
import numpy as np
import pytest
from heic import needs_heic_grids, write_heic
from helpers import (
    PLAIN_HERTZ,
    SPATIAL_HERTZ,
    a_video_file,
    fails,
    ffmpeg,
    loudest_hertz,
    pmag,
    spatial_clip,
)

from pocketmagpie import file_grades, sam, tools, zones
from pocketmagpie.machines import cancel_render
from pocketmagpie.presets import presets
from pocketmagpie.scan import read_video, scan
from pocketmagpie.state import UserError, is_locked, open_folder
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
        if not name.startswith(own_structure) and name.split(":")[0] != "JFIF"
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
    assert (states[photo], states[png]) == ("old", "not_ours")
    copy = folder.root / "Exports/Graded/day/IMG_1-jpg.jpg"
    plain = copy.read_bytes()
    assert list(pmag("grades", "export")["made"]) == [photo]
    assert copy.read_bytes() != plain

    copy.write_bytes(b"edited by the user")
    graded({photo: {}})
    last = pmag("grades", "export")
    assert photo in last["not_ours"] and not last["made"]
    states = {each["clip"]: each["copy"] for each in pmag("grades", "list")["files"]}
    assert states[photo] == "not_ours"
    assert copy.read_bytes() == b"edited by the user"


def test_one_broken_file_does_not_stop_the_rest(folder, clip):
    graded({clip(VIDEO): {}, clip(JPEG): {}, clip(PNG): {}})
    (folder.root / VIDEO).write_bytes(b"not a video")
    done = pmag("grades", "export")
    assert "Fix:" in done["failed"][clip(VIDEO)]
    assert sorted(done["made"]) == sorted([clip(JPEG), clip(PNG)])


def test_a_dry_run_says_what_it_would_make_and_writes_nothing(
    folder, clip, monkeypatch
):
    monkeypatch.setattr(file_grades, "ESTIMATED_JPEG_BYTES_PER_PIXEL", 1000)
    graded({clip(VIDEO): {}, clip(JPEG): {}})
    state = sorted(folder.root.rglob("*"))
    plan = pmag("grades", "export", "--dry-run")
    assert sorted(plan["to_make"]) == sorted([clip(VIDEO), clip(JPEG)])
    assert plan["undecided"] == [clip(PNG)]
    assert plan["video_seconds"] == pytest.approx(FRAMES * 1001 / 30000, abs=0.01)
    assert plan["estimated_mb"] == pytest.approx(96 * 64 * 1000 / 1e6, abs=0.15)
    assert plan["place"] == str(folder.root / "Exports/Graded")
    assert sorted(folder.root.rglob("*")) == state


def test_sheets_and_scopes_need_no_cut_and_leave_one_alone(folder, clip):
    head = folder.artifacts / "edits/head.json"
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
    assert measured.keys() == {"clips"}
    found = {each["clip"]: each for each in measured["clips"]}
    assert list(found) == sorted([clip(VIDEO), clip(JPEG), clip(PNG)])
    every = {"clip", "times", "shot", "warning", "balance"}
    assert found[clip(PNG)].keys() == every
    assert found[clip(JPEG)].keys() == every | {"graded"}
    assert [len(found[clip(path)]["times"]) for path in (VIDEO, JPEG, PNG)] == [3, 1, 1]
    spot = pmag("grades", "scopes", clip(JPEG), "--at", "0.5,0.25")
    [at_the_point] = spot.pop("clips")
    assert not spot and at_the_point.keys() == {"clip", "point"}
    assert at_the_point["point"]["rgb"]

    assert sorted(head.parent.rglob("*")) == cut
    assert head.read_text() == "a cut that no command here may read"


def folder_of(root, *photos):
    for name in photos:
        cv2.imwrite(str(root / name), np.full((64, 96, 3), 90, np.uint8))
    return scanned(root)


def scanned(root):
    scan(open_folder(root))
    pmag("proxies")
    listed = pmag("grades", "list")["files"]
    return {each["path"]: each["clip"] for each in listed}


def copies_in(root):
    return sorted(path.name for path in (root / "Exports/Graded").rglob("*"))


def every(seconds, count, start=0.0):
    return [start + seconds * number for number in range(count)]


PHONE = [0, *np.cumsum([1 / 24, 1 / 30] * 30)]
DROPPED = [number / 30 for number in range(60) if number % 4 != 1]
LATE_BY_HALF_A_FRAME = [24741 / 90000, 25741 / 90000, 0.3, 0.5]
FILM_HELD = [*every(1 / 24, 24), *every(1 / 24, 5, start=5)]
HELD = [*every(1 / 30, 30), *every(1 / 30, 5, start=5)]
BURST = [*every(1 / 120, 12), *every(1 / 30, 30, start=0.1)]
ONE_LATE = [*every(1 / 60, 30), *every(1 / 60, 30, start=29 / 60 + 0.025)]


@pytest.mark.parametrize(
    ("average", "nominal", "times", "copied_at"),
    [
        (29.8, 30, None, 29.8),
        (30, 15, None, 30),
        (29, 1000, None, 29),
        (26.7, 120, PHONE, 60),
        (22.5, 30, DROPPED, 30),
        (6, 120, HELD, 30),
        (5, 120, FILM_HELD, 24),
        (37, 120, BURST, 120),
        (58, 120, ONE_LATE, 60),
        (30, 120, LATE_BY_HALF_A_FRAME, 120),
        (26.7, 120, [], 120),
    ],
    ids=[
        "steady",
        "nominal below",
        "only a time base",
        "24 and 30",
        "dropped",
        "holds",
        "film with a hold",
        "burst",
        "one late",
        "two pictures in one frame, but for float rounding",
        "no times",
    ],
)
def test_the_copy_rate_is_the_lowest_that_keeps_every_picture(
    monkeypatch, average, nominal, times, copied_at
):
    def probe(original):
        assert times is not None, "a file at its average rate is not probed"
        return times

    monkeypatch.setattr(file_grades, "picture_times", probe)
    video = a_video_file().video
    assert video
    update = {"fps": average, "nominal_fps": nominal, "duration": 6}
    variable = video.model_copy(update=update)
    assert file_grades.copy_timing(variable, Path("v.mp4")).fps == copied_at


def test_a_copy_has_a_frame_for_a_last_picture_stated_too_short(monkeypatch):
    times = [*every(1 / 60, 30), 0.508]
    monkeypatch.setattr(file_grades, "picture_times", lambda _: times)
    video = a_video_file().video
    assert video
    update = {"fps": 59, "nominal_fps": 120, "duration": 0.509}
    ends_early = video.model_copy(update=update)
    assert file_grades.copy_timing(ends_early, Path("v.mp4")) == (60, 31)


@pytest.mark.parametrize(
    ("nominal", "stated_in_h264"), [(2, 2), (240, 30)], ids=["time lapse", "burst"]
)
def test_a_last_picture_stated_too_short_is_kept(tmp_path, nominal, stated_in_h264):
    greys = f"color=s=64x36:r={nominal}:d={10 / nominal},format=gray,geq=lum='20+20*N'"
    short_last = f"setts=duration=1,h264_metadata=tick_rate={2 * stated_in_h264}"
    ffmpeg(
        *("-f", "lavfi", "-i", greys, "-fps_mode", "vfr"),
        *("-vf", "select='not(eq(n,3)+eq(n,6))',settb=1/960"),
        *("-enc_time_base", "1/960", "-pix_fmt", "yuv420p", "-bf", "0"),
        *("-bsf:v", short_last, tmp_path / "short.mp4"),
    )
    assert read_video(tmp_path / "short.mp4").nominal_fps == nominal
    clip = scanned(tmp_path)["short.mp4"]
    graded({clip: {}})
    copy = pmag("grades", "export")["made"][clip]
    before, last = frames_of(copy, 64, 36)[-2:].mean((1, 2, 3))
    assert last > before + 10


def test_the_size_estimate_counts_the_frames_of_the_copy(tmp_path):
    found = presets(open_folder(tmp_path))
    file = a_video_file()
    sound = found.audio.bitrate_kbps * 1000 * 100 / 8
    at_30 = file_grades._estimated_bytes(found, file, 30) - sound
    assert file_grades._estimated_bytes(found, file, 60) - sound == pytest.approx(
        2 * at_30
    )


def test_a_phone_clip_is_copied_at_60_with_every_picture_on_time(tmp_path):
    greys = "color=s=64x36:r=30:d=1,format=gray,geq=lum='20+7*N'"
    gaps_of_24_and_30 = "settb=1/120,setpts='4*N+floor((N+1)/2)'"
    ffmpeg(
        *("-f", "lavfi", "-i", greys, "-f", "lavfi", "-i", "sine=d=1.125"),
        *("-vf", gaps_of_24_and_30, "-fps_mode", "vfr", "-enc_time_base", "1/120"),
        *("-pix_fmt", "yuv420p", "-c:a", "aac"),
        tmp_path / "v.mp4",
    )
    assert read_video(tmp_path / "v.mp4").nominal_fps == 120
    clip = scanned(tmp_path)["v.mp4"]
    graded({clip: {}})

    copy = pmag("grades", "export")["made"][clip]

    streams = {each["codec_type"]: each for each in probed(copy)["streams"]}
    assert streams["video"]["avg_frame_rate"] == "60/1"
    filmed = np.array([(4 * n + (n + 1) // 2) / 120 for n in range(30)])
    shown = frames_of(copy, 64, 36).mean((1, 2, 3))
    original_greys = frames_of(tmp_path / "v.mp4", 64, 36).mean((1, 2, 3))
    greys_filmed = np.unique(original_greys.round(2))
    assert len(greys_filmed) == 30
    pictures = np.abs(shown[:, None] - greys_filmed).argmin(axis=1)
    numbers, first_frames = np.unique(pictures, return_index=True)
    assert list(numbers) == list(range(30))
    assert (np.diff(pictures) >= 0).all()
    assert np.abs(first_frames / 60 - filmed).max() <= 0.5 / 60 + 0.0002
    assert float(streams["audio"]["duration"]) == pytest.approx(
        float(streams["video"]["duration"]), abs=0.03
    )


def test_a_variable_rate_video_keeps_the_frames_of_its_bursts(tmp_path):
    burst_then_one_in_five = "select='lt(n,15)+not(mod(n,5))'"
    ffmpeg(
        *("-f", "lavfi", "-i", "color=s=64x36:r=30:d=3,format=gray,geq=lum='20+2*N'"),
        *("-vf", burst_then_one_in_five, "-fps_mode", "vfr", "-pix_fmt", "yuv420p"),
        tmp_path / "v.mp4",
    )
    clip = scanned(tmp_path)["v.mp4"]
    graded({clip: {}})
    copy = pmag("grades", "export")["made"][clip]
    picture = probed(copy)["streams"][0]
    assert picture["avg_frame_rate"] == "30/1"
    burst = frames_of(copy, 64, 36)[:15].mean((1, 2, 3))
    assert (np.diff(burst) > 0).all()


@pytest.mark.parametrize(("channels", "kept"), [(6, 6), (9, 2)])
def test_sound_with_more_channels_than_aac_takes_comes_down_to_stereo(
    tmp_path, channels, kept
):
    waves = "|".join(["sin(880*PI*t)"] * channels)
    ffmpeg(
        *("-f", "lavfi", "-i", f"aevalsrc={waves}:d=1", "-f", "lavfi"),
        *("-i", "color=s=64x36:r=10:d=1", "-c:a", "pcm_s16le"),
        *("-pix_fmt", "yuv420p", tmp_path / "s.mov"),
    )
    clip = scanned(tmp_path)["s.mov"]
    graded({clip: {}})
    copy = pmag("grades", "export")["made"][clip]
    show = [
        "-select_streams",
        "a",
        "-show_entries",
        "stream=channels",
        "-of",
        "csv=p=0",
    ]
    assert int(run_tool("ffprobe", *show, copy)) == kept


@pytest.mark.parametrize(
    ("hertz", "kept"),
    [((SPATIAL_HERTZ, PLAIN_HERTZ), [PLAIN_HERTZ]), ((SPATIAL_HERTZ,), [])],
)
def test_a_copy_takes_the_sound_beside_spatial_audio(tmp_path, hertz, kept):
    spatial_clip(tmp_path / "s.mov", hertz)
    clip = scanned(tmp_path)["s.mov"]
    graded({clip: {}})
    copy = pmag("grades", "export")["made"][clip]
    sound = [each for each in probed(copy)["streams"] if each["codec_type"] == "audio"]
    assert len(sound) == len(kept)
    if kept:
        assert loudest_hertz(copy) == pytest.approx(kept[0], abs=2)


def test_any_error_of_one_file_is_reported_and_the_rest_are_made(
    folder, clip, monkeypatch
):
    graded({clip(VIDEO): {}, clip(JPEG): {}})

    def break_down(*args):
        raise ValueError("cannot reshape the array")

    monkeypatch.setattr(file_grades, "_video_copy", break_down)
    done = pmag("grades", "export")
    assert done["failed"] == {clip(VIDEO): "failed: cannot reshape the array"}
    assert list(done["made"]) == [clip(JPEG)]


def test_a_photo_that_cannot_be_encoded_says_so_and_leaves_nothing(
    folder, clip, monkeypatch
):
    graded({clip(JPEG): {}})
    monkeypatch.setattr(cv2, "imencode", lambda *args: (False, None))
    done = pmag("grades", "export")
    assert "Fix:" in done["failed"][clip(JPEG)] and not done["made"]
    assert "IMG_1-jpg.jpg" not in copies_in(folder.root)


def test_a_copy_keeps_its_name_when_a_namesake_arrives(tmp_path):
    clips = folder_of(tmp_path, "IMG_1.jpg")
    graded({clips["IMG_1.jpg"]: {}})
    pmag("grades", "export")
    clips = folder_of(tmp_path, "IMG_1.png")
    graded({clips["IMG_1.png"]: {}})
    done = pmag("grades", "export")
    assert done["current"] == [clips["IMG_1.jpg"]]
    assert copies_in(tmp_path) == ["IMG_1-png.jpg", "IMG_1.jpg"]


def test_names_differing_only_in_case_or_unicode_form_are_told_apart(tmp_path):
    composed, decomposed = "Caf\u00e9.jpg", "cafe\u0301.jpg"
    files = {
        name: a_video_file(id=name, clip=name, kind="photo").model_copy(
            update={"path": path}
        )
        for name, path in (("c1", composed), ("c2", decomposed))
    }
    nothing_written = file_grades.WrittenCopies()
    paths = file_grades.copy_paths(open_folder(tmp_path), files, nothing_written)
    assert paths["c1"].endswith("-jpg.jpg")
    assert paths["c2"].endswith("-jpg-c2.jpg")


def test_a_record_cannot_give_a_copy_the_name_of_an_original(tmp_path):
    clips = folder_of(tmp_path, "a.jpg")
    original = tmp_path / "a.jpg"
    stat, before = original.stat(), original.read_bytes()
    [file] = file_grades.clips(open_folder(tmp_path))
    record = file_grades.WrittenCopy(
        made_from="x", size=stat.st_size, mtime_ns=stat.st_mtime_ns, file=file.id
    )
    planted = file_grades.WrittenCopies(copies={"a.jpg": record})
    planted.save(tmp_path / ".pocketmagpie/graded-copies.json")
    graded({clips["a.jpg"]: {}})
    made = pmag("grades", "export")["made"][clips["a.jpg"]]
    assert made.endswith("Exports/Graded/a.jpg")
    assert original.read_bytes() == before


@pytest.mark.parametrize("moved", [True, False])
def test_a_copy_stays_ours_when_the_export_is_cut_off_around_the_move(
    folder, clip, monkeypatch, moved
):
    photo = clip(JPEG)
    graded({photo: {}})
    pmag("grades", "export")
    graded({photo: WARMER})
    replace = Path.replace

    def cut_off(source, target):
        if "Exports" not in Path(target).parts:
            return replace(source, target)
        if moved:
            replace(source, target)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", cut_off)
        with pytest.raises(KeyboardInterrupt):
            file_grades.export(folder, [])
    [listed] = [f for f in pmag("grades", "list")["files"] if f["clip"] == photo]
    assert listed["copy"] == ("current" if moved else "old")
    assert not pmag("grades", "export")["not_ours"]


def test_the_scratch_of_an_export_is_in_the_cache_that_clean_empties(
    folder, clip, monkeypatch
):
    graded({clip(JPEG): {}})
    scratch = []
    move = file_grades._move_into_place

    def seen(*args):
        scratch.append(args[2])
        move(*args)

    monkeypatch.setattr(file_grades, "_move_into_place", seen)
    pmag("grades", "export")
    [new] = scratch
    assert new.is_relative_to(folder.state.resolve() / "cache")
    assert not new.parent.exists()


def test_a_copy_without_a_profile_says_it_is_srgb(folder, clip):
    graded({clip(PNG): {}})
    copy = pmag("grades", "export")["made"][clip(PNG)]
    assert tags(copy)["ExifIFD:ColorSpace"] == "sRGB"


def test_a_cancelled_export_says_how_to_go_on(folder, clip, monkeypatch):
    graded({clip(JPEG): {}})

    def cancel_and_wait(*args):
        stop = tools.stop.get()
        assert stop
        stamps = folder.artifacts / "stamps"
        threading.Thread(target=cancel_render, args=[stamps]).start()
        assert stop.wait(10)
        raise KeyboardInterrupt

    monkeypatch.setattr(file_grades, "_photo_copy", cancel_and_wait)
    with pytest.raises(UserError, match="Fix: pmag grades export"):
        file_grades.export(folder, [])


def test_the_project_can_be_edited_during_an_export(folder, clip, monkeypatch):
    graded({clip(JPEG): {}})
    held = []

    def look_at_the_locks(*args):
        stamps = folder.artifacts / "stamps"
        held.extend(is_locked(stamps / f"{name}.lock") for name in ("edit", "video"))
        raise ValueError("seen enough")

    monkeypatch.setattr(file_grades, "_photo_copy", look_at_the_locks)
    file_grades.export(folder, [])
    assert held == [False, True]


def test_an_object_zone_draws_on_a_photo_at_its_full_size(tmp_path, monkeypatch):
    wide, high, radius = 2400, 1600, 400
    down, across = np.mgrid[:high, :wide]
    away = np.hypot(across - wide / 2, down - high / 2)
    photo = np.where(away[..., None] < radius, (20, 60, 255), (90, 40, 20))
    cv2.imwrite(str(tmp_path / "disc.png"), photo.astype(np.uint8))
    clip = scanned(tmp_path)["disc.png"]
    fake_the_cut_out_model(monkeypatch)

    found = pmag("cutouts", clip, "--of", "things", "--at", "0.5,0.5")

    assert (found["frames"], found["start"], found["end"]) == (1, 0, 1)
    assert cv2.imread(found["sheet"]) is not None
    thing = {"object": {"at": [0.5, 0.5], "soft": 0}, "grade": GREYED}
    graded({clip: {"zones": [thing]}})
    assert pmag("grades", "sheet", clip)["warnings"]
    pmag("check-cutout", found["id"], "good", "--subject", "disc", "--seen", "all")
    assert not pmag("grades", "sheet", clip)["warnings"]
    assert not pmag("grades", "sheet", "--compare", "--clip", clip)["warnings"]
    copy = cv2.imread(str(tmp_path / pmag("grades", "export")["made"][clip])).astype(
        int
    )
    assert copy.shape == (high, wide, 3)
    colour_left = np.ptp(copy, axis=-1)
    assert colour_left[away < radius - 5].max() < 25
    assert colour_left[away > radius + 5].min() > 40


def fake_the_cut_out_model(monkeypatch):
    def cut_out(frames, count, *_, **__):
        return [np.packbits(each[..., 0] > 200) for each in np.load(frames)[:count]]

    monkeypatch.setattr(sam, "check_ready", lambda model: None)
    monkeypatch.setattr(sam, "cut_out", cut_out)


def test_a_name_too_long_for_the_disk_does_not_stop_the_list(tmp_path):
    long = "a" * 249
    clips = folder_of(tmp_path, f"{long}.png", f"{long}.tif", "ok.jpg")
    assert len(clips) == 3
    graded({clips["ok.jpg"]: {}})
    assert {each["copy"] for each in pmag("grades", "list")["files"]} == {"none"}


def test_a_photo_copy_gets_the_bloom_of_its_zone(tmp_path):
    lamp = np.zeros((64, 96, 3), np.uint8)
    lamp[24:40, 40:56] = 255
    cv2.imwrite(str(tmp_path / "lamp.png"), lamp)
    clips = scanned(tmp_path)
    graded({clips["lamp.png"]: {"zones": [{"bloom": 1}]}})
    made = pmag("grades", "export")["made"][clips["lamp.png"]]
    copy = cv2.imread(str(tmp_path / made)).astype(int)
    assert copy[32, 59].min() > 10
    assert copy[0, 0].max() <= 2 and copy[32, 48].min() >= 253


def test_moving_shows_a_grade_that_goes_away_during_the_video(folder, clip):
    going = [{"at": 0, "value": 1}, {"at": 0.4, "value": 0}]
    graded({clip(VIDEO): {"zones": [{"grade": GREYED, "amount": going}]}})
    made = pmag("grades", "moving", clip(VIDEO), "--end", "0.6", "--count", "3")
    [sheet] = made["files"]
    first, _, last = np.array_split(cv2.imread(sheet)[24:].astype(int), 3, axis=1)
    assert np.ptp(first, axis=-1).mean() < np.ptp(last, axis=-1).mean() / 2


def test_moving_draws_a_tall_video_in_many_small_cells(tmp_path):
    flat = ("-f", "lavfi", "-i", "color=c=gray:s=90x160:r=30:d=1")
    ffmpeg(*flat, "-pix_fmt", "yuv420p", tmp_path / "tall.mp4")
    clips = scanned(tmp_path)
    graded({clips["tall.mp4"]: {"zones": [{"grade": GREYED, "clarity": 0.2}]}})
    made = pmag("grades", "moving", clips["tall.mp4"], "--count", "24")
    assert len(made["files"]) == 1


@pytest.mark.parametrize(("rate", "frames"), [(30, 18), (240, 241)])
def test_a_time_after_the_last_frame_shows_the_last_frame(tmp_path, rate, frames):
    brighter = f"color=s=64x36:r={rate},format=gray,geq=lum='20+200*N/{frames}'"
    made = ("-frames:v", str(frames), "-pix_fmt", "yuv420p", tmp_path / "up.mp4")
    ffmpeg("-f", "lavfi", "-i", brighter, *made)
    video = scanned(tmp_path)["up.mp4"]
    graded({video: {}})
    end = frames / rate
    moving = ("moving", video, "--start", f"{end - 0.05:.4f}", "--count", "24")
    compare = ("sheet", "--clip", video, "--compare", "--at", f"{end - 0.001:.4f}")
    for command in (moving, compare):
        [sheet] = pmag("grades", *command)["files"]
        picture = cv2.imread(sheet)
        for cell in (picture[40:-10, 20:40], picture[-40:-20, -40:-20]):
            assert cell.mean() > 120, sheet


def test_moving_refuses_a_photo_and_a_time_outside_the_video(folder, clip):
    assert "photo" in fails("grades", "moving", clip(JPEG))
    assert "Fix:" in fails("grades", "moving", clip(VIDEO), "--start", "99")


def test_pictures_of_two_moments_are_two_files(folder, clip):
    video = clip(VIDEO)
    graded({video: {"grade": GREYED}})
    compare = ("grades", "sheet", "--clip", video, "--compare", "--at")
    moving = ("grades", "moving", video, "--count", "2", "--start")
    for command in (compare, moving):
        first, second = (pmag(*command, at)["files"] for at in ("0", "0.3"))
        assert first != second


def test_compare_shows_a_video_at_the_second_asked_for(folder, clip):
    going = [{"at": 0, "value": 1}, {"at": 0.4, "value": 0}]
    video = clip(VIDEO)
    graded({video: {"zones": [{"grade": GREYED, "amount": going}]}})

    def after(at):
        [sheet] = pmag("grades", "sheet", "--clip", video, "--compare", "--at", at)[
            "files"
        ]
        picture = cv2.imread(sheet)[30:-10].astype(int)
        return np.ptp(picture[:, picture.shape[1] // 2 + 10 : -10], axis=-1).mean()

    assert after("0") < after("0.5") / 2
    assert "ends at" in fails(
        "grades", "sheet", "--clip", video, "--compare", "--at", "9"
    )
    assert "--compare" in fails("grades", "sheet", "--clip", video, "--at", "0")


def test_one_frame_of_a_clip_fills_the_sheet(folder, clip):
    sheet = cv2.imread(pmag("frames", clip(VIDEO), "--count", "1")["file"])
    assert sheet[40:].any(axis=2).mean() > 0.95


def test_compare_shows_one_file_before_and_after_side_by_side(folder, clip):
    graded({clip(VIDEO): {"grade": GREYED}})
    assert "--clip" in fails("grades", "sheet", "--compare")
    [sheet] = pmag("grades", "sheet", "--clip", clip(VIDEO), "--compare")["files"]
    picture = cv2.imread(sheet).astype(int)
    high, wide = picture.shape[:2]
    assert high == pytest.approx(20 + wide / 2 * HIGH / WIDE, abs=4)
    halves = (
        picture[20 + 10 : high - 10, : wide // 2 - 10],
        picture[20 + 10 : high - 10, wide // 2 + 10 : -10],
    )
    colourful = [np.ptp(half, axis=-1).mean() for half in halves]
    assert colourful[1] < colourful[0] / 3
