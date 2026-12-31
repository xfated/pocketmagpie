import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from helpers import CLICKS, cut, fails, ffmpeg, made_up_cut, make_trip, pmag

from pocketmagpie import cards, render, server, song, used_songs
from pocketmagpie.keys import Key
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.songs import hash_sound, songs
from pocketmagpie.state import (
    Config,
    Folder,
    FolderSettings,
    config_path,
    file_hash,
    open_folder,
)
from pocketmagpie.tools import run_tool


@pytest.fixture(autouse=True)
def beats(monkeypatch):
    def find(samples):
        found = [float(t) for t in np.arange(0.1, len(samples) / song.RATE, 0.5)]
        return found, found[::4]

    monkeypatch.setattr(song, "find_beats", find)


def trip(tmp_path, name="Trip", source=CLICKS):
    (tmp_path / name).mkdir()
    folder = open_folder(tmp_path / name)
    scan(folder)
    if source:
        pmag("song", source)
    return folder


def save(folder, seconds, **settings):
    used_songs.save_used_song(folder, made_up_cut(seconds, **settings))


def listed():
    return pmag("songs", "used")["songs"]


def only():
    [row] = listed()
    return row


def sounds():
    return sorted(path.name for path in used_songs.used_songs.folder.glob("*.flac"))


def sound_of(row):
    return used_songs.used_songs.folder / f"{row['id']}.flac"


def probed(path, entries):
    shown = run_tool("ffprobe", "-show_entries", entries, "-of", "json", path.resolve())
    return json.loads(shown)["format"]


def length(path):
    return float(probed(path, "format=duration")["duration"])


def record_of(row):
    return json.loads(sound_of(row).with_suffix(".json").read_text())


def stretch_of(tmp_path, source, start, end):
    made = tmp_path / f"expected-{start}-{end}.flac"
    ffmpeg("-i", source, "-af", f"atrim={start}:{end}", "-c:a", "flac", made)
    return hash_sound(made)


def test_the_part_is_what_the_video_plays_without_the_sources_tags(tmp_path):
    tagged = tmp_path / "walk.mov"
    ffmpeg(
        *("-i", CLICKS, "-c:a", "pcm_s16le"),
        *("-metadata", "location=+12.3+045.6/", "-metadata", "comment=here"),
        tagged,
    )
    folder = trip(tmp_path, source=tagged)
    shutil.copyfile(tagged, tmp_path / "before.mov")

    save(folder, 5, start=2, delay=1)

    row = only()
    assert length(sound_of(row)) == pytest.approx(4, abs=0.01)
    assert row["seconds"] == 4
    assert row["title"] == "Song from Trip"
    assert row["from"] == {"project": "Trip", "workflow": None}
    assert "location" not in str(probed(sound_of(row), "format_tags"))
    assert "here" not in str(probed(sound_of(row), "format_tags"))
    save(folder, 30, start=12)
    assert only()["seconds"] == pytest.approx(length(CLICKS) - 12, abs=0.01)
    assert tagged.read_bytes() == (tmp_path / "before.mov").read_bytes()


def test_a_newer_cut_replaces_the_part_and_a_silent_song_drops_it(tmp_path):
    folder = trip(tmp_path)
    save(folder, 3)
    first = only()
    written = sound_of(first).stat().st_mtime_ns
    save(folder, 3)
    assert sound_of(only()).stat().st_mtime_ns == written

    save(folder, 4, start=1)

    assert sounds() == [f"{only()['id']}.flac"]
    project_song = folder.artifacts / "audio/song.flac"
    assert hash_sound(sound_of(only())) == stretch_of(tmp_path, project_song, 1, 5)
    for silent in ({"volume": -60}, {"delay": 9}):
        save(folder, 4, **silent)
        assert listed() == []
        assert list(used_songs.used_songs.folder.glob("*.*")) == []
        save(folder, 4)
    save(folder, 4, volume=[Key(at=0, value=-60), Key(at=1, value=0)])
    assert len(listed()) == 1


