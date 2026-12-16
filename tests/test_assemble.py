import json
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pocketmagpie import assemble as engine
from pocketmagpie import pipeline, song
from pocketmagpie.analyse import Scores, Shot, analyse
from pocketmagpie.assemble import Clip, Slot, assemble, cut_points, load_revision
from pocketmagpie.cli import app
from pocketmagpie.outings import Entry, Outing, Outings, OutingSettings
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import library
from pocketmagpie.song import Bar, Song
from pocketmagpie.state import FolderSettings, UserError, config, open_folder
from pocketmagpie.tools import find_tool

FIXTURES = Path(__file__).parent / "synthetic"


def music(bands, beat=0.5, first=0.0):
    """Bars of four beats, after a short one of `first` seconds."""
    edges = [first + 4 * beat * n for n in range(len(bands) + 1)]
    bars = [
        Bar(start=a, end=b, energy=0, band=band)
        for a, b, band in zip(edges, edges[1:], bands, strict=False)
    ]
    if first:
        bars.insert(0, Bar(start=0, end=first, energy=0, band=bands[0]))
    beats = [round(first + beat * n, 3) for n in range(4 * len(bands))]
    return Song(duration=edges[-1], beats=beats, downbeats=edges[:-1], bars=bars)


def cuts(tune, longest=60, fps=30, **settings):
    """The start of every slot, and the end of the last one."""
    changed = OutingSettings.model_validate(settings)
    slots = cut_points(tune, changed, fps, longest)
    assert [s.end for s in slots[:-1]] == [s.start for s in slots[1:]]  # No gaps.
    return [*(slot.start for slot in slots), slots[-1].end]


def test_louder_bars_have_more_cuts():
    tune = music(["low", "low", "low", "mid", "mid", "high"])
    assert cuts(tune) == [0, 4, 6, 8, 10, 11, 12]
    slots = cut_points(tune, OutingSettings(), 30, longest=60)
    assert [s.band for s in slots] == ["low", "low", "mid", "mid", "high", "high"]
    pacing = {"low": "1 bar", "mid": "3 beats", "high": "1 beat"}
    expected = [0, 2, 4, 6, 7.5, 8, 9.5, 10, 10.5, 11, 11.5, 12]
    assert cuts(tune, pacing=pacing) == expected
    fast = cuts(music(["high"] * 2, beat=0.2))
    assert fast == pytest.approx([0, 0.4, 0.8, 1.2, 1.6], abs=0.02)


def test_a_reel_can_be_a_part_of_the_song():
    tune = music(["mid"] * 6)
    assert cuts(tune, length=5) == [0, 2, 4, 5]
    assert cuts(tune, song={"start": 3}, length=5) == [3, 4, 6, 8]
    # A cut never leaves less than a quarter of a second.
    assert cuts(tune, length=4.2) == [0, 2, 4.2]
    assert cuts(tune, song={"start": 1.9}, length=4.1) == [1.9, 4, 6]
    assert cuts(music(["mid"] * 2, first=0.2)) == [0, 2.2, 4.2]
    with pytest.raises(UserError, match=r"song\.start=0"):
        cuts(tune, song={"start": 12})


def test_cuts_are_on_frames_and_do_not_drift():
    tune = music(["mid"] * 12, beat=0.4567)
    found = cuts(tune, fps=24, length=20)
    frames = [time * 24 for time in found]
    assert frames == pytest.approx([round(frame) for frame in frames], abs=1e-4)
    real = [bar.start for bar in tune.bars if bar.start < 20]
    assert found[:-1] == pytest.approx(real, abs=1 / 48 + 1e-6)
    assert 19.98 - 1 / 24 < cuts(tune, length=19.98, fps=24)[-1] <= 19.98


def test_a_slot_is_never_longer_than_the_longest_clip():
    tune = music(["low"] * 2)
    assert cuts(tune, longest=2.1) == [0, 2, 4]
    assert cuts(tune, longest=2) == [0, 1, 2, 3, 4]  # One frame is kept spare.
    with pytest.raises(UserError, match="add a longer clip"):
        cuts(tune, longest=0.4)


