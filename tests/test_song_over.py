import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie import song, songs
from pocketmagpie.cli import app
from tests.test_song_join import (
    FIRST_BEAT,
    ROOTS,
    add,
    beats,
    pmag,
    sine,
    track,
)
from tests.test_song_mix import layer, mix, splitter

__all__ = ["beats", "splitter"]

CHORDS = [
    *("C", "A:m", "f", "e:m", "D", "B:m", "g", "f:m"),
    *("a", "G:m", "E", "c:m", "F", "D:m", "B", "E:m"),
]
LAST_BAR = ["C"] * 4


@pytest.fixture(autouse=True)
def sung_pitches(splitter):
    splitter.voice_pitches = (780, 1600)


def twice(chords):
    return [chord for chord in chords for _ in range(2)]


def sung(chords, seconds_each, silent_first=0):
    voice = []
    for number, chord in enumerate(chords):
        root = ROOTS[chord.partition(":")[0]]
        frequency = 261.63 * 2 ** (root / 12) * 4
        frequency = frequency / 2 if frequency >= 1590 else frequency
        volume = 0 if number < silent_first else 0.2
        voice.append(sine(frequency, seconds_each) * volume)
    return np.concatenate(voice)


def at_tempo(chords, tempo, faster):
    return twice(chords) if tempo == faster else list(chords)


def singer(tmp_path, name, chords, silent_first=0, tempo=120, faster=120, pauses=()):
    played = [*at_tempo(chords, tempo, faster), *LAST_BAR]
    band = track(played, tempo=tempo, volume=0.6)
    voice = sung(chords, 120 / faster, silent_first)
    start = int(FIRST_BEAT * song.RATE)
    for begins, ends in pauses:
        voice[int(begins * song.RATE) - start : int(ends * song.RATE) - start] = 0
    band[start : start + len(voice)] += voice
    add(tmp_path, name, band)


def reordered_band(tmp_path, name, tempo=120, faster=120):
    played = [*at_tempo([*CHORDS[8:], *CHORDS[:8]], tempo, faster), *LAST_BAR]
    add(tmp_path, name, track(played, tempo=tempo, semitones=-5))


@pytest.mark.parametrize(
    ("voice_tempo", "band_tempo", "jump_beat", "place_beats"),
    [(120, 120, 16, 32), (150, 75, 16, 32), (75, 150, 8, 16)],
)
def test_the_right_key_and_bars_are_found_and_the_band_jumps_once(
    tmp_path, splitter, voice_tempo, band_tempo, jump_beat, place_beats
):
    faster = max(voice_tempo, band_tempo)
    singer(tmp_path, "one", CHORDS, tempo=voice_tempo, faster=faster)
    reordered_band(tmp_path, "two", band_tempo, faster)
    found = pmag("over", "one", "two")
    assert (found["fits"], found["why_not"], found["tempo_change"]) == (True, None, 0)
    best = found["places"][0]
    bar = 4 * 60 / faster
    assert [best["start"], best["end"]] == pytest.approx(
        [FIRST_BEAT, FIRST_BEAT + 8 * bar], abs=0.05
    )
    assert best["semitones"] == 5
    assert best["beats"] == place_beats
    assert best["fit"] > 1
    assert best["sung"] == 1
    assert [part["at_beat"] for part in best["band"]] == [0, jump_beat]
    stretches = [(part["start"], part["end"]) for part in best["band"]]
    assert np.ravel(stretches) == pytest.approx(
        [FIRST_BEAT + n * bar for n in (4, 8, 0, 4)], abs=0.05
    )
    pmag("over", "one", "two", "--semitones", 2)
    assert splitter.calls == 1


def test_a_band_of_other_chords_does_not_fit_and_says_why(tmp_path, splitter):
    singer(tmp_path, "one", CHORDS)
    add(tmp_path, "two", track([*["C"] * 32, *LAST_BAR]))
    found = pmag("over", "one", "two")
    assert (found["fits"], found["places"]) == (False, [])
    assert found["best_fit"] < found["least_fit"] == 0.6
    assert "under 0.6. Blend the whole songs instead" in found["why_not"]
    shown = CliRunner().invoke(app, ["songs", "over", "one", "two"])
    assert "Blend the whole songs" in " ".join(shown.output.split())


