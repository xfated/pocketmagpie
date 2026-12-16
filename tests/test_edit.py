import json

import pytest
from typer.testing import CliRunner

from pocketmagpie import assemble as assembler
from pocketmagpie.analyse import Scores, Shot, Shots
from pocketmagpie.assemble import (
    TOLERANCE,
    Revision,
    _seconds,
    assemble_step,
    load_revision,
)
from pocketmagpie.cli import app
from pocketmagpie.colour import Tone
from pocketmagpie.framing import Crop, Subject, main_subject
from pocketmagpie.outings import (
    Entry,
    Outing,
    Outings,
    change_settings,
    outing_settings,
)
from pocketmagpie.scan import File, Library, Video
from pocketmagpie.song import Bar, Song, load_song, song_path, song_step
from pocketmagpie.state import FolderSettings, open_folder

BEAT = 0.5


@pytest.fixture
def folder(tmp_path):
    """An outing of four clips of 10 s, and a song with 4 quiet and 4 loud bars."""
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    facts = {"rotation": 0, "fps": 30, "nominal_fps": 30, "start": 0, "bit_depth": 8}
    colours = dict.fromkeys(("primaries", "transfer", "matrix"))
    video = Video(width=1920, height=1080, duration=10, **facts, **colours)
    ids = "abcd"
    files = [
        File(
            id=id,
            path=f"{id}.mp4",
            copies=[],
            kind="video",
            clip=f"c00{number}",
            video=video,
        )
        for number, id in enumerate(ids, 1)
    ]
    Library(files=files).save(folder.state / "library.json")
    entries = [Entry(id=file.id, path=file.path) for file in files]
    outing = Outing(id="day", label="", date="2027-03-04", files=entries)
    Outings(outings=[outing], ungrouped=[]).save(folder.state / "outings.json")
    place = folder.state / "outings/day"
    shots = []
    for number, id in enumerate(ids):
        quality = 0.9 - number / 10
        scores = dict.fromkeys(("steadiness", "sharpness", "exposure"), quality)
        window = {"in": 2, "out": 8, "total": quality}
        motion = Scores(**scores, motion=number / 10)
        shots.append(Shot(id=f"{id}1", file=id, scores=motion, **window))
    Shots(shots=shots, lengths=dict.fromkeys(ids, 10)).save(place / "shots.json")
    bars = [
        Bar(start=2 * n, end=2 * n + 2, energy=0, band="low" if n < 4 else "high")
        for n in range(8)
    ]
    beats = [BEAT * n for n in range(32)]
    tune = Song(duration=16, beats=beats, downbeats=beats[::4], bars=bars)
    tune.save(place / "beats.json")
    song_step(folder, outing).run(lambda: (None, []))
    pmag("set", "length=12")
    assert pmag("assemble").exit_code == 0
    return folder


def pmag(command, *args):
    """`edit swap 1 a1` is for the outing `day`."""
    words = command.split()
    return CliRunner().invoke(app, [*words, "day", *map(str, args)])


def edit(folder, command, *args):
    result = pmag(f"edit {command}", *args)
    assert result.exit_code == 0, result.stderr
    return now(folder)


def now(folder):
    return load_revision(folder, day(folder))


def day(folder):
    return Outings.load(folder.state / "outings.json").find("day")


def lengths(cut):
    return [round(clip.length, 3) for clip in cut.clips]