def shot(name, quality, motion, start=0, end=4):
    scores = Scores(
        steadiness=quality, sharpness=quality, exposure=quality, motion=motion
    )
    place = {"in": start, "out": end}
    return Shot(id=name, file=name[:4], **place, scores=scores, total=quality)


def slot(band, length=2):
    return Slot(start=10, end=10 + length, band=band)


def fill(slots, shots, durations, tune=None, letter="a", slow=None, **settings):
    found = OutingSettings.model_validate(settings)
    tune = tune or music(["mid"])
    return engine.fill(slots, shots, durations, found, tune, letter, slow)


def test_calm_shots_go_with_quiet_bars():
    shots = [shot("wild", 0.8, 0.9), shot("mild", 0.8, 0.5), shot("calm", 0.8, 0.1)]
    durations = {"wild": 4, "mild": 4, "calm": 4}
    slots = [slot("high"), slot("low"), slot("mid")]
    assert [c.shot for c in fill(slots, shots, durations)] == ["wild", "calm", "mild"]
    assert fill([slot("mid")], shots, durations)[0].shot == "mild"
    assert fill([slot("high")], shots, durations | {"wild": 1})[0].shot == "mild"
    # A shaking camera isn't lively.
    shaky = [shot("wild", 0.3, 0.9), *shots[1:]]
    found = fill([slot("high")], shaky, durations, weights={"quality": 0})
    assert found[0].shot == "mild"
    # Quality counts as well.
    better = [shot("wild", 1, 0.9), shot("mild", 0.1, 0.5), shot("calm", 0.1, 0.1)]
    assert fill([slot("mid")], better, durations)[0].shot == "wild"


def test_shots_are_centred_and_used_once():
    shots = [shot("long1", 0.9, 0, 4, 8), shot("long2", 0.8, 0, 8, 12)]
    durations = {"long": 12}
    both = fill([slot("low"), slot("low")], shots, durations)
    assert [(c.slot, c.shot, c.in_, c.out) for c in both] == [
        (1, "long1", 5, 7),
        (2, "long2", 9, 11),
    ]
    # The start and the end of the clip are the limits.
    assert fill([slot("low", 6)], [shot("long1", 1, 0)], durations)[0].in_ == 0
    assert fill([slot("low", 6)], shots[1:], durations)[0].in_ == 6
    # Then comes the footage beside what was shown, and only then a repeat.
    seconds = fill([slot("low", 1)] * 9, [shot("long1", 1, 0)], {"long": 8})
    assert sorted(c.in_ for c in seconds[:7]) == [0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5]
    assert seconds[0].in_ == 1.5
    assert seconds[7].in_ in {0, 7}
    both = [shot("best1", 1, 0), shot("long1", 0.1, 0)]
    three = fill([slot("low", 4)] * 3, both, {"best": 4, "long": 8})
    assert [(c.shot, c.in_) for c in three] == [
        ("long1", 0),
        ("best1", 0),
        ("long1", 4),
    ]
    with pytest.raises(UserError, match="no shots"):
        fill([slot("low")], shots, {})


def test_a_slot_is_not_longer_than_you_want():
    tune = music(["low"] * 4, beat=0.9)
    assert cuts(tune) == pytest.approx([0, 3.6, 7.2, 10.8, 14.4], abs=0.02)
    slow = {"max_seconds": 7.15}  # Beats are a little uneven.
    assert cuts(tune, pacing=slow) == pytest.approx([0, 7.2, 14.4], abs=0.02)
    # Without a beat inside, it stays whole.
    sparse = tune.model_copy(update={"beats": [0, 7.2]})
    assert cuts(sparse) == pytest.approx([0, 7.2, 14.4], abs=0.02)


