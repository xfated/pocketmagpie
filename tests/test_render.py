import json
import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie import pipeline, render
from pocketmagpie.assemble import Clip, Head, Revision
from pocketmagpie.cli import app
from pocketmagpie.colour import FROM_709, to_rgb
from pocketmagpie.outings import (
    Entry,
    Look,
    Outing,
    Outings,
    OutingSettings,
    load_outings,
)
from pocketmagpie.presets import presets
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import File, Video, library
from pocketmagpie.state import Folder, FolderSettings, UserError, open_folder
from pocketmagpie.tools import find_tool, run_tool

CLICKS = Path(__file__).parent / "synthetic/clicks.flac"
SQUARE = (0, 0.21875, 1, 0.5625)  # Of a vertical clip.
cv2.setNumThreads(1)  # Its threads crash in the processes that mutmut forks.


def ffmpeg(*args):
    subprocess.run([find_tool("ffmpeg"), "-v", "error", *map(str, args)], check=True)


def make_trip(made, edge):
    """A scanned folder. In its two clips, every frame is one level brighter."""
    tall = f"color=s={edge * 9 // 16}x{edge}:r=30:d=3,format=gray,geq=lum='20+N'"
    ffmpeg("-f", "lavfi", "-i", tall, "-pix_fmt", "yuv420p", made / "a.mp4")
    # The sound starts half a second before the picture. The sides are white, and a
    # vertical reel doesn't show them.
    wide = f"color=s={edge}x{edge * 9 // 16}:r=60:d=2,format=gray"
    wide += f",geq=lum='if(lt(abs(X-{edge // 2}),{edge * 21 // 128}),100+N,255)'"
    sound = ["-f", "lavfi", "-i", "sine=d=2.5", "-pix_fmt", "yuv420p"]
    ffmpeg("-itsoffset", "0.5", "-f", "lavfi", "-i", wide, *sound, made / "b.mov")
    folder = Folder(made)
    pipeline.scan(folder)
    files = {file.path: file.id for file in library(folder).files}
    entries = [Entry(id=id, path=path) for path, id in files.items()]
    outing = Outing(id="day", label="", date="2027-03-04", files=entries)
    Outings(outings=[outing], ungrouped=[]).save(folder.state / "outings.json")
    pipeline.scan(folder)
    return made


@pytest.fixture(scope="module")
def trip(tmp_path_factory):
    """With proxies, which several tests need and one test must do without."""
    made = make_trip(tmp_path_factory.mktemp("Trip"), 640)
    with pytest.MonkeyPatch.context() as patch:  # Nothing of the person's own.
        patch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
        patch.setattr("pocketmagpie.presets.HARDWARE", False)
        folder = open_folder(made)
        [outing] = pipeline.load_outings(folder).outings
        make_proxies(folder, outing)
    return made


# Small pictures, because their size changes nothing about which frames are shown. Widths
# of 16 times a whole number keep the levels exact in every converter.
REEL = {"long_edge": 256, "max_upscale": 1.58}
SMALL = {"draft": {"long_edge": 512}, "formats": {"reels_vertical": REEL}}


@pytest.fixture(scope="module")
def small_trip(tmp_path_factory):
    made = make_trip(tmp_path_factory.mktemp("Small"), 192)
    FolderSettings(presets=SMALL).save(open_folder(made).state / "folder.json")
    return made


@pytest.fixture
def folder(tmp_path, monkeypatch, trip):
    folder = open_folder(shutil.copytree(trip, tmp_path / "Trip"))
    cut(folder, {"look": {"preset": None}})
    return folder


def cut(folder, settings):
    files = {file.path: file.id for file in library(folder).files}
    places = [("a.mp4", 1, 1.5), ("b.mov", 0.5, 1.25), ("a.mp4", 2.5, 3.1)]
    clips = [
        Clip(slot=n, shot=f"s{n}", file=files[path], **{"in": a}, out=b, why="")
        for n, (path, a, b) in enumerate(places, 1)
    ]
    clips[1].speed = 0.75
    head = Head(alternative="a", revision=1)
    edits = folder.state / "outings/day/edits"
    Revision(
        **head.model_dump(),
        parent=None,
        command="assemble",
        settings=OutingSettings.model_validate(settings),
        clips=clips,
    ).save(edits / "a/r0001.json")
    head.save(edits / "head.json")


