import json
import shutil
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from test_song import kicks
from typer.testing import CliRunner

from pocketmagpie import assemble as assembler
from pocketmagpie import edit as edit_module
from pocketmagpie import edit_parts
from pocketmagpie import song as songlib
from pocketmagpie.analyse import Scores, Shot, Shots
from pocketmagpie.assemble import (
    TOLERANCE,
    Revision,
    _seconds,
    add_revision,
    assemble_step,
    load_revision,
)
from pocketmagpie.cli import app
from pocketmagpie.collage import Cell, Collage
from pocketmagpie.colour import Grade, Tone
from pocketmagpie.edit import Heard, Part, _hold_problem, wrong_fields
from pocketmagpie.effects import Use
from pocketmagpie.effects.base import KeyedColour
from pocketmagpie.framing import Crop, Subject, main_subject
from pocketmagpie.insets import Inset, InsetBox
from pocketmagpie.notes import set_brief
from pocketmagpie.pitches import Pitch, Pitches, StoryShot
from pocketmagpie.project import change_settings, project_settings
from pocketmagpie.scan import File, Library, Video
from pocketmagpie.song import Bar, Beats, Song, load_song, song_path, song_step
from pocketmagpie.songs import known_beats
from pocketmagpie.state import (
    Director,
    State,
    UserError,
    activities,
    frame_at,
    open_folder,
)
from pocketmagpie.steady import Held, Steady

BEAT = 0.5
FADE = {"way": "out", "colour": "black", "ease": "linear", "amount": 1.0}


@pytest.fixture
def folder(tmp_path):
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
    Library(files=files).save(folder.analysis / "library.json")
    place = folder.artifacts
    shots = []
    for number, id in enumerate(ids):
        quality = 0.9 - number / 10
        scores = dict.fromkeys(("steadiness", "sharpness", "exposure"), quality)
        window = {"in": 2, "out": 8, "total": quality}
        motion = Scores(**scores, motion=number / 10)
        shots.append(Shot(id=f"{id}1", file=id, scores=motion, **window))
    Shots(shots=shots, lengths=dict.fromkeys(ids, 10)).save(
        folder.analysis / "shots.json"
    )
    bars = [
        Bar(start=2 * n, end=2 * n + 2, energy=0, band="low" if n < 4 else "high")
        for n in range(8)
    ]
    beats = [BEAT * n for n in range(32)]
    tune = Song(duration=16, beats=beats, downbeats=beats[::4], bars=bars)
    tune.save(place / "beats.json")
    song_step(folder).run(lambda: (None, []))
    pmag("set", "length=12")
    assert pmag("assemble").exit_code == 0
    return folder


def pmag(command, *args):
    words = command.split()
    return CliRunner().invoke(app, [*words, *map(str, args)])


def edit(folder, command, *args):
    result = pmag(f"edit {command}", *args)
    assert result.exit_code == 0, result.stderr
    return now(folder)


def now(folder):
    return load_revision(folder)


def lengths(cut):
    return [round(clip.length, 3) for clip in cut.clips]


def test_each_edit_is_a_revision_and_nothing_else_changes(folder):
    first = now(folder)
    assert lengths(first) == [4, 4, 1, 1, 1, 1]
    cut = edit(folder, "swap", 2, "d1")
    assert (cut.revision, cut.parent, cut.command) == (2, 1, "edit swap 2 d1")
    changed = cut.clips[1]
    assert (changed.shot, changed.file, changed.pinned) == ("d1", "d", True)
    assert (changed.in_, changed.out) == (3, 7)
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
    assert later.out - later.in_ == pytest.approx(4.5, abs=1e-5)

    look = edit(folder, "look", "warm_film", "--strength", 0.2)
    assert look.settings.look.model_dump() == {"preset": "warm_film", "strength": 0.2}
    assert edit(folder, "look", "null").settings.look.strength == 0.2
    assert assemble_step(folder).status(needs={}).status == "ready"
    history = (folder.artifacts / "history.jsonl").read_text().splitlines()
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
    shots = folder.analysis / "shots.json"
    found = Shots.load(shots)
    found.lengths["d"] = 3.5
    found.save(shots)
    assert "shorter than" in pmag("edit swap", 1, "d1").stderr
    found.lengths["d"] = 4.5
    found.save(shots)
    assert edit(folder, "swap", 1, "d1").clips[0].out == 4.5
    library = Library.load(folder.analysis / "library.json")
    library.files[3].missing = True
    library.save(folder.analysis / "library.json")
    assert "no shot 'd1'" in pmag("edit swap", 2, "d1").stderr


def test_a_speed_change_keeps_the_length_and_stays_in_the_clip(folder):
    library = Library.load(folder.analysis / "library.json")
    for file, fps in zip(library.files, (30, 29.97, 119.9, 24), strict=True):
        file.video.fps = fps
    library.save(folder.analysis / "library.json")
    pmag("set", "slowmo_in=null")
    edit(folder, "swap", 1, "c1")
    edit(folder, "unpin", 1)
    slow = edit(folder, "speed", 1, 0.25)
    assert slow.command == "edit speed 1 0.25"
    kept = slow.clips[0]
    assert (kept.in_, kept.out, kept.length) == (4.5, 5.5, 4)
    assert kept.pinned
    for value in (0.009, "nan"):
        message = "slowest speed of clip 1 is 0.01. Fix: choose 0.01 or more"
        assert message in pmag("edit speed", 1, value).stderr
    shorter = edit(folder, "trim", 1, "--out", "-1").clips[0]
    assert (shorter.in_, shorter.out, shorter.length) == (4.5, 5.25, 3)
    longer = edit(folder, "trim", 1, "--in", "-1").clips[0]
    assert (longer.in_, longer.out, longer.length) == (4.25, 5.25, 4)
    assert edit(folder, "pace", "high", "1 beat").clips[0] == longer
    for shot in ("a1", "b1", "d1"):
        clip = edit(folder, "swap", 1, shot).clips[0]
        assert (clip.speed, clip.length) == (1, 4)
    fast = edit(folder, "speed", 1, 2.4).clips[0]
    assert (fast.in_, fast.out) == (0.2, 9.8)
    assert "12.00 s of footage" in pmag("edit speed", 1, 3).stderr
    edit(folder, "swap", 1, "c1")
    edit(folder, "trim", 1, "--in", "-3")
    edit(folder, "trim", 1, "--out", "-3.833333")
    shots = Shots.load(folder.analysis / "shots.json")
    shots.lengths["c"] = 3.166667
    shots.save(folder.analysis / "shots.json")
    edit(folder, "speed", 1, 0.25)
    whole = edit(folder, "speed", 1, 1).clips[0]
    assert (whole.in_, whole.out) == (0, 3.166667)


def test_colours_are_matched_to_the_typical_clip(folder):
    place = folder.analysis / "shots.json"
    shots = Shots.load(place)
    levels = {"a": [0.3] * 8 + [0.4] * 9, "b": [0.4] * 90, "c": [0.4], "d": [0.46]}
    shots.tones = {
        id: [Tone(light=light, black=0, white=1) for light in found]
        for id, found in levels.items()
    }
    shots.save(place)
    edit(folder, "swap", 1, "a1")
    moved = edit(folder, "move", 1, "--to", 3)
    pmag("set", "colour_match=1")
    cut = now(folder)
    gammas = {clip.shot: clip.gamma for clip in cut.clips}
    assert gammas["b1"] is gammas["c1"] is None
    assert gammas["d1"][0] > 1
    assert gammas["a1"][0] < 1
    order = [clip.shot for clip in cut.clips]
    assert order == [clip.shot for clip in moved.clips]
    pmag("set", "colour_match=0")
    assert {clip.gamma for clip in now(folder).clips} == {None}


def test_an_older_cut_without_saved_settings_keeps_its_look_and_matching(folder):
    pmag("set", "look.preset=muted_film", "colour_match=0.5", "length=30")
    assert pmag("assemble").exit_code == 0
    (folder.artifacts / "project.json").unlink()
    cut = edit(folder, "speed", 1, 0.9)
    assert (cut.settings.look.preset, cut.settings.colour_match) == ("muted_film", 0.5)


def test_a_crop_is_yours_or_around_the_subject(folder):
    place = folder.analysis / "shots.json"
    shots = Shots.load(place)
    people = [Subject(kind="person", box=(n / 10, 0, 0.1, 0.5)) for n in range(10)]
    shots.subjects = {"c": [[person] for person in people]}
    shots.save(place)
    clip = edit(folder, "swap", 1, "c1").clips[0]
    assert (clip.in_, clip.out) == (3, 7)
    assert clip.subject == pytest.approx((0.45, 0, 0.1, 0.5))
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
    assert now(folder).clips == cut.clips
    assert edit(folder, "crop", 1, "--format", "square").clips[0].crops == {}
    assert "no format" in pmag("edit crop", 1, "--format", "round").stderr
    edit(folder, "crop", 1, "--format", "square", "--x", "0")
    assert edit(folder, "swap", 1, "d1").clips[0].crops == {}


def test_a_crop_can_fit_a_clip_and_say_what_shows_behind_it(folder):
    cut = edit(
        folder, "crop", 1, "--format", "square", "--mode", "fit", "--behind", "blur"
    )
    assert cut.clips[0].crops == {"square": Crop(mode="fit", behind="blur")}
    assert cut.clips[0].pinned
    assert cut.command == "edit crop 1 --format square --mode fit --behind blur"


def test_what_a_crop_leaves_out_stays(folder):
    edit(folder, "crop", 1, "--format", "square", "--mode", "fit", "--behind", "blur")
    cut = edit(folder, "crop", 1, "--format", "square", "--behind", "#112233")
    assert cut.clips[0].crops == {"square": Crop(mode="fit", behind="#112233")}


def test_null_takes_the_choice_of_a_crop_away(folder):
    edit(folder, "crop", 1, "--format", "square", "--mode", "fit", "--behind", "blur")
    cut = edit(
        folder, "crop", 1, "--format", "square", "--mode", "null", "--behind", "null"
    )
    assert cut.clips[0].crops == {"square": Crop()}


def test_a_colour_in_the_recorded_command_can_be_pasted_in_a_shell(folder):
    cut = edit(
        folder, "crop", 1, "--format", "square", "--mode", "fit", "--behind", "#112233"
    )
    assert cut.command == ("edit crop 1 --format square --mode fit --behind '#112233'")


def test_fitting_a_placed_clip_drops_its_placement(folder):
    edit(folder, "crop", 1, "--format", "square", "--x", "0.3", "--zoom", "2")
    cut = edit(folder, "crop", 1, "--format", "square", "--mode", "fit")
    assert cut.clips[0].crops == {"square": Crop(mode="fit")}


