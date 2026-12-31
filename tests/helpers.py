import json
import re
import stat
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie import questions
from pocketmagpie.assemble import Clip, Head, Revision
from pocketmagpie.cli import app
from pocketmagpie.cutout_checks import set_check
from pocketmagpie.cutouts import (
    CutoutsReport,
    Target,
    cache_path,
    frame_range,
    rounded,
    save,
)
from pocketmagpie.layers import text
from pocketmagpie.looks import Look, record_looks
from pocketmagpie.presets import FORMATS_NEWER_THAN_SAVED_DRAFTS, presets
from pocketmagpie.project import ProjectSettings, SongSettings
from pocketmagpie.proxies import clips, proxy_fps, ready_proxy
from pocketmagpie.scan import File, Video, library, scan
from pocketmagpie.sound.levels import Mix
from pocketmagpie.state import (
    Config,
    Folder,
    config_path,
    fingerprint,
    folder_settings,
    open_folder,
)
from pocketmagpie.tools import find_tool, run_tool
from pocketmagpie.used_songs import save_used_song

CLICKS = Path(__file__).parent / "synthetic/clicks.flac"


def ffmpeg(*args):
    subprocess.run([find_tool("ffmpeg"), "-v", "error", *map(str, args)], check=True)


def disc_clip(folder, scale=1, name="d.mp4"):
    left, step, middle, radius = (round(each * scale) for each in (150, 20, 180, 70))
    width, height = round(640 * scale), round(360 * scale)
    centre = f"hypot(X-({left}+{step}*N)\\,Y-{middle})"
    paint = ":".join(
        f"{c}='if(lt({centre}\\,{radius})\\,{inside}\\,60)'"
        for c, inside in zip("rgb", (255, 40, 20), strict=True)
    )
    size = f"s={width}x{height}"
    source = f"color=c=0x3c3c3c:{size}:r=10:d=2,format=gbrp,geq={paint}"
    ffmpeg("-f", "lavfi", "-i", source, "-pix_fmt", "yuv420p", folder / name)
    scan(open_folder(folder))
    pmag("proxies")


SPATIAL_HERTZ, PLAIN_HERTZ = 440, 1760


def spatial_clip(path, hertz=(SPATIAL_HERTZ, PLAIN_HERTZ), picture=True):
    """ffmpeg can't write iPhone spatial audio (APAC), so an AAC track is renamed to it."""
    video = ["-f", "lavfi", "-i", "testsrc=s=160x90:r=30:d=2"]
    inputs = video if picture else []
    maps = ["-map", "0:v", "-pix_fmt", "yuv420p"] if picture else []
    for number, pitch in enumerate(hertz):
        inputs += ["-f", "lavfi", "-i", f"sine={pitch}:r=48000:d=2"]
        maps += ["-map", f"{number + picture}:a"]
        maps += [f"-disposition:a:{number}", "0" if number else "default"]
    ffmpeg(*inputs, *maps, "-c:a", "aac", path)
    _rename_first_sound_to_apac(path)


def _rename_first_sound_to_apac(path):
    data = bytearray(path.read_bytes())
    for table in re.finditer(b"stsd", bytes(data)):
        size_at, type_at = table.start() + 12, table.start() + 16
        if data[type_at : type_at + 4] == b"mp4a":
            end = size_at + int.from_bytes(data[size_at:type_at], "big")
            config = data.index(b"esds", type_at, end)
            data[config : config + 4] = b"dapa"
            data[type_at : type_at + 4] = b"apac"
            path.write_bytes(data)
            return
    raise ValueError(f"{path} has no AAC track")


