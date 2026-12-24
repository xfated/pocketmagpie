import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import pytest
from heic import needs_heic_grids, write_heic
from helpers import a_video_file

from pocketmagpie import pictures, proxies, tools
from pocketmagpie.state import UserError
from pocketmagpie.tools import ToolError

PNG = b"\x89PNG\r\n\x1a\n"
HEIC = b"\0\0\0\x18ftypheic\0\0\0\0"


def chunk(kind, length=0):
    return length.to_bytes(4, "big") + kind + bytes(length) + b"\0\0\0\0"


def picture_file(tmp_path, content, name="a.png"):
    path = tmp_path / name
    path.write_bytes(content)
    return path


@pytest.mark.parametrize(
    ("start", "name"),
    [
        (PNG, "png_pipe"),
        (b"\xff\xd8\xff\xe0", "jpeg_pipe"),
        (b"RIFF\0\0\0\0WEBP", "webp_pipe"),
        (b"II*\0", "tiff_pipe"),
        (b"MM\0*", "tiff_pipe"),
        (HEIC, "mov"),
        (b"\0\0\0\x18ftypmif1", "mov"),
        (b"\0\0\0\x18ftypheix", "mov"),
        (b"\0\0\0\x18ftypmsf1", None),
        (b"\0\0\0\x18ftypavif", None),
        (b"GIF89a", None),
        (b"RIFF\0\0\0\0WAVE", None),
    ],
)
def test_a_picture_is_known_by_its_first_bytes(tmp_path, start, name):
    assert tools.still_format(picture_file(tmp_path, start)) == name


def test_a_file_that_is_not_a_still_is_refused_with_its_name_only(tmp_path):
    path = picture_file(tmp_path, b"GIF89a", "clip.gif")
    with pytest.raises(ToolError) as refused:
        tools.still_input(path)
    assert str(refused.value) == (
        "clip.gif can't be read as one still picture. "
        "Fix: use a PNG, JPEG, WebP, TIFF or HEIC file"
    )
    assert str(tmp_path) not in str(refused.value)


def test_a_still_has_the_size_ffprobe_reports_for_its_first_stream(
    tmp_path, monkeypatch
):
    asked = []

    def probed(*args, **more):
        asked.append((args, more))
        return json.dumps({"streams": [{"width": 640, "height": 480}]}).encode()

    monkeypatch.setattr(tools, "run_tool", probed)
    path = picture_file(tmp_path, PNG)
    assert tools.still_size(path) == (640, 480)
    [(args, more)] = asked
    assert args[0] == "ffprobe" and args[1:3] == ("-f", "png_pipe")
    assert args[-3:-1] == ("-of", "json") and args[-1] == path
    assert more == {"allow_stills": True}


