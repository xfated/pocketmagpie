import numpy as np
import pytest

from pocketmagpie import song_stems, tools
from pocketmagpie.sound import clip_voices
from pocketmagpie.sound.clip_voices import Change, treated, warnings_of
from pocketmagpie.sound.timeline import Window
from tests.test_song_stems import FixedShareSplitter, folder, install, two_songs

__all__ = ["folder", "two_songs"]

RATE = clip_voices.TREATED_RATE


class SpeechByLevel:
    name, version = "stand-in", "1"

    def check_ready(self):
        pass

    def classify(self, wav):
        level = np.abs(song_stems._read_cell(wav)).max()
        return [Window(0, 1, {"speech": float(level)})]


class File:
    id = "b2:clip"


def test_a_clip_is_split_once_and_from_its_own_seconds(
    folder, two_songs, tmp_path, monkeypatch
):
    install()
    fake = FixedShareSplitter()
    monkeypatch.setattr(tools, "run_program", fake)
    monkeypatch.setattr(clip_voices, "chosen_classifier", SpeechByLevel)
    source = two_songs["one"].path

    def without_voices(start, end):
        made = treated(folder, File(), source, 0, (start, end), (start, end), "out")
        return made, song_stems._read_cell(made.path)

    whole = song_stems._decode_part(source, 0, 0, 20 * RATE, tmp_path / "whole.f32")
    made, sound = without_voices(13.0, 14.5)
    assert made.begins == 13
    assert np.abs(sound - 0.7 * whole[13 * RATE : int(14.5 * RATE)]).max() < 1e-4
    assert made.change.after == pytest.approx(0.7 * made.change.before, abs=0.01)
    assert made.change.quieter_by == pytest.approx(3.1)
    written = made.path.stat().st_ino
    assert without_voices(13.0, 14.5)[0] == made
    assert made.path.stat().st_ino == written
    without_voices(12.5, 15.0)
    assert fake.asked == [[("kim", 1, ["voice"])]]
    place = song_stems.cache_place(folder, "b2:clip-0", "kim")
    assert [path.name for path in place.iterdir()] == ["voice-00003.wav"]
    _, past_the_end = without_voices(19.0, 25.0)
    assert len(past_the_end) == 6 * RATE and not past_the_end[RATE:].any()
    assert sorted(path.name for path in place.iterdir()) == [
        "voice-00003.wav",
        "voice-00004.wav",
    ]
    heard_after_it = treated(folder, File(), source, 0, (21, 22), (19, 25), "out")
    assert heard_after_it.change.before == 0


def test_the_warnings_on_the_measured_clips():
    measured = {
        "0194": (0.61, 0.02, 6.1),
        "0172": (0.33, 0.10, 0.9),
        "0169": (0.34, 0.13, 6.9),
        "0167": (0.46, 0.24, 0.8),
        "7136": (0.21, 0.08, 0.2),
        "0213": (0.47, 0.23, 0.9),
        "0199": (0.34, 0.23, 0.4),
        "0217": (0.28, 0.27, 0.0),
        "0156": (0.40, 0.42, 0.3),
        "0154": (0.54, 0.59, 0.3),
    }

    def warned(voices, before, after, quieter_by):
        change = Change(before=before, after=after, quieter_by=quieter_by)
        return " ".join(warnings_of("Clip 3", voices, change))

    said = {name: warned("out", *row) for name, row in measured.items()}
    assert [name for name, text in said.items() if "still heard" in text] == [
        *("0199", "0217", "0156", "0154")
    ]
    assert [name for name, text in said.items() if "quieter" in text] == [
        *("0194", "0169")
    ]
    assert "wasn't checked" in warned("out", None, None, 0)
    assert not warned("only", None, None, 15)
    assert "almost nothing (23.0 dB quieter)" in warned("only", None, None, 23)