def test_clips_take_turns():
    """The name of a shot starts with the four letters of its clip."""
    good = [shot("goodA", 0.9, 0), shot("goodB", 0.8, 0, 20, 24)]
    poor = [shot("poorA", 0.7, 0)]
    far = [shot("goodC", 0.75, 0, 40, 44)]
    durations = {"good": 60, "poor": 60}

    def names(slots, shots):
        return [c.shot for c in fill(slots, shots, durations)]

    assert names([slot("low")] * 2, good + poor) == ["goodA", "poorA"]
    # Not two in a row, if there is a choice.
    again = fill([slot("low")] * 3, good + poor, durations)
    assert [c.shot for c in again] == ["goodA", "poorA", "goodB"]
    assert again[0].why.endswith("1 of 2 shots from this clip")
    # When it must be the same clip, footage from another part of it comes first.
    beside = [shot("goodA", 0.9, 0), shot("goodB", 0.8, 0, 4, 8)]
    assert names([slot("low")] * 2, beside + far) == ["goodA", "goodC"]
    # Quality wins when you don't care about variety.
    none = fill([slot("low")] * 2, good + poor, durations, weights={"variety": 0})
    assert [c.shot for c in none] == ["goodA", "goodB"]
    # The score of a shot says nothing about the footage around it.
    short = [shot("goodA", 0.9, 0, 0, 2), shot("goodB", 0.2, 0, 30, 32)]
    weights = {"variety": 0, "energy": 0}
    last = fill([slot("low")] * 2, short, durations, weights=weights)[1]
    assert (last.shot, last.in_) == ("goodB", 30)


def test_shots_are_swapped_when_that_makes_the_reel_better():
    shots = [shot("calm", 0.5, 0), shot("mild", 0.9, 0.5), shot("wild", 0.5, 1)]
    durations = dict.fromkeys(("calm", "mild", "wild"), 4)
    # The quiet slot comes first and would take the best shot from the middle one.
    found = fill([slot("low"), slot("mid")], shots, durations)
    assert [c.shot for c in found] == ["calm", "mild"]
    # Not when the shot is too short for the other slot.
    short = fill([slot("low"), slot("mid", 3)], shots, durations | {"mild": 2})
    assert [c.shot for c in short] == ["mild", "calm"]


def reel_slots(bands):
    return [Slot(start=2 * n, end=2 * n + 2, band=b) for n, b in enumerate(bands)]


def test_heroes_get_the_strong_moments():
    bands = ["high", "low", "high", "high", "mid", "low"]
    tune = music(bands)
    for bar, energy in zip(tune.bars, [0.7, 0.1, 0.8, 0.9, 0.5, 0.2], strict=True):
        bar.energy = energy
    shots = [shot(f"c00{n}_w01", 0.9 - n / 10, n / 10) for n in range(9)]
    durations = {each.file: 4 for each in shots}

    def places(*heroes, slots=None):
        cut = fill(
            slots or reel_slots(bands), shots, durations, tune, hero_shots=[*heroes]
        )
        assert len(cut) == 6
        assert [c.slot for c in cut if "hero shot" in c.why] == sorted(
            c.slot for c in cut if c.shot in {hero.split("@")[0] for hero in heroes}
        )
        shown = {c.shot: c.slot for c in cut}
        return [shown[hero.split("@")[0]] for hero in heroes]

    # Where the loudest part starts, and then at the end.
    assert places("c008_w01", "c007_w01") == [3, 6]
    assert places("c008_w01", "c007_w01@high") == [6, 3]
    assert places("c008_w01@high", "c007_w01@high") == [3, 4]
    assert places("c008_w01@end", "c007_w01@mid", "c006_w01@low") == [6, 5, 2]
    kept = Clip(slot=3, shot="x", file="x", out=2, why="", pinned=True, **{"in": 0})
    slots = reel_slots(bands)
    slots[2].pinned = kept
    assert places("c008_w01@high", slots=slots) == [4]
    # A clip that is too short for that moment goes somewhere else.
    slots[3].end = slots[3].start + 5
    durations["c000"] = 5
    assert places("c008_w01@high", slots=slots) == [1]