def test_equal_parts_of_two_ideas_are_one_entry(tmp_path):
    first, second = trip(tmp_path), trip(tmp_path, "Second")
    save(first, 3)
    pmag("songs", "used", "rename", only()["id"], "Ours")
    save(second, 3)
    assert (only()["from"]["project"], only()["title"]) == ("Trip", "Ours")

    save(first, 5)

    assert [row["from"]["project"] for row in listed()] == ["Trip", "Second"]


def test_a_deleted_song_stays_away_from_its_idea_only(tmp_path, monkeypatch):
    first, second = trip(tmp_path), trip(tmp_path, "Second")
    kept = [
        songs.folder / "clicks.flac",
        first.artifacts / "audio/song.flac",
        CLICKS,
    ]
    before = [file_hash(path) for path in kept]
    save(first, 3)
    deleted = only()
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    said = "Only the user"
    assert said in fails("songs", "used", "rename", deleted["id"], "Mine")
    assert said in fails("songs", "used", "remove", deleted["id"])
    monkeypatch.delenv("PMAG_ACTOR")

    pmag("songs", "used", "remove", deleted["id"])

    assert listed() == [] == sounds()
    assert record_of(deleted)["title"] == ""
    assert "no saved song" in fails("songs", "used", "remove", deleted["id"])
    assert "no saved song" in fails("song", "--used", "../../x")
    save(first, 4, start=1)
    assert listed() == []
    pmag("song", "--kept", "clicks")
    save(second, 3)
    assert only()["id"] == deleted["id"]
    save(first, 3)
    assert only()["from"]["project"] == "Second"
    assert len(record_of(only())["ideas"]) == 1
    assert [file_hash(path) for path in kept] == before


def test_a_picked_part_brings_its_facts_and_its_new_idea_joins_it(tmp_path):
    first = trip(tmp_path)
    pmag("songs", "set", "clicks", "--licence", "own", "--not-cleared")
    save(first, 3, start=1)
    pmag("songs", "describe", "clicks", "--tag", "calm", "--title", "Morning walk")
    row = only()
    assert row["title"] == "Morning walk"
    assert row["tags"] == ["calm"]
    assert row["cleared"] is False
    assert row["whole_song"] == "clicks"
    assert row["in_project"]
    second = trip(tmp_path, "Second", source=None)
    assert not only()["in_project"]

    pmag("song", "--used", row["id"])

    assert only()["in_project"]
    [copy] = [each for each in pmag("songs")["songs"] if each["name"] != "clicks"]
    assert copy["name"] == "morning_walk"
    assert (copy["title"], copy["tags"]) == ("Morning walk", ["calm"])
    assert (copy["licence"], copy["cleared"]) == ("own", False)
    save(second, 2)
    assert sounds() == [f"{row['id']}.flac"]
    assert len(record_of(row)["ideas"]) == 2
    pmag("songs", "set", "morning_walk", "--cleared")
    assert only()["cleared"] is True
    save(second, 2, volume=-60)
    pmag("songs", "used", "remove", row["id"])
    save(second, 2)
    assert listed() == []


def test_a_song_that_may_not_be_posted_stays_so(tmp_path):
    first = trip(tmp_path)
    save(first, 3, start=1)
    row = only()
    trip(tmp_path, "Second", source=None)
    pmag("song", "--used", row["id"])
    pmag("songs", "set", "clicks", "--not-cleared")
    pmag("songs", "used", "rename", row["id"], "Ours")

    pmag("song", "--used", row["id"])

    copies = [each for each in pmag("songs")["songs"] if each["name"] != "clicks"]
    assert [(each["cleared"], each["title"]) for each in copies] == [(False, "Ours")]
    pmag("songs", "remove", "clicks")
    pmag("open", first.root)
    pmag("song", CLICKS)
    pmag("songs", "describe", "clicks", "--tag", "calm")
    pmag("songs", "set", "clicks", "--licence", "own")
    assert (only()["cleared"], only()["tags"]) == (False, ["calm"])
    save(first, 3, start=1)
    assert only()["cleared"] is False