def test_each_edit_is_a_revision_and_nothing_else_changes(folder):
    first = now(folder)
    assert lengths(first) == [4, 4, 1, 1, 1, 1]
    cut = edit(folder, "swap", 2, "d1")
    assert (cut.revision, cut.parent, cut.command) == (2, 1, "edit swap 2 d1")
    changed = cut.clips[1]
    assert (changed.shot, changed.file, changed.pinned) == ("d1", "d", True)
    assert (changed.in_, changed.out) == (3, 7)  # In the middle of the shot.
    assert cut.clips[:1] + cut.clips[2:] == first.clips[:1] + first.clips[2:]

    moved = edit(folder, "move", 2, "--to", 4)
    order = [clip.shot for clip in cut.clips]
    assert [clip.shot for clip in moved.clips] == [
        order[0], *order[2:4], "d1", *order[4:]
    ]  # fmt: skip
    assert [clip.slot for clip in moved.clips] == [1, 2, 3, 4, 5, 6]

    shorter = edit(folder, "trim", 4, "--in", "+0.5s", "--out", "-1beats").clips[3]
    assert (shorter.in_, shorter.out) == (3.5, 6.5)
    later = edit(folder, "trim", 1, "--in", "-0.51").clips[0]
    assert later.pinned
    assert later.out == first.clips[0].out
    assert later.out - later.in_ == pytest.approx(4.5, abs=1e-5)  # On a frame.

    look = edit(folder, "look", "warm_film", "--strength", 0.2)
    assert look.settings.look.model_dump() == {"preset": "warm_film", "strength": 0.2}
    assert edit(folder, "look", "null").settings.look.strength == 0.2
    assert assemble_step(folder, day(folder)).status(needs={}).status == "ready"
    history = (folder.state / "outings/day/history.jsonl").read_text().splitlines()
    commands = [json.loads(line)["command"] for line in history]
    assert commands == [
        "assemble",
        "edit swap 2 d1",
        "edit move 2 --to 4",
        "edit trim 4 --in +0.5s --out -1beats",
        "edit trim 1 --in -0.51",
        "edit look warm_film --strength 0.2",
        "edit look null",
    ]
    assert now(folder).actor == "you-terminal"
    same = now(folder)
    assert edit(folder, "look", "null") == same
    # Other settings keep the moved clips as well.
    assert pmag("set", "formats=square", "song.fade_out=3").exit_code == 0
    new = now(folder)
    assert (new.settings.formats, new.clips) == (["square"], look.clips)
    assert new.parent == same.revision


@pytest.mark.parametrize(
    ("command", "message"),
    [
        ("swap 7 a1", "no clip 7. Choose from: 1 to 6"),
        ("swap 0 a1", "no clip 0"),
        ("swap 1 x1", "no shot 'x1'"),
        ("move 1 --to 9", "no clip 9"),
        ("trim 1 --out +3.5", "a file of 10.00 s"),
        ("trim 1 --in -3.5", "a file of 10.00 s"),
        ("trim 3 --out -0.9", "trim less"),
        ("trim 1 --out 1bar", "'1bar' is not a time"),
        ("trim 1", "say how much"),
        ("pace loud 1beat", "pacing.loud"),
        ("look pink", "no look called pink"),
        ("pick b", "no revision"),
        ("pick A", "no alternative 'A'. Choose from: a, b, c"),
        ("undo", "no revision"),
        ("redo", "no revision"),
    ],
)
def test_impossible_edits_are_explained_and_change_nothing(folder, command, message):
    name, *args = command.split()
    result = pmag(f"edit {name}", *args)
    assert result.exit_code in (1, 2)
    assert message in result.stderr
    assert now(folder).revision == 1


def test_an_edit_cannot_outlast_the_song_or_the_clip(folder):
    pmag("set", "length=16")
    result = pmag("edit trim", 1, "--out", "+0.5")
    assert "longer than the song" in result.stderr
    shots = folder.state / "outings/day/shots.json"
    found = Shots.load(shots)
    found.lengths["d"] = 3.5
    found.save(shots)
    assert "shorter than" in pmag("edit swap", 1, "d1").stderr
    found.lengths["d"] = 4.5
    found.save(shots)
    assert edit(folder, "swap", 1, "d1").clips[0].out == 4.5  # At the end of the file.
    outings = Outings.load(folder.state / "outings.json")
    del outings.outings[0].files[3]
    outings.save(folder.state / "outings.json")
    assert "no shot 'd1'" in pmag("edit swap", 2, "d1").stderr


