import json
import math
import shutil
import subprocess
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated

import cv2
import numpy as np
import pytest
from helpers import (
    CLICKS,
    a_video_file,
    build_two_shots,
    cut,
    ffmpeg,
    make_trip,
    pmag,
    song_and_lengths,
)
from pydantic import Field
from typer.testing import CliRunner

from pocketmagpie import (
    collage,
    colour,
    compose,
    effects,
    moves,
    pipeline,
    render,
    sheets,
    timing,
)
from pocketmagpie.assemble import Clip, load_revision
from pocketmagpie.cli import app
from pocketmagpie.colour import FROM_709, Grade, grade, to_rgb
from pocketmagpie.framing import TrackPoint
from pocketmagpie.health import SHORT_OF_MEMORY, ShortOfMemory
from pocketmagpie.insets import Inset, InsetBox
from pocketmagpie.keys import Key
from pocketmagpie.presets import presets
from pocketmagpie.project import Look, ProjectSettings
from pocketmagpie.proxies import make_proxies
from pocketmagpie.render import PIECES_BEGIN_SECONDS, planned_sizes
from pocketmagpie.scan import File, Video, library, scan
from pocketmagpie.sheets import CAPTION_PIXELS, GAP_PIXELS, GRADE_COLUMNS, SHEET_PIXELS
from pocketmagpie.sound import mix
from pocketmagpie.sound.loudness import LOUDNESS_METER, measured_loudness
from pocketmagpie.state import FolderSettings, UserError, is_locked, open_folder
from pocketmagpie.timing import FollowPoint, Playback
from pocketmagpie.tools import Stalled, ToolError, find_tool, run_tool

SQUARE = (0, 0.21875, 1, 0.5625)  # Of a vertical clip.
cv2.setNumThreads(1)  # Its threads crash in the processes that mutmut forks.


DRAFT_LONG_EDGE = 640


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        make_trip(made, 640)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            folder = open_folder(made)
            FolderSettings(presets={"draft": {"long_edge": DRAFT_LONG_EDGE}}).save(
                folder.state / "folder.json"
            )
            make_proxies(folder)

    return shared_template("render", build)


# Small pictures, because their size changes nothing about which frames are shown. Widths
# of 16 times a whole number keep the levels exact in every converter.
REEL = {"long_edge": 256, "max_upscale": 1.58}
SMALL = {"draft": {"long_edge": 512}, "formats": {"reels_vertical": REEL}}


@pytest.fixture(scope="module")
def small_trip(shared_template):
    def build(made):
        make_trip(made, 192)
        FolderSettings(presets=SMALL).save(open_folder(made).state / "folder.json")

    return shared_template("render_small", build)


@pytest.fixture
def folder(tmp_path, monkeypatch, trip):
    folder = open_folder(shutil.copytree(trip, tmp_path / "Trip"))
    cut(folder, {"look": {"preset": None}})
    return folder


@pytest.mark.hardware
def test_a_reel_shows_the_right_frames_at_the_right_times(
    tmp_path, monkeypatch, small_trip
):
    folder = open_folder(shutil.copytree(small_trip, tmp_path / "Trip"))
    cut(folder, {"look": {"preset": None}})
    assert [f.video and f.video.start for f in library(folder).files] == [0, 0.5]
    pmag("proxies")
    monkeypatch.setattr(
        "pocketmagpie.song.find_beats", lambda samples: ([0.5, 1, 1.5], [0.5])
    )
    pmag("song", CLICKS)

    def status(final):
        return render.render_step(folder, final=final).status(needs={})

    expected = [
        *range(50, 65),
        *np.arange(130, 175, 1.5),
        *range(95, 110),
        109,
        109,
        109,
    ]
    sizes = {"draft": (288, 512), "final": (96, 170)}
    for kind, (width, height) in sizes.items():
        result = pmag("render", f"--{kind}")
        [path] = result["files"]
        # The final is made from the originals.
        shutil.rmtree(folder.analysis / "proxies", ignore_errors=True)
        raw = run_tool("ffmpeg", "-i", Path(path), "-pix_fmt", "gray", "-f", "rawvideo")
        frames = np.frombuffer(raw, np.uint8).reshape(-1, height, width)
        levels = frames[:, height // 4 : -height // 4, width // 12 : -width // 12].mean(
            axis=(1, 2)
        )
        assert levels == pytest.approx(expected, abs=1.5), kind
        # Being one frame off would change the mean by 1.
        assert levels.mean() == pytest.approx(np.mean(expected), abs=0.5), kind
        assert frames[20].max() < 150  # No white sides.
        assert status(final=kind == "final").status == "ready"
    assert Path(path).parent == folder.root / "Exports"
    assert "1.6 times larger" in result["warnings"][0]
    assert len(result["warnings"]) == 1

    probe = ["-show_entries", "stream=color_transfer,duration:format_tags", "-of"]
    facts = json.loads(run_tool("ffprobe", *probe, "json", Path(path)))
    video, sound = facts["streams"]
    assert video["color_transfer"] == "bt709"
    assert float(sound["duration"]) == pytest.approx(63 / 30, abs=0.03)

    raw = run_tool("ffmpeg", "-i", Path(path), "-ac", "1", "-f", "f32le")
    samples = abs(np.frombuffer(raw, np.float32))
    assert samples[:48000].max() > 0.1
    assert samples[98000:].max() < 0.02  # It fades out.

    # Only the shot that changed is made again.
    segments = set((folder.state / "cache/segments").iterdir())
    cut(folder, {"look": {"preset": None}, "song": {"start": 1}})
    assert status(final=False).reason == "changed: revision"
    later = pmag("render", "--final")["files"]
    changed = {**SMALL, "audio": {"bitrate_kbps": 128}}
    FolderSettings(presets=changed).save(folder.state / "folder.json")
    assert status(final=True).reason == "changed: presets"
    assert later != [path]  # Exports are kept.
    song = folder.artifacts / "audio/song.flac"
    ffmpeg("-y", "-f", "lavfi", "-i", "sine=f=900:d=4", song)
    assert pmag("render", "--final")["files"] not in ([path], later)
    assert set((folder.state / "cache/segments").iterdir()) == segments

    faster = {**SMALL, "formats": {"reels_vertical": {**REEL, "fps": 60}}}
    FolderSettings(presets=faster).save(folder.state / "folder.json")
    [_, slow] = pmag("render", "--final")["warnings"]
    assert "Clip 2 is too slow for the 60 pictures per second" in slow


def test_the_final_song_has_the_wanted_loudness_and_fades_out(folder):
    song = folder.root / "song.flac"
    # Quiet, with loud clicks that leave no room to make it louder.
    tune = "sine=f=500:d=10,volume=0.3,volume='if(lt(mod(t,1),0.01),9,1)':eval=frame"
    ffmpeg("-f", "lavfi", "-i", tune, "-ac", "2", "-ar", "48000", song)
    part = ["-ss", "0", "-t", "8", "-i", song]
    voices = mix.Voices([mix.Voice(part, ["afade=t=out:st=7:d=1"], "song")])
    louder = mix.loudness(voices, 8, -14)
    raw = run_tool(
        "ffmpeg",
        *voices.inputs,
        *voices.filters(8, 0, louder),
        *("-f", "f32le"),
    )
    samples = np.frombuffer(raw, np.float32)
    assert 0.7 < abs(samples).max() < 0.86  # -1.5 dB, and a little more in between.
    assert abs(samples[-1000:]).max() < 0.02
    meter = f"{louder},ebur128=metadata=1,ametadata=print:key=lavfi.r128.I:file=-"
    printed = run_tool(
        "ffmpeg", *voices.inputs, *voices.filters(8, 0, meter), "-f", "null"
    ).decode()
    assert float(printed.rsplit("=", 1)[-1]) == pytest.approx(-14, abs=0.3)


def test_a_draft_of_a_quiet_song_is_as_loud_as_the_final(folder, monkeypatch):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    quiet = folder.root / "quiet.flac"
    ffmpeg("-f", "lavfi", "-i", "sine=f=500:d=10,volume=0.05", "-ar", "48000", quiet)
    pmag("song", quiet)
    for kind in ([], ["--final"]):
        [video] = pmag("render", *kind)["files"]
        loudness = measured_loudness("-i", video, "-vn", "-af", LOUDNESS_METER)
        assert loudness == pytest.approx(-14, abs=1)


def test_a_final_is_not_exported_if_a_preset_changes(folder, monkeypatch):
    settings = {"presets": {"formats": {"square": {"long_edge": 160}}}}
    FolderSettings.model_validate(settings).save(folder.state / "folder.json")
    cut(folder, {"formats": ["square"]})
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    pmag("song", CLICKS)

    def final():
        return CliRunner().invoke(app, ["render", "--final"]).stderr

    def shrink_during_the_final(*args):
        settings["presets"]["formats"]["square"]["long_edge"] = 80
        FolderSettings.model_validate(settings).save(folder.state / "folder.json")
        return "anull"

    monkeypatch.setattr(mix, "loudness", shrink_during_the_final)
    assert "changed during the render" in final()
    # The same for what a person confirmed in the app.
    monkeypatch.setenv("PMAG_ACTOR", "you-ui")
    _, seen = pipeline.current_cut(folder)
    with pytest.raises(UserError, match="changed after you saw it"):
        render.render(folder, final=True, confirmed="")
    settings["presets"]["formats"]["square"]["long_edge"] = 160
    FolderSettings.model_validate(settings).save(folder.state / "folder.json")
    with pytest.raises(UserError, match="changed after you saw it"):
        render.render(folder, final=True, confirmed=seen)
    _, seen = pipeline.current_cut(folder)
    with pytest.raises(UserError, match="changed during the render"):
        render.render(folder, final=True, confirmed=seen)
    assert not (folder.root / "Exports").exists()


def test_a_look_is_mixed_in_at_its_strength(folder):
    file = next(f for f in library(folder).files if f.path == "a.mp4")

    def colour(gamma=None, **look):
        chosen = {"preset": "muted_film"} | look
        settings = ProjectSettings.model_validate({"look": chosen}).look
        options = render._filters(
            folder,
            file,
            SQUARE,
            (64, 64),
            30,
            settings,
            False,
            Playback(1),
            (0, 0),
            gamma,
        )
        picture = ["-i", folder.root / "a.mp4", *options, "-frames:v", "1"]
        raw = run_tool("ffmpeg", *picture, "-pix_fmt", "rgb24", "-f", "rawvideo")
        return np.frombuffer(raw, np.uint8).reshape(-1, 3).mean(axis=0)

    shutil.copy(CLICKS.parent / "portrait_hlg.mov", folder.root)
    pipeline.scan(folder)
    hdr = next(f for f in library(folder).files if f.path == "portrait_hlg.mov")
    for final, convert in ((True, to_rgb(folder, hdr)), (False, FROM_709)):
        made = render._filters(
            folder, hdr, SQUARE, (64, 64), 30, Look(), final, Playback(1), (0, 0)
        )
        assert convert in made[-1]

    plain, half, full = colour(preset=None), colour(strength=0.5), colour(strength=1)
    assert abs(full - plain).max() > 3
    assert half == pytest.approx((plain + full) / 2, abs=1)
    matched = colour(gamma=(1.5, 1, 1), preset=None)  # Less red.
    assert matched[0] < plain[0] - 3
    assert matched[1:] == pytest.approx(plain[1:], abs=1)