def test_the_words_of_the_part_stay_when_the_kept_song_is_removed(tmp_path):
    folder = trip(tmp_path)
    record = songs.folder / "clicks.json"
    lines = [
        {
            "start": at,
            "end": at + 1,
            "text": text,
            "words": [{"text": text, "start": at}],
        }
        for at, text in ((0.5, "before"), (3.0, "inside"), (9.0, "after"))
    ]
    heard = {"transcriber": "t", "model": "m", "language": "en", "lines": lines}
    record.write_text(json.dumps(json.loads(record.read_text()) | {"lyrics": heard}))
    record.write_text(
        json.dumps(json.loads(record.read_text()) | {"from_reference": "loved"})
    )
    pmag("songs", "describe", "clicks", "--tag", "calm", "--title", "Walk")
    said = fails("songs", "describe", "clicks", "--title", "x" * 61)
    assert "1 to 60" in said

    save(folder, 4, start=2)

    assert (only()["words"], only()["title"]) == ("inside", "Walk")
    [line] = record_of(only())["lyrics"]["lines"]
    assert (line["start"], line["words"][0]["start"]) == (1, 1)
    pmag("songs", "remove", "clicks")
    save(folder, 4, start=2)
    assert (only()["words"], only()["tags"]) == ("inside", ["calm"])
    pmag("song", "--used", only()["id"])
    [copy] = songs.folder.glob("*.json")
    kept = json.loads(copy.read_text())
    assert [line["text"] for line in kept["lyrics"]["lines"]] == ["inside"]
    assert (kept["from_reference"], kept["tags"], kept["title"]) == (
        "loved",
        ["calm"],
        "Walk",
    )
    assert kept["source"] == record_of(only())["source"] != ""


def test_a_persons_name_wins_and_follows_the_next_cut(tmp_path):
    folder = trip(tmp_path)
    save(folder, 3)
    pmag("songs", "used", "rename", only()["id"], "Our road trip")

    pmag("songs", "describe", "clicks", "--title", "Clicks", "--tag", "fast")
    save(folder, 4)

    assert only()["title"] == "Our road trip"
    assert only()["tags"] == ["fast"]
    assert "1 to 60" in fails("songs", "used", "rename", only()["id"], "x" * 61)
    tone = tmp_path / "tone.wav"
    ffmpeg("-f", "lavfi", "-i", "sine=d=6", tone)
    pmag("song", tone)
    save(folder, 4)
    pmag("songs", "describe", "clicks", "--title", "Another")
    assert only()["title"] == "tone"
    save(folder, 9)
    save(trip(tmp_path, "Second", source=tone), 2)
    assert sorted(row["seconds"] for row in listed()) == [2, 6]


def test_a_moved_folder_keeps_its_idea_and_a_copied_workflow_has_its_own(tmp_path):
    folder = trip(tmp_path)
    save(folder, 3)
    moved = open_folder(folder.root.rename(tmp_path / "Elsewhere"))
    save(moved, 4)
    assert only()["from"]["project"] == "Elsewhere"

    pmag("workflow", "new", "Copy", "--copy")
    copy = Folder(moved.root, pmag("workflow")["workflows"][-1]["id"])
    save(copy, 2)

    assert sorted(row["from"]["workflow"] or "" for row in listed()) == ["", "Copy"]