def test_a_clip_that_fills_cannot_say_what_shows_behind_it(folder):
    said = pmag("edit crop", 1, "--format", "square", "--behind", "blur")
    assert "Clip 1 fills square" in said.stderr
    assert "Fix: add --mode fit" in said.stderr


def test_a_placed_clip_in_a_format_that_fits_cannot_say_what_shows_behind_it(folder):
    pmag("set", "framing.default_mode=fit")
    edit(folder, "crop", 1, "--format", "square", "--x", "0.3")
    said = pmag("edit crop", 1, "--format", "square", "--behind", "blur")
    assert "Fix: add --mode fit" in said.stderr


def test_a_clip_in_a_format_that_fits_can_say_what_shows_behind_it(folder):
    pmag("set", "framing.default_mode=fit")
    cut = edit(folder, "crop", 1, "--format", "square", "--behind", "blur")
    assert cut.clips[0].crops == {"square": Crop(behind="blur")}


def test_a_crop_with_nothing_chosen_stays_as_a_pinned_fill(folder):
    cut = edit(folder, "crop", 1, "--format", "square", "--zoom", "1")
    assert cut.clips[0].crops == {"square": Crop(zoom=1)}


def test_a_wrong_colour_behind_a_clip_is_refused_with_one_fix(folder):
    said = pmag("edit crop", 1, "--format", "square", "--behind", "red")
    assert "Value error" not in said.stderr
    assert said.stderr.count("Fix:") == 1
    assert "Fix: use black, blur or a colour such as #1a1a1a" in said.stderr


def test_a_wrong_colour_behind_every_shot_is_refused_with_one_fix(folder):
    said = pmag("set", "framing.behind=red")
    assert said.stderr.count("Fix:") == 1
    assert "black, blur or a colour" in said.stderr


def test_a_grade_is_for_one_clip_or_the_whole_reel(folder):
    cut = edit(folder, "grade", "--clip", 2, "--exposure", 0.3)
    assert cut.command == "edit grade --clip 2 --exposure 0.3"
    assert [clip.grade for clip in cut.clips] == [Grade(), Grade(exposure=0.3)] + [
        Grade()
    ] * 4
    assert cut.clips[1].pinned
    assert assemble_step(folder).status(needs={}).status == "ready"
    cut = edit(folder, "grade", "--clip", 2, "--warmth", 0.2)
    assert cut.clips[1].grade == Grade(exposure=0.3, warmth=0.2)
    cut = edit(folder, "grade", "--clip", 2, "--reset", "--tint", -0.1)
    assert cut.clips[1].grade == Grade(tint=-0.1)
    assert cut.command == "edit grade --clip 2 --reset --tint -0.1"
    assert pmag("assemble").exit_code == 0
    assert now(folder).clips[1].grade == Grade(tint=-0.1)

    shots = [clip.shot for clip in cut.clips]
    reel = edit(folder, "grade", "--contrast", 0.4, "--saturation", -0.2)
    assert reel.command == "edit grade --contrast 0.4 --saturation -0.2"
    assert reel.settings.grade == Grade(contrast=0.4, saturation=-0.2)
    assert [clip.shot for clip in reel.clips] == shots
    assert edit(folder, "grade", "--saturation", 0.1).settings.grade.contrast == 0.4
    assert edit(folder, "grade", "--reset").settings.grade == Grade()
    assert edit(folder, "grade", "--reset", "--clip", 2).clips[1].grade == Grade()
    inputs = assemble_step(folder).inputs()
    assert "settings.grade" not in inputs
    assert inputs["settings.min_rating"] == str(project_settings(folder).min_rating)
    assert assemble_step(folder).status(needs={}).status == "ready"

    edit(folder, "grade", "--clip", 1, "--exposure", 1)
    assert edit(folder, "swap", 1, "d1").clips[0].grade == Grade()


def test_a_grade_that_is_wrong_or_missing_is_refused(folder):
    assert "--exposure" in pmag("edit grade").stderr
    assert "exposure" in pmag("edit grade", "--exposure", 3).stderr
    assert "exposure" in pmag("edit grade", "--clip", 1, "--exposure", 3).stderr
    assert "no clip 9" in pmag("edit grade", "--clip", 9, "--tint", 1).stderr
    assert "no clip 0" in pmag("edit grade", "--clip", 0, "--tint", 1).stderr


def test_a_following_crop_keeps_the_subject_of_each_second_in_the_cut(folder):
    place = folder.analysis / "shots.json"
    shots = Shots.load(place)
    people = [Subject(kind="person", box=(n / 10, 0, 0.1, 0.5)) for n in range(10)]
    shots.subjects = {"c": [[person] for person in people]}
    shots.save(place)
    plain = edit(folder, "swap", 1, "c1")
    assert (plain.clips[0].in_, plain.clips[0].out) == (3, 7)
    assert plain.clips[0].track == []
    followed = pmag("set", "framing.follow=true")
    assert followed.exit_code == 0, followed.stderr
    track = now(folder).clips[0].track
    assert [point.at for point in track] == [2.5, 3.5, 4.5, 5.5, 6.5, 7.5]
    assert track[0].box == pytest.approx((0.2, 0, 0.1, 0.5))
    assert track[-1].box == pytest.approx((0.7, 0, 0.1, 0.5))
    assert [clip.shot for clip in now(folder).clips] == [
        clip.shot for clip in plain.clips
    ]
    pmag("set", "framing.follow=false")
    assert all(clip.track == [] for clip in now(folder).clips)


def test_slow_motion_files_are_slowed(folder):
    library = Library.load(folder.analysis / "library.json")
    library.files[0].video.fps = 120
    library.files[1].video.fps = 60
    library.save(folder.analysis / "library.json")
    pmag("set", "must_include=a1,b1", "pacing.high=1 bar", "slowmo_in=low,mid,high")
    speeds = {clip.shot: clip.speed for clip in now(folder).clips}
    assert speeds["a1"] == 0.25
    assert speeds["b1"] == 1
    assert sum(lengths(now(folder))) == 12
    assert " at 0.25x  " in pmag("assemble").stdout


def test_a_failed_command_leaves_the_cut_as_it_was(folder):
    cut, place = now(folder), folder.artifacts
    (place / "history.jsonl").unlink()
    (place / "history.jsonl").mkdir()
    for command in ("edit swap 1 d1", "set length=8"):
        assert CliRunner().invoke(app, command.split()).exit_code != 0
    assert now(folder) == cut
    assert len(list(place.glob("edits/a/*"))) == 1


def test_an_edit_never_hides_what_changed_since_the_cut(folder, monkeypatch):
    change_settings(folder, {"length": 10})
    assert "Fix: pmag assemble" in pmag("edit pin", 2).stderr
    tune = load_song(folder)
    (folder.artifacts / "audio").mkdir()
    song_path(folder).touch()
    monkeypatch.setattr("pocketmagpie.assemble.song_changes", lambda folder: [])
    beats = folder.artifacts / "beats.json"
    song_step(folder).run(lambda: (None, [beats]))
    pmag("assemble")
    moved = edit(folder, "move", 1, "--to", 3)
    change_settings(folder, {"song": {"downbeat_offset": 1}})

    def analyse(folder, known):
        offset = project_settings(folder).song.downbeat_offset
        other = tune.model_copy(update={"downbeats": [BEAT * offset]})
        song_step(folder).run(lambda: (other.save(beats), [beats]))

    monkeypatch.setattr("pocketmagpie.assemble.analyse_song", analyse)
    assert pmag("assemble").exit_code == 0
    assert load_song(folder).downbeats == [BEAT]
    assert edit(folder, "undo") == moved
    analyse(folder, None)
    assert load_song(folder).downbeats == [0]
    assert assemble_step(folder).status(needs={}).status == "ready"


def test_undo_does_not_outlast_a_shorter_song(folder):
    place = folder.artifacts
    pmag("set", "length=6")
    tune = load_song(folder)
    tune.model_copy(update={"duration": 9}).save(place / "beats.json")
    result = pmag("edit undo")
    assert "longer than the song" in result.stderr
    assert (now(folder).revision, now(folder).settings.length) == (2, 6)
    assert project_settings(folder).length == 6
    tune.model_copy(update={"duration": 3}).save(place / "beats.json")
    assert sum(lengths(edit(folder, "trim", 1, "--out", "-0.5"))) == 5.5
    tune.model_copy(update={"duration": 12}).save(place / "beats.json")
    edit(folder, "undo")
    assert sum(lengths(edit(folder, "undo"))) == 12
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
    assert lengths(cut) == [2, 3.8, 2.2, 1, 1, 1, 1]
    mine = [(c.in_, c.out) for c in cut.clips if c.file == kept[1].file]
    for (_, before), (after, _) in zip(sorted(mine), sorted(mine)[1:], strict=False):
        assert before <= after
    assert pmag("assemble").exit_code == 0
    assert now(folder) == cut

    pmag("set", "length=6")
    short = now(folder)
    assert [clip.pinned for clip in short.clips] == [False, True, True]
    assert sum(lengths(short)) == pytest.approx(6)
    pmag("set", "length=12")
    edit(folder, "unpin", 2)
    edit(folder, "unpin", len(now(folder).clips))
    edit(folder, "unpin", 3)
    pmag("assemble")
    assert lengths(now(folder)) == [2, 2, 2, 2, 1, 1, 1, 1]


def test_unpin_all_lets_every_clip_go_in_one_revision(folder):
    edit(folder, "pin", 1)
    before = edit(folder, "pin", 3)
    result = pmag("edit unpin", "--all", "--json")
    assert result.exit_code == 0, result.stderr
    assert json.loads(result.stdout)["revision"] == before.revision + 1
    assert not any(clip.pinned for clip in now(folder).clips)
    assert "not both" in pmag("edit unpin", 1, "--all").stderr
    assert "--all" in pmag("edit unpin").stderr
    assert now(folder).revision == before.revision + 1


def test_pinned_clips_that_outlast_the_song_are_refused(folder):
    for number in range(1, 7):
        edit(folder, "pin", number)
    refused = pmag("set", "song.start=6").stderr
    assert "pmag edit unpin <number>" in refused and "pmag edit unpin --all" in refused
    assert now(folder).revision == 7
    assert assemble_step(folder).status(needs={}).status == "ready"
    edit(folder, "unpin", 1)
    assert pmag("set", "song.start=6").exit_code == 0
    assert sum(lengths(now(folder))) == pytest.approx(10)


def test_changing_the_steps_per_beat_keeps_the_hand_built_clips(folder):
    swapped = edit(folder, "swap", 2, "d1")
    assert pmag("set", "song.steps_per_beat=3").exit_code == 0
    assert now(folder).clips == swapped.clips
    assert edit(folder, "swap", 1, "d1").clips[1:] == swapped.clips[1:]