def test_slow_motion_files_are_slowed_where_you_want_it():
    shots = [shot("slow", 0.9, 0), shot("mild", 0.1, 0)]
    found = {"durations": {"slow": 2, "mild": 2}, "slow": {"slow": 0.25}}
    weights = {"energy": 0}
    quiet = fill([slot("low", 4)], shots, **found, weights=weights)[0]
    # A quarter of the footage, around the same moment, also fills a longer slot.
    assert (quiet.shot, quiet.in_, quiet.out, quiet.speed) == ("slow", 1, 2, 0.25)
    assert quiet.length == 4
    assert quiet.why.endswith("slow motion")
    loud = fill([slot("high")], shots, **found, weights=weights)[0]
    assert (loud.shot, loud.speed, loud.length) == ("slow", 1, 2)
    assert "slow motion" not in loud.why
    both = {"slowmo_in": ["high"], "weights": weights}
    assert fill([slot("high")], shots, **found, **both)[0].speed == 0.25


def test_footage_of_an_excluded_shot_is_avoided():
    shots = [shot("longA", 0.9, 0, 0, 5), shot("longB", 0.8, 0, 5, 10)]

    def starts(number, length):
        slots = [slot("low", length)] * number
        cut = fill(slots, shots, {"long": 12}, exclude=["longA"])
        assert {c.shot for c in cut} == {"longB"}
        return sorted(c.in_ for c in cut)

    assert starts(2, 3) == [6, 9]
    # Showing something twice is better.
    assert min(starts(6, 2)) >= 5


def test_you_decide_which_shots_are_used():
    shots = [shot(f"c00{n}_w01", 0.9 - n / 10, n / 10) for n in range(5)]
    durations = {each.file: 4 for each in shots}

    def used(number=2, **settings):
        slots = reel_slots(["low"] * number)
        return {c.shot[:4] for c in fill(slots, shots, durations, **settings)}

    assert used() == {"c000", "c001"}
    assert used(exclude=["c000_w01"]) == {"c001", "c002"}
    stars = {"c000_w01": 2, "c004_w01": 5}
    assert used(ratings={"c003_w01": 5, "c000_w01": 1}) == {"c003", "c001"}
    assert used(ratings=stars, min_rating=2) == {"c000", "c001"}
    assert used(1, ratings={"c000_w01": 5}, min_rating=5) == {"c000"}
    assert used(ratings=stars, min_rating=3, weights={"rating": 0}) == {"c001", "c002"}
    wanted = {"must_include": ["c004_w01", "c000_w01"]}
    assert used(**wanted, ratings=stars, min_rating=3) == {"c000", "c004"}
    with pytest.raises(UserError, match="no room for c00"):
        used(1, **wanted)
    with pytest.raises(UserError, match="exclude=null"):
        used(exclude=[each.id for each in shots])
    cut = fill(reel_slots(["low"]), shots, durations, must_include=["c004_w01"])
    assert (
        "2 of 5 stars"
        in fill(reel_slots(["low"]), shots, durations, ratings=stars)[0].why
    )
    assert cut[0].why.startswith("must be in the reel, quality 0.50, 0% fit")


