import subprocess

import numpy as np
import pytest

from pocketmagpie.song import RATE
from pocketmagpie.song_place import SongPlace, nearest_the_reel, same_song
from pocketmagpie.tools import find_tool

NOTE_SECONDS = 0.25
SONG_SECONDS = 20


def music(seed: int) -> np.ndarray:
    random = np.random.default_rng(seed)
    times = np.arange(round(NOTE_SECONDS * RATE)) / RATE
    notes = []
    for number in range(round(SONG_SECONDS / NOTE_SECONDS)):
        pitch = 220 * 2 ** (int(random.integers(0, 24)) / 12)
        tone = sum(np.sin(2 * np.pi * pitch * h * times) / h for h in (1, 2, 3))
        note = 0.2 * tone * np.exp(-times * 4)
        if number % 2 == 0:
            note += 0.4 * np.sin(2 * np.pi * 55 * times) * np.exp(-times * 30)
        else:
            note += 0.05 * random.normal(size=len(times)) * np.exp(-times * 40)
        notes.append(note)
    return np.concatenate(notes).astype(np.float32)


def part_of(song: np.ndarray, start: float, seconds: float) -> np.ndarray:
    return song[round(start * RATE) : round((start + seconds) * RATE)]


def silence(seconds: float) -> np.ndarray:
    return np.zeros(round(seconds * RATE), np.float32)


def voice_like(seconds: float, level: float) -> np.ndarray:
    count = round(seconds * RATE)
    spectrum = np.fft.rfft(np.random.default_rng(5).normal(size=count))
    pitches = np.fft.rfftfreq(count, 1 / RATE)
    spectrum[(pitches < 300) | (pitches > 3000)] = 0
    heard = np.fft.irfft(spectrum, count)
    syllables = 0.5 - 0.5 * np.cos(2 * np.pi * 4 * np.arange(count) / RATE)
    return (heard * syllables * level / heard.std()).astype(np.float32)


@pytest.fixture(scope="module")
def song():
    return music(1)


def aac_again(samples: np.ndarray, folder) -> np.ndarray:
    kind = ["-f", "f32le", "-ar", str(RATE), "-ac", "1"]
    ffmpeg = [find_tool("ffmpeg"), "-v", "error"]
    made = folder / "again.m4a"
    subprocess.run(
        [*ffmpeg, *kind, "-i", "-", "-c:a", "aac", "-b:a", "96k", made],
        input=samples.tobytes(),
        check=True,
    )
    raw = subprocess.run(
        [*ffmpeg, "-i", made, *kind, "-"], capture_output=True, check=True
    ).stdout
    return np.frombuffer(raw, np.float32)


def only_place(reference: np.ndarray, song: np.ndarray) -> SongPlace:
    [place] = same_song(reference, song)
    return place


def test_a_re_encoded_quieter_part_of_the_song_is_found_where_it_starts(song, tmp_path):
    reference = aac_again(part_of(song, 7.3031, 8) * 0.3, tmp_path)

    place = only_place(reference, song)

    assert place.at == pytest.approx(7.3031, abs=0.005)
    assert (place.start, place.end) == pytest.approx((0, 8), abs=0.05)


def test_a_part_with_a_voice_over_it_is_still_found(song):
    reference = part_of(song, 4, 8).copy()
    reference[2 * RATE : 5 * RATE] += voice_like(3, reference.std())

    place = only_place(reference, song)

    assert place.at == pytest.approx(4, abs=0.005)
    assert (place.start, place.end) == pytest.approx((0, 8), abs=0.05)


def test_a_reference_may_start_before_the_song_and_run_on_after_it(song):
    early = np.concatenate([silence(3), part_of(song, 0, 6)])
    late = np.concatenate([part_of(song, 15, 5), silence(4)])

    before, after = only_place(early, song), only_place(late, song)

    assert before.at == pytest.approx(-3, abs=0.005)
    assert (before.start, before.end) == pytest.approx((3, 9), abs=0.05)
    assert after.at == pytest.approx(15, abs=0.005)
    assert (after.start, after.end) == pytest.approx((0, 5), abs=0.05)


def test_another_song_is_not_found(song):
    assert same_song(part_of(music(2), 3, 8), song) == []


def test_the_same_song_at_another_speed_is_not_found(song):
    reference = part_of(song, 3, 9)
    faster = np.interp(
        np.arange(0, len(reference) - 1, 1.05), np.arange(len(reference)), reference
    )
    assert same_song(faster.astype(np.float32), song) == []


def test_sounds_too_short_to_tell_are_not_found(song):
    assert same_song(part_of(song, 3, 1.5), song) == []
    assert same_song(silence(8), song) == []


def test_a_short_loop_that_matches_perfectly_does_not_beat_the_longer_match():
    loop = part_of(music(9), 0, 2)
    parts = [loop, part_of(music(1), 0, 14), loop, part_of(music(3), 0, 6)]
    song = np.concatenate(parts)
    reference = song[10 * RATE : 18 * RATE].copy()
    reference[: 6 * RATE] += voice_like(6, reference.std() * 0.3)

    assert only_place(reference, song).at == pytest.approx(10, abs=0.005)


def test_each_place_of_a_repeated_chorus_is_found(song):
    chorus = part_of(music(4), 0, 8)
    repeated = np.concatenate(
        [part_of(song, 0, 8), chorus, part_of(song, 8, 8), chorus]
    )

    places = same_song(chorus, repeated)

    assert sorted(each.at for each in places) == pytest.approx([8, 24], abs=0.005)


@pytest.mark.parametrize(("reel_start", "at"), [(0, 8), (20, 24), (30, 24)])
def test_the_place_that_the_reel_covers_most_is_taken(reel_start, at):
    places = [SongPlace(at=each, start=0, end=8) for each in (8, 24)]
    assert nearest_the_reel(places, reel_start, 8).at == at


@pytest.mark.parametrize(
    ("places", "at"),
    [
        ([(24, 0, 8), (8, 0, 8)], 8),
        ([(8, 0, 2), (24, 0, 8)], 24),
        ([(2, 6, 8), (20, 0, 6)], 20),
    ],
    ids=["the nearest of equals", "the longer match", "the matched part only"],
)
def test_a_long_reel_takes_the_place_with_most_matched_in_it(places, at):
    found = [SongPlace(at=a, start=start, end=end) for a, start, end in places]
    assert nearest_the_reel(found, 1, 100).at == at


def test_less_than_half_a_second_at_an_edge_still_counts(song):
    early = np.concatenate([silence(0.7), part_of(song, 0, 6)])

    before = only_place(early, song)
    long = only_place(part_of(song, 4, 6.4), song)

    assert (before.start, before.end) == pytest.approx((0.7, 6.7), abs=0.05)
    assert (long.start, long.end) == pytest.approx((0, 6.4), abs=0.05)