def test_a_move_is_drawn_in_8_bits_after_the_colour_work_with_no_hidden_conversion(
    folder,
):
    file = next(f for f in library(folder).files if f.path == "a.mp4")
    push = {"zoom": [{"at": 0, "value": 1}, {"at": 1, "value": 1.3}]}
    shot_moves = [moves.Use(move="frame", settings=moves.check("frame", push))]
    look = Look(preset="muted_film", strength=1)
    options = render._filters(
        folder, file, SQUARE, (64, 64), 30, look, False, Playback(1), (0, 4), (1.5, 1, 1),
        shot_moves=shot_moves,
    )  # fmt: skip
    chain = options[options.index("-vf") + 1]
    assert (
        chain.index("curves=") < chain.index(render.RGB) < chain.index("perspective=")
    )
    command = [find_tool("ffmpeg"), "-v", "verbose", "-i", folder.root / "a.mp4"]
    run = subprocess.run(
        [*command, *options, "-frames:v", "2", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=True,
    )
    inserted = [line for line in run.stderr.splitlines() if "auto-inserting" in line]
    assert not [line for line in inserted if "perspective" in line]


def test_a_grade_is_the_function_in_drafts_and_finals(folder):
    file = next(f for f in library(folder).files if f.path == "b.mov")
    clip = Grade(exposure=0.4, warmth=0.3, shadows=0.4)
    reel = Grade(contrast=0.3, saturation=-0.3, tint=0.2)

    def frame(final, clip=None, reel=None):
        cache = folder.state / "cache/grades"
        grading = colour.grade_filter(cache, clip or Grade(), reel or Grade())
        look, whole = Look(preset=None), (0, 0, 1, 1)
        args = (folder, file, whole, (128, 72), 30, look, final, Playback(1), (0, 0))
        options = render._filters(*args, grading=grading)
        picture = ["-i", folder.root / "b.mov", *options, "-frames:v", "1"]
        raw = run_tool("ffmpeg", *picture, "-pix_fmt", "rgb24", "-f", "rawvideo")
        return np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(float)

    for final in (False, True):
        plain, graded = frame(final), frame(final, clip, reel)
        wanted = grade(grade(plain / 255, clip), reel) * 255
        assert abs(graded - plain).max() > 20
        assert np.percentile(abs(graded - wanted), 99) < 3
    assert frame(False, reel=reel) == pytest.approx(frame(False, reel, Grade()), abs=1)


def test_own_luts_change_the_colours_as_they_say(folder, cube):
    file = next(f for f in library(folder).files if f.path == "a.mp4")
    for kind in ("look", "conversion"):
        path = str(cube(f"my_{kind}.cube"))
        added = CliRunner().invoke(app, ["luts", "add", path, f"--kind={kind}"])
        assert added.exit_code == 0, added.stderr
    listed = CliRunner().invoke(app, ["luts", "--json"]).stdout
    found = {
        (row["kind"], row["name"], row["origin"]) for row in json.loads(listed)["luts"]
    }
    assert {("look", "my_look", "own"), ("conversion", "my_conversion", "own")} <= found
    assert ("look", "muted_film", "built in") in found
    assert ("conversion", "dlog", "DJI") in found
    assert str(Path.home()) not in listed
    text = CliRunner().invoke(app, ["luts", "list"]).stdout
    assert (
        "look        my_look              own       ~/.pocketmagpie/luts/looks/" in text
    )
    assert "muted_film" in text and "built in" in text

    def green(preset, final):
        look = ProjectSettings.model_validate(
            {"look": {"preset": preset, "strength": 1}}
        )
        options = render._filters(
            folder, file, SQUARE, (64, 64), 30, look.look, final, Playback(1), (0, 0)
        )
        picture = ["-i", folder.root / "a.mp4", *options, "-frames:v", "1"]
        raw = run_tool("ffmpeg", *picture, "-pix_fmt", "rgb24", "-f", "rawvideo")
        return np.frombuffer(raw, np.uint8).reshape(-1, 3).mean(axis=0)[1]

    assert green(None, False) > 10
    assert green("my_look", False) < 1  # Green is gone, so the look was used.
    FolderSettings(colour_profiles={"unknown": "my_conversion"}).save(
        folder.state / "folder.json"
    )
    assert green(None, True) < 1  # Only the conversion can have done it.


def test_clips_are_not_enlarged_too_much(folder):
    facts = dict.fromkeys(("primaries", "transfer", "matrix"))
    video = Video(
        width=1920, height=1080, rotation=0, fps=30, nominal_fps=30, start=0,
        duration=5, bit_depth=8, **facts,
    )  # fmt: skip
    clip = File(id="f", path="a", copies=[], kind="video", clip="c001", video=video)
    formats = presets(folder).formats

    def size(name, file, part):
        return render.frame_size(formats[name], [(file, part)])

    assert size("landscape_1080", clip, (0, 0, 1, 1)) == (1920, 1080, 1)
    # A tall part of a wide clip is 608 wide, and it can only become 912.
    tall = (0.3, 0, 0.316406, 1)
    assert size("reels_vertical", clip, tall) == (912, 1620, 1.5)
    assert size("square", clip, (0, 0, 0.5625, 1))[2] == 1
    assert size("feed_portrait", clip, (0, 0, 0.45, 1))[2] == pytest.approx(1.25)
    part = (0.3, 0.2, 0.3, 0.8)  # 576 x 864 pixels.
    assert size("square", clip, part)[2] == pytest.approx(1.25)
    # A whole picture between bars is enlarged less than one that is cropped.
    assert size("feed_portrait", clip, (0, 0, 1, 1))[2] == pytest.approx(0.5625)


def test_the_chosen_part_is_shown_or_the_whole_picture_with_bars(folder):
    wide = next(f for f in library(folder).files if f.path == "b.mov")

    def rows_and_columns(part, size=(64, 64)):
        plain = Look(preset=None)
        options = render._filters(
            folder, wide, part, size, 30, plain, False, Playback(1), (0, 0)
        )
        picture = ["-i", folder.root / "b.mov", *options, "-frames:v", "1"]
        raw = run_tool("ffmpeg", *picture, "-pix_fmt", "gray", "-f", "rawvideo")
        picture = np.frombuffer(raw, np.uint8).reshape(size[::-1])
        return picture.mean(axis=1), picture.mean(axis=0)

    # The left 215 of 640 pixels are white, and then it is grey.
    _, columns = rows_and_columns((0, 0.1, 0.5625, 1))
    assert (columns[5] > 230, columns[-5] < 120) == (True, True)
    rows, columns = rows_and_columns((0, 0, 1, 1))
    assert [round(rows[at]) for at in (0, 12, 51, 63)] == [0, 0, 0, 0]
    assert rows[16:48].min() > 120
    assert columns[2] == pytest.approx(columns[-3], abs=2)
    # Half of the height is 320 x 180 pixels, so 28 of 64 columns are 16 high.
    _, columns = rows_and_columns((0.25, 0.25, 0.5, 0.5), (64, 16))
    assert [round(columns[at]) for at in (0, 16, 47, 63)] == [0, 0, 0, 0]
    assert columns[20:44].min() > 90


def test_problems_say_how_to_fix_them(folder):
    def error(*args):
        return CliRunner().invoke(app, ["render", *args]).stderr

    assert "Fix: pmag song <file>" in error()
    shutil.rmtree(folder.analysis / "proxies")
    beats = {"duration": 9, "beats": [], "downbeats": []}
    bar = {"start": 0, "end": 9, "energy": 1, "band": "high"}
    path = folder.artifacts / "beats.json"
    path.write_text(json.dumps({**beats, "bars": [bar]}))
    (path.parent / "audio").mkdir(exist_ok=True)
    (path.parent / "audio/song.flac").touch()
    assert "Fix: pmag proxies" in error()
    cut(folder, {"formats": ["huge"]})
    assert "Choose from: landscape_4k" in error()
    cut(folder, {"song": {"start": 50}})
    assert "The song ends before 50.0 s" in error()
    cut(folder, {})
    (folder.root / "b.mov").unlink()
    pipeline.scan(folder)
    cut(folder, {})
    assert "The files of s2 are gone" in error()
    gone = CliRunner().invoke(app, ["sizes"])
    assert "The files of s2 are gone" in gone.stderr
    (folder.artifacts / "edits/head.json").unlink()
    assert "Fix: pmag assemble" in error()


def test_clips_with_missing_frames(folder):
    def levels(select, start, *more, speed=1):
        path = folder.root / f"{start}.mp4"
        select = ["-fps_mode", "vfr", "-vf", f"select='{select}'"]
        ffmpeg("-i", folder.root / "a.mp4", *select, *more, path)
        pipeline.scan(folder)
        file = next(f for f in library(folder).files if f.path == path.name)
        look = Look(preset=None)
        options = [
            *render._filters(
                folder,
                file,
                (0, 0, 1, 1),
                (360, 640),
                10,
                look,
                True,
                Playback(speed),
                (0, 0),
            ),
            *("-frames:v", "6", "-c:v", "libx264"),
        ]
        times = {"in": start, "out": 9, "speed": speed}
        clip = Clip(slot=1, shot="s", file=file.id, **times, why="")
        segment = render._segment(folder, clip, file, options, {}, final=True)
        raw = run_tool("ffmpeg", "-i", segment, "-pix_fmt", "gray", "-f", "rawvideo")
        return np.frombuffer(raw, np.uint8).reshape(6, -1).mean(axis=1)

    # Nothing between 0.6 and 2 s: the frame from before stays until then.
    gap = levels("lt(t,0.6)+gte(t,2)", 1.7)
    assert gap == pytest.approx([37, 37, 37, 80, 83, 86], abs=1.5)
    # Two frames per second, and the shot starts after the last one, at 2.5 s.
    assert levels("not(mod(n,15))", 2.7) == pytest.approx([80] * 6, abs=1.5)
    # The last of 61 frames stays for 2 seconds, as in a recording of a screen.
    stays = "setts=duration=if(eq(N\\,60)\\,DURATION*60\\,DURATION)"
    held = levels("lt(n,61)", 3.2, "-bf", "0", "-bsf:v", stays, speed=0.5)
    assert held == pytest.approx([80] * 6, abs=1.5)


def test_contact_sheets(folder, monkeypatch):
    def sheet(*args):
        picture = cv2.imread(pmag("contact-sheet", *args)["file"])
        assert picture.shape == (1200, 1200, 3)  # Two by two.
        centres = [(310, 300), (310, 900), (910, 300), (910, 900)]
        return [picture[y, x].mean() for y, x in centres], picture

    files = {file.path: file.id for file in library(folder).files}
    scores = {"steadiness": 1, "sharpness": 1, "exposure": 1, "motion": 0}
    shots = [
        {
            "id": id,
            "file": files.get(path, "gone"),
            "in": a,
            "out": b,
            "scores": scores,
            "total": 1,
        }
        for id, path, a, b in (
            ("s0", "taken out of the project", 1, 2),
            ("s1", "a.mp4", 1, 2),
            ("s2", "b.mov", 0, 1),
            ("s4", "a.mp4", 9, 10),
            ("s3", "a.mp4", 0, 1),
        )
    ]
    path = folder.analysis / "shots.json"
    path.write_text(json.dumps({"shots": shots, "lengths": {}}))
    levels, picture = sheet("--top", "3")
    # There is nothing at 9 s, so the last one shows the start.
    assert levels == pytest.approx([65, 130, 20, 0], abs=3)
    assert picture[:20, :300].max() > 200  # The number, the shot and its score.
    assert picture[300, 5].max() < 5  # All of the tall picture, with black beside it.

    path = folder.artifacts / "sheets/top.jpg"
    path.unlink()
    path.symlink_to(folder.root / "a.mp4")
    before = (folder.root / "a.mp4").read_bytes()
    sheet()
    assert (folder.root / "a.mp4").read_bytes() == before

    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    pmag("song", CLICKS)
    # The middle of each shot of the reel.
    assert sheet("--draft")[0] == pytest.approx([57, 152, 104, 0], abs=3)
    assert not (folder.root / "Exports").exists()
    shutil.rmtree(folder.analysis / "proxies")
    assert "Fix: pmag proxies" in CliRunner().invoke(app, ["contact-sheet"]).stderr


def test_frame_sheets_show_the_frames_at_the_times_they_say(folder, monkeypatch):
    # Apple Vision crashes in the processes that mutmut forks, and isn't needed here.
    monkeypatch.setattr("pocketmagpie.framing.find_subjects", lambda picture: [])

    def frames(*args):
        made = pmag("frames", "c001", *args)
        return made, cv2.imread(made["file"])

    made, picture = frames("--start", 0.5, "--end", 2, "--count", 4)
    # Every frame of the clip is one level brighter, at 30 frames a second.
    assert made["times"] == [0.5, 1, 1.467, 1.967]
    assert picture.shape == (1448, 1200, 3)  # Stills of 396 by 704, three to a row.
    levels = [picture[y, x].mean() for y, x in [(370, 200), (370, 600), (370, 1000)]]
    levels.append(picture[1100, 200].mean())
    [proxy] = (folder.analysis / "proxies").glob(f"{library(folder).files[0].id}-*.mp4")
    raw = run_tool("ffmpeg", "-i", proxy, "-pix_fmt", "bgr24", "-f", "rawvideo")
    shown = np.frombuffer(raw, np.uint8).reshape(-1, 640 * 360 * 3).mean(axis=1)
    assert levels == pytest.approx(shown[[15, 30, 44, 59]], abs=0.7)
    assert [second["second"] for second in made["seconds"]] == [0, 1]
    assert {"steadiness", "sharpness", "motion", "light"} <= set(made["seconds"][0])
    assert picture[:20, :300].max() > 200  # The number and the time.

    assert b"Exif" not in Path(made["file"]).read_bytes()  # So no location either.
    short = frames("--start", 1.01, "--end", 1.01)[0]  # The picture at that moment.
    assert (short["times"], [s["second"] for s in short["seconds"]]) == ([1], [1])
    # Twelve tall stills go five to a row, so that the sheet is about square.
    assert frames()[1].shape == (1320, 1200, 3)
    past = CliRunner().invoke(app, ["frames", "c001", "--start", "3"])
    assert "Fix: change --start or --end." in past.stderr
    missing = CliRunner().invoke(app, ["frames", "c009"])
    assert "c001, c002" in missing.stderr


def middle_brightness(kind="draft"):
    [video] = pmag("render", f"--{kind}")["files"]
    size = (DRAFT_LONG_EDGE, 360) if kind == "draft" else (540, 304)
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "gray", "-f", "rawvideo")
    frames = np.frombuffer(raw, np.uint8).reshape(-1, *size)
    return frames[:, size[0] // 4 : -size[0] // 4, 20:-20].mean(axis=(1, 2))


def test_a_built_edit_is_cut_on_the_frames_it_says(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    levels = middle_brightness()
    # One level a frame in the first clip, and two in the second, which has 60 fps.
    assert levels == pytest.approx([*range(50, 65), *range(130, 166, 2)], abs=1.5)


def test_a_window_too_long_for_one_argument_still_renders(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    curved_push = {"ease": [0.4, 0, 0.2, 1], "angle": 30}
    pmag(
        "build",
        json.dumps(
            {
                "clips": [
                    {
                        "clip": "c001",
                        "in": 1,
                        "until": 0.5,
                        "then": {
                            "transition": "push",
                            "length": 0.2,
                            "settings": curved_push,
                        },
                    },
                    {"clip": "c002", "in": 0.5, "until": 1.1},
                ]
            }
        ),
    )
    assert len(middle_brightness()) == 33


def segments(folder):
    return {path.name for path in (folder.state / "cache/segments").glob("*.mp4")}


def test_a_grade_remakes_only_the_shots_that_it_changes(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    plain, before = middle_brightness(), segments(folder)
    pmag("edit", "grade", "--clip", 2, "--exposure", 0.8)
    one = middle_brightness()
    assert one[:15] == pytest.approx(plain[:15], abs=0.5)
    assert one[15:].mean() > plain[15:].mean() + 5
    assert len(segments(folder) - before) == 1
    assert len(one) == len(plain)
    pmag("edit", "grade", "--exposure", -0.8)
    assert middle_brightness()[:15].mean() < plain[:15].mean() - 5
    assert len(segments(folder) - before) == 3


def test_the_grade_sheet_shows_each_clip_before_and_after(folder):
    clips = len(load_revision(folder).clips)
    columns = min(GRADE_COLUMNS, clips)
    [planned, *_] = planned_sizes(folder, final=False)
    cell = SHEET_PIXELS // columns - GAP_PIXELS
    height = round(cell * planned.height / planned.width / 2) * 2
    row = CAPTION_PIXELS + height
    half = row * math.ceil(clips / columns)

    def sheet():
        picture = cv2.imread(pmag("contact-sheet", "--grade")["file"])
        assert picture.shape == (2 * half, SHEET_PIXELS, 3)
        return picture[CAPTION_PIXELS:half], picture[half + CAPTION_PIXELS :]

    pmag("set", "look.preset=null")
    pmag("edit", "pin", 3)
    before, after = sheet()
    assert abs(before.astype(int) - after).max() < 5  # The rows start in other blocks.
    pmag("edit", "grade", "--clip", 2, "--exposure", 1)
    pmag("edit", "grade", "--contrast", 0.3)
    graded_before, graded_after = sheet()
    assert abs(graded_before.astype(int) - before).max() < 5
    assert abs(graded_after.mean() - before.mean()) > 5
    first_cell = slice(0, cell)
    assert (
        abs(graded_after[:, first_cell].astype(int) - before[:, first_cell]).max() > 5
    )


def test_a_grade_sheet_with_long_filters_is_the_same(folder, monkeypatch):
    inline = Path(pmag("contact-sheet", "--grade")["file"])
    pixels = cv2.imread(str(inline))
    inline.unlink()
    monkeypatch.setattr(render, "LONGEST_INLINE_FILTERS", 10)
    from_files = Path(pmag("contact-sheet", "--grade")["file"])
    assert list((folder.state / "cache/filters").iterdir())
    assert np.array_equal(cv2.imread(str(from_files)), pixels)


def test_a_grade_sheet_is_made_once_for_a_revision(folder):
    cut = load_revision(folder)
    path = Path(pmag("contact-sheet", "--grade")["file"])
    made = path.stat().st_mtime_ns
    assert path.name == f"grade-{cut.alternative}-{cut.revision}.jpg"
    assert Path(pmag("contact-sheet", "--grade")["file"]).stat().st_mtime_ns == made
    pmag("edit", "grade", "--exposure", 0.5)
    assert Path(pmag("contact-sheet", "--grade")["file"]) != path


def test_an_effect_changes_only_its_own_time(folder, monkeypatch):
    seen = []

    def spy(use, on):
        seen.append((*on[:5], on.cache.parts[-2:]))
        return filters(use, on)

    filters = effects.filters
    monkeypatch.setattr(effects, "filters", spy)
    build_two_shots(folder, monkeypatch)
    plain, without = middle_brightness(), segments(folder)

    def add(start, end, way="out"):
        fade = {"effect": "fade", "from": start, "to": end, "settings": {"way": way}}
        result = pmag("build", json.dumps({"effects": [fade]}))
        assert (result["clips"], result["effects"]) == (2, 1)
        return middle_brightness()

    faded = add(7 / 30, 0.8)  # From the odd frame 7, over the cut at 15, to frame 24.
    outside = [*range(7), *range(24, 33)]
    assert faded[outside] == pytest.approx(plain[outside], abs=0.6)
    assert faded[23] < 2
    hour = PIECES_BEGIN_SECONDS
    times = (hour + 0.233333, hour + 0.8)
    assert seen[0] == (360, DRAFT_LONG_EDGE, 30, *times, ("cache", "effects"))
    four = [8, 12, 18]
    assert faded[four] == pytest.approx(plain[four] * [0.94, 0.69, 0.31], rel=0.08)
    assert middle_brightness("final") == pytest.approx(faded, abs=2)

    # Only the shot under the effect is made again.
    assert len(segments(folder) - without) == 4  # Two shots, as draft and as final.
    before = segments(folder)
    assert add(0, 0.3, "in")[0] < 2
    assert len(segments(folder) - before) == 1

    # A trim keeps the effects at their times, so some are cut short or left out. What
    # is printed then is still an edit that builds, and one frame-exact edit rebuilds unchanged.
    both = [
        {"effect": "fade", "to": 0.3, "settings": {"way": "in"}},
        {"effect": "fade", "from": 0.6, "settings": {"way": "out", "colour": "white"}},
        {"effect": "fade", "from": 0.99, "settings": {"way": "in"}},
        {"effect": "fade", "from": 29 / 30, "to": 31 / 30, "settings": {"way": "in"}},
        {"effect": "fade", "from": 0.9, "to": 1, "settings": {"way": "in"}},
    ]
    first = pmag("build", json.dumps({"effects": both}))
    text = CliRunner().invoke(app, ["build"]).stdout
    assert pmag("build", text)["revision"] == first["revision"]  # Frames, so no change.
    trim = CliRunner().invoke(app, ["edit", "trim", "2", "--out", "-0.1"])
    assert trim.exit_code == 0
    cut = load_revision(folder)
    # Times are put on frames: 0.99 is frame 30.
    assert [(use.from_, use.to) for use in cut.effects] == [
        (0, 0.3),
        (0.6, 1.1),
        (1, 1.1),
        (0.966667, 1.033333),
        (0.9, 1),
    ]
    short, left, edge = pmag("render", "--draft")["warnings"]  # Not the fifth.
    assert "Effect 2, fade is cut short at 1.00 s" in short
    assert "Effect 3, fade is left out: it starts after the reel ends" in left
    assert "Effect 4, fade is cut short at 1.00 s" in edge  # A frame before the end.
    text = CliRunner().invoke(app, ["build"]).stdout
    [_, second, _, last] = json.loads(text)["effects"]  # Without the third.
    assert second["to"] == "0b"  # 1 s
    assert last == {
        "effect": "fade",
        "from": 0.9,
        "to": "0b",
        "settings": {"way": "in"},
    }
    pmag("build", text)


def test_an_effect_does_not_move_the_bars_of_a_shot(folder, monkeypatch):
    # The wide shot shows whole, 94 rows high in 300, so its bars end at the odd row 103.
    small = {"draft": {"long_edge": 300, "bitrate_mbps": 1}}
    FolderSettings(presets=small).save(folder.state / "folder.json")
    build_two_shots(folder, monkeypatch)
    pmag("set", "framing.default_mode=fit")

    def column():
        [video] = pmag("render", "--draft")["files"]
        raw = run_tool(
            "ffmpeg", "-i", Path(video), "-pix_fmt", "gray", "-f", "rawvideo"
        )
        return (
            np.frombuffer(raw, np.uint8).reshape(-1, 300, 168)[30:, :, 84].astype(int)
        )

    without = column()
    fade = {"effect": "fade", "from": 0.5, "to": 0.7, "settings": {"way": "in"}}
    pmag("build", json.dumps({"effects": [fade]}))
    # Frames 30 to 32 are after the effect. A row of shift shows at the edge of a bar.
    assert abs(column() - without).max() < 8


def test_a_new_effect_is_listed_and_checked(folder, monkeypatch, scratch_tools):
    @effects.effect(examples=[{"kind": "a"}])
    def blank(
        on, kind: str, level: Annotated[int, Field(ge=0, le=9, description="How.")] = 3
    ):
        """Make the picture  one colour."""
        return f"lutrgb=r={level}:g={level}:b={level}:enable='lt(t,{on.end})'"

    def show(*args):
        return json.loads(CliRunner().invoke(app, ["effects", *args, "--json"]).stdout)

    assert show()["effects"]["blank"] == "Make the picture one colour."
    assert show("blank")["settings"]["level"]["maximum"] == 9
    assert show("blank")["required"] == ["kind"]
    K = {"kind": "a"}
    result = build_two_shots(
        folder,
        monkeypatch,
        effects=[{"effect": "blank", "to": 0.5, "settings": K}],
    )
    assert (result["length"], result["cuts"]) == (1.1, [0.5, 1.1])
    # What is printed leaves the defaults out, and builds the same edit.
    text = CliRunner().invoke(app, ["build"]).stdout
    assert json.loads(text)["effects"] == [
        {"effect": "blank", "to": 0.5, "settings": K}
    ]
    assert set(json.loads(text)) == {"song_start", "song_delay", "clips", "effects"}
    assert pmag("build", text)["revision"] == result["revision"]

    def refused(*added):
        plan = json.dumps({"effects": list(added)})
        return CliRunner().invoke(app, ["build", plan]).stderr

    wrong = refused(
        {"from": 1},
        {"effect": "spin"},
        {"effect": "blank", "settings": {**K, "level": 10, "zz": 1}},
        {"effect": "blank", "settings": K, "from": 0.5, "to": 0.5},
        {"effect": "blank", "settings": K, "to": 2},
        {"effect": "fade", "settings": {"colour": "red", "way": "in", "x": 1}},
        {"effect": "blank"},
        {"effect": "blank", "settings": K, "from": 0.5, "to": 0.51},
        {"effect": "blank", "settings": K, "to": 1.1 + 0.6 / 30},
    )
    assert "effect 1: effect: Field required" in wrong
    assert "effect 7: blank: kind: Field required" in wrong
    assert "blank: zz: Extra inputs" in wrong
    names = ", ".join(effects.EFFECTS)
    assert f"effect 2: effect: There is no effect 'spin'. Choose from: {names}" in wrong
    assert "effect 3: blank: level: Input should be less than or equal to 9" in wrong
    assert "effect 4: blank: to must be after from" in wrong
    assert "effect 5: blank: the reel ends at 1.10 s" in wrong
    assert "effect 8: blank: to must be after from" in wrong
    assert "effect 9: blank: the reel ends at 1.10 s" in wrong
    assert "effect 6: fade: colour: String should match" in wrong
    assert "fade: x: Extra inputs are not permitted" in wrong
    # A wrong shot is named with them, and the reel's end isn't known then.
    both = json.dumps(
        {
            "clips": [{"clip": "c9", "in": 0, "until": 1}],
            "effects": [{"effect": "blank", "to": 5, "settings": K}, {"effect": "x"}],
        }
    )
    mixed = CliRunner().invoke(app, ["build", both]).stderr
    assert (
        "Shot 1: c9 isn't one of" in mixed
        and "effect 2: effect: There is no effect 'x'" in mixed
    )
    assert "effect 1" not in mixed
    beat = {"effect": "blank", "settings": K, "from": "0b"}  # The song's beat at 1 s.
    one = {"effect": "blank", "settings": K, "from": 1, "to": 1.1 + 0.4 / 30}  # In.
    dry = CliRunner().invoke(
        app, ["build", "--dry-run", json.dumps({"effects": [beat, one]})]
    )
    assert dry.exit_code == 0, dry.stderr
    assert "Fix:" not in refused()  # Without effects, it takes them away.
    assert load_revision(folder).effects == []


FORMATS = {
    "exact": {"size": "200x120"},
    "tall_fill": {"aspect": "9:16", "long_edge": "source", "mode": "fill"},
    "tall_fit": {"aspect": "9:16", "long_edge": "source", "mode": "fit"},
}


@pytest.fixture
def formats_folder(tmp_path, monkeypatch, small_trip):
    folder = open_folder(shutil.copytree(small_trip, tmp_path / "Trip"))
    base = {name: {"fps": 30, "bitrate_mbps": 1, "max_upscale": 1} for name in FORMATS}
    formats = {name: {**base[name], **FORMATS[name]} for name in FORMATS}
    FolderSettings(presets={**SMALL, "formats": formats}).save(
        folder.state / "folder.json"
    )
    cut(folder, {"look": {"preset": None}, "framing": {"default_mode": "fit"}})
    pmag("proxies")
    monkeypatch.setattr(
        "pocketmagpie.song.find_beats", lambda samples: ([0.5, 1, 1.5], [0.5])
    )
    pmag("song", CLICKS)
    return folder


def picture_size(path):
    probe = ["-show_entries", "stream=width,height", "-of", "csv=p=0:s=x"]
    return (
        run_tool("ffprobe", "-select_streams", "v:0", *probe, Path(path))
        .decode()
        .strip()
    )


def test_sizes_are_shown_before_rendering(formats_folder):
    cut(formats_folder, {"formats": list(FORMATS), "framing": {"default_mode": "fit"}})
    planned = {size["format"]: size for size in pmag("sizes", "--final")["sizes"]}
    assert [(planned[name]["width"], planned[name]["height"]) for name in FORMATS] == [
        (200, 120),
        (60, 108),
        (108, 192),
    ]
    assert [planned[name]["mode"] for name in FORMATS] == ["fit", "fill", "fit"]
    assert all(
        size["upscale"] <= 1 for name, size in planned.items() if name != "exact"
    )


def test_a_format_makes_the_size_it_says_and_follows_its_own_mode(formats_folder):
    cut(formats_folder, {"formats": list(FORMATS), "framing": {"default_mode": "fit"}})
    files = pmag("render", "--final")["files"]
    sizes = {Path(path).name.split("-")[1]: picture_size(path) for path in files}
    assert sizes == {"exact": "200x120", "tall_fill": "60x108", "tall_fit": "108x192"}

    def rows(name):
        [path] = [path for path in files if f"-{name}-" in path]
        raw = run_tool("ffmpeg", "-i", Path(path), "-pix_fmt", "gray", "-f", "rawvideo")
        width, height = map(int, sizes[name].split("x"))
        return np.frombuffer(raw, np.uint8).reshape(-1, height, width)[30].mean(axis=1)

    fitted, filled = rows("tall_fit"), rows("tall_fill")
    assert filled.min() > 20
    shown = np.flatnonzero(fitted > 20)
    assert fitted[:30].max() < 5 and fitted[-30:].max() < 5
    unstretched_height = 108 * 108 / 192
    assert shown.max() - shown.min() + 1 == pytest.approx(unstretched_height, abs=3)


SQUARE_SIZE, SQUARE_SPEED, SOURCE_WIDTH, SOURCE_HEIGHT = 30, 80, 320, 180


@pytest.fixture
def moving_square(tmp_path, monkeypatch):
    made = tmp_path / "Walk"
    made.mkdir()
    moving = f"overlay=x='t*{SQUARE_SPEED}':y=75"
    ffmpeg(
        *("-f", "lavfi", "-i", f"color=c=gray:s={SOURCE_WIDTH}x{SOURCE_HEIGHT}:r=30:d=3"),
        *("-f", "lavfi", "-i", f"color=c=white:s={SQUARE_SIZE}x{SQUARE_SIZE}:r=30:d=3"),
        *("-filter_complex", moving, "-pix_fmt", "yuv420p", made / "walk.mp4"),
    )  # fmt: skip
    folder = open_folder(made)
    scan(folder)
    FolderSettings(presets=SMALL).save(folder.state / "folder.json")
    [file] = library(folder).files
    seconds = [
        [
            {
                "kind": "person",
                "box": [
                    (SQUARE_SPEED * (second + 0.5)) / SOURCE_WIDTH,
                    75 / SOURCE_HEIGHT,
                    SQUARE_SIZE / SOURCE_WIDTH,
                    SQUARE_SIZE / SOURCE_HEIGHT,
                ],
            }
        ]
        for second in range(3)
    ]
    shots = {"shots": [], "lengths": {file.id: 3}, "subjects": {file.id: seconds}}
    place = folder.analysis
    place.mkdir(parents=True, exist_ok=True)
    (place / "shots.json").write_text(json.dumps(shots))
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    pmag("proxies")
    pmag("song", CLICKS)
    pmag("set", "look.preset=null", "formats=reels_vertical")
    return folder


def square_columns(follow, folder, *more):
    pmag(
        "set",
        f"framing.follow={follow}",
        "framing.follow_smoothing=0",
        "framing.follow_speed=0.25",
        *more,
    )
    pmag("build", json.dumps({"clips": [{"clip": "c001", "in": 0.5, "until": 2}]}))
    return shown_columns()


def shown_frames():
    [video] = pmag("render", "--draft")["files"]
    wide, high = map(int, picture_size(video).split("x"))
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "gray", "-f", "rawvideo")
    return wide, np.frombuffer(raw, np.uint8).reshape(-1, high, wide)


def bright_columns(frame, level=200):
    return np.flatnonzero((frame > level).any(axis=0))


def shown_columns():
    wide, frames = shown_frames()
    first, last = (bright_columns(frame) for frame in frames[[0, -1]])
    return wide, first, last


def test_a_following_crop_moves_smoothly_through_a_transition(moving_square):
    pmag("set", "framing.follow=true", "framing.follow_smoothing=0")
    plan = [
        {
            "clip": "c001",
            "in": 0.5,
            "until": 1,
            "then": {"transition": "mix", "length": 0.3},
        },
        {"clip": "c001", "in": 1.5, "until": 2},
    ]
    pmag("build", json.dumps({"clips": plan}))
    wide, frames = shown_frames()
    centres = [bright_columns(frame, 100).mean() for frame in frames]
    assert all(abs(centre - wide / 2) < wide * 0.2 for centre in centres)
    assert max(abs(np.diff(centres))) < wide * 0.05


def test_a_following_crop_keeps_a_moving_subject_in_the_middle(moving_square):
    wide, first, last = square_columns("true", moving_square)
    assert len(first) and len(last)
    assert abs(first.mean() - wide / 2) < wide * 0.15
    assert abs(last.mean() - wide / 2) < wide * 0.15
    plain = square_columns("false", moving_square)
    assert len(plain[1]) == 0 or abs(plain[1].mean() - wide / 2) > wide * 0.3


def test_a_reversed_shot_follows_its_subject_in_every_piece(moving_square, monkeypatch):
    monkeypatch.setattr(render, "REVERSED_PIECE_FRAMES", 20)
    pmag(
        "set",
        "framing.follow=true",
        "framing.follow_smoothing=0",
        "framing.follow_speed=0.25",
    )
    plan = {"clips": [{"clip": "c001", "in": 0.5, "until": 2, "reverse": True}]}
    pmag("build", json.dumps(plan))
    wide, frames = shown_frames()
    assert len(frames) > 2 * 20
    centres = [bright_columns(frame).mean() for frame in frames]
    assert all(abs(centre - wide / 2) < wide * 0.2 for centre in centres)
    pmag("set", "framing.follow=false")
    pmag("build", json.dumps(plan))
    _, plain = shown_frames()
    seen = [bright_columns(frame) for frame in plain]
    assert any(
        len(each) == 0 or abs(each.mean() - wide / 2) > wide * 0.2 for each in seen
    )
    seen = [each.mean() for each in seen if len(each)]
    assert len(seen) > 1
    assert seen[0] > seen[-1]


def inset_columns(folder, **more):
    pmag("set", "framing.follow=true", "framing.follow_smoothing=0")
    pmag("set", "framing.follow_speed=0.25")
    base = {"clip": "c001", "in": 0, "until": 2}
    inset = {
        "clip": "c001",
        "in": 0.5,
        "from": 0,
        "to": 1.5,
        "box": {"x": 0.2, "y": 0.5, "width": 0.3, "height": 1},
        **more,
    }
    pmag("build", json.dumps({"clips": [base], "insets": [inset]}))
    wide, frames = shown_frames()
    box_left, box_right = round(wide * 0.05), round(wide * 0.35)
    return wide, [
        bright_columns(frames[number][:, box_left:box_right]) + box_left
        for number in (0, 44)
    ]


@pytest.mark.parametrize("reverse", [False, True])
def test_an_inset_follows_its_subject_inside_its_box(moving_square, reverse):
    wide, shown = inset_columns(moving_square, reverse=reverse)
    middle = wide * 0.2
    assert all(len(columns) for columns in shown)
    assert all(abs(columns.mean() - middle) < wide * 0.05 for columns in shown)


def test_an_inset_with_a_hand_set_crop_does_not_follow(moving_square):
    crops = {"reels_vertical": {"x": 0.9}}
    _, shown = inset_columns(moving_square, crops=crops)
    assert all(len(columns) == 0 for columns in shown)


def test_a_frozen_shot_and_a_frozen_inset_get_no_follow_path(monkeypatch):
    monkeypatch.setattr(render, "follow_path", lambda *args, **more: "a path")
    track = [TrackPoint(at=n + 0.5, box=(n * 0.2, 0.4, 0.1, 0.2)) for n in range(3)]
    clip = Clip(slot=1, shot="s", file="f", **{"in": 0}, out=3, why="", track=track)
    inset = Inset(
        shot="s",
        file="f",
        **{"in": 0, "from": 0},
        out=3,
        to=3,
        box=InsetBox(width=0.5, height=0.5),
        track=track,
    )
    file = SimpleNamespace(video=object())
    cut = SimpleNamespace(settings=ProjectSettings())

    def followed(shown, freeze):
        shown = shown.model_copy(update={"freeze": freeze})
        return render.followed(shown, file, 9 / 16, None, "fill", cut)

    for shown in (clip, inset):
        assert followed(shown, False) == "a path"
        assert followed(shown, True) == ()


def test_a_following_crop_leaves_a_hand_set_crop_and_a_whole_picture_alone(
    moving_square,
):
    square_columns("true", moving_square)
    pmag("edit", "crop", 1, "--format", "reels_vertical", "--x", 0.5)
    wide, first, _ = shown_columns()
    assert len(first) == 0 or abs(first.mean() - wide / 2) > wide * 0.3
    pmag("edit", "crop", 1, "--format", "reels_vertical")
    pmag("set", "framing.default_mode=fit")
    wide, first, last = shown_columns()
    assert first.mean() < wide * 0.3
    assert last.mean() > wide * 0.6


def test_the_moving_corner_is_timed_from_the_start_of_the_segment_in_the_reel(
    tmp_path,
):
    ramp = "color=s=256x16:r=30:d=2,format=gray,geq=lum='X'"
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        ramp,
        "-c:v",
        "ffv1",
        "-pix_fmt",
        "gray",
        tmp_path / "ramp.mkv",
    )
    path = (FollowPoint(0.0, 0.1, 0.2), FollowPoint(1.0, 0.5, 0.2))
    across, down = compose.follow_corner(path, 15, 30)
    crop = f"crop=iw*0.25:ih*0.5:'{across}':'{down}',format=gray"
    ffmpeg("-i", tmp_path / "ramp.mkv", "-vf", crop, "-f", "rawvideo", tmp_path / "out")
    frames = np.fromfile(tmp_path / "out", np.uint8).reshape(-1, 8, 64)
    left = frames[:, 0, 0].astype(float)
    assert left[0] == pytest.approx(0.3 * 256, abs=3)
    assert left[-1] == pytest.approx(0.5 * 256, abs=3)
    assert list(left) == sorted(left)


@pytest.mark.parametrize(
    ("reads_from_files", "option"),
    [(True, "-/filter:v"), (False, "-filter_script:v")],
)
def test_a_long_filter_chain_of_a_shot_stays_text_until_ffmpeg_gets_it_in_a_file(
    folder, monkeypatch, reads_from_files, option
):
    monkeypatch.setattr(
        render, "ffmpeg_reads_options_from_files", lambda: reads_from_files
    )
    file = next(f for f in library(folder).files if f.path == "a.mp4")
    keys = [Key(at=0, value=1), Key(at=100, value=2)]
    args = (folder, file, SQUARE, (64, 64), 30, Look(), False)

    long = render._filters(*args, Playback(keys), (0, 2500))
    assert long[-2] == "-vf"
    assert len(long[-1]) > 100_000
    given = render.with_long_filters_in_files(folder, long)
    script = Path(given[-1])
    assert given[:-2] == long[:-2]
    assert given[-2] == option
    assert script.is_relative_to(folder.state / "cache")
    assert script.read_text() == long[-1]
    assert render.with_long_filters_in_files(folder, long) == given


@pytest.mark.parametrize(
    ("reads_from_files", "option"),
    [(True, "-/filter_complex"), (False, "-filter_complex_script")],
)
def test_a_long_whole_graph_goes_in_a_script(
    tmp_path, monkeypatch, reads_from_files, option
):
    monkeypatch.setattr(
        render, "ffmpeg_reads_options_from_files", lambda: reads_from_files
    )
    graph = long_chain("[0:v]", "[v]")
    given, script = render.with_long_filters_in_files(
        open_folder(tmp_path), ["-filter_complex", graph]
    )
    assert given == option
    assert Path(script).read_text() == graph


def test_a_short_filter_chain_does_not_ask_for_the_version_of_ffmpeg(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(render, "ffmpeg_reads_options_from_files", pytest.fail)
    options = ["-vf", "null", "-filter_complex", "null"]
    assert render.with_long_filters_in_files(open_folder(tmp_path), options) == options


def long_chain(start="", end=""):
    padding = "x" * 1000
    fillers = [
        f"null@{n}{padding}" for n in range(render.LONGEST_INLINE_FILTERS // 1000)
    ]
    return start + ",".join(["negate", *fillers]) + end


@pytest.mark.parametrize("whole", [False, True])
def test_the_installed_ffmpeg_renders_a_long_filter_chain(tmp_path, whole):
    clip = Path(__file__).parent / "synthetic/landscape.mp4"
    ends = ("[0:v]", "[v]") if whole else ("", "")
    chain = long_chain(*ends)
    assert len(chain) > render.LONGEST_INLINE_FILTERS

    def rendered(filters):
        inline = ["-filter_complex" if whole else "-vf", filters]
        options = render.with_long_filters_in_files(open_folder(tmp_path), inline)
        mapped = ["-map", "[v]"] if whole else []
        raw = ["-frames:v", "3", "-pix_fmt", "gray", "-f", "rawvideo"]
        return run_tool("ffmpeg", "-i", clip, *mapped, *options, *raw)

    assert rendered(chain) == rendered("negate".join(ends))


def test_a_filter_script_that_fails_to_be_written_leaves_nothing(folder, monkeypatch):
    def full(descriptor):
        raise OSError("disk full")

    monkeypatch.setattr("pocketmagpie.state.os.fsync", full)
    with pytest.raises(OSError, match="disk full"):
        render._filters_file(folder, "null")
    assert not list((folder.state / "cache/filters").iterdir())


def picture_that_stays(made):
    levels = "color=s=64x64:r=30:d=1,format=gray,geq=lum='8*N'"
    stays = "duration='if(eq(N,29),5/TB,DURATION)'"
    ffmpeg("-f", "lavfi", "-i", levels, "-bf", "0", "-bsf:v", f"setts={stays}", made)
    return made


def test_only_one_render_of_a_folder_makes_pictures_at_a_time(tmp_path, monkeypatch):
    folder = open_folder(tmp_path)
    lock = folder.state / "stamps/making-pictures.lock"
    seen = []
    monkeypatch.setattr(
        render, "_play_or_from_the_start", lambda *_: seen.append(is_locked(lock))
    )
    for options in (["-vf", timing.MAKING_FILTER], ["-vf", "negate"]):
        render._play(folder, run_tool, [], options)
    assert seen == [True, False]


def test_a_long_chain_shows_the_same_last_picture_that_stays_as_a_short_one(tmp_path):
    clip = picture_that_stays(tmp_path / "stays.mp4")
    folder = open_folder(tmp_path)

    def shown(filters):
        output = folder.state / "shown.mkv"
        output.unlink(missing_ok=True)
        output.parent.mkdir(exist_ok=True)
        render._play(
            folder,
            partial(run_tool, "ffmpeg", output=output, folder=folder.state),
            [(clip, "3.000000", 1)],
            ["-vf", f"fps=30:start_time=0,{filters}", "-frames:v", "3", "-c:v", "ffv1"],
        )
        return run_tool("ffmpeg", "-i", output, "-pix_fmt", "gray", "-f", "rawvideo")

    short = shown("negate")
    assert shown(long_chain()) == short
    assert np.frombuffer(short, np.uint8).mean() < 50


def frame_means(folder):
    [video] = pmag("render", "--draft")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "gray", "-f", "rawvideo")
    return video, np.frombuffer(raw, np.uint8).reshape(33, -1).mean(axis=1)


def test_a_move_is_drawn_inside_its_shot_and_leaves_other_shots_alone(
    folder, monkeypatch
):
    build_two_shots(folder, monkeypatch)
    plain_video, plain = frame_means(folder)
    shrink = [{"at": 0.5, "value": 1}, {"at": 0.8, "value": 0.5, "ease": "hold"}]
    move = {"move": "frame", "settings": {"zoom": shrink}}
    plan = [
        {"clip": "c001", "in": 1, "until": 0.5},
        {"clip": "c002", "in": 0.5, "until": 1.1, "moves": [move]},
    ]
    warned = pmag("build", json.dumps({"clips": plan}))["warnings"]
    assert warned and "from 0.80 to 1.10 s" in warned[0]
    moved_video, moved = frame_means(folder)
    assert moved_video != plain_video
    assert moved.shape == plain.shape
    assert (moved[:15] == plain[:15]).all()
    assert abs(moved[15:24] - plain[15:24]).max() <= 1
    assert moved[24:].mean() < plain[24:].mean() * 0.8


def test_a_frame_after_the_end_of_a_short_clip_is_read_from_the_start(monkeypatch):
    calls = []

    def fake(*args):
        calls.append(args)
        return b"" if len(calls) == 1 else bytes(2 * 3 * 3)

    monkeypatch.setattr(sheets, "run_tool", fake)
    picture = sheets.first_frame(Path("v.mp4"), 1.5, ["-vf", "x"], (3, 2))
    assert picture.shape == (2, 3, 3)
    assert calls[0][:4] == ("ffmpeg", "-ss", "1.500000", "-i")
    assert calls[1][:3] == ("ffmpeg", "-i", Path("v.mp4"))
    assert "-ss" not in calls[1]


def test_a_stalled_shot_is_not_tried_again_from_the_start_of_its_file(tmp_path):
    calls = []

    def stuck(*args):
        calls.append(args)
        raise Stalled("stuck")

    with pytest.raises(Stalled):
        render._play(open_folder(tmp_path), stuck, [(tmp_path / "a.mp4", "1", 1)], [])
    assert len(calls) == 1


def test_a_keyed_speed_shot_keeps_ffmpegs_own_error(tmp_path):
    calls = []

    def broken(*args):
        calls.append(args)
        raise ToolError("ffmpeg's own reason")

    keyed = [Key(at=0, value=1), Key(at=1, value=2)]
    with pytest.raises(ToolError, match="ffmpeg's own reason"):
        render._play(
            open_folder(tmp_path), broken, [(tmp_path / "a.mp4", "1", keyed)], []
        )
    assert len(calls) == 1


def test_shots_and_joining_may_be_slow_and_a_stalled_join_keeps_the_shots(
    folder, monkeypatch
):
    build_two_shots(folder, monkeypatch)
    calls = []

    def stuck_at_the_join(*args, **options):
        calls.append(options)
        if "join" in options:
            raise Stalled("stuck")
        return run_tool(*args, **options)

    monkeypatch.setattr(render, "run_tool", stuck_at_the_join)
    cut = load_revision(folder)
    with pytest.raises(Stalled):
        render.render_cut(folder, cut, "reels_vertical", final=False)
    assert len(calls) == 3
    assert all(options.get("while_working") for options in calls)


def test_the_grade_sheet_pairs_each_clip_with_its_ungraded_self(folder, monkeypatch):
    pmag("edit", "grade", "--clip", 2, "--exposure", 0.5)
    pmag("edit", "grade", "--contrast", 0.2)
    pmag("edit", "look", "muted_film")
    seen, looks, laid = [], [], {}

    def fake_frame(folder, cut, planned, clip, file, size):
        seen.append((cut.settings.grade, clip.grade))
        looks.append(cut.settings.look.preset)
        return np.zeros((size[1], size[0], 3), np.uint8)

    def fake_cells(cells, columns, box):
        laid.update(cells=cells, columns=columns, box=box)
        return np.zeros((1, 1, 3), np.uint8)

    monkeypatch.setattr(sheets, "clip_frame", fake_frame)
    monkeypatch.setattr(sheets, "_cells", fake_cells)
    cut = load_revision(folder)
    [planned, *_] = planned_sizes(folder, final=False)
    sheets._graded_cells(folder, cut, planned)
    columns, cells = laid["columns"], laid["cells"]
    count = len(cut.clips)
    assert columns == min(GRADE_COLUMNS, count)
    assert len(cells) % columns == 0
    captions = [caption for caption, _ in cells]
    assert captions[0] == "1 before"
    assert captions[columns] == "1 after"
    shown = [caption for caption in captions if caption]
    assert len(shown) == 2 * count
    assert f"{count} after" in shown
    pictures = [picture for caption, picture in cells if not caption]
    assert all(
        picture.shape == (laid["box"][1], laid["box"][0], 3) for picture in pictures
    )
    neutral = (Grade(), Grade())
    graded = [pair for pair in seen if pair != neutral]
    assert len(seen) == 2 * count
    assert seen.count(neutral) == count
    assert (cut.settings.grade, cut.clips[1].grade) in graded
    assert (cut.settings.grade, Grade()) in graded
    assert looks.count(None) == count
    assert looks.count(cut.settings.look.preset) == count


def test_a_window_follows_its_subject_as_the_shot_does(moving_square):
    pmag("set", "framing.follow=true", "framing.follow_smoothing=0")
    pmag("set", "framing.follow_speed=0.25")
    shot = {"clip": "c001", "in": 0.5, "until": 2}
    pmag("build", json.dumps({"clips": [shot]}))
    _, plain = shown_frames()
    window = {
        "clip": "c001",
        "in": 0.7,
        "from": 0.2,
        "to": 1.2,
        "window": True,
        "box": {"x": 0.5, "y": 0.5, "width": 0.9, "height": 0.3},
    }
    pmag("build", json.dumps({"clips": [shot], "insets": [window]}))
    wide, framed = shown_frames()
    for number in (15, 30):
        assert (
            abs(
                bright_columns(framed[number]).mean()
                - bright_columns(plain[number]).mean()
            )
            < wide * 0.02
        )


FRAME, PICTURE = (200, 120), (60, 100)
SOURCE = (
    f"color=c=0x6090c0:s={PICTURE[0]}x{PICTURE[1]}:r=30:d=1,"
    "drawbox=x=20:y=30:w=20:h=40:color=red:t=fill,format=yuv420p"
)
AS_RGB = f"format=gbrp,{compose.RGB},"
MIDDLE_OF_THE_FIRST_SHOT = 5
NEAR_THE_END = -3


def raw_frame(graph, *, inputs=1):
    sources = [part for _ in range(inputs) for part in ("-f", "lavfi", "-i", SOURCE)]
    options = ["-filter_complex" if inputs > 1 else "-vf", graph]
    command = [find_tool("ffmpeg"), "-v", "error", *sources, *options]
    command += ["-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    return subprocess.run(command, capture_output=True, check=True).stdout


def padded_frame(graph):
    return np.frombuffer(raw_frame(graph), np.uint8).reshape(FRAME[::-1])


def fitted_middle(frame):
    left, top = (FRAME[0] - PICTURE[0]) // 2, (FRAME[1] - PICTURE[1]) // 2
    return frame[top : top + PICTURE[1], left : left + PICTURE[0]]


def fitted_in_rgb(behind, label=""):
    return compose.fitted(FRAME, compose.Surround(behind), label=label)


def fitted_in_the_output_format(behind):
    return compose.converted_and_fitted(FRAME, compose.Surround(behind))


def blurred_contrast(blur):
    frame = np.frombuffer(raw_frame(compose._blurred_copy(FRAME, blur)), np.uint8)
    middle_row = frame.reshape(FRAME[::-1])[FRAME[1] // 2].astype(int)
    return middle_row[: FRAME[0] // 8].mean() - middle_row[FRAME[0] // 2]


def test_a_stronger_blur_behind_shows_less_of_the_picture():
    assert blurred_contrast(0.02) > blurred_contrast(0.2) > 0


def test_black_is_padded_as_before():
    black = f"pad=200:120:{compose.EVEN_MIDDLE},{compose.HOLD_LAST}"
    assert fitted_in_rgb("black") == black


@pytest.mark.parametrize("behind", ["blur", "#00ff00"])
@pytest.mark.parametrize("fit", [fitted_in_rgb, fitted_in_the_output_format])
def test_what_is_behind_a_picture_leaves_the_middle_as_it_was(fit, behind):
    black = padded_frame(AS_RGB + fit("black"))
    around = padded_frame(AS_RGB + fit(behind))
    assert np.abs(fitted_middle(around).astype(int) - fitted_middle(black)).max() <= 1


@pytest.mark.parametrize("fit", [fitted_in_rgb, fitted_in_the_output_format])
def test_a_blurred_copy_fills_the_sides(fit):
    blurred = padded_frame(AS_RGB + fit("blur"))
    assert blurred[:, :20].min() > 16 and blurred[:, -20:].min() > 16


def test_blurred_copies_in_one_graph_need_labels_of_their_own():
    each = [fitted_in_rgb("blur", f"{name}_") for name in "ab"]
    graph = f"[0:v]{AS_RGB}{each[0]}[x];[1:v]{AS_RGB}{each[1]}[y];[x][y]hstack"
    both = np.frombuffer(raw_frame(graph, inputs=2), np.uint8)
    both = both.reshape(FRAME[1], 2 * FRAME[0])
    first, second = both[:, : FRAME[0]], both[:, FRAME[0] :]
    assert first[:, :20].min() > 16 and second[:, :20].min() > 16
    assert (fitted_middle(first) == fitted_middle(second)).all()


def test_the_picture_of_an_hdr_clip_is_the_same_whatever_is_behind_it(folder):
    shutil.copy(CLICKS.parent / "portrait_hlg.mov", folder.root)
    pipeline.scan(folder)
    hdr = next(f for f in library(folder).files if f.path == "portrait_hlg.mov")
    frame = (320, 180)
    middle = (slice(10, 170), slice(130, 190))

    def centre(behind):
        options = render._filters(
            folder,
            hdr,
            (0, 0, 1, 1),
            frame,
            30,
            Look(preset=None),
            True,
            Playback(1),
            (0, 0),
            surround=compose.Surround(behind),
        )
        picture = ["-i", folder.root / hdr.path, *options, "-frames:v", "1"]
        raw = run_tool("ffmpeg", *picture, "-pix_fmt", "gray", "-f", "rawvideo")
        return np.frombuffer(raw, np.uint8).reshape(frame[::-1]).astype(int)[middle]

    black = centre("black")
    for behind in ("blur", "#1a3b5c"):
        assert np.abs(centre(behind) - black).max() <= 1


def first_frames(path, count, size, pixels="gray"):
    raw = run_tool(
        "ffmpeg",
        *("-i", Path(path)),
        *("-frames:v", str(count)),
        *("-pix_fmt", pixels),
        *("-f", "rawvideo"),
    )
    shape = (-1, size[1], size[0], *([3] if pixels == "rgb24" else []))
    return np.frombuffer(raw, np.uint8).reshape(shape)


def exact_reel(folder, mode):
    cut(folder, {"look": {"preset": None}})
    pmag("set", "formats=exact", f"framing.default_mode={mode}")


@pytest.mark.parametrize(
    ("flags", "choose"),
    [
        (("--draft",), ("edit", "crop", 1, "--format", "exact", "--behind", "blur")),
        ((), ("set", "framing.behind=blur")),
    ],
)
def test_a_fitted_shot_keeps_its_picture_with_a_blurred_copy_behind_it(
    formats_folder, flags, choose
):
    exact_reel(formats_folder, "fit")

    def first_shot():
        [path] = pmag("render", *flags)["files"]
        wide, high = map(int, picture_size(path).split("x"))
        return first_frames(path, 10, (wide, high))[MIDDLE_OF_THE_FIRST_SHOT]

    def middle(frame):
        high, wide = frame.shape
        return frame[high // 3 : -high // 3, wide * 2 // 5 : wide * 3 // 5].astype(int)

    black = first_shot()
    pmag(*choose)
    blurred = first_shot()
    assert blurred[:, :40].min() > 5 and blurred[:, -40:].min() > 5
    assert np.abs(middle(blurred) - middle(black)).max() <= 1


def test_a_colour_behind_a_fitted_shot_is_the_colour_asked_for(formats_folder):
    colour = "#c04080"
    exact_reel(formats_folder, "fit")
    pmag("set", f"framing.behind={colour}")
    [path] = pmag("render", "--draft")["files"]
    bars = first_frames(path, 10, (512, 308), "rgb24")[MIDDLE_OF_THE_FIRST_SHOT]
    bars = bars[:, :40]
    asked = [int(colour[place : place + 2], 16) for place in (1, 3, 5)]
    assert np.abs(bars.reshape(-1, 3).mean(0) - asked).max() < 8


def test_a_clip_can_fit_in_a_reel_that_fills(formats_folder):
    exact_reel(formats_folder, "fill")
    pmag("edit", "crop", 1, "--format", "exact", "--mode", "fit")
    [path] = pmag("render", "--draft")["files"]
    frames = first_frames(path, 1000, (512, 308))
    fitted, filled = frames[MIDDLE_OF_THE_FIRST_SHOT], frames[NEAR_THE_END]
    assert fitted[:, :40].max() < 5 and fitted[:, -40:].max() < 5
    assert filled[:, :40].min() > 5 and filled[:, -40:].min() > 5


MARKS = {"left": "red", "right": "0x00ff00", "top": "blue", "bottom": "yellow"}
AROUND = "#ff00ff"
SHOWN = {
    "red": (255, 0, 0),
    "green": (0, 255, 0),
    "blue": (0, 0, 255),
    "yellow": (255, 255, 0),
    "magenta": (255, 0, 255),
    "black": (0, 0, 0),
    "gray": (128, 128, 128),
}
# A 180 x 320 draft of a picture that is 0.9 of the largest that fits.
SMALLER = {"wide": (8, 114, 170, 206), "four_by_three": (8, 98, 170, 220)}
CLIP_OF = {"wide": "c001", "four_by_three": "c002"}


def marked(path, wide, high):
    bars = ",".join(
        f"drawbox=x={x}:y={y}:w={w}:h={h}:color={MARKS[side]}:t=fill"
        for side, x, y, w, h in (
            ("top", 0, 0, wide, 16),
            ("bottom", 0, high - 16, wide, 16),
            ("left", 0, 16, 16, high - 32),
            ("right", wide - 16, 16, 16, high - 32),
        )
    )
    look = f"color=c=0x808080:s={wide}x{high}:r=30:d=3,format=rgb24,{bars}"
    ffmpeg("-f", "lavfi", "-i", look, "-pix_fmt", "yuv420p", path)


@pytest.fixture(scope="module")
def marked_trip(shared_template):
    def build(made):
        marked(made / "a_wide.mp4", 320, 180)
        marked(made / "b_four_by_three.mp4", 320, 240)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            folder = open_folder(made)
            scan(folder)
            FolderSettings(presets={"draft": {"long_edge": 320}}).save(
                folder.state / "folder.json"
            )
            make_proxies(folder)
            with pytest.MonkeyPatch.context() as beats:
                beats.setattr(
                    "pocketmagpie.song.find_beats", lambda samples: ([1], [1])
                )
                song_and_lengths(folder)

    return shared_template("render_marked", build)


@pytest.fixture
def marked_folder(tmp_path, marked_trip):
    folder = open_folder(shutil.copytree(marked_trip, tmp_path / "Trip"))
    pmag("set", "framing.default_mode=fit")
    return folder


def built(*clips, **more):
    pmag("build", json.dumps({"clips": list(clips), **more}))
    [video] = pmag("render", "--draft")["files"]
    return first_frames(video, 1000, (180, 320), "rgb24").astype(int)


def a_marked_shot(shape, **more):
    return {"clip": CLIP_OF[shape], "in": 0, "until": 1, **more}


def colour_of(frame, x, y):
    pixel = frame[y, x]
    return min(SHOWN, key=lambda name: np.abs(pixel - SHOWN[name]).sum())


def sides(frame, box, inwards):
    left, top, right, bottom = box
    middle, centre = (top + bottom) // 2, (left + right) // 2
    return [
        colour_of(frame, left + inwards, middle),
        colour_of(frame, right - 1 - inwards, middle),
        colour_of(frame, centre, top + inwards),
        colour_of(frame, centre, bottom - 1 - inwards),
    ]


MARKED_SIDES = ["red", "green", "blue", "yellow"]


@pytest.mark.parametrize(
    ("shape", "behind", "effect"),
    [
        ("wide", "black", False),
        ("four_by_three", AROUND, False),
        ("wide", "blur", False),
        ("four_by_three", "black", True),
        ("wide", "blur", True),
    ],
)
def test_a_smaller_fitted_shot_keeps_the_whole_picture(
    marked_folder, shape, behind, effect
):
    pmag("set", "framing.fit_scale=0.9", f"framing.behind={behind}")
    tone = {"effect": "tone", "from": 0, "to": 1, "settings": {"exposure": -0.1}}
    frame = built(a_marked_shot(shape), effects=[tone] if effect else [])[5]
    box = SMALLER[shape]
    assert sides(frame, box, 3) == MARKED_SIDES
    around = sides(frame, box, -4)
    if behind == "blur":
        assert not set(around) & {*MARKED_SIDES, "black"}
    else:
        assert around == ["magenta" if behind == AROUND else "black"] * 4


@pytest.mark.parametrize(("behind", "effect"), [("black", False), (AROUND, True)])
def test_round_corners_show_what_is_around_and_keep_the_middle_of_each_side(
    marked_folder, behind, effect
):
    around = "magenta" if behind == AROUND else "black"
    pmag(
        "set",
        "framing.fit_scale=0.9",
        "framing.fit_round=0.6",
        f"framing.behind={behind}",
    )
    tone = {"effect": "tone", "from": 0, "to": 1, "settings": {"exposure": -0.1}}
    frames = built(a_marked_shot("wide"), effects=[tone] if effect else [])
    assert len(frames) == 30
    left, top, right, bottom = SMALLER["wide"]
    corners = [
        colour_of(frames[5], x, y)
        for x in (left + 2, right - 3)
        for y in (top + 2, bottom - 3)
    ]
    assert corners == [around] * 4
    assert sides(frames[5], SMALLER["wide"], 3) == MARKED_SIDES


def test_a_soft_edge_fades_inwards(marked_folder):
    pmag("set", "framing.fit_scale=0.9", f"framing.behind={AROUND}")
    hard = built(a_marked_shot("wide"))[5]
    pmag("set", "framing.fit_soft=0.02")
    soft = built(a_marked_shot("wide"))[5]
    left, top, _, bottom = SMALLER["wide"]
    middle = (top + bottom) // 2
    assert np.abs(soft[middle, left - 2] - hard[middle, left - 2]).max() <= 6
    assert soft[middle, left][2] > hard[middle, left][2] + 80
    assert np.abs(soft[middle, left + 9] - hard[middle, left + 9]).max() <= 6


def test_the_middle_of_a_small_picture_stays_clear_under_the_widest_soft_edge(
    marked_folder,
):
    pmag(
        "set",
        "framing.fit_scale=0.1",
        "framing.fit_soft=0.05",
        f"framing.behind={AROUND}",
    )
    frame = built(a_marked_shot("wide"))[5]
    assert colour_of(frame, 90, 160) == "gray"


def test_the_enlargement_counts_the_smaller_picture(marked_folder):
    pmag("build", json.dumps({"clips": [a_marked_shot("wide")]}))
    [whole] = planned_sizes(marked_folder, final=True)
    pmag("set", "framing.fit_scale=0.5")
    [smaller] = planned_sizes(marked_folder, final=True)
    assert (smaller.width, smaller.height) == (whole.width, whole.height)
    assert smaller.upscale == pytest.approx(whole.upscale / 2, rel=0.01)


def test_a_transition_between_fitted_shots_keeps_their_place(marked_folder):
    pmag(
        "set",
        "framing.fit_scale=0.9",
        "framing.fit_round=0.6",
        f"framing.behind={AROUND}",
    )
    mix = {"then": {"transition": "mix", "length": 0.4}}
    frames = built(
        a_marked_shot("wide", **mix), a_marked_shot("wide", **{"in": 1, "until": 2})
    )
    left, top, _, _ = SMALLER["wide"]
    assert len(frames) == 60
    for number in (27, 30, 33):
        assert sides(frames[number], SMALLER["wide"], 3) == MARKED_SIDES, number
        assert sides(frames[number], SMALLER["wide"], -4) == ["magenta"] * 4, number
        assert colour_of(frames[number], left + 2, top + 2) == "magenta", number


def test_a_filled_shot_and_a_plain_inset_are_not_framed(marked_folder):
    pmag("set", "framing.default_mode=fill", f"framing.behind={AROUND}")
    inset = {
        "clip": "c002",
        "in": 0,
        "from": 0.1,
        "to": 0.4,
        "box": {"x": 0.5, "y": 0.3, "width": 0.5, "height": 0.2},
        "crops": {"reels_vertical": {"mode": "fit"}},
    }
    plain = built(a_marked_shot("wide"), insets=[inset])
    pmag(
        "set",
        "framing.fit_scale=0.5",
        "framing.fit_round=1",
        "framing.fit_soft=0.02",
    )
    assert (built(a_marked_shot("wide"), insets=[inset]) == plain).all()


def test_the_scopes_of_a_clip_leave_out_how_it_is_framed(marked_folder):
    built(a_marked_shot("wide"))
    plain = pmag("scopes")
    pmag(
        "set",
        "framing.fit_scale=0.5",
        "framing.fit_round=1",
        f"framing.behind={AROUND}",
    )
    assert pmag("scopes")["clips"] == plain["clips"]


def test_the_mask_of_a_zone_lands_on_the_smaller_picture(marked_folder):
    pmag("set", "framing.fit_scale=0.5")
    pmag("build", json.dumps({"clips": [a_marked_shot("wide")]}))
    cut = load_revision(marked_folder)
    [clip] = cut.clips
    [file] = [each for each in library(marked_folder).files if each.clip == "c001"]
    [planned, *_] = planned_sizes(marked_folder, final=False)
    cell = sheets._mask(marked_folder, cut, planned, clip, file, (180, 320), 0.2)
    rows, columns = np.nonzero(cell.framed.any(axis=2))
    assert columns.min() == 45 and 130 < columns.max() < 135
    assert rows.max() + 1 - rows.min() == 50


def test_a_render_without_ffprobe_stops_before_any_work(monkeypatch):
    monkeypatch.setattr(
        "pocketmagpie.tools.find_tool",
        lambda name: None if name == "ffprobe" else "/bin/ffmpeg",
    )
    with pytest.raises(UserError, match=r"ffprobe is missing\. Fix: just setup"):
        render.render_cut(None, SimpleNamespace(effects=[]), "x", final=False)


def test_a_render_with_text_checks_the_text_tools_before_any_work(monkeypatch):
    monkeypatch.setattr("pocketmagpie.tools.find_tool", lambda name: f"/bin/{name}")

    def no_node():
        raise UserError("node is missing")

    monkeypatch.setattr(render.text_engine, "tools", no_node)
    with pytest.raises(UserError, match="node is missing"):
        render.render_cut(
            None,
            SimpleNamespace(effects=[SimpleNamespace(effect="text")]),
            "x",
            final=False,
        )


def a_collage_cell(**more):
    shown = collage.Collage.model_validate(
        {"from": 0, "to": 2, "columns": 3, "rows": 2, "gap": 0, "cells": []}
    )
    cell = collage.Cell.model_validate(
        {
            "shot": "c1",
            "file": "f1",
            "in": 3,
            "out": 5,
            "column": 3,
            "row": 2,
            "lands": 0.5,
            **more,
        }
    )
    return shown, cell


def a_shoot_for_cells(monkeypatch, tmp_path, final, proxy_share=0.1):
    file = a_video_file()
    seen = {}

    def prepare(
        folder, file, part, size, fps, look, final, playback, span, gamma, **more
    ):
        seen["prepare"] = SimpleNamespace(
            size=size,
            fps=fps,
            look=look,
            final=final,
            playback=playback,
            span=span,
            gamma=gamma,
            more=more,
        )
        return "PREPARED", []

    def make(folder, fed, options, versions, from_original, timeout):
        seen["make"] = (fed, options, versions, from_original, timeout)
        return Path("made.mp4")

    monkeypatch.setattr("pocketmagpie.flicker.mean_of_pictures", lambda *_: None)
    monkeypatch.setattr(compose, "prepare", prepare)
    monkeypatch.setattr(render, "_make_fed_segment", make)
    monkeypatch.setattr(
        render.Shoot,
        "_proxy",
        lambda self, file: collage.Proxy(proxy_share, proxy_share, True, False),
    )
    cut = SimpleNamespace(
        settings=SimpleNamespace(
            grade=Grade(),
            look=Look(),
            framing=SimpleNamespace(behind="black", behind_blur=0.1),
        )
    )
    folder = SimpleNamespace(state=tmp_path)
    style = SimpleNamespace(fps=30.0)
    shoot = render.Shoot(
        folder,
        cut,
        "reels_vertical",
        style,
        (300, 200),
        "fill",
        final,
        tmp_path,
        {"f1": file},
        8.0,
        [],
        [],
        [],
    )
    return shoot, seen


@pytest.mark.parametrize(
    ("columns", "rows", "column", "row", "size"),
    [(3, 2, 3, 2, (100, 100)), (4, 3, 1, 1, (76, 68))],
    ids=["even", "odd"],
)
def test_a_collage_cell_is_made_at_its_even_size_for_the_frames_it_shows(
    monkeypatch, tmp_path, columns, rows, column, row, size
):
    shoot, seen = a_shoot_for_cells(monkeypatch, tmp_path, final=False)
    shown, cell = a_collage_cell(speed=2, column=column, row=row)
    shown = shown.model_copy(update={"columns": columns, "rows": rows})
    assert shoot.cell(shown, cell) == Path("made.mp4")
    prepared = seen["prepare"]
    assert prepared.size == size
    assert prepared.fps == 30.0 and prepared.look == Look()
    assert prepared.final is False
    assert prepared.playback == Playback(2, freeze=False)
    assert prepared.span == (0, 45) and prepared.gamma is None
    assert prepared.more == {"grading": ""}
    fed, options, versions, from_original, timeout = seen["make"]
    assert fed[0].in_ == 3 and fed[0].offset == 0 and fed[0].speed == 2
    assert options[:2] == ["-map", "0:V:0"] and "-an" in options
    assert options[options.index("-frames:v") + 1] == "45"
    assert options[options.index("-bf") + 1] == "0"
    assert options[options.index("-g") + 1] == "60"
    assert options[options.index("-b:v") + 1] == "8.0M"
    assert versions == {"collage": collage.VERSION}
    assert from_original is False
    assert timeout == 60 + 60 * 45 / 30


@pytest.mark.parametrize(
    ("final", "proxy_share", "from_original"),
    [(True, 0.1, False), (True, 0.05, True), (False, 0.05, False)],
)
def test_only_a_final_collage_cell_reads_the_original_when_the_proxy_is_too_small(
    monkeypatch, tmp_path, final, proxy_share, from_original
):
    shoot, seen = a_shoot_for_cells(monkeypatch, tmp_path, final, proxy_share)
    shown, cell = a_collage_cell(freeze=True, out=3)
    shoot.cell(shown, cell)
    assert seen["make"][3] is from_original
    assert seen["prepare"].final is from_original
    assert seen["prepare"].playback == Playback(1, freeze=True)


def test_a_render_waits_for_room_and_stops_when_memory_stays_short(folder, monkeypatch):
    def short(kind, settings):
        raise ShortOfMemory(SHORT_OF_MEMORY)

    monkeypatch.setattr("pocketmagpie.health.wait_for_room", short)
    with pytest.raises(ShortOfMemory):
        render.render(folder, final=False)
    assert not list(folder.output.glob("**/*.mp4"))


def test_a_final_render_waits_for_room_before_taking_any_lock(folder, monkeypatch):
    held = []

    def short(kind, settings):
        step = render.render_step(folder, final=True)
        held.append(is_locked(step.lock) or is_locked(step.stamps / "edit.lock"))
        raise ShortOfMemory(SHORT_OF_MEMORY)

    monkeypatch.setattr("pocketmagpie.health.wait_for_room", short)
    with pytest.raises(ShortOfMemory):
        render.render(folder, final=True, confirmed="anything")
    assert held == [False]