def test_a_reel_from_clips_and_a_song(tmp_path, monkeypatch):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    for name in ("variable_rate.mp4", "wide.mp4"):
        shutil.copy(FIXTURES / name, folder.root)
    tiny = {"long_edge": 160}  # The cut doesn't depend on the size of the pictures.
    small = {"proxy": tiny, "draft": tiny}
    FolderSettings(presets=small).save(folder.state / "folder.json")
    pipeline.scan(folder)
    files = [Entry(id=file.id, path=file.path) for file in library(folder).files]
    outing = Outing(id="day", label="", date="2027-03-04", files=files)
    Outings(outings=[outing], ungrouped=[]).save(folder.state / "outings.json")
    pipeline.scan(folder)

    def pmag(*args):
        return CliRunner().invoke(app, [args[0], "day", *map(str, args[1:])])

    assert "Fix: pmag analyse day" in pmag("assemble").stderr
    pmag("proxies")
    pmag("analyse")
    assert "Fix: pmag song day <file>" in pmag("assemble").stderr
    grid = [n / 2 for n in range(1, 32)]
    monkeypatch.setattr(song, "find_beats", lambda samples: (grid, grid[::4]))
    pmag("song", FIXTURES / "clicks.flac")
    assert pipeline.status(folder).next == "pmag assemble day"

    first = json.loads(pmag("assemble", "--json").stdout)
    assert (first["revision"], first["length"]) == (1, pytest.approx(16.25, abs=0.1))
    assert pipeline.status(folder).next == "pmag render day"
    assert json.loads(pmag("assemble", "--json").stdout) == first  # Nothing changed.

    settings = folder.state / "outings/day/outing.json"
    changes = {"length": 5, "song": {"start": 0.25}, "pacing": {"low": "1 bar"}}
    OutingSettings.model_validate(changes).save(settings)
    step = pipeline.status(folder).outings["day"]["assemble"]
    assert (step.status, step.reason) == (
        "stale",
        "changed: settings.length, settings.pacing, settings.song",
    )
    assert "Revision 2: " in pmag("assemble").stdout
    cut = load_revision(folder, outing)
    assert (cut.revision, cut.parent, cut.settings.length) == (2, 1, 5)
    pmag("render")
    before = pipeline.status(folder), (settings.parent / "beats.json").read_bytes()
    for _ in range(2):  # Nothing is kept, so trying again gives the same error.
        late = ["song.start=99", "song.downbeat_offset=2"]
        assert "pmag set <outing> song.start=0" in pmag("set", *late).stderr
    after = pipeline.status(folder), (settings.parent / "beats.json").read_bytes()
    assert after == before
    assert OutingSettings.load(settings) == cut.settings
    assert json.loads(pmag("set", "length=5.0", "--json").stdout)["revision"] is None
    OutingSettings(length=6).save(settings)  # As when a command was killed.
    assert json.loads(pmag("set", "length=6", "--json").stdout)["revision"] == 3
    OutingSettings.model_validate(changes).save(settings)
    assert "Revision 4: " in pmag("assemble").stdout
    edits = folder.state / "outings/day/edits"
    (edits / "a/r0004.json").rename(edits / "a/r0001 copy.json")
    assert pmag("set", "length=5").exit_code == 0
    assert "Revision 4: " in pmag("assemble").stdout  # The broken one was deleted.
    for number, change in enumerate(["look.strength=0", "song.downbeat_offset=1"], 5):
        assert f"New revision: {number}." in pmag("set", change).stdout
    assert pipeline.status(folder).next == "pmag render day"
    (edits / "head.json").unlink()
    assert pipeline.status(folder).next == "pmag assemble day"


