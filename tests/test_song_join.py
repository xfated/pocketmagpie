import json
import wave
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie import song
from pocketmagpie.cli import app
from pocketmagpie.scan import scan
from pocketmagpie.song_join import (
    AskedPart,
    Piece,
    SourceSong,
    _fade_pieces,
    beat_line,
    line_near,
    stretch_to,
)
from pocketmagpie.songs import KeptSong, joined_rights
from pocketmagpie.state import UserError, open_folder
from pocketmagpie.tools import run_tool

FIRST_BEAT = 0.2
ROOTS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11, "c": 1, "e": 3}
ROOTS |= {"f": 6, "g": 8, "a": 10}
SECTION_A = ["C", "A:m", "F", "G", "D:m", "E", "A", "F:m"]
SECTION_B = ["D", "B:m", "e", "g:m", "a", "c:m", "B", "f"]
SECTION_C = ["e:m", "g", "a:m", "c", "f:m", "B:m", "E:m", "D:m"]
ABAC = [*SECTION_A, *SECTION_B, *SECTION_A, *SECTION_C]


def sine(frequency, seconds):
    return np.sin(
        2 * np.pi * frequency * np.arange(int(seconds * song.RATE)) / song.RATE
    )


def chord(name, seconds, semitones):
    root, _, minor = name.partition(":")
    steps = (0, 3 if minor else 4, 7)
    return sum(
        sine(261.63 * 2 ** ((ROOTS[root] + step + semitones) / 12), seconds)
        for step in steps
    )


def track(chords, tempo=120, semitones=0, volume=1.0):
    beat = 60 / tempo
    count = len(chords)
    samples = np.zeros(int((FIRST_BEAT + count * beat) * song.RATE))
    click = sine(6000, 0.02) * np.exp(-np.arange(int(0.02 * song.RATE)) / 100) * 0.6
    for number, name in enumerate(chords):
        at = int((FIRST_BEAT + number * beat) * song.RATE)
        end = int((FIRST_BEAT + (number + 1) * beat) * song.RATE)
        samples[at:end] += chord(name, 1, semitones)[: end - at] * 0.08
        samples[at : at + len(click)] += click
    return samples * volume


def write_wav(path, samples):
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(song.RATE)
        out.writeframes((samples * 32767).astype(np.int16).tobytes())
    return path


def click_times(samples):
    sharp = np.abs(np.diff(samples, prepend=0))
    loud = np.flatnonzero(sharp > sharp.max() * 0.4) / song.RATE
    return loud[np.diff(loud, prepend=-1) > 0.2]


@pytest.fixture(autouse=True)
def beats(monkeypatch):
    def find(samples):
        found = [round(float(t), 3) for t in click_times(samples)]
        return found, found[::4]

    monkeypatch.setattr(song, "find_beats", find)


def library():
    return Path.home() / ".pocketmagpie/songs"


def pmag(*args, ok=True):
    result = CliRunner().invoke(app, ["songs", *map(str, args), "--json"])
    assert (result.exit_code == 0) == ok, result.output
    return json.loads(result.stdout) if ok else " ".join(result.output.split())


def add(tmp_path, name, samples, **said):
    path = write_wav(tmp_path / f"{name}.wav", samples)
    options = [f"--{key}={value}" for key, value in said.items()]
    pmag("add", path, "--name", name, *options)
    return path


def heard(name):
    return song.decode_song(library() / f"{name}.flac")


def duration(name):
    shown = run_tool(
        *("ffprobe", "-show_entries", "format=duration", "-of", "csv=p=0"),
        library() / f"{name}.flac",
    )
    return float(shown)


def beat_number(time, tempo=120):
    return round((time - FIRST_BEAT) * tempo / 60)


def pitch_between(name, start, end):
    part = heard(name)[int(start * song.RATE) : int(end * song.RATE)]
    spectrum = np.abs(np.fft.rfft(part * np.hanning(len(part)), 8 * len(part)))
    pitches = np.fft.rfftfreq(8 * len(part), 1 / song.RATE)
    spectrum[pitches > 2000] = 0
    return pitches[spectrum.argmax()]


def rms_between(name, start, end):
    part = heard(name)[int(start * song.RATE) : int(end * song.RATE)]
    return 20 * np.log10(np.sqrt(np.mean(part**2)))


