import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest
from helpers import blue_strip_photo, rotated_jpeg
from typer.testing import CliRunner

from pocketmagpie import pipeline
from pocketmagpie.cli import app
from pocketmagpie.colour import quote, to_rgb
from pocketmagpie.presets import fit, presets
from pocketmagpie.proxies import clips, make_proxies, proxy_path, still, thumbnail
from pocketmagpie.scan import library, scan
from pocketmagpie.state import Config, FolderSettings, UserError, config, open_folder
from pocketmagpie.tools import find_tool, run_tool

FIXTURES = Path(__file__).parent / "synthetic"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def add(folder, *names):
    for name in names:
        shutil.copy(FIXTURES / name, folder.root)
    scan(folder)


def frames(path, colours="gray"):
    small = "setpts=PTS-STARTPTS,fps=60,scale=64:36:flags=area"
    raw = ["-vf", small, "-pix_fmt", colours, "-f", "rawvideo"]
    data = run_tool("ffmpeg", "-i", path, "-map", "0:v:0", *raw)
    depth = 3 if colours == "rgb24" else 1
    return np.frombuffer(data, np.uint8).astype(int).reshape(-1, 36, 64, depth)


def probe(path, *facts):
    show = ["-select_streams", "v:0", "-count_packets", "-of", "csv=p=0:nk=0"]
    out = run_tool("ffprobe", *show, "-show_entries", f"stream={','.join(facts)}", path)
    found = dict(fact.split("=") for fact in out.decode().strip().split(","))
    return tuple(found[fact] for fact in facts)