def test_a_heic_still_is_sized_by_the_one_function_that_reads_it(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_heif_size", lambda path: (4032, 3024))
    monkeypatch.setattr(tools, "run_tool", lambda *_, **__: pytest.fail("ran"))
    assert tools.still_size(picture_file(tmp_path, HEIC, "a.heic")) == (4032, 3024)


@pytest.mark.parametrize("size", [(0, 10), (10, 0), (-1, 10), (10, -5)])
def test_a_still_without_a_positive_size_is_refused(tmp_path, monkeypatch, size):
    monkeypatch.setattr(tools, "_heif_size", lambda path: size)
    with pytest.raises(ToolError, match="a.heic can't be read as one still"):
        tools.still_size(picture_file(tmp_path, HEIC, "a.heic"))


@pytest.mark.parametrize(
    "answer",
    [
        b'{"streams": []}',
        b'{"streams": [{"width": 4}]}',
        b'{"streams": [{"width": "x", "height": 1}]}',
        b"nope",
    ],
)
def test_an_answer_that_is_not_a_size_is_refused_as_not_a_still(
    tmp_path, monkeypatch, answer
):
    monkeypatch.setattr(tools, "run_tool", lambda *_, **__: answer)
    with pytest.raises(ToolError, match="can't be read as one still"):
        tools.still_size(picture_file(tmp_path, PNG))


def test_a_tool_that_fails_on_a_still_is_refused_as_not_a_still(tmp_path, monkeypatch):
    def fails(*_, **__):
        raise ToolError("ffprobe failed at /secret/place")

    monkeypatch.setattr(tools, "run_tool", fails)
    with pytest.raises(ToolError) as refused:
        tools.still_size(picture_file(tmp_path, PNG))
    assert "/secret/place" not in str(refused.value)


def test_exiftool_gives_the_size_of_a_heif_picture_and_runs_on_that_file(
    tmp_path, monkeypatch
):
    asked = []

    def exif(*args):
        asked.append(args)
        return b'[{"ImageWidth": 4032, "ImageHeight": 3024}]'

    monkeypatch.setattr(tools, "run_tool", exif)
    path = picture_file(tmp_path, HEIC, "a.heic")
    assert tools.still_size(path) == (4032, 3024)
    assert asked == [("exiftool", "-j", "-n", "-ImageWidth", "-ImageHeight", path)]


@pytest.fixture
def sized(monkeypatch):
    sizes = {}
    monkeypatch.setattr(pictures, "still_size", lambda path: sizes[path.name])
    return sizes


@pytest.mark.parametrize(
    ("size", "fine"),
    [((8192, 100), True), ((100, 8192), True), ((8193, 1), False), ((1, 8193), False)],
)
def test_a_picture_may_be_8192_pixels_across_or_down_but_no_more(
    tmp_path, sized, size, fine
):
    sized["a.png"] = size
    path = picture_file(tmp_path, PNG + chunk(b"IDAT"))
    if fine:
        assert pictures.read_picture(path) == pictures.Size(*size)
        return
    with pytest.raises(UserError) as refused:
        pictures.read_picture(path)
    assert str(refused.value) == (
        "a.png is too large (over 8192 pixels wide or high) for a picture"
    )


def test_an_animated_png_is_refused_whatever_its_size(tmp_path, sized):
    sized["a.png"] = (10, 10)
    path = picture_file(tmp_path, PNG + chunk(b"IHDR", 13) + chunk(b"acTL", 8))
    with pytest.raises(UserError) as refused:
        pictures.read_picture(path)
    assert str(refused.value).startswith("a.png is an animated PNG, not one still")
    assert str(refused.value).endswith(
        "Fix: use a PNG, JPEG, WebP or HEIC file with one picture"
    )


@pytest.mark.parametrize(
    "content",
    [
        PNG + chunk(b"IHDR", 13) + chunk(b"IDAT", 4) + chunk(b"acTL", 8),
        PNG + chunk(b"IHDR", 13) + chunk(b"IEND"),
        PNG + b"\0\0",
        PNG,
        b"\xff\xd8\xff\xe0 acTL",
    ],
)
def test_a_png_is_still_when_the_image_data_comes_before_any_animation(
    tmp_path, sized, content
):
    sized["a.png"] = (10, 20)
    assert pictures.read_picture(picture_file(tmp_path, content)) == (10, 20)


def test_a_picture_is_stored_as_one_rgba_png_frame_inside_its_folder(
    tmp_path, monkeypatch
):
    asked = []
    monkeypatch.setattr(pictures, "run_tool", lambda *a, **m: asked.append((a, m)))
    monkeypatch.setattr(pictures, "still_size", lambda path: (10, 10))
    source = picture_file(tmp_path, PNG + chunk(b"IDAT"))
    target = tmp_path / "library" / "pictures" / "logo.png"
    pictures.store_as_png(source, target)
    assert target.parent.is_dir()
    [(args, more)] = asked
    assert args == (
        "ffmpeg",
        "-f",
        "png_pipe",
        "-i",
        source,
        *("-filter_complex", "[0:v:0]format=rgba[picture]", "-map", "[picture]"),
        "-frames:v",
        "1",
    )
    assert more == {"output": target, "folder": target.parent, "allow_stills": True}


@needs_heic_grids
def test_an_iphone_heic_is_stored_whole_and_upright(tmp_path):
    source, target = tmp_path / "photo.heic", tmp_path / "pictures" / "photo.png"
    strip = "color=gray:s=128x64:d=1,drawbox=w=32:h=64:color=blue:t=fill"
    write_heic(source, strip, 2, 1, quarter_turns_left=3)
    pictures.store_as_png(source, target)
    stored = cv2.imread(str(target))
    blue = stored[..., 0].astype(int) - stored[..., 2] > 100
    assert stored.shape[:2] == (128, 64)
    assert blue[:28].all()
    assert not blue[36:].any()


def test_a_picture_that_is_too_large_is_not_stored(tmp_path, monkeypatch):
    monkeypatch.setattr(pictures, "run_tool", lambda *_, **__: pytest.fail("ran"))
    monkeypatch.setattr(pictures, "still_size", lambda path: (9000, 10))
    with pytest.raises(UserError, match="too large"):
        pictures.store_as_png(picture_file(tmp_path, PNG), tmp_path / "out" / "a.png")


def test_a_target_in_a_link_is_refused_in_plain_words(tmp_path, monkeypatch):
    def outside(*_, **__):
        raise ValueError("not inside")

    monkeypatch.setattr(pictures, "run_tool", outside)
    monkeypatch.setattr(pictures, "still_size", lambda path: (10, 10))
    target = tmp_path / "out" / "a.png"
    with pytest.raises(UserError) as refused:
        pictures.store_as_png(picture_file(tmp_path, PNG), target)
    assert str(refused.value) == (
        f"{target.parent} is or is inside a link. Fix: remove the link, so that "
        "~/.pocketmagpie is a normal folder"
    )


def a_clip(**more):
    return a_video_file(duration=10, **more)


@pytest.fixture
def decoding(tmp_path, monkeypatch):
    state = SimpleNamespace(
        folder=SimpleNamespace(analysis=tmp_path / "analysis"),
        seen=[],
        size=(480, 270),
        root=tmp_path,
    )

    def decoded(name, *args, **more):
        state.seen.append(args)
        width, height = state.size
        return bytes(width * height * 3)

    monkeypatch.setattr(proxies, "run_tool", decoded)
    monkeypatch.setattr(proxies, "decoder", list)
    monkeypatch.setattr(
        proxies, "ready_proxy", lambda folder, file: tmp_path / "p-abc.mp4"
    )
    monkeypatch.setattr(
        proxies, "proxy_path", lambda folder, file: tmp_path / "p-abc.mp4"
    )
    monkeypatch.setattr(proxies, "original", lambda folder, file: Path("/clips/x.mov"))
    monkeypatch.setattr(proxies.colour, "check_lut", lambda folder, file: None)
    monkeypatch.setattr(proxies.colour, "to_rgb", lambda folder, file: "TORGB")
    return state


def test_a_thumbnail_is_taken_from_the_middle_of_the_original_at_480_pixels(decoding):
    path = proxies.thumbnail(decoding.folder, a_clip())
    assert path == decoding.root / "analysis/thumbnails/p-abc.jpg"
    [args] = decoding.seen
    assert args == (
        "-ss",
        "5.000000",
        "-i",
        Path("/clips/x.mov"),
        "-map",
        "0:V:0",
        "-frames:v",
        "1",
        "-vf",
        "zscale=w=480:h=270,TORGB,format=bgr24",
        "-pix_fmt",
        "bgr24",
        "-f",
        "rawvideo",
    )
    assert cv2.imread(str(path)).shape == (270, 480, 3)


def test_a_portrait_thumbnail_is_480_pixels_high(decoding):
    decoding.size = (270, 480)
    path = proxies.thumbnail(decoding.folder, a_clip(width=1080, height=1920))
    assert "zscale=w=270:h=480," in decoding.seen[0][decoding.seen[0].index("-vf") + 1]
    assert cv2.imread(str(path)).shape == (480, 270, 3)


def test_a_thumbnail_of_a_photo_is_its_still_at_the_start(decoding):
    path = proxies.thumbnail(decoding.folder, a_clip(kind="photo"))
    assert path.name == "p-abc-0.0.jpg"


def test_a_clip_without_a_picture_in_the_middle_has_no_thumbnail(decoding, monkeypatch):
    monkeypatch.setattr(proxies, "run_tool", lambda *_, **__: b"")
    with pytest.raises(UserError) as refused:
        proxies.thumbnail(decoding.folder, a_clip())
    assert str(refused.value) == "x.mov has no picture in the middle."


@pytest.mark.parametrize(
    ("at", "used"),
    [(3.14, "3.1"), (-2, "0.0"), (50, "9.8"), (9.8, "9.8"), (0.04, "0.0")],
)
def test_a_still_is_taken_from_the_proxy_at_a_tenth_of_a_second_inside_the_clip(
    decoding, at, used
):
    path = proxies.still(decoding.folder, a_clip(), at)
    assert path == decoding.root / f"analysis/thumbnails/p-abc-{used}.jpg"
    [args] = decoding.seen
    assert args == (
        "-ss",
        used,
        "-i",
        decoding.root / "p-abc.mp4",
        "-frames:v",
        "1",
        "-vf",
        "scale=480:270",
        "-pix_fmt",
        "bgr24",
        "-f",
        "rawvideo",
    )
    assert cv2.imread(str(path)).shape == (270, 480, 3)


def test_a_still_of_a_photo_is_always_its_first_moment(decoding):
    path = proxies.still(decoding.folder, a_clip(kind="photo"), 5)
    assert path.name == "p-abc-0.0.jpg" and decoding.seen[0][1] == "0.0"


@pytest.mark.parametrize(
    "take",
    [
        lambda folder, at: proxies.thumbnail(folder, a_clip()),
        lambda folder, at: proxies.still(folder, a_clip(), at),
    ],
    ids=["thumbnail", "still"],
)
def test_a_picture_that_exists_is_not_made_again(decoding, take):
    first = take(decoding.folder, 2.0)
    assert take(decoding.folder, 2.04) == first
    assert len(decoding.seen) == 1


def test_a_proxy_without_a_picture_at_that_time_has_no_still(decoding, monkeypatch):
    monkeypatch.setattr(proxies, "run_tool", lambda *_, **__: b"")
    with pytest.raises(UserError) as refused:
        proxies.still(decoding.folder, a_clip(), 2.0)
    assert str(refused.value) == "x.mov has no picture at 2.0 s."