def test_a_mix_and_a_song_without_a_record_are_saved_and_stay_deleted(tmp_path):
    folder = trip(tmp_path)
    pmag("songs", "join", "clicks:0-4", "clicks:8-12", "--name", "joined")
    pmag("song", "--kept", "joined")
    save(folder, 3)
    pmag("songs", "used", "remove", only()["id"])
    save(folder, 4)
    assert listed() == []
    pmag("song", "--kept", "clicks")
    save(folder, 4)
    assert listed() == []

    pmag("songs", "describe", "clicks", "--title", "Ticking")
    pmag("song", "--kept", "clicks", "--cut", "0-2", "--name", "short")
    titles = {each["name"]: each["title"] for each in pmag("songs")["songs"]}
    assert titles["short"] == "Ticking"
    pmag("songs", "remove", "short")
    save(folder, 3)
    assert only()["title"] == "short"
    assert only()["whole_song"] is None
    pmag("songs", "used", "remove", only()["id"])
    save(folder, 4)
    assert listed() == []

    second = trip(tmp_path, "Second", source=None)
    pmag("song", "--kept", "clicks", "--cut", "8-10", "--name", "later")
    save(second, 3)
    pmag("songs", "used", "remove", only()["id"])
    pmag("songs", "remove", "later")
    save(second, 4)
    assert listed() == []


def test_what_a_crash_left_is_not_listed_and_is_mended(tmp_path):
    first, second = trip(tmp_path), trip(tmp_path, "Second")
    save(first, 3)
    save(second, 5)
    own = used_songs.used_songs.folder
    five, three = (own / f"{row['id']}.json" for row in listed())
    record = json.loads(three.read_text())
    for idea, used_in in json.loads(five.read_text())["ideas"].items():
        record["ideas"][idea] = used_in | {"cut": "of an earlier draft"}
    three.write_text(json.dumps(record))
    orphan = own / "0123456789abcdef.flac"
    shutil.copyfile(CLICKS, orphan)
    sound_of({"id": five.stem}).unlink()
    sound_of({"id": five.stem}).symlink_to(CLICKS)
    assert [row["id"] for row in listed()] == [three.stem]
    sound_of({"id": five.stem}).unlink()

    save(second, 5)

    assert not orphan.exists()
    assert len(listed()) == 2
    assert [len(json.loads(path.read_text())["ideas"]) for path in (three, five)] == [
        1,
        1,
    ]


def test_the_most_allowed_stops_new_songs_but_not_replacements(tmp_path):
    first, second = trip(tmp_path), trip(tmp_path, "Second")
    Config(most_used_songs=1, active_folder=second.root).save(config_path())
    save(first, 3)
    save(second, 5)
    assert only()["from"]["project"] == "Trip"
    save(first, 4)
    assert only()["seconds"] == 4

    Config(most_used_songs=0).save(config_path())
    save(first, 6)
    assert only()["seconds"] == 4


def test_a_draft_saves_the_part_and_an_error_leaves_the_draft(tmp_path, monkeypatch):
    make_trip(tmp_path, 192)
    folder = open_folder(tmp_path)
    FolderSettings(presets={"draft": {"long_edge": 256}}).save(
        folder.state / "folder.json"
    )
    make_proxies(folder)
    cut(folder, {"look": {"preset": None}})
    pmag("song", CLICKS)

    drawn = render.render(folder, final=False)

    assert only()["seconds"] == pytest.approx(2.1, abs=0.01)
    assert not any("song couldn't be saved" in each for each in drawn.warnings)

    def new_song():
        drafts = server._unfinished(folder)
        return cards.scene_summary(folder, drafts, lambda read, _: read(), [])[
            "new_song"
        ]

    assert not new_song()
    pmag("song", "--kept", "clicks", "--cut", "0-4", "--name", "short")
    assert new_song()
    finished = Path(render.render(folder, final=True).files[0])
    assert not new_song()
    pmag("song", "--kept", "clicks")
    shutil.copy(finished, finished.with_name("t-square_with_bars-r1-11112222.mp4"))
    assert new_song()
    shutil.rmtree(used_songs.used_songs.folder)
    used_songs.used_songs.folder.symlink_to(tmp_path)
    assert "is a link" in fails("songs", "used")
    cut(folder, {"look": {"preset": None}, "song": {"start": 1}})
    drawn = render.render(folder, final=False)
    assert all(Path(file).is_file() for file in drawn.files)
    assert any(
        "song couldn't be saved" in each and "is a link" in each
        for each in drawn.warnings
    )