def test_undo_and_redo_restore_the_settings_of_that_revision(folder):
    original = now(folder)
    paced = edit(folder, "pace", "high", "1 beat")
    edit(folder, "swap", 1, "d1")
    change_settings(folder, {"song": {"fade_out": 3}})
    edit(folder, "undo")
    assert edit(folder, "undo") == original
    settings = project_settings(folder)
    assert settings.pacing == original.settings.pacing
    assert settings.song.fade_out == 3
    assert "settings.song" in pmag("why", "assemble").stdout
    assert edit(folder, "redo") == paced
    assert project_settings(folder).pacing.high == "1 beat"
    edit(folder, "undo")
    other = edit(folder, "swap", 1, "c1")
    assert (other.revision, other.parent) == (4, 1)
    assert "no revision" in pmag("edit redo").stderr
    edit(folder, "undo")
    assert edit(folder, "redo") == other


def test_alternatives_are_other_cuts_around_the_same_pins(folder, monkeypatch):
    pinned = edit(folder, "swap", 1, "d1").clips[0]
    shown = pmag("assemble", "--alternatives", 3).stdout
    assert "pmag edit pick b" in shown
    first = now(folder)
    assert first.alternative == "a"
    (folder.artifacts / "edits/b/r0001.json").unlink()
    (folder.artifacts / "edits/c/r0001.json").unlink()
    with monkeypatch.context() as patch:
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
    assert pmag("assemble", "--alternatives", 2).exit_code == 0
    assert now(folder) == others[1]
    changed = edit(folder, "pace", "high", "1 beat")
    assert (changed.alternative, changed.revision) == ("c", 2)
    pmag("assemble", "--alternatives", 2)
    assert now(folder) == changed
    assert [edit(folder, "pick", x).revision for x in "ab"] == [4, 2]
    assert assemble_step(folder).status(needs={}).status == "ready"


def test_hero_shots_are_added_one_by_one(folder):
    preview = pmag("edit hero", "d1", "--at", "high", "--dry-run").stdout
    assert "hero_shots = ['d1@high']" in preview
    assert now(folder).revision == 1
    cut = edit(folder, "hero", "d1", "--at", "high")
    assert (cut.clips[2].shot, cut.command) == ("d1", "edit hero d1 --at high")
    cut = edit(folder, "hero", "c1")
    assert (cut.settings.hero_shots, cut.command) == (["c1", "d1@high"], "edit hero c1")
    assert edit(folder, "hero", "c1") == cut
    cut = edit(folder, "hero", "d1")
    assert cut.settings.hero_shots == ["d1", "c1"]
    assert (cut.clips[2].shot, cut.clips[-1].shot) == ("d1", "c1")
    for wrong, message in (("x1", "no shot x1"), ("a1 --at top", "hero_shots")):
        assert message in pmag("edit hero", *wrong.split()).stderr
    assert "can't be excluded" in pmag("set", "exclude=b1,c1").stderr
    assert now(folder) == cut
    place = folder.analysis / "shots.json"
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
    path = folder.analysis / "shots.json"
    shots = Shots.load(path)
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
    assert project_settings(folder).ratings == {"a1": 1}
    pmag("set", "ratings=null")
    assert now(folder).settings.ratings == {}
    assert assemble_step(folder).status(needs={}).status == "ready"


def test_pick_goes_to_the_newest_revision_of_an_alternative(folder):
    cut = now(folder)
    for number in (1, 2):
        new = {"alternative": "b", "revision": number, "command": "assemble"}
        path = folder.artifacts / f"edits/b/r000{number}.json"
        Revision.model_validate(cut.model_dump(by_alias=True) | new).save(path)
    picked = edit(folder, "pick", "b")
    assert (picked.alternative, picked.revision) == ("b", 2)
    changed = edit(folder, "swap", 1, "d1")
    assert (changed.alternative, changed.revision, changed.parent) == ("b", 3, 2)
    shown = json.loads(pmag("edit undo", "--json").stdout)
    assert (shown["alternative"], shown["revision"], shown["clips"]) == ("b", 2, 6)
    assert edit(folder, "pick", "b").revision == 2
    assert edit(folder, "pick", "a") == cut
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


def off_frame_beats(folder):
    slow_second_file(folder)
    beats = [round(0.51 * n + 0.013, 3) for n in range(31)]
    path = folder.artifacts / "beats.json"
    tune = load_song(folder)
    tune.model_copy(update={"beats": beats, "downbeats": beats[::4]}).save(path)


def test_build_makes_exactly_the_edit_that_is_given(folder, monkeypatch):
    off_frame_beats(folder)
    before = now(folder)
    plan = {
        "song_start": 1.0,
        "clips": [
            {"clip": "c001", "in": 3.2, "until": "4b", "why": "quiet opening"},
            {"clip": "c002", "in": 0.5, "until": 3.75, "speed": 0.6},
            {
                "clip": "c003",
                "in": 9,
                "until": "8.5b",
                "crops": {"square": {"x": 0.4}},
                "grade": {"exposure": 0.3},
            },
        ],
    }
    assert built(folder, plan, "--dry-run")["revision"] is None
    assert now(folder) == before
    result = built(folder, plan)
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
    assert cut.clips[2].grade == Grade(exposure=0.3)
    assert (cut.settings.song.start, cut.settings.length) == (1, 4.366667)
    assert assemble_step(folder).status(needs={}).status == "ready"
    assert built(folder, plan)["revision"] == 2

    edit_now = printed(folder)
    assert edit_now["song_start"] == 1
    assert edit_now["clips"][0]["until"] == "4b"
    assert edit_now["clips"][1] == {
        "clip": "c002",
        "in": 0.5,
        "until": "7.25b",
        "speed": 0.6,
        "then": {"transition": "cut"},
    }
    assert edit_now["clips"][2]["grade"] == {"exposure": 0.3}
    assert "grade" not in edit_now["clips"][0]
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
    assert project_settings(folder).length == 12
    assert now(folder) == before

    short = {"song_start": 1.053, "clips": [{"clip": "c004", "in": 0, "until": 1}]}
    assert built(folder, short, "--dry-run")["bars"] == []
    early = {"song_start": 1.133, "clips": [{"clip": "c004", "in": 0, "until": "4b"}]}
    assert built(folder, early, "--dry-run")["cuts"] == [1.933333]
    ends = {"song_start": 0, "clips": [{"clip": "c004", "in": 0, "until": "0.5b"}]}
    ends["clips"].append({"clip": "c001", "in": 0, "until": 2.04})
    ends["clips"].append({"clip": "c002", "in": 1, "until": "8b"})
    ends["clips"].append({"clip": "c003", "in": 9, "until": 5.1})
    slow = {"clip": "c004", "in": 0, "until": 5.133333, "speed": 1 / TOLERANCE}
    ends["clips"].append(slow)
    cuts = [0.266667, 2.033333, 4.1, 5.1, 5.133333]
    assert built(folder, ends, "--dry-run")["cuts"] == cuts

    built(folder, plan)
    assert pmag("assemble").exit_code == 0
    pmag("set", "pacing.high=1 beat")
    assert [(c.file, c.in_, c.out) for c in now(folder).clips] == [
        (c.file, c.in_, c.out) for c in cut.clips
    ]

    assert pmag("assemble", "--alternatives", 2).exit_code == 0
    edit(folder, "pick", "b")
    assert built(folder, short, "--dry-run")["alternative"] == "b"
    first = now(folder).clips[0]
    library = folder.analysis / "library.json"
    footage = Library.load(library)
    Library(files=[f for f in footage.files if f.id != first.file]).save(library)
    assert f"The file of clip {first.slot} is gone" in pmag("build").stderr
    footage.save(library)
    asked = []
    monkeypatch.setattr("pocketmagpie.edit.analyse_song", lambda *a: asked.append(a))
    (folder.artifacts / "audio").mkdir()
    song_path(folder).touch()
    built(folder, short, "--dry-run")
    assert [(a, b.func, b.args) for a, b in asked] == [(folder, known_beats, (folder,))]
    (folder.artifacts / "edits/head.json").unlink()
    assert built(folder, short, "--dry-run")["alternative"] == "a"