def test_a_clip_is_only_as_slow_as_its_frame_rate_allows(folder):
    library = Library.load(folder.state / "library.json")
    for file, fps in zip(library.files, (30, 29.97, 119.9, 24), strict=True):
        file.video.fps = fps
    library.save(folder.state / "library.json")
    pmag("set", "slowmo_in=null")
    edit(folder, "swap", 1, "c1")
    edit(folder, "unpin", 1)
    slow = edit(folder, "speed", 1, 0.25)
    assert slow.command == "edit speed 1 0.25"
    kept = slow.clips[0]
    # It shows less footage, around the same moment, for the same time.
    assert (kept.in_, kept.out, kept.length) == (4.5, 5.5, 4)
    assert kept.pinned
    message = "slowest speed is 0.25 in a reel with 30"
    for value in (0.24, "nan"):
        assert message in pmag("edit speed", 1, value).stderr
    # A trim is in seconds of the reel.
    shorter = edit(folder, "trim", 1, "--out", "-1").clips[0]
    assert (shorter.in_, shorter.out, shorter.length) == (4.5, 5.25, 3)
    longer = edit(folder, "trim", 1, "--in", "-1").clips[0]
    assert (longer.in_, longer.out, longer.length) == (4.25, 5.25, 4)
    assert edit(folder, "pace", "high", "1 beat").clips[0] == longer
    # Another shot starts at normal speed.
    for shot, value in (("a1", 0.9), ("b1", 0.98), ("d1", 0.98)):
        clip = edit(folder, "swap", 1, shot).clips[0]
        assert (clip.speed, clip.length) == (1, 4)
        assert "slowest speed is 1 in" in pmag("edit speed", 1, value).stderr
    fast = edit(folder, "speed", 1, 2.4).clips[0]
    assert (fast.in_, fast.out) == (0.2, 9.8)
    assert "12.00 s of footage" in pmag("edit speed", 1, 3).stderr
    # Back to the normal speed of a clip that fills its file.
    edit(folder, "swap", 1, "c1")
    edit(folder, "trim", 1, "--in", "-3")
    edit(folder, "trim", 1, "--out", "-3.833333")
    shots = Shots.load(folder.state / "outings/day/shots.json")
    shots.lengths["c"] = 3.166667
    shots.save(folder.state / "outings/day/shots.json")
    edit(folder, "speed", 1, 0.25)
    whole = edit(folder, "speed", 1, 1).clips[0]
    assert (whole.in_, whole.out) == (0, 3.166667)
    # The slowest speed depends on the fastest of the formats.
    faster = {"formats": {"square": {"fps": 60}}}
    FolderSettings.model_validate({"presets": faster}).save(
        folder.state / "folder.json"
    )
    edit(folder, "swap", 1, "c1")
    pmag("set", "formats=square,reels_vertical")
    assert "is 0.5 in a reel with 60" in pmag("edit speed", 1, 0.25).stderr


def test_colours_are_matched_to_the_typical_clip(folder):
    place = folder.state / "outings/day/shots.json"
    shots = Shots.load(place)
    levels = {"a": [0.3] * 8 + [0.4] * 9, "b": [0.4] * 90, "c": [0.4], "d": [0.46]}
    shots.tones = {
        id: [Tone(light=light, black=0, white=1) for light in found]
        for id, found in levels.items()
    }
    shots.save(place)
    edit(folder, "swap", 1, "a1")
    moved = edit(folder, "move", 1, "--to", 3)
    pmag("set", "colour_match=1")  # Towards 0.4: a, b, c and d count once each.
    cut = now(folder)
    gammas = {clip.shot: clip.gamma for clip in cut.clips}
    assert gammas["b1"] is gammas["c1"] is None
    assert gammas["d1"][0] > 1  # Darker.
    assert gammas["a1"][0] < 1
    order = [clip.shot for clip in cut.clips]
    assert order == [clip.shot for clip in moved.clips]  # It was not cut again.
    pmag("set", "colour_match=0")
    assert {clip.gamma for clip in now(folder).clips} == {None}


def test_a_crop_is_yours_or_around_the_subject(folder):
    place = folder.state / "outings/day/shots.json"
    shots = Shots.load(place)
    people = [Subject(kind="person", box=(n / 10, 0, 0.1, 0.5)) for n in range(10)]
    shots.subjects = {"c": [[person] for person in people]}
    shots.save(place)
    clip = edit(folder, "swap", 1, "c1").clips[0]
    assert (clip.in_, clip.out) == (3, 7)
    assert clip.subject == pytest.approx((0.45, 0, 0.1, 0.5))  # Of seconds 3 to 6.
    for start, end, left in (
        (3.999999, 4.333, 0.4),
        (2.9, 4.000001, 0.25),
        (10.2, 10.7, 0.9),
    ):
        clip.in_, clip.out = start, end
        seen = main_subject(_seconds(shots.subjects, clip))
        assert seen[0] == pytest.approx(left)
    edit(folder, "unpin", 1)
    edit(folder, "crop", 1, "--format", "square", "--x", "0.2")
    cut = edit(folder, "crop", 1, "--format", "square", "--zoom", "1.5")
    assert cut.command == "edit crop 1 --format square --zoom 1.5"
    assert cut.clips[0].crops == {"square": Crop(x=0.2, zoom=1.5)}
    assert cut.clips[0].pinned
    pmag("set", "framing.default_mode=fit")
    assert now(folder).clips == cut.clips  # The same cut.
    assert edit(folder, "crop", 1, "--format", "square").clips[0].crops == {}
    assert "no format" in pmag("edit crop", 1, "--format", "round").stderr
    edit(folder, "crop", 1, "--format", "square", "--x", "0")
    assert edit(folder, "swap", 1, "d1").clips[0].crops == {}