def test_match_finds_the_same_bars_of_a_repeated_section(tmp_path):
    add(tmp_path, "abac", track(ABAC))
    found = pmag("match", "abac", "--beats", 4)
    assert (found["other"], found["tempo_change"]) == ("abac", 0)
    assert found["key"] == {"semitones": 0, "alike": 1}
    best = found["places"][0]
    leave, enter = beat_number(best["leave"]), beat_number(best["enter"])
    assert abs(enter - leave) == 16
    assert {leave % 16, enter % 16} == {4}
    assert best["alike"] > 0.95
    jumps = [beat_number(p["enter"]) - beat_number(p["leave"]) for p in found["places"]]
    assert len(jumps) == len(set(jumps))
    assert all(abs(jump) >= 4 for jump in jumps)
    assert all(p["alike"] < 0.8 for p, j in zip(found["places"], jumps) if abs(j) != 16)


def test_match_keeps_to_the_parts_asked_for(tmp_path):
    add(tmp_path, "abac", track(ABAC))
    into_b = pmag(
        "match", "abac", "--beats", 4, "--leave", "2-3", "--enter", "5-7", "--most", 1
    )["places"]
    [place] = into_b
    assert beat_number(place["leave"]) == 4
    assert beat_number(place["enter"]) == 12
    assert place["alike"] < 0.6


def test_match_says_how_much_louder_it_gets(tmp_path):
    samples = track(SECTION_A + SECTION_A)
    half = beat_number(len(samples) / song.RATE) // 2
    samples[int((FIRST_BEAT + half * 0.5) * song.RATE) :] *= 0.5
    add(tmp_path, "fades", samples)
    enter = FIRST_BEAT + half * 0.5
    found = pmag(
        *("match", "fades", "--beats", 4, "--most", 1),
        *("--leave", f"{enter - 0.1}-{enter + 0.1}", "--enter", "0-0.3"),
    )
    assert found["places"][0]["level_db"] == pytest.approx(0, abs=0.5)
    back = pmag(
        *("match", "fades", "--beats", 4, "--most", 1),
        *("--leave", "2-2.4", "--enter", f"{enter - 0.1}-{enter + 0.1}"),
    )
    assert back["places"][0]["level_db"] == pytest.approx(-6, abs=0.5)


def test_match_finds_the_key_and_tempo_of_another_song(tmp_path):
    add(tmp_path, "one", track(SECTION_A + SECTION_B))
    add(tmp_path, "two", track(SECTION_A + SECTION_B, tempo=110, semitones=2))
    found = pmag("match", "one", "two", "--beats", 4, "--semitones", -2)
    assert found["key"]["semitones"] == -2
    assert 0.9 < found["key"]["alike"] <= 1
    assert found["tempo_change"] == pytest.approx(120 / 110 * 100 - 100, abs=1)
    best = found["places"][0]
    assert beat_number(best["leave"]) == beat_number(best["enter"], 110)
    assert best["alike"] > 0.9
    assert abs(best["level_db"]) < 1
    assert pmag("match", "one", "two", "--beats", 4)["places"][0]["alike"] < 0.8


def test_match_prints_the_join_to_run(tmp_path):
    add(tmp_path, "abac", track(ABAC))
    shown = CliRunner().invoke(app, ["songs", "match", "abac", "--beats", "4"])
    assert "pmag songs join abac:-" in shown.output


def test_match_with_no_place_says_how_to_get_one(tmp_path):
    add(tmp_path, "abac", track(ABAC))
    shown = CliRunner().invoke(app, ["songs", "match", "abac", "--leave", "0-0.1"])
    assert "Fix:" in shown.output


def test_join_of_two_songs_keeps_the_beat_of_the_first(tmp_path):
    first = add(tmp_path, "one", track(SECTION_A + SECTION_B))
    add(tmp_path, "two", track(SECTION_A + SECTION_B, tempo=110))
    before = (first.read_bytes(), (library() / "two.flac").read_bytes())
    enter = FIRST_BEAT + 4 * 60 / 110
    made = pmag("join", "one:-4.21", f"two:{enter:.3f}-")
    assert made["name"] == "one_join"
    one, two = made["joined"]
    assert (one["start"], one["at"]) == (0, 0)
    assert one["end"] == pytest.approx(4.2, abs=0.01)
    assert two["start"] == pytest.approx(enter, abs=0.01)
    assert two["at"] == pytest.approx(4.2, abs=0.02)
    assert two["tempo_change"] == pytest.approx(120 / 110 * 100 - 100, abs=0.5)
    stretched = (two["end"] - two["start"]) * 110 / 120
    assert duration("one_join") == pytest.approx(4.2 + stretched, abs=0.03)
    clicks = click_times(heard("one_join"))
    off_grid = (clicks - FIRST_BEAT + 0.25) % 0.5 - 0.25
    assert len(clicks) >= 18
    assert np.abs(off_grid).max() < 0.02
    assert (first.read_bytes(), (library() / "two.flac").read_bytes()) == before
    assert pmag("join", "one:-4.21", f"two:{enter:.3f}-")["new"] is False