@pytest.mark.parametrize(
    ("name", "size", "rate", "count"),
    [
        ("portrait_hlg.mov", ("180", "320"), "30/1", "60"),
        ("variable_rate.mp4", ("320", "180"), "30/1", "120"),
        ("late_start.mp4", ("320", "180"), "30/1", "60"),
        ("slow_motion.mp4", ("320", "180"), "60/1", "60"),
        pytest.param(
            *("long.mp4", ("160", "90"), "10/1", "620"),
            marks=pytest.mark.hardware,  # It places keyframes in its own way.
        ),
    ],
)
def test_the_same_time_shows_the_same_moment(folder, name, size, rate, count):
    if name == "long.mp4":
        source = "testsrc2=s=160x90:r=10:d=62"
        fast = ["-c:v", "libx264", "-preset", "ultrafast"]
        command = [find_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", source]
        subprocess.run([*command, *fast, folder.root / name], check=True)
        add(folder)
    else:
        add(folder, name)
    make_proxies(folder)
    proxy = proxy_path(folder, clips(folder)[0])
    facts = ("width", "height", "pix_fmt", "color_transfer", "r_frame_rate")
    facts += ("start_time", "nb_read_packets")
    colour = ("yuv420p", "bt709")
    assert probe(proxy, *facts) == (*size, *colour, rate, "0.000000", count)
    flags = run_tool(
        "ffprobe", "-show_entries", "packet=flags", "-of", "csv=p=0", proxy
    )
    seconds = int(count) / int(rate.removesuffix("/1"))
    assert flags.count(b"K") >= 2 * seconds
    copy, original = frames(proxy), frames(folder.root / name)
    for number in (1, 31, len(original) - 6):
        near = {
            step: np.abs(copy[number] - original[number + step]).mean()
            for step in (-4, 0, 4)
            if number + step >= 0
        }
        assert min(near, key=near.get) == 0, near


def test_only_new_clips_get_a_proxy(folder):
    add(folder, "landscape.mp4")
    assert pipeline.status(folder).next == "pmag proxies"
    assert make_proxies(folder).made == 1
    assert pipeline.status(folder).project["proxies"].status == "ready"
    add(folder, "wide.mp4")
    (folder.root / "clicks.mp3").touch()
    step = pipeline.status(folder).project["proxies"]
    assert (step.status, step.reason) == ("blocked", "scan is stale")
    scan(folder)
    result = make_proxies(folder)
    assert (result.made, result.ready) == (1, 2)
    proxy_path(folder, clips(folder)[0]).unlink()
    step = pipeline.status(folder).project["proxies"]
    assert (step.status, step.reason[:16]) == ("stale", "deleted: ../prox")


def test_a_replaced_clip_gets_no_proxy_and_does_not_stop_the_others(folder):
    add(folder, "landscape.mp4", "late_start.mp4", "wide.mp4")
    shutil.copy(folder.root / "wide.mp4", folder.root / "landscape.mp4")
    result = CliRunner().invoke(app, ["proxies"])
    assert result.exit_code == 1
    assert "landscape.mp4 changed since the last scan" in result.stderr
    replaced, *good = clips(folder)
    assert not proxy_path(folder, replaced).exists()
    assert [proxy_path(folder, clip).exists() for clip in good] == [True, True]


def test_colour_follows_the_tags_or_the_setting_for_the_camera(folder):
    add(folder, "landscape.mp4")
    assert make_proxies(folder).warnings == []
    plain = frames(proxy_path(folder, clips(folder)[0]), "rgb24")[30]
    original = frames(folder.root / "landscape.mp4", "rgb24")[30]
    assert np.abs(plain - original).mean() < 3

    source = ["-i", FIXTURES / "landscape.mp4", "-t", "1.5", "-an"]
    untag = "setparams=color_primaries=unknown:color_trc=unknown:colorspace=unknown"
    command = [find_tool("ffmpeg"), "-v", "error", *source, "-vf", untag]
    subprocess.run([*command, folder.root / "landscape.mp4", "-y"], check=True)
    add(folder)
    [clip] = clips(folder)
    assert clip.video.transfer is None
    [warning] = make_proxies(folder).warnings
    assert warning.startswith("c002: the file doesn't say how its colour was recorded")
    untagged = frames(proxy_path(folder, clip), "rgb24")[30]
    assert np.abs(untagged - original).mean() < 3

    luts = Path.home() / ".pocketmagpie/luts/dji"
    for profile in ("normal", "hdr", "dlog"):
        settings = FolderSettings(colour_profiles={clip.camera or "unknown": profile})
        settings.save(folder.state / "folder.json")
        if profile == "dlog":
            with pytest.raises(UserError, match="fetch_luts"):
                make_proxies(folder)
            luts.mkdir(parents=True)
            rows = ["LUT_3D_SIZE 2", *["0.25 0.5 0.75"] * 8]
            (luts / "dlog_to_rec709.cube").write_text("\n".join(rows))
        assert make_proxies(folder).warnings == []
        shown = frames(proxy_path(folder, clip), "rgb24")[30]
        if profile == "normal":
            assert np.abs(shown - original).mean() < 3
        elif profile == "hdr":
            assert np.abs(shown - original).mean() > 10
        else:
            colour = shown.reshape(-1, 3).mean(axis=0)
            assert np.abs(colour - [64, 128, 191]).max() < 4


def test_which_conversion_is_used(folder):
    add(folder, "landscape.mp4")
    [clip] = library(folder).files
    for profile, transfer, start, has in (
        ("auto", "arib-std-b67", "zscale=t=linear", "tonemap"),
        ("hdr", "bt709", "zscale=pin=2020:tin=arib-std-b67", "tonemap"),
        ("auto", "smpte170m", "zscale=p=709", "format=gbrpf32le"),
        ("normal", "arib-std-b67", "zscale=pin=709", "format=gbrpf32le"),
        ("auto", None, "zscale=pin=709", "format=gbrpf32le"),
        ("dlog2", "bt709", "zscale=pin=709:tin=709:min=709:rin=limited", "dlog2_to_"),
    ):
        clip.video.transfer = transfer
        settings = FolderSettings(colour_profiles={clip.camera or "unknown": profile})
        settings.save(folder.state / "folder.json")
        filters = to_rgb(folder, clip)
        assert (filters.startswith(start), has in filters) == (True, True), profile
        untagged = clip.video.model_copy(update={"matrix": None})
        other = clip.model_copy(update={"video": untagged})
        assert to_rgb(folder, other).startswith("zscale=pin=")


def test_a_photo_gets_a_one_frame_still_upright_and_capped_by_the_photo_preset(folder):
    rotated_jpeg(folder.root / "turned.jpg")
    FolderSettings(presets={"photo": {"long_edge": 24}}).save(
        folder.state / "folder.json"
    )
    scan(folder)
    make_proxies(folder)
    [photo] = clips(folder)
    found = probe(
        proxy_path(folder, photo), "width", "height", "nb_read_packets", "duration"
    )
    assert found == ("12", "24", "1", "1.000000")
    assert thumbnail(folder, photo).exists()
    assert still(folder, photo, 5).exists()


@pytest.mark.parametrize("suffix", [".jpg", ".png"])
def test_a_photo_in_any_format_is_turned_by_its_orientation(folder, suffix):
    blue_strip_photo(folder.root / f"strip{suffix}")
    scan(folder)
    make_proxies(folder)
    [photo] = clips(folder)
    raw = run_tool(
        "ffmpeg", *("-i", proxy_path(folder, photo), "-frames:v", "1"),
        *("-pix_fmt", "rgb24", "-f", "rawvideo"),
    )  # fmt: skip
    picture = np.frombuffer(raw, np.uint8).reshape(40, 20, 3).astype(int)
    source = folder.root / f"strip{suffix}"
    tail = "format=gbrp,zscale=m=709:r=limited,setsar=1,format=yuv420p"
    side = "sidedata=mode=delete:type=DISPLAYMATRIX"
    variants = {
        "now": f"transpose=1,{side},scale=20:40:flags=lanczos,{tail}",
        "crop": f"crop=iw:ih:0:0:exact=1,transpose=1,{side},scale=20:40:flags=lanczos,{tail}",
        "scale_first": f"scale=40:20:flags=lanczos,transpose=1,{side},{tail}",
        "no_side": f"transpose=1,scale=20:40:flags=lanczos,{tail}",
        "no_zscale": f"transpose=1,{side},scale=20:40:flags=lanczos,format=yuv420p",
    }
    report = []
    for name, vf in variants.items():
        made = folder.root / f"{name}.mp4"
        enc = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-noautorotate",
                "-display_rotation",
                "0",
                "-f",
                "jpeg_pipe",
                "-i",
                str(source),
                "-frames:v",
                "1",
                "-r",
                "1",
                "-vf",
                vf,
                "-c:v",
                "libx264",
                "-crf",
                "14",
                str(made),
            ],
            capture_output=True,
            check=False,
        )
        out = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(made),
                "-frames:v",
                "1",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "-",
            ],
            capture_output=True,
            check=False,
        )
        dims = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=width,height,coded_width,coded_height",
                "-of",
                "csv",
                str(made),
            ],
            capture_output=True,
            check=False,
            text=True,
        ).stdout.strip()
        got = np.frombuffer(out.stdout, np.uint8)
        report.append(
            f"{name}: {dims} row0 B: {got[2:60:3].tolist()} err {enc.stderr[-200:]!r}"
        )
    debug = "\n".join(report)
    assert picture[:6, :, 2].min() - picture[:6, :, 0].max() > 100, debug
    assert abs(picture[14:, :, 2] - picture[14:, :, 0]).max() < 30
    shown = run_tool(
        "ffprobe", *("-show_entries", "stream_side_data:frame_side_data"),
        *("-of", "json", proxy_path(folder, photo)),
    )  # fmt: skip
    assert "rotation" not in shown.decode().lower()
    assert "displaymatrix" not in shown.decode().lower().replace(" ", "")