def test_slow_motion_files_are_slowed(folder):
    library = Library.load(folder.state / "library.json")
    library.files[0].video.fps = 120
    library.files[1].video.fps = 60  # Not slow motion, but you can still slow it.
    library.save(folder.state / "library.json")
    pmag("set", "must_include=a1,b1", "pacing.high=1 bar", "slowmo_in=low,mid,high")
    speeds = {clip.shot: clip.speed for clip in now(folder).clips}
    assert speeds["a1"] == 0.25
    assert speeds["b1"] == 1
    assert sum(lengths(now(folder))) == 12
    assert " at 0.25x  " in pmag("assemble").stdout


def test_a_failed_command_leaves_the_cut_as_it_was(folder):
    cut, place = now(folder), folder.state / "outings/day"
    (place / "history.jsonl").unlink()
    (place / "history.jsonl").mkdir()
    for command in ("edit swap day 1 d1", "set day length=8"):
        assert CliRunner().invoke(app, command.split()).exit_code != 0
    assert now(folder) == cut
    assert len(list(place.glob("edits/a/*"))) == 1


def test_an_edit_never_hides_what_changed_since_the_cut(folder, monkeypatch):
    change_settings(folder, day(folder), {"length": 10})  # As when `set` was killed.
    assert "Fix: pmag assemble day" in pmag("edit pin", 2).stderr
    tune = load_song(folder, day(folder))
    (folder.state / "outings/day/audio").mkdir()
    song_path(folder, day(folder)).touch()
    beats = folder.state / "outings/day/beats.json"
    song_step(folder, day(folder)).run(lambda: (None, [beats]))
    pmag("assemble")
    moved = edit(folder, "move", 1, "--to", 3)
    change_settings(folder, day(folder), {"song": {"downbeat_offset": 1}})

    def analyse(folder, outing):
        offset = outing_settings(folder, outing).song.downbeat_offset
        other = tune.model_copy(update={"downbeats": [BEAT * offset]})
        song_step(folder, outing).run(lambda: (other.save(beats), [beats]))

    monkeypatch.setattr("pocketmagpie.assemble.analyse_song", analyse)
    assert pmag("assemble").exit_code == 0
    assert load_song(folder, day(folder)).downbeats == [BEAT]
    assert edit(folder, "undo") == moved
    # When the beats are found again, the cut that fits them stays.
    analyse(folder, day(folder))
    assert load_song(folder, day(folder)).downbeats == [0]
    assert assemble_step(folder, day(folder)).status(needs={}).status == "ready"


def test_undo_does_not_outlast_a_shorter_song(folder):
    place = folder.state / "outings/day"
    pmag("set", "length=6")
    tune = load_song(folder, day(folder))
    tune.model_copy(update={"duration": 9}).save(place / "beats.json")
    result = pmag("edit undo")
    assert "longer than the song" in result.stderr
    assert (now(folder).revision, now(folder).settings.length) == (2, 6)
    assert outing_settings(folder, day(folder)).length == 6
    # A reel that is too long can still be made shorter.
    tune.model_copy(update={"duration": 3}).save(place / "beats.json")
    assert sum(lengths(edit(folder, "trim", 1, "--out", "-0.5"))) == 5.5
    tune.model_copy(update={"duration": 12}).save(place / "beats.json")
    edit(folder, "undo")
    assert sum(lengths(edit(folder, "undo"))) == 12  # As long as the song.
    tune.model_copy(update={"beats": [1]}).save(place / "beats.json")
    assert "only one beat" in pmag("edit trim", 1, "--out", "-1beat").stderr