def test_join_of_one_song_snaps_to_beats_and_is_made_once(tmp_path):
    add(tmp_path, "abac", track(ABAC))
    made = pmag("join", "abac:-2.28", "abac:10.13-12.2")
    one, two = made["joined"]
    assert one["end"] == pytest.approx(2.2, abs=0.005)
    assert two["start"] == pytest.approx(10.2, abs=0.005)
    assert two["end"] == 12.2
    assert (two["tempo_change"], two["gain_db"]) == (0, 0)
    assert duration("abac_join") == pytest.approx(4.2, abs=0.01)
    again = pmag("join", "abac:-2.28", "abac:10.13-12.2", "--name", "other")
    assert (again["name"], again["new"]) == ("abac_join", False)
    assert not (library() / "other.flac").exists()


def test_join_moves_the_pitch_by_semitones(tmp_path):
    tone = sine(440, FIRST_BEAT + 8) * 0.2
    add(tmp_path, "tone", tone + track(["C"] * 16, volume=0.5))
    pmag("join", "tone:-4.2", "tone:4.2-:+2")
    assert pitch_between("tone_join", 1, 3) == pytest.approx(440, abs=3)
    assert pitch_between("tone_join", 5, 7) == pytest.approx(440 * 2 ** (2 / 12), abs=4)


@pytest.mark.parametrize(
    ("option", "apart"), [("--match-level", 0), ("--no-match-level", -12)]
)
def test_join_matches_the_loudness_of_the_whole_songs(tmp_path, option, apart):
    add(tmp_path, "loud", track(SECTION_A))
    add(tmp_path, "soft", track(SECTION_A, volume=0.25))
    pmag("join", "loud:-2.2", "soft:2.2-", option)
    difference = rms_between("loud_join", 3, 4) - rms_between("loud_join", 0.5, 1.5)
    assert difference == pytest.approx(apart, abs=1.5)


def test_a_fade_with_no_sound_to_run_on_is_short(tmp_path):
    add(tmp_path, "one", track(SECTION_A))
    add(tmp_path, "two", track(SECTION_B))
    made = pmag("join", "one", "two", "--fade-beats", 4)
    assert duration("one_join") == pytest.approx(made["length"], abs=0.02)
    assert made["length"] == pytest.approx(8.19, abs=0.02)


def piece(name, start, end, length=10, stretch=1):
    source = SourceSong(Path(name), name, length, [], None)
    return Piece(AskedPart(name, start, end, 0), source, start, end, stretch)


@pytest.mark.parametrize(
    ("before", "after", "seconds", "curve"),
    [
        (piece("one", 0, 5), piece("two", 5, 10), 2, "qsin"),
        (piece("one", 0, 5), piece("one", 7, 10), 2, "tri"),
        (piece("one", 0, 9.5), piece("two", 5, 10), 1, "qsin"),
        (piece("one", 0, 9, stretch=1.25), piece("two", 5, 10), 1.6, "qsin"),
        (piece("one", 0, 5), piece("two", 1, 10, stretch=1.25), 1.6, "qsin"),
        (piece("one", 0, 10), piece("two", 0, 10), 0.01, "qsin"),
    ],
)
def test_a_fade_is_as_long_as_the_sound_past_the_join_allows(
    before, after, seconds, curve
):
    [fade] = _fade_pieces([before, after], 2)
    assert (fade.samples, fade.curve) == (round(seconds * 48000), curve)


@pytest.mark.parametrize(
    ("wanted", "beat", "stretch"),
    [(0.5, 0.6, 1.2), (0.5, 0.45, 0.9), (0.5, 0.9, 0.9), (0.5, 0.3, 1.2)],
)
def test_half_and_double_time_count_as_the_same_tempo(wanted, beat, stretch):
    assert stretch_to(wanted, beat) == pytest.approx(stretch)