def test_presets_can_be_changed_for_every_folder_or_for_one(folder):
    default = presets(folder).proxy
    mine = config().model_dump() | {"presets": {"proxy": {"long_edge": 160}}}
    Config.model_validate(mine).save(Path.home() / ".pocketmagpie/config.json")
    assert open_folder(folder.root) == folder
    settings = FolderSettings(presets={"proxy": {"max_fps": 24}})
    settings.save(folder.state / "folder.json")
    changed = presets(folder).proxy
    assert (changed.long_edge, changed.max_fps) == (160, 24)
    assert changed.bitrate_mbps == default.bitrate_mbps
    add(folder, "landscape.mp4")
    make_proxies(folder)
    proxy = proxy_path(folder, clips(folder)[0])
    assert probe(proxy, "width", "height", "r_frame_rate") == ("160", "90", "24/1")
    FolderSettings(presets={"proxy": 3}).save(folder.state / "folder.json")
    with pytest.raises(UserError, match="The preset proxy is wrong"):
        presets(folder)


@pytest.mark.parametrize(
    ("size", "fitted"),
    [
        ((3840, 2160), (1280, 720)),
        ((2160, 3840), (720, 1280)),
        ((322, 136), (322, 136)),
        ((3840, 1607), (1280, 536)),
        ((4000, 2), (1280, 2)),
    ],
)
def test_fit(size, fitted):
    assert fit(*size, 1280) == fitted


def test_lut_paths_are_escaped(tmp_path):
    lut = tmp_path / "it's a: [LUT], 50%;\\ok.cube"
    lut.write_text("LUT_3D_SIZE 2\n" + "1 1 1\n" * 8)
    look = ["-vf", f"format=gbrp,lut3d={quote(lut)},format=gray", "-frames:v", "1"]
    data = run_tool("ffmpeg", "-i", FIXTURES / "wide.mp4", *look, "-f", "rawvideo")
    assert min(data) > 250


def test_a_thumbnail_has_the_shape_and_colour_of_the_clip(folder):
    add(folder, "portrait_hlg.mov")
    [clip] = library(folder).files
    path = thumbnail(folder, clip)
    picture = cv2.imread(path)
    assert picture.shape == (320, 180, 3)
    make_proxies(folder)
    middle = frames(proxy_path(folder, clip), "rgb24")[60]
    small = cv2.resize(picture, (64, 36), interpolation=cv2.INTER_AREA)[:, :, ::-1]
    assert abs(small - middle).mean() < 6
    made = path.stat().st_mtime_ns
    assert thumbnail(folder, clip).stat().st_mtime_ns == made
    path.unlink()
    assert thumbnail(folder, clip).exists()