def test_pinned_clips_stay_when_the_reel_is_cut_again(folder):
    edit(folder, "trim", 2, "--out", "-0.2")
    kept = edit(folder, "pin", 4).clips
    shown = pmag("edit pace", "low", "1 bar", "--dry-run").stdout
    assert "pacing.low = 1 bar" in shown
    assert now(folder).revision == 3
    cut = edit(folder, "pace", "low", "1 bar")
    assert cut.settings.pacing.low == "1 bar"
    assert (cut.clips[1], cut.clips[3]) == (kept[1], kept[3])
    # After the pinned one of 3.8 s, the next cut is on the next bar that is far enough.
    assert lengths(cut) == [2, 3.8, 2.2, 1, 1, 1, 1]
    # No moment of a pinned clip is shown twice.
    mine = [(c.in_, c.out) for c in cut.clips if c.file == kept[1].file]
    for (_, before), (after, _) in zip(sorted(mine), sorted(mine)[1:], strict=False):
        assert before <= after
    assert pmag("assemble").exit_code == 0
    assert now(folder) == cut  # Nothing changed.

    pmag("set", "length=6")  # Too short for a fourth clip in its place.
    short = now(folder)
    assert [clip.pinned for clip in short.clips] == [False, True, True]
    assert sum(lengths(short)) == pytest.approx(6)
    pmag("set", "length=12")
    edit(folder, "unpin", 2)
    edit(folder, "unpin", len(now(folder).clips))
    edit(folder, "unpin", 3)
    pmag("assemble")
    assert lengths(now(folder)) == [2, 2, 2, 2, 1, 1, 1, 1]


def test_pinned_clips_that_outlast_the_song_are_refused(folder):
    for number in range(1, 7):
        edit(folder, "pin", number)
    assert "pmag edit unpin day" in pmag("set", "song.start=6").stderr
    assert now(folder).revision == 7
    # Otherwise, make-reel would cut again, and lose a move.
    assert assemble_step(folder, day(folder)).status(needs={}).status == "ready"
    edit(folder, "unpin", 1)
    assert pmag("set", "song.start=6").exit_code == 0
    assert sum(lengths(now(folder))) == pytest.approx(10)


def test_undo_and_redo_restore_the_settings_of_that_revision(folder):
    original = now(folder)
    paced = edit(folder, "pace", "high", "1 beat")
    edit(folder, "swap", 1, "d1")
    change_settings(folder, day(folder), {"song": {"fade_out": 3}})  # As by hand.
    edit(folder, "undo")
    assert edit(folder, "undo") == original
    settings = outing_settings(folder, day(folder))
    assert settings.pacing == original.settings.pacing
    assert settings.song.fade_out == 3
    assert "settings.song" in pmag("why", "assemble").stdout
    assert edit(folder, "redo") == paced
    assert outing_settings(folder, day(folder)).pacing.high == "1 beat"
    edit(folder, "undo")
    other = edit(folder, "swap", 1, "c1")
    assert (other.revision, other.parent) == (4, 1)
    assert "no revision" in pmag("edit redo").stderr
    edit(folder, "undo")
    assert edit(folder, "redo") == other


def test_alternatives_are_other_cuts_around_the_same_pins(folder, monkeypatch):
    pinned = edit(folder, "swap", 1, "d1").clips[0]
    shown = pmag("assemble", "--alternatives", 3).stdout
    assert "pmag edit pick day b" in shown
    first = now(folder)
    assert first.alternative == "a"
    (folder.state / "outings/day/edits/b/r0001.json").unlink()
    (folder.state / "outings/day/edits/c/r0001.json").unlink()
    with monkeypatch.context() as patch:  # Stopped after b.
        later = iter([assembler.fill])
        patch.setattr(assembler, "fill", lambda *args: next(later)(*args))
        assert pmag("assemble", "--alternatives", 3).exit_code != 0
    assert now(folder) == first
    assert pmag("assemble", "--alternatives", 3).exit_code == 0
    others = [edit(folder, "pick", letter) for letter in "bc"]
    assert [(cut.revision, cut.parent) for cut in others] == [(1, None)] * 2
    cuts = [first.clips, *(cut.clips for cut in others)]
    assert [cut[0] for cut in cuts] == [pinned] * 3
    assert all(a != b for a, b in zip(cuts, [*cuts[1:], cuts[0]], strict=True))
    # The same again makes nothing new, and the current one stays the current one.
    assert pmag("assemble", "--alternatives", 2).exit_code == 0
    assert now(folder) == others[1]
    changed = edit(folder, "pace", "high", "1 beat")
    assert (changed.alternative, changed.revision) == ("c", 2)
    pmag("assemble", "--alternatives", 2)
    assert now(folder) == changed
    assert [edit(folder, "pick", x).revision for x in "ab"] == [4, 2]
    assert assemble_step(folder, day(folder)).status(needs={}).status == "ready"