def record(**said):
    return KeptSong(
        added="2026-01-01T00:00:00+00:00",
        sound_hash="sha256:x",
        length=1,
        beats=[],
        downbeats=[],
        bands="",
        **({"source": "a.wav"} | said),
    )


@pytest.mark.parametrize(
    ("first", "second", "cleared"),
    [
        (True, True, True),
        (True, None, None),
        (None, False, False),
        (True, False, False),
    ],
)
def test_the_strictest_clearance_wins(first, second, cleared):
    found = joined_rights([record(cleared=first), record(cleared=second)])
    assert found["cleared"] is cleared


def test_licences_credits_sources_and_references_add_up():
    one = record(licence="cc0", credit="Ann", from_reference="r1")
    two = record(licence="by", credit="Bo", source="b.wav", from_reference="r2")
    assert joined_rights([one, two, one]) == {
        "source": "a.wav + b.wav",
        "licence": "cc0 + by",
        "credit": "Ann; Bo",
        "cleared": None,
        "from_reference": "r1, r2",
    }
    bare = joined_rights([one, record()])
    assert (bare["licence"], bare["credit"]) == (None, "Ann")


@pytest.mark.parametrize(
    ("field", "joined", "single", "expected"),
    [
        ("source", "a.wav + b.wav", "a.wav", "a.wav + b.wav"),
        ("licence", "cc0 + by", "by", "cc0 + by"),
        ("credit", "Ann; Bo", "Bo", "Ann; Bo"),
        ("from_reference", "r1, r2", "r2", "r1, r2"),
    ],
)
def test_joining_a_joined_song_repeats_nothing(field, joined, single, expected):
    records = [record(**{field: joined}), record(**{field: single})]
    assert joined_rights(records)[field] == expected


def test_a_joined_song_can_be_cut_and_outlives_its_sources(tmp_path, monkeypatch):
    monkeypatch.setattr("pocketmagpie.songs.refuse_claude", lambda message: None)
    add(tmp_path, "one", track(SECTION_A), licence="cc0")
    add(tmp_path, "two", track(SECTION_B))
    pmag("join", "one:-2.2", "two:2.2-")
    pmag("remove", "two")
    (tmp_path / "Trip").mkdir()
    scan(open_folder(tmp_path / "Trip"))
    command = ["song", "--kept", "one_join", "--cut", "1.2-2.2", "--json"]
    placed = CliRunner().invoke(app, command)
    kept = json.loads(placed.stdout)["kept"]
    assert (kept["name"], kept["cut_from"], kept["licence"]) == (
        "one_join_cut",
        "one_join",
        None,
    )


@pytest.mark.parametrize(
    ("parts", "said"),
    [
        (["one"], "at least two"),
        (["one", "none"], "no song called none"),
        (["one:-2.2", "slow:2.2-"], "tempo"),
        (["one:-99", "one"], "outside"),
        (["one:3-2", "one"], "before its end"),
        (["one:-1", "one"], "beats"),
        (["one:-2.2", "one:2.2-4", "one"], "shorter than its fades"),
        (["one:x", "one"], "NAME:START-END"),
        (["one:1-2:9", "one"], "NAME:START-END"),
        (["one:-2.2:+7", "one"], "semitones"),
        (["one:+2", "one"], "NAME:START-END"),
    ],
)
def test_a_join_that_cannot_be_made_is_refused(tmp_path, parts, said):
    add(tmp_path, "one", track(SECTION_A))
    add(tmp_path, "slow", track(SECTION_A, tempo=85))
    fade = ["--fade-beats", 16] if said == "shorter than its fades" else []
    assert said in pmag("join", *parts, *fade, ok=False)
    assert not (library() / "one_join.flac").exists()


@pytest.mark.parametrize(
    ("extra", "missed"),
    [([], [7]), ([7.5], []), ([2.5, 7.5, 11.4], []), ([7.5], [3])],
)
def test_a_beat_line_is_not_bent_by_rounding_or_a_wrong_beat(extra, missed):
    true = 0.313 + np.arange(16) * 0.48
    found = [*np.delete(true, missed), *(0.313 + np.array(extra) * 0.48)]
    line = beat_line(sorted(round(t * 50) / 50 for t in found))
    assert line.period == pytest.approx(0.48, abs=0.002)
    assert line.nearest(true[12] + 0.1, 100) == pytest.approx(true[12], abs=0.02)