def pmag(*args):
    result = CliRunner().invoke(app, [args[0], "day", *map(str, args[1:]), "--json"])
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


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
    [outing] = pipeline.load_outings(folder).outings

    def status(final):
        return render.render_step(folder, outing, final=final).status(needs={})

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
        shutil.rmtree(folder.state / "proxies", ignore_errors=True)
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
    song = folder.state / "outings/day/audio/song.flac"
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
    filters = render._loudness(part, "afade=t=out:st=7:d=1", -14)
    raw = run_tool(
        "ffmpeg", *part, "-af", f"afade=t=out:st=7:d=1,{filters}", "-f", "f32le"
    )
    samples = np.frombuffer(raw, np.float32)
    assert 0.7 < abs(samples).max() < 0.86  # -1.5 dB, and a little more in between.
    assert abs(samples[-1000:]).max() < 0.02
    meter = f"afade=t=out:st=7:d=1,{filters},ebur128=metadata=1"
    meter += ",ametadata=print:key=lavfi.r128.I:file=-"
    printed = run_tool("ffmpeg", *part, "-af", meter, "-f", "null").decode()
    assert float(printed.rsplit("=", 1)[-1]) == pytest.approx(-14, abs=0.3)


def test_a_final_is_not_exported_if_a_preset_changes(folder, monkeypatch):
    settings = {"presets": {"formats": {"square": {"long_edge": 160}}}}
    FolderSettings.model_validate(settings).save(folder.state / "folder.json")
    cut(folder, {"formats": ["square"]})
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    pmag("song", CLICKS)

    def final():
        env = {"PMAG_ACTOR": "claude"}
        return CliRunner().invoke(app, ["render", "day", "--final"], env=env).stderr

    pmag_approve = ["approve", final().split()[-1]]
    assert CliRunner().invoke(app, pmag_approve).exit_code == 0

    def change(*args):
        """While the final is made, after the size was read."""
        settings["presets"]["formats"]["square"]["long_edge"] = 80
        FolderSettings.model_validate(settings).save(folder.state / "folder.json")
        return "anull"

    monkeypatch.setattr(render, "_loudness", change)
    assert "changed during the render" in final()
    # The same for what a person confirmed in the app.
    monkeypatch.setenv("PMAG_ACTOR", "you-ui")
    [day] = load_outings(folder).outings
    _, seen = pipeline.current_cut(folder, day)
    with pytest.raises(UserError, match="changed after you saw it"):
        render.render(folder, day, final=True, confirmed="")
    settings["presets"]["formats"]["square"]["long_edge"] = 160
    FolderSettings.model_validate(settings).save(folder.state / "folder.json")
    with pytest.raises(UserError, match="changed after you saw it"):
        render.render(folder, day, final=True, confirmed=seen)
    _, seen = pipeline.current_cut(folder, day)
    with pytest.raises(UserError, match="changed during the render"):
        render.render(folder, day, final=True, confirmed=seen)
    assert not (folder.root / "Exports").exists()