def test_hero_shots_are_added_one_by_one(folder):
    preview = pmag("edit hero", "d1", "--at", "high", "--dry-run").stdout
    assert "hero_shots = ['d1@high']" in preview
    assert now(folder).revision == 1
    cut = edit(folder, "hero", "d1", "--at", "high")
    assert (cut.clips[2].shot, cut.command) == ("d1", "edit hero d1 --at high")
    cut = edit(folder, "hero", "c1")
    assert (cut.settings.hero_shots, cut.command) == (["c1", "d1@high"], "edit hero c1")
    assert edit(folder, "hero", "c1") == cut
    # Asking again moves it, and the newest one goes first.
    cut = edit(folder, "hero", "d1")
    assert cut.settings.hero_shots == ["d1", "c1"]
    assert (cut.clips[2].shot, cut.clips[-1].shot) == ("d1", "c1")
    for wrong, message in (("x1", "no shot x1"), ("a1 --at top", "hero_shots")):
        assert message in pmag("edit hero", *wrong.split()).stderr
    assert "can't be excluded" in pmag("set", "exclude=b1,c1").stderr
    assert now(folder) == cut
    # A hero that is gone after measuring again doesn't stop other changes.
    place = folder.state / "outings/day/shots.json"
    found = Shots.load(place)
    fewer = [shot for shot in found.shots if shot.id != "c1"]
    found.model_copy(update={"shots": fewer}).save(place)
    assert pmag("set", "must_include=a1").exit_code == 0
    found.save(place)
    assert pmag("set", "hero_shots=null", "must_include=null").exit_code == 0
    assert pmag("set", "exclude=b1 c1").exit_code == 0
    assert now(folder).settings.hero_shots == []
    assert {clip.shot for clip in now(folder).clips} <= {"a1", "d1"}


def test_slots_fit_the_clips_that_you_allow(folder):
    path = folder.state / "outings/day/shots.json"
    shots = Shots.load(path)
    # The end of a clip can be rounded up, past the end of its file.
    shots.lengths.update(b=3, c=3, d=3.0000006)
    shots.save(path)
    pmag("set", "exclude=a1")
    assert {clip.shot for clip in now(folder).clips} == {"b1", "c1", "d1"}
    assert lengths(now(folder))[:2] == [2, 2]
    kept = edit(folder, "swap", 1, "d1").clips[0]
    assert kept.out > 3.0000006
    assert edit(folder, "pace", "high", "1 beat").clips[0] == kept


def test_ratings_can_be_cleared_and_undone(folder):
    assert "no shot x1" in pmag("set", "ratings.x1=5").stderr
    pmag("set", "ratings.a1=1")
    pmag("set", "ratings.b1=5")
    assert now(folder).settings.ratings == {"a1": 1, "b1": 5}
    pmag("set", "ratings.a1=null")
    assert now(folder).settings.ratings == {"b1": 5}
    edit(folder, "undo")
    edit(folder, "undo")
    assert outing_settings(folder, day(folder)).ratings == {"a1": 1}
    pmag("set", "ratings=null")
    assert now(folder).settings.ratings == {}
    assert assemble_step(folder, day(folder)).status(needs={}).status == "ready"


def test_pick_goes_to_the_newest_revision_of_an_alternative(folder):
    cut = now(folder)
    for number in (1, 2):
        new = {"alternative": "b", "revision": number, "command": "assemble"}
        path = folder.state / f"outings/day/edits/b/r000{number}.json"
        Revision.model_validate(cut.model_dump(by_alias=True) | new).save(path)
    picked = edit(folder, "pick", "b")
    assert (picked.alternative, picked.revision) == ("b", 2)
    changed = edit(folder, "swap", 1, "d1")
    assert (changed.alternative, changed.revision, changed.parent) == ("b", 3, 2)
    shown = json.loads(pmag("edit undo", "--json").stdout)
    assert (shown["alternative"], shown["revision"], shown["clips"]) == ("b", 2, 6)
    assert edit(folder, "pick", "b").revision == 2
    assert edit(folder, "pick", "a") == cut
    # Any revision can be restored, also from another alternative.
    b = ["--alternative", "b"]
    restored = edit(folder, "restore", 1, *b)
    assert (restored.alternative, restored.revision) == ("b", 1)
    assert edit(folder, "restore", 3) == changed
    assert "restore 9" in pmag("edit restore", 9, *b).stderr
    wrong = pmag("edit restore", 1, "--alternative", "B")  # Mac files ignore case.
    assert "There is no alternative 'B'" in wrong.stderr
    assert now(folder) == changed