@pytest.mark.parametrize("tempo", [128, 124])
@pytest.mark.parametrize("count", [16, 32, 64, 128])
def test_a_song_trimmed_to_the_bar_keeps_its_edges(tempo, count):
    length = count * 60 / tempo
    beats = [round(i * 60 / tempo * 50) / 50 for i in range(count)]
    for edge in (0, length):
        line = line_near("trimmed", beats, 0, length, edge)
        assert line.nearest(edge, length) == pytest.approx(edge, abs=0.01)


def test_a_song_that_starts_just_before_a_beat_is_entered_on_a_beat():
    beats = [round(0.46 + i * 0.5, 2) for i in range(16)]
    line = line_near("late", beats, 0, 9, 0)
    assert line.nearest(0, 9) == pytest.approx(0.46, abs=0.01)


@pytest.mark.parametrize("before_join", [3, 4, 5, 6, 7])
def test_a_beat_line_follows_the_beats_by_the_join(before_join):
    early = [i * 0.5 for i in range(20)]
    late = [10.25 + i * 0.5 for i in range(before_join + 1)]
    join = late[-1]
    line = line_near("cut", early + late, 0, join, join)
    assert line.nearest(join, 100) == pytest.approx(join, abs=0.01)


def test_match_offers_no_place_that_join_would_move_far(tmp_path, monkeypatch):
    def find(samples):
        found = [round(float(t), 3) for t in click_times(samples)][:15]
        found[12:] = [round(t + 0.25, 3) for t in found[12:]]
        return found, found[::4]

    monkeypatch.setattr(song, "find_beats", find)
    add(tmp_path, "one", track(SECTION_A + SECTION_A))
    found = pmag("match", "one", "--beats", 1, "--leave", "6.3-6.6")
    assert found["places"] == []


def test_beats_that_fit_no_one_beat_length_are_refused():
    with pytest.raises(UserError, match="Fix:"):
        beat_line([0, 0.3, 1.3, 1.5, 2.9])


def test_a_join_made_again_is_no_more_cleared_than_its_parts(tmp_path, monkeypatch):
    monkeypatch.setattr("pocketmagpie.songs.refuse_claude", lambda message: None)
    add(tmp_path, "one", track(SECTION_A))
    add(tmp_path, "two", track(SECTION_B))
    join = ("join", "one:-2.2", "two:2.2-")
    pmag(*join)
    pmag("set", "one_join", "--cleared")
    assert pmag(*join)["cleared"] is True
    pmag("set", "two", "--not-cleared")
    assert pmag(*join)["cleared"] is False
    pmag("set", "two", "--cleared")
    assert pmag(*join)["cleared"] is False


@pytest.mark.parametrize(("first", "second"), [("full", "half"), ("half", "full")])
def test_match_finds_the_same_bar_in_a_song_tracked_at_half_time(
    tmp_path, monkeypatch, first, second
):
    def find(samples):
        found = [round(float(t), 3) for t in click_times(samples)]
        if np.abs(samples).max() < 0.6:
            found = found[::2]
        return found, found[::4]

    monkeypatch.setattr(song, "find_beats", find)
    add(tmp_path, "full", track(ABAC))
    add(tmp_path, "half", track(ABAC, volume=0.5))
    found = pmag("match", first, second)
    best = found["places"][0]
    assert (beat_number(best["enter"]) - beat_number(best["leave"])) % 16 == 0
    assert best["alike"] > 0.95
    assert found["tempo_change"] == pytest.approx(0, abs=0.5)


def test_match_offers_only_places_with_enough_beats_to_join(tmp_path, monkeypatch):
    def find(samples):
        found = [round(float(t), 3) for t in click_times(samples)]
        return found, found[2::4]

    monkeypatch.setattr(song, "find_beats", find)
    add(tmp_path, "one", track(SECTION_A))
    for span in (("--leave", "1-1.5"), ("--enter", "3-4")):
        assert pmag("match", "one", "--beats", 1, *span)["places"] == []
    places = pmag("match", "one", "--beats", 1, "--most", 50)["places"]
    assert {beat_number(p["leave"]) for p in places} == {6}
    assert {beat_number(p["enter"]) for p in places} == {2}


def test_match_refuses_a_tempo_that_join_refuses(tmp_path):
    add(tmp_path, "one", track(SECTION_A))
    add(tmp_path, "slow", track(SECTION_A, tempo=85))
    refused = pmag("match", "one", "slow", "--beats", 4, ok=False)
    assert refused == pmag("join", "one:-2.2", "slow:2.2-", ok=False)