def loudest_hertz(path):
    rate = 48000
    decode = ["-map", "0:a:0", "-ac", "1", "-ar", str(rate), "-f", "f32le"]
    raw = run_tool("ffmpeg", "-i", path, *decode)
    spectrum = np.abs(np.fft.rfft(np.frombuffer(raw, np.float32)))
    return float(np.fft.rfftfreq(len(raw) // 4, 1 / rate)[spectrum.argmax()])


SOUND_HEAD_START_SECONDS = 0.5


def make_trip(made, edge):
    tall = f"color=s={edge * 9 // 16}x{edge}:r=30:d=3,format=gray,geq=lum='20+N'"
    ffmpeg("-f", "lavfi", "-i", tall, "-pix_fmt", "yuv420p", made / "a.mp4")
    # The sides are white, and a vertical reel doesn't show them.
    wide = f"color=s={edge}x{edge * 9 // 16}:r=60:d=2,format=gray"
    wide += f",geq=lum='if(lt(abs(X-{edge // 2}),{edge * 21 // 128}),100+N,255)'"
    sound = ["-f", "lavfi", "-i", "sine=d=2.5", "-pix_fmt", "yuv420p"]
    ffmpeg(
        "-itsoffset",
        str(SOUND_HEAD_START_SECONDS),
        "-f",
        "lavfi",
        "-i",
        wide,
        *sound,
        made / "b.mov",
    )
    folder = Folder(made)
    scan(folder)
    return made


def look_at_every_clip(folder, spacing=0.1):
    record_looks(
        folder,
        [
            Look(file=file.id, first=0, last=file.video.duration, spacing=spacing)
            for file in library(folder).files
            if file.video
        ],
    )


def a_video_file(
    id="f1", clip="c1", kind="video", width=1920, height=1080, duration=100
):
    video = Video(
        width=width,
        height=height,
        rotation=0,
        fps=30,
        nominal_fps=30,
        start=0,
        duration=duration,
        bit_depth=8,
        primaries=None,
        transfer=None,
        matrix=None,
    )
    return File(id=id, path="x.mov", copies=[], kind=kind, clip=clip, video=video)


def cut(folder, settings):
    files = {file.path: file.id for file in library(folder).files}
    places = [("a.mp4", 1, 1.5), ("b.mov", 0.5, 1.25), ("a.mp4", 2.5, 3.1)]
    clips = [
        Clip(slot=n, shot=f"s{n}", file=files[path], **{"in": a}, out=b, why="")
        for n, (path, a, b) in enumerate(places, 1)
    ]
    clips[1].speed = 0.75
    head = Head(alternative="a", revision=1)
    edits = folder.artifacts / "edits"
    Revision(
        **head.model_dump(),
        parent=None,
        command="assemble",
        settings=ProjectSettings.model_validate(settings),
        clips=clips,
    ).save(edits / "a/r0001.json")
    head.save(edits / "head.json")


def rotated_jpeg(path):
    ffmpeg("-f", "lavfi", "-i", "color=red:s=32x16", "-frames:v", "1", path)
    data = path.read_bytes()
    exif = b"Exif\0\0MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01\0\x06\0\0\0\0\0\0"
    segment = b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif
    path.write_bytes(data[:2] + segment + data[2:])


def blue_strip_photo(path):
    strip = "color=gray:s=40x20,drawbox=x=0:y=0:w=10:h=20:color=blue:t=fill"
    ffmpeg("-f", "lavfi", "-i", strip, "-frames:v", "1", path)
    run_tool("exiftool", "-overwrite_original", "-Orientation#=6", path)


def pmag(*args):
    result = CliRunner().invoke(app, [*map(str, args), "--json"])
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


def every_page(*args):
    shown = [CliRunner().invoke(app, [*args, "--json"]).stdout]
    for number in range(2, json.loads(shown[0]).get("pages", 1) + 1):
        result = CliRunner().invoke(app, [*args, "--page", str(number), "--json"])
        shown.append(result.stdout)
    assert max(map(len, shown)) < 30_000
    return [json.loads(page) for page in shown]


def presets_print_without_additions(folder):
    return fingerprint(
        presets(folder).model_dump(
            exclude={
                "proxy": True,
                "graded_copy": True,
                "signoff": True,
                "magpie": True,
                "formats": FORMATS_NEWER_THAN_SAVED_DRAFTS,
            }
        )
    )


def fails(*args):
    result = CliRunner().invoke(app, [*map(str, args), "--json"])
    assert result.exit_code != 0, result.stdout
    return " ".join(result.stderr.split())


def song_and_lengths(folder):
    pmag("song", CLICKS)
    lengths = {file.id: file.video.duration for file in library(folder).files}
    path = folder.analysis / "shots.json"
    path.write_text(json.dumps({"shots": [], "lengths": lengths}))
    pmag("set", "look.preset=null")


def skip_measuring_loudness(monkeypatch):
    monkeypatch.setattr("pocketmagpie.render.mix.loudness", lambda *_: "volume=0dB")


def build_two_shots(folder, monkeypatch, **more):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    if not (folder.artifacts / "audio/song.flac").exists():
        song_and_lengths(folder)
    plan = [
        {"clip": "c001", "in": 1, "until": 0.5},
        {"clip": "c002", "in": 0.5, "until": 1.1},
    ]
    return pmag("build", json.dumps({"clips": plan} | more))


def prepare_two_shots(made, before=None):
    folder = open_folder(made)
    with pytest.MonkeyPatch.context() as patch:
        if before:
            before(folder)
        build_two_shots(folder, patch)


def save_fake_cutouts(folder, clip, start, end, of, at, shape, matte_on, *, good=True):
    file = next(each for each in clips(folder) if each.clip == clip)
    proxy, rate = ready_proxy(folder, file), proxy_fps(folder, file)
    first, total = frame_range(start, end, rate)
    report = CutoutsReport(
        clip=clip,
        start=rounded(first / rate),
        end=end,
        of=of,
        frames=total,
        fps=rate,
        empty_share=0,
        filled=0,
        jump=None,
        cover=0.1,
        box=(0, 0, 1, 1),
        path="x",
    )
    path = cache_path(
        folder, proxy, start, end, Target(of, at), folder_settings(folder).cutouts
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    mattes = [matte_on(first + number) for number in range(total)]
    kept = [
        None if each is None or not each.any() else np.packbits(each) for each in mattes
    ]
    save(path, kept, shape, report)
    if good is not None:
        set_check(folder, path.stem, good, "the thing", "all of it, nothing else")
    return path


PRORES_4444 = ["-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le"]
LAYER_START_LEVEL, LAYER_LEVEL_STEP = 100, 4


def page_size_and_frames(work, fps):
    page = (work / "index.html").read_text()
    wide, high, length = (
        re.search(rf'data-{name}="([\d.]+)"', page)[1]
        for name in ["width", "height", "duration"]
    )
    return int(wide), int(high), round(float(length) * float(fps))


def frames_in(video):
    raw = run_tool(
        "ffprobe",
        *("-v", "error", "-count_frames", "-select_streams", "v:0"),
        *("-show_entries", "stream=nb_read_frames", "-of", "csv=p=0"),
        video,
    )
    return int(raw.split()[0])


def stand_in_layer(drawn):
    def draw(work, fps, engine):
        wide, high, frames = page_size_and_frames(work, fps)
        drawn.append((wide, high, frames))
        look = f"color=s={wide}x{high}:r={fps},format=gray"
        look += f",geq=lum='{LAYER_START_LEVEL}+{LAYER_LEVEL_STEP}*N'"
        layer = work / "layer.mov"
        ffmpeg("-f", "lavfi", "-i", look, "-frames:v", frames, *PRORES_4444, layer)

    return draw


def stand_in_words(monkeypatch, *letters, last_from_frame=0):
    def draw(work, fps, engine):
        page = (work / "index.html").read_text()
        wide, high, length = (
            float(re.search(rf'data-{name}="([\d.]+)"', page)[1])
            for name in ["width", "height", "duration"]
        )
        look = [f"color=c=black@0.0:s={wide:.0f}x{high:.0f}:r={fps}", "format=yuva444p"]
        appears = [0] * (len(letters) - 1) + [last_from_frame]
        look += [
            f"drawbox=x={round(x * wide)}:y={round(y * high)}:w={round(w * wide)}"
            f":h={round(h * high)}:color=white@1:t=fill:replace=1"
            f":enable='gte(n,{first})'"
            for (x, y, w, h), first in zip(letters, appears, strict=False)
        ]
        frames = round(length * float(fps))
        source = ["-f", "lavfi", "-i", ",".join(look), "-frames:v", frames]
        ffmpeg(*source, *PRORES_4444, work / "layer.mov")

    monkeypatch.setattr(text, "_render", draw)


def script(path, text):
    path.write_text("#!/bin/sh\n" + text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def configure_text_parts(tmp_path, **parts):
    node = script(tmp_path / "node", "echo v22.19.0")
    found = {
        "node": node,
        "launcher": script(tmp_path / "launcher", ""),
        "browser": script(tmp_path / "browser", ""),
    } | parts
    Config(**{f"graphics_{key}": path for key, path in found.items()}).save(
        config_path()
    )
    return found


def add_question_of(folder, question, pictures=()):
    made = Path(tempfile.mkdtemp(dir=folder.root.parent))
    for name in pictures:
        (made / name).write_bytes(b"picture")
    media = questions.QuestionMedia(
        show=[questions.Media(kind="picture", file=name) for name in pictures],
        options=[[] for _ in question.get("options", [])],
    )
    questions.media_folder(folder).mkdir(parents=True, exist_ok=True)
    draft = questions.QuestionDraft.model_validate(question)
    return questions.add_question(folder, draft, media, made)


def made_up_cut(seconds, start=0.0, delay=0.0, volume=0.0):
    clip = Clip(slot=1, shot="s1", file="f1", **{"in": 0}, out=seconds, why="")
    settings = ProjectSettings(song=SongSettings(start=start, delay=delay))
    return SimpleNamespace(clips=[clip], settings=settings, mix=Mix(song_volume=volume))


def save_a_used_song(folder):
    pmag("open", folder.root)
    pmag("song", CLICKS)
    save_used_song(folder, made_up_cut(3))
    [row] = pmag("songs", "used")["songs"]
    return row["id"]