def built(folder, plan, *args):
    result = pmag("build", json.dumps(plan), *args, "--json")
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


def printed(folder):
    return json.loads(pmag("build").stdout)


def test_build_makes_exactly_the_edit_that_is_given(folder, monkeypatch):
    # Beats that aren't on frames, and a song that starts between two of them.
    tune = load_song(folder, day(folder))
    beats = [round(0.51 * n + 0.013, 3) for n in range(31)]
    path = folder.state / "outings/day/beats.json"
    tune.model_copy(update={"beats": beats, "downbeats": beats[::4]}).save(path)
    footage = Library.load(folder.state / "library.json")
    footage.files[1].video.fps = 60  # So that it can play slowly.
    footage.save(folder.state / "library.json")
    before = now(folder)
    plan = {
        "song_start": 1.0,
        "clips": [
            {"clip": "c001", "in": 3.2, "until": "4b", "why": "quiet opening"},
            {"clip": "c002", "in": 0.5, "until": 3.75, "speed": 0.6},
            {"clip": "c003", "in": 9, "until": "8.5b", "crops": {"square": {"x": 0.4}}},
        ],
    }
    assert built(folder, plan, "--dry-run")["revision"] is None
    assert now(folder) == before
    result = built(folder, plan)
    # Beat 0 is at 1.033 s of the song, so 4b is at 2.073 s and 8.5b at 4.368 s.
    assert result["cuts"] == [2.066667, 3.733333, 4.366667]
    assert (result["revision"], result["length"]) == (2, 4.366667)
    assert result["bars"] == [2, 6]
    cut = now(folder)
    assert [(c.file, c.in_, c.out, c.speed, c.pinned) for c in cut.clips] == [
        ("a", 3.2, 5.266667, 1, True),
        ("b", 0.5, 1.5, 0.6, True),
        ("c", 9, 9.633334, 1, True),
    ]
    assert (cut.command, cut.clips[0].shot, cut.clips[0].why) == (
        "build",
        "c001",
        "quiet opening",
    )
    assert cut.clips[2].crops["square"].x == 0.4
    assert (cut.settings.song.start, cut.settings.length) == (1, 4.366667)
    assert assemble_step(folder, day(folder)).status(needs={}).status == "ready"
    assert built(folder, plan)["revision"] == 2  # The same, so no new one.

    # What is printed can be changed and built again.
    edit_now = printed(folder)
    assert edit_now["song_start"] == 1
    assert edit_now["clips"][0]["until"] == "4b"
    assert edit_now["clips"][1] == {
        "clip": "c002",
        "in": 0.5,
        "until": 3.733334,
        "speed": 0.6,
    }
    edit_now["clips"][1]["in"] = 1
    built(folder, edit_now)
    changed = now(folder)
    assert [c.in_ for c in changed.clips] == [3.2, 1, 9]
    assert [c.length for c in changed.clips] == pytest.approx(
        [c.length for c in cut.clips]
    )
    edit(folder, "undo")
    assert now(folder).clips == cut.clips
    edit(folder, "undo")
    assert outing_settings(folder, day(folder)).length == 12
    assert now(folder) == before

    # The first and last beats can be named, and a reel of a second is enough.
    short = {"song_start": 1.053, "clips": [{"clip": "c004", "in": 0, "until": 1}]}
    assert built(folder, short, "--dry-run")["bars"] == []  # One starts as it ends.
    # A beat 0.1 s before the start still counts, as beat 0.
    early = {"song_start": 1.133, "clips": [{"clip": "c004", "in": 0, "until": "4b"}]}
    assert built(folder, early, "--dry-run")["cuts"] == [1.933333]
    ends = {"song_start": 0, "clips": [{"clip": "c004", "in": 0, "until": "0.5b"}]}
    ends["clips"].append({"clip": "c001", "in": 0, "until": 2.04})
    ends["clips"].append({"clip": "c002", "in": 1, "until": "8b"})
    # A shot can be one frame, as slow as allowed, or end where its clip ends.
    ends["clips"].append({"clip": "c003", "in": 9, "until": 5.1})
    slow = {"clip": "c004", "in": 0, "until": 5.133333, "speed": 1 / TOLERANCE}
    ends["clips"].append(slow)
    cuts = [0.266667, 2.033333, 4.1, 5.1, 5.133333]
    assert built(folder, ends, "--dry-run")["cuts"] == cuts

    # Cutting again keeps every shot.
    built(folder, plan)
    assert pmag("assemble").exit_code == 0
    pmag("set", "pacing.high=1 beat")
    assert [(c.file, c.in_, c.out) for c in now(folder).clips] == [
        (c.file, c.in_, c.out) for c in cut.clips
    ]

    # Another alternative is built on, the song is analysed when it changed, and an
    # edit without a revision starts with a. A clip that is gone is named.
    assert pmag("assemble", "--alternatives", 2).exit_code == 0
    edit(folder, "pick", "b")
    assert built(folder, short, "--dry-run")["alternative"] == "b"
    first = now(folder).clips[0]
    library = folder.state / "library.json"
    footage = Library.load(library)
    Library(files=[f for f in footage.files if f.id != first.file]).save(library)
    assert f"The file of clip {first.slot} is gone" in pmag("build").stderr
    footage.save(library)
    asked = []
    monkeypatch.setattr("pocketmagpie.edit.analyse_song", lambda *a: asked.append(a))
    (folder.state / "outings/day/audio").mkdir()
    song_path(folder, day(folder)).touch()
    built(folder, short, "--dry-run")
    assert asked == [(folder, day(folder))]
    (folder.state / "outings/day/edits/head.json").unlink()
    assert built(folder, short, "--dry-run")["alternative"] == "a"