def test_a_downbeat_heard_in_the_middle_of_a_bar_does_not_hide_the_bar(
    tmp_path, splitter, monkeypatch
):
    found_beats = song.find_beats

    def with_extra_downbeats(samples):
        found, downbeats = found_beats(samples)
        return found, sorted([*downbeats, found[10], found[18]])

    monkeypatch.setattr(song, "find_beats", with_extra_downbeats)
    singer(tmp_path, "one", CHORDS)
    reordered_band(tmp_path, "two")
    best = pmag("over", "one", "two")["places"][0]
    assert [best["start"], best["end"]] == pytest.approx(
        [FIRST_BEAT, FIRST_BEAT + 16], abs=0.05
    )
    assert [part["at_beat"] for part in best["band"]] == [0, 16]


def test_bars_without_a_voice_are_not_offered(tmp_path, splitter):
    singer(tmp_path, "one", CHORDS, silent_first=8)
    reordered_band(tmp_path, "two")
    found = pmag("over", "one", "two", "--bars", 2, "--most", 50)
    starts = [place["start"] for place in found["places"]]
    assert starts
    assert min(starts) > FIRST_BEAT + 2 * 4 - 0.1


def test_places_start_by_a_pause_of_the_voice_and_say_where_to_cut(tmp_path, splitter):
    bar = [FIRST_BEAT + 2 * n for n in range(17)]
    pauses = [(bar[2] + 0.1, bar[2] + 0.5), (bar[4] - 0.6, bar[4] - 0.2)]
    singer(tmp_path, "one", CHORDS, pauses=pauses)
    reordered_band(tmp_path, "two")
    found = pmag("over", "one", "two", "--bars", 2, "--semitones", 5, "--most", 50)
    places = sorted(found["places"], key=lambda place: place["start"])
    assert [place["start"] for place in places] == pytest.approx(
        [bar[0], bar[4]], abs=0.05
    )
    first, later = places
    assert first["lead_in"] == pytest.approx(0.2, abs=0.1)
    assert (first["tail"], first["voice_out"]) == pytest.approx(
        (0.6, bar[2] + 0.3), abs=0.1
    )
    assert (later["lead_in"], later["voice_in"]) == pytest.approx(
        (0.8, bar[4] - 0.4), abs=0.1
    )
    assert (later["tail"], later["voice_out"]) == (None, None)


@pytest.mark.parametrize("comes_in_late_by", [0, 0.03, 0.08, 0.15])
def test_mix_takes_the_lead_in_that_over_gives_without_a_warning(
    tmp_path, splitter, comes_in_late_by
):
    line = FIRST_BEAT + 8
    singer(tmp_path, "one", CHORDS, pauses=[(line - 0.5, line + comes_in_late_by)])
    reordered_band(tmp_path, "two")
    found = pmag("over", "one", "two", "--bars", 2, "--semitones", 5, "--most", 50)
    place = next(p for p in found["places"] if p["start"] == pytest.approx(line, abs=1))
    voice = layer(
        "one", place["start"], place["end"], 2, stem="voice", lead_in=place["lead_in"]
    )
    made = mix(voice, layer("two", 0.2, 4.2, 2, stem="drums"))
    assert not [text for text in made["warnings"] if "starts while" in text]


def test_a_song_joined_from_parts_of_one_song_is_still_one_song(tmp_path, splitter):
    singer(tmp_path, "one", CHORDS)
    reordered_band(tmp_path, "two")
    joined = CliRunner().invoke(
        app, ["songs", "join", "one:0.2-4.2", "one:8.2-12.2", "--name", "again"]
    )
    assert joined.exit_code == 0, joined.output
    voice = layer("one", 0.2, 8.2, 0, stem="voice")
    assert "two or more. Fix:" in pmag("over", "one", "again", ok=False)
    assert "two or more. Fix:" in mix(voice, layer("again", 0, 4, 0), ok=False)
    assert splitter.calls == 0
    songs.cut("again", [(0, 1)], None, "again_cut")
    assert "two or more. Fix:" in pmag("over", "one", "again_cut", ok=False)


def test_one_song_is_never_split_and_an_odd_number_of_bars_is_refused(
    tmp_path, splitter
):
    singer(tmp_path, "one", CHORDS)
    songs.cut("one", [(0, 1)], None, "one_cut")
    for other in ("one", "one_cut"):
        assert "two or more. Fix:" in pmag("over", "one", other, ok=False)
    reordered_band(tmp_path, "two")
    odd = CliRunner().invoke(app, ["songs", "over", "one", "two", "--bars", "3"])
    assert odd.exit_code != 0
    assert splitter.calls == 0