def test_a_stopped_build_leaves_the_settings_as_they_were(folder, monkeypatch):
    before = project_settings(folder)

    def stop(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr("pocketmagpie.edit.add_revision", stop)
    plan = {"song_start": 1.0, "clips": [{"clip": "c001", "in": 0, "until": 2}]}
    assert pmag("build", json.dumps(plan)).exit_code != 0
    assert project_settings(folder) == before


def test_build_refuses_clashing_text_settings_and_saves_nothing(folder, drawn):
    words = {"words": "a b", "font": "Inter", "size": 0.1, "colour": "white"}
    settings = words | {"piece": "word", "times": [0, 0.5]}
    title = {"effect": "text", "from": 0, "to": 2, "settings": settings}
    clips = [{"clip": "c001", "in": 0, "until": 2}]
    built(folder, {"clips": clips, "effects": [title]})
    before = now(folder)
    changes = [{"set": "effects/1/settings/gap", "to": 0.1}]

    result = pmag("build", "--changes", json.dumps(changes))

    assert result.exit_code == 1, result.stdout
    assert "effect 1: text: times replaces gap and order" in result.stderr
    assert now(folder) == before


def test_build_names_every_wrong_shot_and_saves_nothing(folder):
    before = now(folder), project_settings(folder)

    def refused(plan):
        text = plan if isinstance(plan, str) else json.dumps(plan)
        result = pmag("build", text)
        assert result.exit_code == 1, result.stdout
        assert (now(folder), project_settings(folder)) == before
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
        ({"clips": [shot(speed=0.2, reverse=True)]}, "slowest speed of c001 is 1"),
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


def test_a_delayed_song_counts_beats_from_where_it_is_heard(folder):
    beats = [0.5 * n for n in range(32)]
    path = folder.artifacts / "beats.json"
    tune = load_song(folder).model_copy(
        update={"beats": beats, "downbeats": beats[::4]}
    )
    tune.save(path)
    clips = [
        {"clip": "c001", "in": 0, "until": "0b"},
        {"clip": "c002", "in": 0.5, "until": "4b"},
    ]
    plan = {"song_start": 1.0, "song_delay": 2.0, "clips": clips}
    result = built(folder, plan)
    assert (result["cuts"], result["bars"]) == ([2, 4], [2])
    edit_now = printed(folder)
    assert (edit_now["song_start"], edit_now["song_delay"]) == (1, 2)
    assert [clip["until"] for clip in edit_now["clips"]] == ["0b", "4b"]
    assert built(folder, edit_now)["revision"] == result["revision"]
    edit(folder, "undo")
    assert project_settings(folder).song.delay == 0

    long = {"song_start": 13, "song_delay": 2}
    shot = {"clip": "c001", "in": 0, "until": 5}
    built(folder, long | {"clips": [shot]}, "--dry-run")
    refused = pmag("build", json.dumps(long | {"clips": [shot | {"until": 5.1}]}))
    assert "but the song ends at 16.00 s" in refused.stderr


def slow_second_file(folder):
    footage = Library.load(folder.analysis / "library.json")
    footage.files[1].video.fps = 60
    footage.save(folder.analysis / "library.json")


def test_keyed_speed_keeps_the_cut_and_follow_starts_where_the_shot_before_ended(
    folder,
):
    slow_second_file(folder)
    ramp = [{"at": 0, "value": 1}, {"at": 2, "value": 0.5}]
    plan = {
        "clips": [
            {"clip": "c002", "in": 0, "until": 2, "speed": ramp},
            {"clip": "c002", "in": "follow", "until": 3},
        ]
    }
    assert built(folder, plan)["cuts"] == [2, 3]
    first, second = now(folder).clips
    assert (first.in_, first.out, first.length) == (0, 1.5, pytest.approx(2))
    assert [key.at for key in first.speed] == [0, 2]
    assert (second.in_, second.out) == (1.5, 2.5)
    later = {
        "clips": [
            {
                **plan["clips"][0],
                "until": 3,
                "speed": [{"at": 2, "value": 1}, {"at": 3, "value": 0.5}],
            }
        ]
    }
    assert built(folder, later)["cuts"] == [3]
    assert now(folder).clips[0].speed[0].at == 2
    shown = printed(folder)["clips"][0]["speed"]
    assert [key["at"] for key in shown] == ["4b", "6b"]


def test_build_refuses_what_keyed_speed_and_follow_cannot_do(folder):
    slow_second_file(folder)
    before = now(folder)

    def refused(*clips):
        result = pmag("build", json.dumps({"clips": list(clips)}))
        assert result.exit_code == 1, result.stdout
        assert now(folder) == before
        return result.stderr

    def keys(*values):
        return [{"at": n, "value": value} for n, value in enumerate(values)]

    def shot(clip="c002", start=0, until=2, **more):
        return {"clip": clip, "in": start, "until": until, **more}

    assert "slowest speed of c002 is 0.5" in refused(
        shot(speed=keys(1, 0.4), reverse=True)
    )
    assert "sound is not allowed with keyed speed" in refused(
        shot(speed=keys(1, 0.6), sound=-6)
    )
    assert "speed key 4 (at 3) is outside the shot, 0 to 2" in refused(
        shot(speed=keys(1, 1, 1, 1))
    )
    assert "in follow needs a shot before it" in refused(shot(start="follow"))
    assert "but the shot before is of c001, not c002" in refused(
        shot("c001"), shot(start="follow", until=3)
    )
    assert "(4.00 s of footage is missing)" in refused(
        shot(start=8, until=3, speed=keys(2, 2))
    )
    assert "cut is" not in refused(shot(speed=keys(1, 0.6)), shot(speed=keys(0.4)))


def test_a_plain_speed_above_the_keyed_limit_still_prints_but_a_key_is_bounded():
    shot = {"clip": "c001", "in": 0, "until": 1}
    assert Part.model_validate({**shot, "speed": 150}).speed == 150
    with pytest.raises(ValueError, match="outside 0.01 to 100"):
        Part.model_validate({**shot, "speed": [{"at": 0, "value": 150}]})
    with pytest.raises(ValueError, match="greater than 0"):
        Part.model_validate({**shot, "speed": 0})


@pytest.mark.parametrize("last", [0.1013, 0.1371, 0.1555, 0.1777])
def test_what_build_printed_after_a_keyed_shot_builds_again(folder, last):
    footage = Library.load(folder.analysis / "library.json")
    footage.files[1].video.fps = 300
    footage.save(folder.analysis / "library.json")
    ramp = [
        {"at": 0, "value": 0.1011},
        {"at": 3.3333333, "value": last, "ease": [0.3, 0.1, 0.7, 0.9]},
    ]
    plan = {
        "clips": [
            {"clip": "c002", "in": 0, "until": 3.3333333, "speed": ramp},
            {
                "clip": "c002",
                "in": "follow",
                "until": 4.1,
                "speed": [{"at": 3.3333333, "value": 0.7}, {"at": 4.1, "value": 1}],
            },
        ]
    }
    built(folder, plan)
    again = pmag("build", json.dumps({"clips": printed(folder)["clips"]}), "--json")
    assert again.exit_code == 0, again.stderr


def ramp(first, last, values=(1, 0.6)):
    return [{"at": at, "value": value} for at, value in zip((first, last), values)]


def assert_builds_the_same_again(folder, plan):
    built(folder, plan)
    before = now(folder)
    built(folder, printed(folder))
    again = now(folder)
    assert (again.clips, again.insets) == (before.clips, before.insets)


@pytest.mark.parametrize(("name", "values"), [("speed", (1, 0.6)), ("soft", (0.05, 0))])
@pytest.mark.parametrize("cut", ["3b", "4b"], ids=["end of a shot", "start of a shot"])
def test_a_key_on_a_cut_that_is_between_frames_builds_again(folder, name, values, cut):
    off_frame_beats(folder)
    plan = {
        "clips": [
            {"clip": "c002", "in": 0, "until": cut, name: ramp(0, cut, values)},
            {"clip": "c002", "in": 3, "until": "8b", name: ramp(cut, "8b", values)},
        ]
    }
    assert_builds_the_same_again(folder, plan)


def test_keys_beside_a_beat_keep_their_own_times(folder):
    off_frame_beats(folder)
    speed = [
        {"at": "5b", "value": 1},
        {"at": 2.575, "value": 0.6},
        {"at": "6b", "value": 0.8},
    ]
    clips = [{"clip": "c002", "in": 0, "until": "8b", "speed": speed}]
    assert_builds_the_same_again(folder, {"clips": clips})
    shown = printed(folder)["clips"][0]["speed"]
    assert [key["at"] for key in shown] == ["5b", 2.575, "6b"]


@pytest.mark.parametrize(("at", "shown"), [("5b", "5b"), (2.575, 2.575)])
def test_a_sound_beside_a_beat_keeps_its_own_time(at, shown):
    beats = Beats([round(0.51 * n + 0.013, 3) for n in range(31)], 30, 2)
    heard = Heard.model_validate({"sound": "click", "at": at}, context=beats)
    assert heard.model_dump(context=beats)["at"] == shown


def test_move_keys_on_one_frame_are_refused(folder):
    off_frame_beats(folder)
    zoom = [{"at": "5b", "value": 1}, {"at": 2.575, "value": 1.5}]
    moves = [{"move": "frame", "settings": {"zoom": zoom}}]
    clips = [{"clip": "c002", "in": 0, "until": "8b", "moves": moves}]
    result = pmag("build", json.dumps({"clips": clips}))
    assert "Shot 1: move 1" in result.stderr
    assert "at the same time as key 1" in result.stderr


def test_a_key_on_the_edge_of_an_inset_that_is_between_frames_builds_again(folder):
    off_frame_beats(folder)
    shot = {"clip": "c001", "in": 0, "until": "12b"}
    box = {"x": 0.5, "y": 0.5, "width": 0.4, "height": 0.4}
    insets = [
        {
            "clip": "c002",
            "in": 0,
            "from": start,
            "to": end,
            "box": box,
            "speed": ramp(start, end),
        }
        for start, end in (("1b", "3b"), ("4b", "8b"))
    ]
    assert_builds_the_same_again(folder, {"clips": [shot], "insets": insets})


def test_build_refuses_two_keys_that_meet_on_the_cut(folder):
    off_frame_beats(folder)
    met = [{"at": "4b", "value": 1}, {"at": 2.066667, "value": 0.6}]
    plan = {
        "clips": [
            {"clip": "c002", "in": 0, "until": "4b"},
            {"clip": "c002", "in": 3, "until": "8b", "speed": met},
        ]
    }
    result = pmag("build", json.dumps(plan))
    assert result.exit_code == 1, result.stdout
    assert (
        "Shot 2: speed key 2 (at 2.06667): at the same time as key 1" in result.stderr
    )


def past_the_edge(warnings):
    return [each for each in warnings if "past the edge" in each]


def test_moves_are_kept_from_the_shot_in_seconds_from_its_start(folder):
    push = {"zoom": [{"at": 2, "value": 1}, {"at": "6b", "value": 1.4}]}
    plan = {
        "clips": [
            {"clip": "c001", "in": 0, "until": 2},
            {
                "clip": "c002",
                "in": 0,
                "until": 4,
                "moves": [{"move": "frame", "settings": push}],
            },
        ]
    }
    assert past_the_edge(built(folder, plan)["warnings"]) == []
    saved = now(folder).clips[1].moves[0]
    assert [key["at"] for key in saved.settings["zoom"]] == [0, 1]
    assert saved.settings["rotation"] == 0
    shown = printed(folder)["clips"][1]["moves"]
    assert [key["at"] for key in shown[0]["settings"]["zoom"]] == [2, 3]
    assert built(folder, printed(folder))["revision"] == 2
    assert edit(folder, "swap", 2, "d1").clips[1].moves == [saved]
    assert edit(folder, "move", 2, "--to", 1).clips[0].moves == [saved]
    assert built(folder, {"song_start": 0})["revision"] == 4
    assert now(folder).clips[0].moves == [saved]


def test_build_refuses_a_move_that_is_not_right_for_its_shot(folder):
    before = now(folder)

    def refused(*moves):
        plan = {"clips": [{"clip": "c001", "in": 0, "until": 2, "moves": list(moves)}]}
        result = pmag("build", json.dumps(plan))
        assert result.exit_code == 1, result.stdout
        assert now(folder) == before
        return result.stderr

    late = [{"at": 0, "value": 1}, {"at": 3, "value": 2}]
    assert "zoom: key 2 (at 3) is outside the shot, 0 to 2" in refused(
        {"move": "frame", "settings": {"zoom": late}}
    )
    assert "There is no move 'wobble'" in refused({"move": "wobble"})
    assert "zoom" in refused({"move": "frame", "settings": {"zoom": 9}})


def test_build_warns_with_times_where_a_move_shows_past_the_edge(folder):
    out = [{"at": 1, "value": 1}, {"at": 3, "value": 0.5}]
    move = {"move": "frame", "settings": {"zoom": out}}
    plan = {
        "clips": [
            {"clip": "c001", "in": 0, "until": 1},
            {"clip": "c002", "in": 0, "until": 3, "moves": [move]},
        ]
    }
    [warning] = built(folder, plan, "--dry-run")["warnings"]
    assert warning.startswith("Shot 2: a move shows past the edge of the picture in ")
    assert " from 1." in warning and warning.endswith(
        " to 3.00 s. Fix: zoom in more there"
    )


def test_build_warns_once_of_a_shake_that_crosses_the_edge_many_times(folder):
    closer = {"move": "frame", "settings": {"zoom": 1.05}}
    shaky = {"move": "shake", "settings": {"amount": 0.03}}
    shot = {"clip": "c001", "in": 0, "until": 3, "moves": [closer, shaky]}
    [warning] = past_the_edge(built(folder, {"clips": [shot]}, "--dry-run")["warnings"])
    assert " times from " in warning


def test_a_shot_without_moves_has_the_fingerprint_it_had_before(folder):
    assert "moves" not in now(folder).fingerprinted()["clips"][0]


PUSH = [{"at": 2, "value": 1}, {"at": 3, "value": 1.2}]


def moved_plan(settings, clips=2):
    shots = [{"clip": f"c00{n}", "in": 0, "until": 2 * n} for n in range(1, clips + 1)]
    shots[-1]["moves"] = [{"move": "frame", "settings": settings}]
    return {"clips": shots}


@pytest.mark.parametrize(("side", "amount"), [("--in", "+0.5"), ("--out", "-0.5")])
def test_trim_refuses_a_shot_with_keyed_moves(folder, side, amount):
    built(folder, moved_plan({"zoom": PUSH}))
    before = now(folder)
    result = pmag("edit trim", 2, side, amount)
    assert result.exit_code == 1
    assert "keyed moves" in result.stderr and "Fix:" in result.stderr
    assert now(folder) == before


def test_trim_keeps_a_shot_with_plain_moves(folder):
    built(folder, moved_plan({"zoom": 1.5}))
    assert edit(folder, "trim", 2, "--out", "-0.5").clips[1].length == 1.5


def test_the_edge_warning_uses_the_shape_that_fit_mode_draws_on(folder):
    pmag("set", "framing.default_mode=fit", "formats=square")
    plan = moved_plan({"zoom": 1.2, "rotation": 10}, clips=1)
    [warning] = built(folder, plan, "--dry-run")["warnings"]
    assert "in square" in warning


def test_half_frame_key_times_are_saved_on_the_frame_effects_use(folder):
    push = [{"at": 2 + 0.5 / 30, "value": 1}, {"at": 3, "value": 1.2}]
    built(folder, moved_plan({"zoom": push}))
    saved = now(folder).clips[1].moves[0].settings["zoom"]
    assert frame_at(saved[0]["at"], 30) == 0


def test_a_shot_can_start_where_a_moment_starts(folder):
    saved = pmag(
        "moments", "add", "c002", "--start", 3, "--end", 5, "--tags", "x", "Sea."
    )
    assert saved.exit_code == 0, saved.stderr
    built(folder, {"clips": [{"moment": "m1", "until": 2}]})
    (shot,) = now(folder).clips
    assert (shot.shot, shot.in_) == ("c002", 3)
    before = now(folder)
    for clip, problem in (
        ({"moment": "m9", "until": 2}, "there is no moment m9"),
        ({"moment": "Secretword", "until": 2}, "there is no such moment"),
        ({"moment": "m1", "in": 0, "until": 2}, "not both"),
        ({"moment": "m1", "clip": "c001", "until": 2}, "not both"),
    ):
        result = pmag("build", json.dumps({"clips": [clip]}))
        assert result.exit_code == 1
        assert problem in result.stderr
        assert "Secretword" not in result.stderr
        assert now(folder) == before


def test_a_moment_shot_without_until_runs_to_the_moment_end(folder):
    pmag("moments", "add", "c002", "--start", 3, "--end", 5, "--tags", "x", "Sea.")
    built(folder, {"clips": [{"moment": "m1"}]})
    assert now(folder).clips[0].length == pytest.approx(2)
    built(folder, {"clips": [{"moment": "m1", "speed": 2}]})
    assert now(folder).clips[0].length == pytest.approx(1)


def test_a_moment_shot_that_ends_with_its_clip_stops_on_a_frame_inside_it(folder):
    pmag("moments", "add", "c002", "--start", 8.01, "--end", 10, "--tags", "x", "Sea.")
    built(folder, {"clips": [{"moment": "m1"}]})
    assert now(folder).clips[0].out <= 10


def test_a_moment_shot_after_a_shot_one_frame_long_keeps_its_whole_length(folder):
    pmag("moments", "add", "c002", "--start", 3, "--end", 5, "--tags", "x", "Sea.")
    built(
        folder,
        {"clips": [{"clip": "c001", "in": 0, "until": 1 / 30}, {"moment": "m1"}]},
    )
    assert now(folder).clips[1].length == pytest.approx(2)


def test_a_moment_shot_with_a_speed_of_zero_is_refused_for_its_speed(folder):
    pmag("moments", "add", "c002", "--start", 3, "--end", 5, "--tags", "x", "Sea.")
    result = pmag("build", json.dumps({"clips": [{"moment": "m1", "speed": 0}]}))
    assert result.exit_code == 1
    assert "speed" in result.stderr


def test_a_moment_shot_with_a_keyed_speed_needs_until(folder):
    pmag("moments", "add", "c002", "--start", 3, "--end", 5, "--tags", "x", "Sea.")
    keyed = [{"at": 0, "value": 1}, {"at": 1, "value": 2}]
    result = pmag("build", json.dumps({"clips": [{"moment": "m1", "speed": keyed}]}))
    assert result.exit_code == 1
    assert "a moment shot with a keyed speed needs until" in result.stderr


def test_the_fingerprint_of_a_cut_leaves_out_what_has_its_default(folder):
    plain = now(folder).fingerprinted()
    assert "grade" not in plain["settings"]
    assert all(not {"grade", "sound", "then"} & clip.keys() for clip in plain["clips"])
    assert "sounds" not in plain
    edit(folder, "grade", "--contrast", 0.2)
    graded = edit(folder, "grade", "--clip", 2, "--exposure", 0.3).fingerprinted()
    assert graded["settings"]["grade"]["contrast"] == 0.2
    assert graded["clips"][1]["grade"]["exposure"] == 0.3
    assert "grade" not in graded["clips"][0]


STEADY = {"smoothing": 1.5, "edges": "follow"}


def steady_plan():
    return {
        "clips": [
            {"clip": "c001", "in": 1, "until": 3, "steady": STEADY},
            {"clip": "c002", "in": 0, "until": 5},
        ]
    }


def test_a_built_steady_is_kept_on_its_shot_only(folder):
    built(folder, steady_plan())
    first, second = now(folder).clips
    assert first.steady == Steady(smoothing=1.5, edges="follow")
    assert second.steady is None


def test_a_built_hold_is_kept_and_printed(folder):
    held = {"hold": 1.5, "enlarge": 1.2}
    clip = {"clip": "c001", "in": 1, "until": 3, "steady": held}
    built(folder, {"clips": [clip]})
    assert now(folder).clips[0].steady == Held(**held)
    assert printed(folder)["clips"][0]["steady"] == held


@pytest.mark.parametrize("inset", [False, True])
def test_a_hold_past_the_end_of_the_clip_is_refused(folder, inset):
    held = {"clip": "c001", "in": 1, "steady": {"hold": 500}}
    plan = {"clips": [{"clip": "c001", "in": 1, "until": 3}]}
    if inset:
        box = {"x": 0.5, "y": 0.5, "width": 0.4, "height": 0.4}
        plan["insets"] = [held | {"from": 0, "to": 1, "box": box}]
    else:
        plan["clips"] = [held | {"until": 3}]
    refused = CliRunner().invoke(app, ["build", json.dumps(plan)])
    assert "hold can be at most" in refused.output


def test_a_hold_can_be_the_last_picture_of_the_clip_and_no_later():
    assert _hold_problem(Held(hold=4.9), "c001", end=5, fps=10) is None
    refused = _hold_problem(Held(hold=4.95), "c001", end=5, fps=10)
    assert refused == "c001 ends at 5.00 s, so hold can be at most 4.90"


def test_a_steady_is_printed_only_on_the_shot_that_has_it(folder):
    built(folder, steady_plan())
    assert printed(folder)["clips"][0]["steady"] == STEADY
    assert "steady" not in printed(folder)["clips"][1]


def test_trim_keeps_the_steady_of_a_shot(folder):
    built(folder, steady_plan())
    kept = now(folder).clips[0].steady
    assert edit(folder, "trim", 1, "--out", "-0.5").clips[0].steady == kept


def test_a_swap_clears_the_steady_of_a_shot_and_the_mark_of_a_change_by_hand(folder):
    built(folder, steady_plan())
    cut = now(folder)
    chosen = cut.clips[0].model_copy(update={"by_hand": True})
    add_revision(folder, cut, "by-hand", [chosen, *cut.clips[1:]])
    swapped = edit(folder, "swap", 1, "d1").clips[0]
    assert (swapped.steady, swapped.by_hand) == (None, False)


@pytest.mark.parametrize(
    ("steady", "named"),
    [
        ({"smoothing": 0.05, "edges": "zoom"}, "smoothing"),
        ({"smoothing": 6, "edges": "zoom"}, "smoothing"),
        ({"smoothing": "1", "edges": "zoom"}, "smoothing"),
        ({"smoothing": 1, "edges": "stretch"}, "edges"),
        ({"smoothing": 1}, "edges"),
        ({"edges": "zoom"}, "smoothing"),
        ({"smoothing": 1, "edges": "zoom", "strength": 1}, "strength"),
        ({"hold": -1}, "hold"),
        ({"hold": 1, "enlarge": 2}, "enlarge"),
        ({"hold": 1, "edges": "zoom"}, "edges"),
    ],
)
def test_build_refuses_a_steady_that_is_out_of_range_unknown_or_incomplete(
    folder, steady, named
):
    plan = {"clips": [{"clip": "c001", "in": 1, "until": 3, "steady": steady}]}
    result = pmag("build", json.dumps(plan))
    assert result.exit_code == 1, result.stdout
    assert named in result.stderr


def test_a_shot_without_steady_keeps_its_fingerprint(folder):
    cut = now(folder)
    steadied = cut.clips[0].model_copy(
        update={"steady": Steady(smoothing=1, edges="zoom")}
    )
    plain_names = set(cut.fingerprinted()["clips"][0])
    with_steady = cut.model_copy(update={"clips": [steadied, *cut.clips[1:]]})
    steady_names = set(with_steady.fingerprinted()["clips"][0])
    assert "steady" not in plain_names
    assert steady_names == plain_names | {"steady"}


def test_a_reel_without_a_choice_of_behind_keeps_its_fingerprint(folder):
    cut = edit(folder, "crop", 1, "--format", "square", "--x", "0.3")
    found = cut.fingerprinted()
    assert found["clips"][0]["crops"] == {"square": {"x": 0.3, "y": None, "zoom": 1.0}}
    framed = {"behind", "behind_blur", "fit_scale", "fit_round", "fit_soft"}
    assert not framed & set(found["settings"]["framing"])
    assert "behind" not in assemble_step(folder).inputs()["settings.framing"]
    assert "fit_" not in assemble_step(folder).inputs()["settings.framing"]


def test_a_crop_with_a_behind_changes_the_fingerprint(folder):
    cut = edit(
        folder, "crop", 1, "--format", "square", "--mode", "fit", "--behind", "blur"
    )
    assert cut.fingerprinted()["clips"][0]["crops"]["square"]["behind"] == "blur"


def test_a_project_frame_changes_the_fingerprint_and_the_inputs(folder):
    chosen = {"fit_scale": 0.9, "fit_round": 0.2, "fit_soft": 0.01}
    pmag("set", *(f"framing.{name}={value}" for name, value in chosen.items()))
    assert chosen.items() <= now(folder).fingerprinted()["settings"]["framing"].items()
    inputs = assemble_step(folder).inputs()["settings.framing"]
    assert all(name in inputs for name in chosen)


def test_a_project_behind_changes_the_fingerprint_and_the_inputs(folder):
    pmag("set", "framing.behind=blur")
    assert "behind" in now(folder).fingerprinted()["settings"]["framing"]
    assert "behind" in assemble_step(folder).inputs()["settings.framing"]


@pytest.mark.parametrize("name", ["freeze", "reverse"])
def test_build_refuses_steady_on_a_shot_that_is_frozen_or_reversed(folder, name):
    steady = {"smoothing": 1, "edges": "zoom"}
    clip = {"clip": "c001", "in": 1, "until": 3, "steady": steady, name: True}
    result = pmag("build", json.dumps({"clips": [clip]}))
    assert result.exit_code == 1
    assert "steady is not allowed with freeze or reverse" in result.stderr


@pytest.mark.parametrize(
    ("command", "said"),
    [
        (["swap", 2, "d1"], "Swapped clip 2 for d1."),
        (["move", 2, "--to", 4], "Moved clip 2 to place 4."),
        (["trim", 1, "--in", "+0.5"], "Trimmed clip 1."),
        (["pace", "low", "1 bar"], "Cut the low energy parts every 1 bar."),
        (["hero", "d1"], "Made d1 a hero shot."),
        (["look", "warm_film"], "Changed the look to warm_film."),
        (["look", "null"], "Took the look away."),
        (["speed", 1, 2], "Set clip 1 to 2x."),
        (["crop", 1, "--format", "square"], "Changed the square crop of clip 1."),
        (["pin", 2], "Pinned clip 2."),
        (["unpin", 1], "Let go of clip 1."),
        (["pick", "a"], "Switched to alternative a."),
        (["undo"], "Went back one revision."),
        (["restore", 1], "Went back to revision 1."),
    ],
)
def test_each_edit_says_what_it_changed(folder, command, said):
    pmag("edit swap", 3, "c1")
    result = pmag(f"edit {command[0]}", *command[1:])
    assert result.exit_code == 0, result.stderr
    assert f"{said} Now at a, revision " in result.stdout


def test_redo_says_what_it_changed(folder):
    pmag("edit swap", 3, "c1")
    pmag("edit undo")
    result = pmag("edit redo")
    assert "Went forward one revision. Now at a, revision " in result.stdout


def test_a_grade_of_clip_zero_is_not_the_whole_reel(folder):
    result = pmag("edit grade", "--clip", 0, "--exposure", 0.1)
    assert result.exit_code == 1
    assert "There is no clip 0" in result.stderr
    assert "whole reel" not in result.stdout


@pytest.mark.parametrize(
    "args",
    [
        ["song", "nope.mp3"],
        ["set-folder", "x=1"],
        ["comment", "hi", "--at", "999"],
        ["moments", "add", "c001", "hi", "--start", "1", "--end", "0", "--tags", "a"],
        ["edit", "restore", "99"],
        ["build", '{"clips": []}'],
    ],
)
def test_a_refusal_always_gives_a_fix(folder, args):
    result = pmag(args[0], *args[1:])
    assert result.exit_code == 1
    assert "Fix:" in result.stderr


def test_a_command_that_looks_for_the_folder_twice_names_it_once(folder):
    result = pmag("edit hero", "d1", "--dry-run")
    assert result.exit_code == 0, result.stderr
    assert result.stdout.count("Folder:") == 1


def test_a_following_inset_keeps_the_subject_of_each_second_of_its_footage(folder):
    place = folder.analysis / "shots.json"
    shots = Shots.load(place)
    people = [Subject(kind="person", box=(n / 10, 0, 0.1, 0.5)) for n in range(10)]
    shots.subjects = {"c": [[person] for person in people]}
    shots.save(place)
    inset = Inset(
        shot="c1",
        file="c",
        **{"in": 2, "from": 0},
        out=4,
        to=1,
        box=InsetBox(width=0.3, height=1),
    )

    def laid():
        old = now(folder)
        return add_revision(folder, old, "test", old.clips, insets=[inset])

    assert laid().insets[0].track == []
    pmag("set", "framing.follow=true")
    track = laid().insets[0].track
    assert [point.at for point in track] == [1.5, 2.5, 3.5, 4.5]
    assert track[0].box == pytest.approx((0.1, 0, 0.1, 0.5))
    pmag("set", "framing.follow=false")
    assert laid().insets[0].track == []
    assert "track" not in laid().fingerprinted()["insets"][0]


def test_an_error_names_each_part_of_its_place_but_not_the_colour_union():
    class Inner(State):
        inner: int

    class Outer(State):
        inner: Inner
        colour: KeyedColour

    try:
        Outer.model_validate({"inner": {"inner": "x"}, "colour": "red"})
    except ValidationError as error:
        wrong = wrong_fields(error, ["effect 1"])
    assert wrong[0].startswith("effect 1: inner: inner: ")
    assert wrong[1].startswith("effect 1: colour: String should match")


def test_show_leaves_out_an_effect_that_starts_at_a_half_frame_end(folder):
    cut = now(folder)
    cut.clips = cut.clips[:2]
    cut.clips[0].in_, cut.clips[0].out = 1, 1.5
    cut.clips[1].in_, cut.clips[1].out, cut.clips[1].speed = 0.5, 0.8875, 0.75
    cut.effects = [Use(effect="fade", **{"from": 1.0}, to=1.2, settings=FADE)]
    cut.save(assembler.revision_path(folder, cut))
    assert "effects" not in edit_module.show(folder)


def files_of(cut):
    return {clip.file for clip in cut.clips}


def test_leaving_a_clip_out_replaces_it_even_where_it_was_pinned_and_undo_brings_it_back(
    folder,
):
    swapped = edit(folder, "swap", 2, "d1")
    held = [n for n, clip in enumerate(swapped.clips, 1) if clip.file == "d"]
    assert 2 in held
    result = pmag("set", "exclude_clips=c004", "--json")
    assert result.exit_code == 0, result.stderr
    answer = json.loads(result.stdout)
    cut = now(folder)
    assert answer["revision"] == cut.revision == swapped.revision + 1
    assert answer["replaced"] == held
    assert "d" not in files_of(cut)
    assert len(cut.clips) == len(swapped.clips)
    assert project_settings(folder).exclude_clips == ["c004"]
    assert edit(folder, "undo") == swapped
    assert project_settings(folder).exclude_clips == []
    pmag("set", "exclude_clips=c001,c002")
    assert project_settings(folder).exclude_clips == ["c001", "c002"]
    assert pmag("set", "exclude_clips=null").exit_code == 0
    assert project_settings(folder).exclude_clips == []


def test_leaving_out_a_clip_that_is_not_in_the_cut_replaces_nothing(folder):
    for number in range(1, 7):
        edit(folder, "swap", number, "a1")
    assert files_of(now(folder)) == {"a"}
    before = now(folder)
    answer = json.loads(pmag("set", "exclude_clips=c004", "--json").stdout)
    assert answer["replaced"] == []
    assert now(folder).revision == before.revision + 1


def lay_over(folder, files):
    old = now(folder)
    insets = [
        Inset(
            shot=f"{file}1",
            file=file,
            **{"in": 2, "from": 0},
            out=4,
            to=1,
            box=InsetBox(width=0.3, height=1),
        )
        for file in files
    ]
    cells = [
        Cell(
            shot=f"{file}1",
            file=file,
            **{"in": 2},
            out=4,
            column=column,
            row=1,
            lands=0,
        )
        for column, file in enumerate(files, 1)
    ]
    collages = [
        Collage(**{"from": 0}, to=1, columns=2, rows=1, cells=cells),
        Collage(**{"from": 1}, to=2, columns=2, rows=1, cells=cells[:1]),
    ]
    return add_revision(
        folder, old, "test", old.clips, insets=insets, collages=collages
    )


def test_leaving_a_clip_out_removes_its_insets_and_the_collages_with_its_cells(folder):
    laid = lay_over(folder, ["a", "c"])
    assert len(laid.insets) == 2
    result = pmag("set", "exclude_clips=c003", "--json")
    assert result.exit_code == 0, result.stderr
    answer = json.loads(result.stdout)
    assert answer["removed_insets"] == [2]
    assert answer["removed_collages"] == [1]
    cut = now(folder)
    assert [inset.file for inset in cut.insets] == ["a"]
    assert [[cell.file for cell in each.cells] for each in cut.collages] == [["a"]]
    text = pmag("set", "exclude_clips=null")
    assert text.exit_code == 0
    lay_over(folder, ["a", "c"])
    said = pmag("set", "exclude_clips=c003").stdout
    assert "Removed insets: 2." in said
    assert "Removed collages: 1." in said


def test_set_works_before_any_shots_are_found(folder):
    (folder.analysis / "shots.json").unlink()
    shutil.rmtree(folder.artifacts / "edits")
    assert pmag("set", "exclude_clips=c004").exit_code == 0
    assert project_settings(folder).exclude_clips == ["c004"]
    assert pmag("set", "length=10").exit_code == 0


def test_the_top_contact_sheet_leaves_out_the_clips_left_out(folder, monkeypatch):
    asked = []

    def ready_proxy(folder, file):
        asked.append(file.id)
        raise UserError("stop")

    monkeypatch.setattr("pocketmagpie.sheets.ready_proxy", ready_proxy)
    pmag("set", "exclude_clips=c001")
    pmag("contact-sheet", "--top", 4)
    assert asked == ["b"]


def test_a_clip_that_is_not_one_is_refused_when_leaving_out(folder):
    for name in ("c099", "d1"):
        result = pmag("set", f"exclude_clips={name}")
        assert result.exit_code == 1
    assert project_settings(folder).exclude_clips == []
    assert "isn't a clip" in pmag("set", "exclude_clips=c099").stderr


def test_a_hero_shot_of_a_left_out_clip_is_refused_both_ways(folder):
    first = pmag("set", "hero_shots=d1", "exclude_clips=c004")
    assert first.exit_code == 1
    assert "can't be excluded and also be in hero_shots" in first.stderr
    pmag("set", "must_include=d1")
    second = pmag("set", "exclude_clips=c004")
    assert second.exit_code == 1
    assert "can't be excluded and also be in hero_shots" in second.stderr
    assert project_settings(folder).exclude_clips == []


def test_swap_refuses_a_shot_of_a_left_out_clip_and_says_how_to_bring_it_back(folder):
    pmag("set", "exclude_clips=c004")
    before = now(folder)
    result = pmag("edit swap", 2, "d1")
    assert result.exit_code == 1
    assert "c004 is left out" in result.stderr
    assert "pmag set exclude_clips" in result.stderr
    assert now(folder) == before


def test_build_refuses_a_left_out_clip_in_a_shot_an_inset_or_a_collage(folder):
    pmag("set", "exclude_clips=c004")
    before = now(folder)
    shot = {"clip": "c004", "in": 1, "until": 2}
    wrong = pmag("build", json.dumps({"clips": [shot]}))
    assert wrong.exit_code == 1
    assert "Shot 1: c004 is left out" in wrong.stderr
    assert "pmag set exclude_clips" in wrong.stderr
    inset = {
        "clip": "c004",
        "from": 0,
        "to": 1,
        "in": 1,
        "box": {"width": 0.5, "height": 0.5},
    }
    other = {"clip": "c001", "in": 1, "until": 2}
    plan = {"clips": [other], "insets": [inset]}
    refused = pmag("build", json.dumps(plan))
    assert refused.exit_code == 1
    assert "Inset 1: c004 is left out" in refused.stderr
    cell = {"clip": "c004", "in": 1}
    grid = {"from": 0, "to": 1, "columns": 2, "rows": 1, "cells": [cell]}
    tiled = pmag("build", json.dumps({"clips": [other], "collages": [grid]}))
    assert tiled.exit_code == 1
    assert "Collage 1: cell 1: c004 is left out" in tiled.stderr
    assert "pmag set exclude_clips" in tiled.stderr
    assert now(folder) == before


def test_shots_hides_a_left_out_clip_and_clip_lists_only_its_shots(folder):
    pmag("set", "exclude_clips=c004")

    def listed(*args):
        return json.loads(pmag("shots", "--json", *args).stdout)

    assert [shot["id"] for shot in listed()["shots"]] == ["a1", "b1", "c1"]
    assert "excluded" not in listed()
    only = listed("--clip", "c004")
    assert [shot["id"] for shot in only["shots"]] == ["d1"]
    assert only["excluded"] is True
    assert listed("--clip", "c001")["excluded"] is False
    assert listed("--clip", "c004", "--top", 1)["shots"][0]["id"] == "d1"
    unknown = pmag("shots", "--clip", "c099")
    assert unknown.exit_code == 1
    assert "isn't a clip" in unknown.stderr


def choose_pitch_number(folder, number):
    path = folder.artifacts / "pitches/pitches.json"
    path.parent.mkdir(exist_ok=True)
    shot = StoryShot(clip="c001", start=0, end=1, see="Waves", why="Opens")
    chosen = Pitch(
        id=number,
        title="Tide",
        idea="Waves.",
        shape="slow",
        length=10,
        formats=["square"],
        storyboard=[shot],
        actor="claude",
        at=datetime.now(UTC),
        state="chosen",
    )
    Pitches(pitches=[chosen]).save(path)


def test_a_revision_records_the_chosen_pitch_and_the_fingerprint_ignores_it(folder):
    first = now(folder)
    assert first.pitch is None
    choose_pitch_number(folder, 3)
    swapped = edit(folder, "swap", 2, "d1")
    assert swapped.pitch == 3
    assert edit(folder, "undo").pitch is None
    plain = Revision.model_validate(swapped.model_dump(by_alias=True) | {"pitch": None})
    assert plain.fingerprinted() == swapped.fingerprinted()
    assert "pitch" not in swapped.fingerprinted()
    saved = json.loads((folder.artifacts / "edits/a/r0001.json").read_text())
    del saved["pitch"]
    assert Revision.model_validate(saved).pitch is None
    choose_pitch_number(folder, 4)
    assert add_revision(folder, swapped, "same", swapped.clips) == swapped


def test_fork_copies_the_cut_to_another_alternative(folder):
    choose_pitch_number(folder, 2)
    first = edit(folder, "swap", 2, "d1")
    forked = edit(folder, "fork", "b")
    assert (forked.alternative, forked.revision, forked.parent) == ("b", 1, None)
    assert (forked.command, forked.pitch) == ("edit fork b", 2)
    assert forked.clips == first.clips
    assert json.loads(pmag("edit fork", "c", "--json").stdout)["alternative"] == "c"
    choose_pitch_number(folder, 7)
    assert edit(folder, "fork", "b").pitch == 2
    assert edit(folder, "pick", "a").alternative == "a"
    again = edit(folder, "fork", "b")
    assert (again.alternative, again.revision, again.pitch) == ("b", 3, 2)
    assert assemble_step(folder).status(needs={}).status == "ready"
    refused = pmag("edit fork", "b")
    assert "already on alternative b. Fix: fork to a or c" in refused.stderr
    assert "no alternative 'z'" in pmag("edit fork", "z").stderr


def make_draft(folder, name):
    renders = folder.output
    renders.mkdir(exist_ok=True)
    (renders / f"trip-square-{name}-draft-0123abcd.mp4").touch()


def variant(folder, *args):
    return pmag(
        "variant add",
        *args,
        "--differs",
        "pacing",
        "--first-does",
        "fast",
        "--second-does",
        "slow",
    )


def test_a_short_film_is_edited_only_while_its_story_is_agreed(folder):
    before = now(folder)
    set_brief(folder, {"director": Director.movie})
    refused = pmag("edit swap", 2, "d1")
    assert refused.exit_code == 1
    assert "offer stories with pmag ask" in refused.stderr
    assert "offer stories with pmag ask" in pmag("edit hero", "d1").stderr
    assert "offer stories with pmag ask" in pmag("assemble").stderr
    assert now(folder) == before
    assert pmag("set", "length=8").exit_code == 0
    before = now(folder)
    set_brief(folder, {"story": "The road home. Two friends find the sea."})
    assert edit(folder, "swap", 2, "d1").revision == before.revision + 1


def test_a_variant_compares_two_rendered_drafts_of_one_pitch(folder):
    choose_pitch_number(folder, 1)
    edit(folder, "swap", 1, "d1")
    edit(folder, "fork", "b")
    edit(folder, "pick", "a")
    for name in ("r1", "r2", "r1b"):
        make_draft(folder, name)
    ran = variant(folder, "2", "1b", "--json")
    assert ran.exit_code == 0, ran.stderr
    added = json.loads(ran.stdout)
    assert (added["id"], added["pitch"], added["differs"]) == (1, 1, "pacing")
    assert [(x["alternative"], x["revision"], x["does"]) for x in added["sides"]] == [
        ("a", 2, "fast"), ("b", 1, "slow"),
    ]  # fmt: skip
    assert variant(folder, "1b", "2a").exit_code == 0
    assert activities(folder)[-1].command == (
        "variant add 1b 2a --differs <text> --first-does --second-does"
    )
    assert [each["id"] for each in variants_of(folder)] == [1, 2]

    for words, message in (
        (("2", "x"), "isn't a draft"),
        (("2", "7b"), "There is no draft 7b"),
        (("2", "2a"), "Both sides are draft 2"),
        (("1", "1b"), "compare two drafts of one pitch"),
    ):
        assert message in variant(folder, *words).stderr
    edit(folder, "swap", 2, "c1")
    assert "Draft 3 has no video. Fix: render it with pmag render --draft" in (
        variant(folder, "3", "1b").stderr
    )
    make_draft(folder, "r3")
    choose_pitch_number(folder, 5)
    edit(folder, "swap", 3, "b1")
    make_draft(folder, "r4")
    assert "compare two drafts of one pitch" in variant(folder, "4", "3").stderr
    assert len(variants_of(folder)) == 2


def variants_of(folder):
    return json.loads(pmag("variant list", "--json").stdout)["variants"]


def test_picking_a_variant_replaces_the_pick_and_changes_no_edit(folder):
    for name in ("r1", "r1b"):
        make_draft(folder, name)
    edit(folder, "fork", "b")
    edit(folder, "pick", "a")
    assert variant(folder, "1", "1b").exit_code == 0
    cut = now(folder)
    picked = json.loads(pmag("variant pick", 1, 2, "--why", "calmer", "--json").stdout)
    assert (picked["picked"], picked["why"]) == (2, "calmer")
    again = json.loads(pmag("variant pick", 1, 1, "--json").stdout)
    assert (again["picked"], again["why"]) == (1, None)
    assert now(folder) == cut
    assert "side is 1 or 2" in pmag("variant pick", 1, 3).stderr
    assert "no variant 9" in pmag("variant pick", 9, 1).stderr


def test_picking_the_same_side_again_keeps_the_words_unless_new_ones_come(folder):
    for name in ("r1", "r1b"):
        make_draft(folder, name)
    edit(folder, "fork", "b")
    edit(folder, "pick", "a")
    assert variant(folder, "1", "1b").exit_code == 0
    pmag("variant pick", 1, 2, "--why", "calmer")
    assert json.loads(pmag("variant pick", 1, 2, "--json").stdout)["why"] == "calmer"
    assert json.loads(pmag("variant pick", 1, 1, "--json").stdout)["why"] is None
    again = pmag("variant pick", 1, 1, "--why", "faster", "--json")
    assert json.loads(again.stdout)["why"] == "faster"


def test_the_words_of_the_owner_and_labels_never_reach_the_log(folder):
    for name in ("r1", "r1b"):
        make_draft(folder, name)
    edit(folder, "fork", "b")
    edit(folder, "pick", "a")
    assert variant(folder, "1", "1b").exit_code == 0
    pmag("variant pick", 1, 2, "--why", "2b")
    pmag("variant pick", 1, 2, "--why", "variant")
    pmag("taste add", "variant", "--kind", "like")
    assert pmag("variant add", "1", "--differs", "1b").exit_code == 1
    commands = [each.command for each in activities(folder)]
    assert commands[-4:-2] == ["variant pick 1 2 --why <text>"] * 2
    assert "variant" not in commands[-2].replace("taste", "")
    assert "1b" not in " ".join(commands[-4:])
    assert commands[-1] == "variant add 1 --differs <text>"


def test_a_wrong_variant_command_gets_the_variant_usage(folder):
    said = pmag("variant", "add", "1").stderr
    assert "That isn't `variant [list]`" in said
    assert "notes" not in said


def test_words_after_a_double_dash_or_in_a_wrong_label_never_reach_the_log(folder):
    for name in ("r1", "r1b"):
        make_draft(folder, name)
    edit(folder, "fork", "b")
    edit(folder, "pick", "a")
    assert variant(folder, "1", "1b").exit_code == 0
    pmag("variant pick", 1, 2, "--why", "--", "3")
    words = ["she wants it calmer", "1b", "--differs", "x"]
    pmag("variant add", *words, "--first-does", "y", "--second-does", "z")
    logged = activities(folder)[-2:]
    assert " 3" not in logged[0].command
    assert "calmer" not in logged[1].model_dump_json()


def test_build_compares_a_plain_repeat_with_its_own_earlier_shot(folder):
    first = {"clip": "c001", "in": 0, "until": 2}
    other = {"clip": "c002", "in": 0, "until": 4}
    repeat = {"clip": "c001", "in": 0, "until": 6}
    plan = {"clips": [first | {"grade": {"exposure": 0.3}}, other, repeat]}
    built(folder, plan)
    assert built(folder, plan)["warnings"] == []


def test_a_shot_that_carries_on_from_a_graded_one_loses_nothing(folder):
    graded = {"clip": "c001", "in": 0.0004, "until": 2, "grade": {"exposure": 0.3}}
    built(folder, {"clips": [graded]})
    ends = now(folder).clips[0].out
    assert 0 < ends - round(ends, 3) < 0.001
    carried_on = {"clip": "c001", "in": round(ends, 3), "until": 4}
    assert built(folder, {"clips": [graded, carried_on]})["warnings"] == []


def test_build_warns_of_the_settings_a_shot_would_lose(folder):
    graded = {"grade": {"exposure": 0.3}}
    first = {"clip": "c001", "in": 0, "until": 2}
    second = {"clip": "c002", "in": 0, "until": 4}
    third = {"clip": "c003", "in": 0, "until": 6}
    cropped = first | graded | {"crops": {"square": {"x": 0.4}}}
    kept = {"clips": [cropped, second, third | graded]}
    built(folder, kept)
    assert built(folder, kept)["warnings"] == []

    [both] = built(folder, {"clips": [first, second, third]}, "--dry-run")["warnings"]
    assert both == (
        "Shots 1 and 3 lose their grade and crops. Fix, if this isn't meant: "
        "`pmag build` prints the edit that has them."
    )
    moved = {"clips": [cropped, second, third | {"in": 5}]}
    assert built(folder, moved, "--dry-run")["warnings"] == []
    [one] = built(folder, {"clips": [cropped, second, third]})["warnings"]
    assert one.startswith("Shot 3 loses its grade. ") and "pmag edit undo" in one


def test_only_pmag_song_with_a_file_moves_the_beats_of_a_saved_analysis(
    folder, monkeypatch
):
    hits = [0.02 + 0.5 * number for number in range(16)]
    late = [round(hit + 0.042, 3) for hit in hits]
    monkeypatch.setattr(songlib, "find_beats", lambda samples: (late, late[::4]))
    track = kicks(folder.root / "kicks.wav", hits, 8.5)

    def song(*args):
        return json.loads(pmag("song", *args, "--json").stdout)

    with monkeypatch.context() as as_analysed_before_beats_were_moved:
        as_analysed_before_beats_were_moved.setattr(
            songlib, "lag_on_hits", lambda beats, samples: 0
        )
        assert song(str(track))["warnings"] == []
    built(folder, {"clips": [{"clip": "c001", "in": 0, "until": "3b"}]})
    edit = printed(folder)

    built(folder, edit)

    assert printed(folder) == edit
    assert song("--downbeat-offset", "1")["warnings"] == []
    assert load_song(folder).beats == late

    [warning] = song(str(track))["warnings"]

    assert warning.startswith("The beats moved by -4")
    assert "build it again" in warning
    assert load_song(folder).beats == pytest.approx(hits, abs=0.01)


def build_an_edit_with_every_part(folder):
    assert pmag("sounds make", "whoosh", "--name", "whoosh").exit_code == 0
    zoom = [{"at": 2.5, "value": 1}, {"at": 3.5, "value": 1.3}]
    slide = [{"at": 1.0, "value": 0.2}, {"at": 3.0, "value": 0.8}]
    quieter = [{"at": 1.0, "value": 0}, {"at": 3.0, "value": -12}]
    title = {"words": "Spring in", "font": "Helvetica", "size": 0.1, "colour": "white"}
    plan = {
        "clips": [
            {"clip": "c001", "in": 1, "until": 2, "why": "opens on it"},
            {
                "clip": "c002",
                "in": 2,
                "until": 4,
                "sound": -12,
                "moves": [{"move": "frame", "settings": {"zoom": zoom}}],
                "then": {"transition": "dip", "length": 0.5},
            },
            {"clip": "c003", "in": 0, "until": 6},
        ],
        "effects": [
            {"effect": "text", "from": 0.5, "to": 3, "settings": title | {"x": slide}},
            {"effect": "fade", "from": 0, "to": 1, "settings": {"way": "in"}},
        ],
        "insets": [
            {
                "clip": "c004",
                "in": 1,
                "from": 1,
                "to": 3,
                "box": {"x": slide, "y": 0.5, "width": 0.3, "height": 0.3},
                "matte": {"matte": "shape"},
            }
        ],
        "sounds": [{"sound": "whoosh", "at": 3.2, "volume": -8}],
        "collages": [
            {
                "from": 4,
                "to": 5,
                "columns": 2,
                "rows": 1,
                "cells": [
                    {"clip": "c001", "in": 0},
                    {"clip": "c002", "in": 0, "lands": 4.5},
                ],
            }
        ],
        "mix": {"song_volume": quieter},
    }
    built(folder, plan)


def outline_lines():
    result = pmag("build", "--outline")
    assert result.exit_code == 0, result.stderr
    return result.stdout.splitlines()


def shown_parts(parts):
    result = pmag("build", "--show", parts)
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


def test_the_outline_names_each_part_with_its_time_and_what_has_keys(folder, drawn):
    build_an_edit_with_every_part(folder)

    assert outline_lines() == [
        "song_start 0",
        "song_delay 0",
        "clips/1 0.00-2.00 c001 in 1.00",
        "clips/2 2.00-4.00 c002 in 2.00 sound, moves, then dip, keys moves/1/settings/zoom",
        "clips/3 4.00-6.00 c003 in 0.00",
        'effects/1 0.50-3.00 text "Spring in" x',
        "effects/2 0.00-1.00 fade",
        "insets/1 1.00-3.00 c004 in 1.00 matte, keys box/x",
        "collages/1 4.00-5.00 2 cells columns, keys cells",
        "sounds/1 3.20 whoosh volume",
        "mix song_volume, keys song_volume",
    ]
    as_json = pmag("build", "--outline", "--json")
    assert json.loads(as_json.stdout) == {"outline": outline_lines()}


def test_show_gives_the_named_parts_as_build_prints_them(folder, drawn):
    build_an_edit_with_every_part(folder)
    edit = printed(folder)

    assert shown_parts("clips/2-3,effects,mix") == {
        "clips/2": edit["clips"][1],
        "clips/3": edit["clips"][2],
        "effects/1": edit["effects"][0],
        "effects/2": edit["effects"][1],
        "mix": edit["mix"],
    }


def test_show_prints_a_space_between_a_colon_and_a_minus_sign(folder, drawn):
    build_an_edit_with_every_part(folder)

    assert '"sound": -12.0' in pmag("build", "--show", "clips/2").stdout


def test_a_plain_edit_has_an_outline_and_empty_parts(folder, drawn):
    vignette = {"effect": "vignette", "from": 0, "to": 1}
    clips = [{"clip": "c001", "in": 1, "until": 2}]
    built(folder, {"clips": clips, "effects": [vignette]})

    assert outline_lines()[2:] == [
        "clips/1 0.00-2.00 c001 in 1.00",
        "effects/1 0.00-1.00 vignette",
    ]
    assert shown_parts("mix,insets") == {"mix": {}}
    assert "has 0 insets" in pmag("build", "--show", "insets/1").stderr


@pytest.mark.parametrize(
    ("settings", "timed"),
    [
        ({"pins": [{"place": "Banff"}, {"place": "Tokyo", "from": 3}]}, ["pins"]),
        ({"views": [{"at": 1.5, "show": ["Canada"]}]}, ["views"]),
        ({"matte": {"over": {"inset": 2, "until": 2.0}}}, ["matte/over/until"]),
        ({"opens": {"from": 1.0}}, ["opens/from"]),
        ({"highlight": {"at": 4.6}}, ["highlight/at"]),
        ({"mask": {"settings": {"from": 0.4}}}, []),
    ],
)
def test_the_outline_marks_settings_with_times_of_their_own(settings, timed):
    assert edit_parts.timed_settings(settings) == timed


def test_each_path_of_the_outline_can_be_shown_and_set_back_unchanged(folder, drawn):
    build_an_edit_with_every_part(folder)
    before = printed(folder)
    paths = [line.split()[0] for line in outline_lines()]

    shown = shown_parts(",".join(paths))
    changes = [{"set": path, "to": part} for path, part in shown.items()]
    result = pmag("build", "--changes", json.dumps(changes))

    assert result.exit_code == 0, result.stderr
    assert list(shown) == paths
    assert printed(folder) == before


@pytest.mark.parametrize(
    ("parts", "message"),
    [
        (
            "clip/1",
            "no clip. It has clips 3, effects 2, insets 1, collages 1, sounds 1",
        ),
        ("clips/4", "has 3 clips, counted from 1"),
        ("clips/0", "has 3 clips, counted from 1"),
        ("effects/2-1", "has 2 effects, counted from 1"),
        ("clips/a-1", "has 3 clips, counted from 1"),
        ("mix/1", "mix is one part"),
    ],
)
def test_show_refuses_a_part_the_edit_does_not_have(folder, drawn, parts, message):
    build_an_edit_with_every_part(folder)

    result = pmag("build", "--show", parts)

    assert result.exit_code == 1
    assert message in result.stderr and "Fix: " in result.stderr


@pytest.mark.parametrize(
    "args",
    [
        ("--outline", "{}"),
        ("--outline", "--dry-run"),
        ("--show", "mix", "--changes", "[]"),
        ("--outline", "--show", "mix"),
    ],
)
def test_the_outline_and_show_only_read_the_edit(folder, args):
    result = pmag("build", *args)

    assert result.exit_code == 1
    assert "Fix: " in result.stderr
    assert now(folder).revision == 1