def test_only_the_part_that_is_left_of_a_clip_is_used(tmp_path, monkeypatch):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    clip = folder.root / "cut off.mp4"
    source = ["-f", "lavfi", "-i", "testsrc2=s=160x90:r=10:d=8", "-c:v", "libx264"]
    options = ["-g", "10", "-bf", "0", "-movflags", "+faststart"]
    command = [find_tool("ffmpeg"), "-v", "error", *source, *options, clip]
    subprocess.run(command, check=True)
    shutil.copy(clip, folder.root / "whole.mp4")
    clip.write_bytes(clip.read_bytes()[: clip.stat().st_size // 2])
    pipeline.scan(folder)
    file, whole = sorted(library(folder).files, key=lambda file: file.path)
    assert file.video.duration == 8  # What it says, but not what is in it.
    files = [Entry(id=file.id, path=file.path) for file in (file, whole)]
    outing = Outing(id="day", label="", date="2027-03-04", files=files)
    Outings(outings=[outing], ungrouped=[]).save(folder.state / "outings.json")
    make_proxies(folder, outing)
    lengths = analyse(folder, outing).lengths
    left = lengths[file.id]
    raw = subprocess.run(
        [find_tool("ffmpeg"), "-v", "quiet", "-i", clip, "-f", "framecrc", "-"],
        capture_output=True,
        check=False,  # The file is damaged.
    ).stdout
    frames = sum(not line.startswith(b"#") for line in raw.splitlines())
    assert lengths == pytest.approx({file.id: frames / 10, whole.id: 8}, abs=0.01)
    assert 3 <= left <= 5
    music(["low"] * 6).save(folder.state / "outings/day/beats.json")
    song.song_step(folder, outing).run(lambda: (None, []))
    cut = assemble(folder, outing)
    assert max(clip.out for clip in cut.clips if clip.file == file.id) <= left


def test_one_command_makes_a_reel_and_changes_no_original(tmp_path, monkeypatch):
    trip = tmp_path / "Trip"
    (trip / "day one").mkdir(parents=True)
    folder = open_folder(trip)
    shutil.copy(FIXTURES / "clicks.flac", trip / "day one")
    for name in ("variable_rate.mp4", "wide.mp4"):
        taken = ["-c", "copy", "-metadata", "creation_time=2027-03-04T09:00:00Z"]
        command = [find_tool("ffmpeg"), "-v", "error", "-i", FIXTURES / name, *taken]
        subprocess.run([*command, trip / "day one" / name], check=True)
    tiny = {"long_edge": 160}
    formats = {"reels_vertical": tiny, "square": tiny, "feed_portrait": tiny}
    small = {"proxy": tiny, "draft": tiny, "formats": formats}
    wrong = {"unknown": "hdr"}  # The files say that their colour is normal.
    settings = FolderSettings(presets=small, colour_profiles=wrong)
    settings.save(folder.state / "folder.json")
    grid = [n / 2 for n in range(1, 32)]
    runs = []
    monkeypatch.setattr(
        song, "find_beats", lambda samples: runs.append(1) or (grid, grid[::4])
    )

    def originals():
        files = [path for path in trip.rglob("*") if folder.state not in path.parents]
        return {
            path: (path.stat().st_mtime_ns, path.is_file() and path.read_bytes())
            for path in files
            if path not in (trip, folder.state)
        }

    def pmag(*args):
        result = CliRunner().invoke(app, [*map(str, args), "--json"])
        assert result.exit_code == 0, result.stderr
        return json.loads(result.stdout)

    before = originals()
    assert len(before) == 4
    tune = trip / "day one/clicks.flac"
    made = pmag("make-reel", "--song", tune, "--length", 3)
    assert any("its camera is set to hdr" in warning for warning in made["warnings"])
    assert pmag("make-reel", "--song", tune) == made
    assert len(runs) == 1  # The same song isn't analysed again.
    assert pipeline.status(folder).next is None
    for options, steps in (
        ([], ""),
        (["--length", 9], "assemble draft"),
        (["--song", tune], "song assemble draft"),
    ):
        would = pmag("make-reel", *options, "--dry-run")["would_run"]
        assert " ".join(step.split()[-1] for step in would) == steps
    wrong = ["make-reel", "--formats", "sqare", "--length", "9", "--dry-run"]
    assert "no format 'sqare'" in CliRunner().invoke(app, wrong).stderr
    vibes = {"odd": {"colour": "red"}}
    config().model_copy(update={"vibes": vibes}).save(
        tmp_path / "home/.pocketmagpie/config.json"
    )
    wrong = ["make-reel", "--vibe", "odd", "--dry-run"]
    assert "The setting colour is wrong" in CliRunner().invoke(app, wrong).stderr
    assert pmag("make-reel") == made  # Keeps the song and settings.
    (trip / "broken.mp4").write_text("not a video")
    before = originals()
    made = pmag("make-reel", "--formats", "square, feed_portrait")
    assert ["-square-" in path for path in made["files"]] == [True, False]
    assert "broken.mp4 can't be read" in made["warnings"][0]
    assert originals() == before
    [outing] = pipeline.load_outings(folder).outings
    finals = map(Path, pmag("render", outing.id, "--final")["files"])
    assert {*originals()} - {*before} == {trip / "Exports", *finals}
    assert before.items() <= originals().items()