def test_a_look_is_mixed_in_at_its_strength(folder):
    file = next(f for f in library(folder).files if f.path == "a.mp4")

    def colour(gamma=None, **look):
        settings = OutingSettings.model_validate({"look": look}).look
        options = render._filters(
            folder, file, SQUARE, (64, 64), 30, settings, False, 1, gamma
        )
        picture = ["-i", folder.root / "a.mp4", *options, "-frames:v", "1"]
        raw = run_tool("ffmpeg", *picture, "-pix_fmt", "rgb24", "-f", "rawvideo")
        return np.frombuffer(raw, np.uint8).reshape(-1, 3).mean(axis=0)

    shutil.copy(CLICKS.parent / "portrait_hlg.mov", folder.root)
    pipeline.scan(folder)
    hdr = next(f for f in library(folder).files if f.path == "portrait_hlg.mov")
    for final, convert in ((True, to_rgb(folder, hdr)), (False, FROM_709)):
        made = render._filters(folder, hdr, SQUARE, (64, 64), 30, Look(), final, 1)
        assert convert in made[-1]

    plain, half, full = colour(preset=None), colour(strength=0.5), colour(strength=1)
    assert abs(full - plain).max() > 3
    assert half == pytest.approx((plain + full) / 2, abs=1)
    matched = colour(gamma=(1.5, 1, 1), preset=None)  # Less red.
    assert matched[0] < plain[0] - 3
    assert matched[1:] == pytest.approx(plain[1:], abs=1)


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
        look = OutingSettings.model_validate(
            {"look": {"preset": preset, "strength": 1}}
        )
        options = render._filters(
            folder, file, SQUARE, (64, 64), 30, look.look, final, 1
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
        options = render._filters(folder, wide, part, size, 30, plain, False, 1)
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
        return CliRunner().invoke(app, ["render", "day", *args]).stderr

    assert "Fix: pmag song day" in error()
    shutil.rmtree(folder.state / "proxies")
    beats = {"duration": 9, "beats": [], "downbeats": []}
    bar = {"start": 0, "end": 9, "energy": 1, "band": "high"}
    path = folder.state / "outings/day/beats.json"
    path.write_text(json.dumps({**beats, "bars": [bar]}))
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
    (folder.state / "outings/day/edits/head.json").unlink()
    assert "Fix: pmag assemble day" in error()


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
                folder, file, (0, 0, 1, 1), (360, 640), 10, look, True, speed
            ),
            *("-frames:v", "6", "-c:v", "libx264"),
        ]
        times = {"in": start, "out": 9, "speed": speed}
        clip = Clip(slot=1, shot="s", file=file.id, **times, why="")
        segment = render._segment(folder, clip, file, options, final=True)
        raw = run_tool("ffmpeg", "-i", segment, "-pix_fmt", "gray", "-f", "rawvideo")
        return np.frombuffer(raw, np.uint8).reshape(6, -1).mean(axis=1)

    # Nothing between 0.6 and 2 s: the shot waits for the next frame.
    gap = levels("lt(t,0.6)+gte(t,2)", 1.7)
    assert gap == pytest.approx([80, 80, 80, 80, 83, 86], abs=1.5)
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
            ("s0", "taken out of the outing", 1, 2),
            ("s1", "a.mp4", 1, 2),
            ("s2", "b.mov", 0, 1),
            ("s4", "a.mp4", 9, 10),
            ("s3", "a.mp4", 0, 1),
        )
    ]
    path = folder.state / "outings/day/shots.json"
    path.write_text(json.dumps({"shots": shots, "lengths": {}}))
    levels, picture = sheet("--top", "3")
    # There is nothing at 9 s, so the last one shows the start.
    assert levels == pytest.approx([65, 130, 20, 0], abs=3)
    assert picture[:20, :300].max() > 200  # The number, the shot and its score.
    assert picture[300, 5].max() < 5  # All of the tall picture, with black beside it.

    path = folder.state / "outings/day/sheets/top.jpg"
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
    shutil.rmtree(folder.state / "proxies")
    assert (
        "Fix: pmag proxies" in CliRunner().invoke(app, ["contact-sheet", "day"]).stderr
    )


def test_frame_sheets_show_the_frames_at_the_times_they_say(folder, monkeypatch):
    # Apple Vision crashes in the processes that mutmut forks, and isn't needed here.
    monkeypatch.setattr("pocketmagpie.analyse.find_subjects", lambda picture: [])

    def frames(*args):
        made = pmag("frames", "c001", *args)
        return made, cv2.imread(made["file"])

    made, picture = frames("--start", 0.5, "--end", 2, "--count", 4)
    # Every frame of the clip is one level brighter, at 30 frames a second.
    assert made["times"] == [0.5, 1, 1.467, 1.967]
    assert picture.shape == (1448, 1200, 3)  # Stills of 396 by 704, three to a row.
    levels = [picture[y, x].mean() for y, x in [(370, 200), (370, 600), (370, 1000)]]
    levels.append(picture[1100, 200].mean())
    [proxy] = (folder.state / "proxies").glob(f"{library(folder).files[0].id}-*.mp4")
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
    past = CliRunner().invoke(app, ["frames", "day", "c001", "--start", "3"])
    assert "Fix: change --start or --end." in past.stderr
    missing = CliRunner().invoke(app, ["frames", "day", "c009"])
    assert "c001, c002" in missing.stderr


def test_a_built_edit_is_cut_on_the_frames_it_says(folder, monkeypatch):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    pmag("song", CLICKS)
    lengths = {file.id: file.video.duration for file in library(folder).files}
    path = folder.state / "outings/day/shots.json"
    path.write_text(json.dumps({"shots": [], "lengths": lengths}))
    pmag("set", "look.preset=null")
    plan = [
        {"clip": "c001", "in": 1, "until": 0.5},
        {"clip": "c002", "in": 0.5, "until": 1.1},
    ]
    pmag("build", json.dumps({"clips": plan}))
    [video] = pmag("render", "--draft")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "gray", "-f", "rawvideo")
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 1280, 720)
    levels = frames[:, 320:-320, 20:-20].mean(axis=(1, 2))
    # One level a frame in the first clip, and two in the second, which has 60 fps.
    assert levels == pytest.approx([*range(50, 65), *range(130, 166, 2)], abs=1.5)
