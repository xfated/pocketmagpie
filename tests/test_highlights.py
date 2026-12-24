# ruff: noqa: F811
import json

from helpers import blue_strip_photo, fails, pmag
from test_pitches import folder, pitch, trip, unlooked_folder  # noqa: F401

from pocketmagpie import highlights, watch
from pocketmagpie.project import change_settings
from pocketmagpie.proxies import make_proxies, proxy_path
from pocketmagpie.scan import library, scan
from pocketmagpie.song import Bar, Song
from pocketmagpie.song_changes import ReelChange


def notes(words):
    return watch.ClipNotes(action_arc=words, camera="static", mood="calm")


def clip(found, name):
    return next(each for each in found["clips"] if each["clip"] == name)


def test_each_clip_comes_with_one_picture_and_all_that_is_known_of_it(
    folder,
    monkeypatch,
):
    pmag("notes", "set", "c001", "Waves.")
    pmag("moments", "add", "c001", "--start", 1, "--end", 2, "--tags", "sea", "A wave")
    pmag("picks", "tick", "c001")
    part = watch.ClipResult(
        clip="c001", start=0, end=2, watched=False, notes=notes("Water moves.")
    )
    monkeypatch.setattr(highlights, "saved_parts", lambda *_: {"c001": [part]})

    first = clip(pmag("highlights"), "c001")

    assert first["file"].endswith(".jpg")
    assert first["note"] == "Waves."
    assert first["must_use"]
    assert first["moments"] == [{"start": 1, "end": 2, "what": "A wave"}]
    assert first["seen"] == [
        {"start": 0, "end": 2, "what": "Water moves.", "camera": "static"}
    ]


def test_a_photo_is_one_still_with_no_length(folder):
    blue_strip_photo(folder.root / "z.jpg")
    scan(folder)
    make_proxies(folder)
    photo = next(each.clip for each in library(folder).files if each.kind == "photo")
    [only] = pmag("highlights", photo)["clips"]
    assert (only["kind"], only["times"]) == ("photo", [0])
    assert "seconds" not in only or only["seconds"] is None


def test_an_unticked_clip_is_left_out_unless_it_is_named(folder):
    pmag("picks", "untick", "c001")
    assert "c001" not in {each["clip"] for each in pmag("highlights")["clips"]}
    [only] = pmag("highlights", "c001")["clips"]
    assert (only["clip"], only["must_use"]) == ("c001", False)


def test_the_stills_follow_the_length_within_the_limits(folder):
    limits = ("highlights.fewest_stills=1", "highlights.most_stills=3")
    pmag("set-folder", "highlights.gap=1", *limits)
    [only] = pmag("highlights", "c001")["clips"]
    assert len(only["times"]) == min(3, int(only["seconds"]) + 1)
    pmag("set-folder", "highlights.fewest_stills=5", "highlights.most_stills=9")
    [only] = pmag("highlights", "c001")["clips"]
    assert len(only["times"]) == 5


def test_too_many_clips_are_refused_with_what_to_do(folder):
    pmag("set-folder", "highlights.most_clips=1")
    assert "at most 1" in fails("highlights")
    assert len(pmag("highlights", "c001")["clips"]) == 1


def test_the_song_is_told_in_seconds_of_the_video(folder, monkeypatch):
    heard = Song(
        duration=12,
        beats=[1, 3, 5, 7, 9, 11],
        downbeats=[1, 5],
        bars=[
            Bar(start=0, end=2, energy=0.9, band="low"),
            Bar(start=2, end=6, energy=0.1, band="low"),
            Bar(start=6, end=8, energy=0.2, band="high"),
            Bar(start=8, end=12, energy=0.8, band="mid"),
        ],
    )
    change = {"strength": 9, "level": 4, "low": 1, "mid": 2, "high": 3, "notes": 0}
    changes = [ReelChange(at=at, reel=None, beat=None, **change) for at in (2, 6, 9.5)]
    monkeypatch.setattr(highlights, "analysis_of_placed_song", lambda _: heard)
    monkeypatch.setattr(highlights, "reel_changes", lambda _: changes)
    change_settings(folder, {"length": 5, "song": {"start": 3}})

    assert pmag("highlights", "c001")["song"] == {
        "ends_at": 5,
        "beats": [0, 2, 4],
        "bars": [
            {"start": 0, "loudness": 0.5, "band": "low"},
            {"start": 3, "loudness": 1, "band": "high"},
        ],
        "changes": [{"at": 3, "louder": 4, "low": 1, "high": 3}],
    }


def test_the_brief_is_told_without_what_is_empty(folder):
    pmag("brief", "set", "--mood", "warm", "--one-pass")
    found = pmag("highlights", "c001")
    assert found["brief"] == {"mood": "warm"}
    assert found["song"] is None


def test_looking_at_the_highlights_checks_no_moment(folder):
    (folder.state / "looks.json").unlink()
    pmag("set-folder", "highlights.gap=0.1", "highlights.most_stills=40")
    pmag("highlights")
    assert "wasn't checked" in fails("pitch", "add", json.dumps(pitch()))


def test_a_clip_without_a_small_copy_is_named_and_left_out(folder):
    proxy_path(folder, library(folder).files[0]).unlink()
    gone = library(folder).files[0].clip
    found = pmag("highlights")
    assert found["unreadable"] == [gone]
    assert gone not in {each["clip"] for each in found["clips"]}
    assert "pmag proxies" in fails("highlights", gone)


def test_a_song_that_starts_after_its_end_has_no_beats(folder, monkeypatch):
    bars = [Bar(start=0, end=12, energy=1, band="low")]
    heard = Song(duration=12, beats=[1], downbeats=[1], bars=bars)
    monkeypatch.setattr(highlights, "analysis_of_placed_song", lambda _: heard)
    monkeypatch.setattr(highlights, "reel_changes", lambda _: [])
    change_settings(folder, {"song": {"start": 20}})
    found = pmag("highlights", "c001")["song"]
    assert found == {"ends_at": 0, "beats": [], "bars": [], "changes": []}


def test_a_long_plan_is_shown_whole(folder):
    long = "One shot becomes the next. " * 600
    pmag("plan", "save", long)
    assert pmag("plan", "show")["text"] == long.strip()


def test_plans_are_kept_and_a_pitch_names_one(folder):
    assert "pmag plan save" in fails("plan", "show")
    assert pmag("plan", "save", "# The tide\n\n0-2 s: it rises.")["id"] == 1
    assert pmag("plan", "save", "Another")["id"] == 2
    assert pmag("plan", "show")["text"] == "Another"
    assert pmag("plan", "show", 1)["text"].endswith("it rises.")
    assert pmag("plan")["plans"] == [
        {"id": 1, "title": "The tide"},
        {"id": 2, "title": "Another"},
    ]
    assert "no plan 3" in fails("pitch", "add", json.dumps(pitch(plan=3)))
    made = pmag("pitch", "add", json.dumps(pitch(plan=1)))
    assert pmag("pitch", "show", made["id"])["plan"] == 1