def test_a_stopped_build_leaves_the_settings_as_they_were(folder, monkeypatch):
    before = outing_settings(folder, day(folder))

    def stop(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr("pocketmagpie.edit.add_revision", stop)
    plan = {"song_start": 1.0, "clips": [{"clip": "c001", "in": 0, "until": 2}]}
    assert pmag("build", json.dumps(plan)).exit_code != 0
    assert outing_settings(folder, day(folder)) == before


def test_build_names_every_wrong_shot_and_saves_nothing(folder):
    before = now(folder), outing_settings(folder, day(folder))

    def refused(plan):
        text = plan if isinstance(plan, str) else json.dumps(plan)
        result = pmag("build", text)
        assert result.exit_code == 1, result.stdout
        assert (now(folder), outing_settings(folder, day(folder))) == before
        return result.stderr

    def shot(clip="c001", start=0, until=2, **more):
        return {"clip": clip, "in": start, "until": until, **more}

    plan = [shot(typo=1), shot("c009"), shot(start=8, until=9), shot(typo=1)]
    wrong = refused({"clips": plan})
    assert "Shot 1: typo: Extra inputs are not permitted" in wrong
    assert "Shot 4: typo: Extra inputs are not permitted" in wrong
    assert "Shot 2: c009 isn't one of c001, c002, c003, c004" in wrong
    assert "Shot 3: c001 ends at 10.00 s, so until can be at most 4.00" in wrong
    for plan, message in (
        ({"clips": [shot(until=2), shot(until=2)]}, "until must be after 2.00 s"),
        ({"clips": [shot(start=11)]}, "ends at 10.00 s, so until can be at most 0.00"),
        ({"clips": [shot(start=8.5)]}, "ends at 10.00 s, so until can be at most 1.50"),
        ({"clips": [shot(start=8, until=3, speed=2)]}, "can be at most 1.00"),
        ({"clips": [shot(speed=0.2)]}, "slowest speed of c001 is 1"),
        ({"clips": [shot(crops={"round": {}})]}, "no format 'round'"),
        ({"clips": [shot(until="40b")]}, "Shot 1: until: the reel has beats 0b to 31b"),
        ({"clips": [shot(until=0.5)]}, "shorter than a second"),
        ({"song_start": 15, "clips": [shot()]}, "but the song ends at 16.00 s"),
        ({"clips": []}, "clips: List should have at least 1 item"),
        ({"clips": [shot(until=1e308)]}, "less than or equal to 86400"),
        ({"clips": [shot(until=True)]}, "must be a number or a beat"),
        ({"clips": [shot(until="4")]}, "must be a number or a beat such as 4b"),
        ({"song_start": 15.95, "clips": [shot(until="4b")]}, "the reel has no beats"),
        ({"song_start": "abc", "clips": [shot()]}, "song_start: Input should be"),
        ("not json", "isn't JSON that build can read"),
        ("[1]", "isn't JSON that build can read"),
    ):
        assert message in refused(plan)
