import importlib.util
import io
import json
import shutil
import sys
import wave
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

from pocketmagpie import localmodel, say
from pocketmagpie.sound.library import read_record, sounds
from pocketmagpie.state import HealthSettings, UserError

TEXT = "Now arriving. Sydney!\nMind the gap at 3.5 metres."


def fake_model():
    folder = say.model_path()
    (folder / "onnx").mkdir(parents=True)
    (folder / "voices").mkdir()
    (folder / "onnx/model.onnx").touch()
    (folder / "voices/bf_emma.bin").touch()


@pytest.fixture
def ready(mac, uv, installed):
    fake_model()
    installed(say.ENGINE)


def speak(run, text=TEXT, name="hello", voice="bf_emma", speed=1.0):
    return say.say_sound(text, name, voice, speed, HealthSettings(), run)


def silent_engine(command, **options):
    request, target, reply = map(Path, command[-3:])
    asked = json.loads(request.read_text())
    with wave.open(str(target), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(24000)
        out.writeframes(bytes(48000))
    lines = [
        {"start": number, "end": number + 0.5, "text": each["text"]}
        for number, each in enumerate(asked["sentences"])
    ]
    reply.write_text(json.dumps({"lines": lines}))


def test_speech_is_asked_sentence_by_sentence_and_stored_with_its_lines(ready):
    seen = {}

    def program(command, **options):
        seen.update(command=command, asked=json.loads(Path(command[-3]).read_text()))
        silent_engine(command)

    made = speak(program, speed=0.9)
    assert seen["command"][-4] == "say"
    asked = seen["asked"]
    assert (asked["voice"], asked["lang"], asked["speed"]) == ("bf_emma", "en-gb", 0.9)
    assert asked["model"] == str(say.model_path())
    assert asked["peak_decibels"] == say.PEAK_DECIBELS
    assert [(each["text"], each["pause"]) for each in asked["sentences"]] == [
        ("Now arriving.", 0),
        ("Sydney!", say.SENTENCE_PAUSE_SECONDS),
        ("Mind the gap at 3.5 metres.", say.LINE_PAUSE_SECONDS),
    ]
    record = read_record(made.path)
    assert (record.source, record.licence, record.role) == ("made", "own", "voice")
    assert record.lines == made.lines
    assert [line.text for line in made.lines][1] == "Sydney!"
    assert made.path == sounds.path("hello")


def test_a_taken_name_is_refused_before_the_model_runs(ready, never_run):
    speak(silent_engine)
    with pytest.raises(UserError, match="hello is already used"):
        speak(never_run)


@pytest.mark.parametrize(
    ("given", "message"),
    [
        ({"voice": "zz_nobody"}, "no voice zz_nobody.*af_heart"),
        ({"text": "  \n "}, "no words"),
        ({"text": "..."}, "no words"),
        ({"text": "a" * 5001}, "at most 5000"),
        ({"speed": 3.0}, "0.5 to 2"),
    ],
)
def test_what_cannot_be_said_is_refused(ready, never_run, given, message):
    with pytest.raises(UserError, match=message):
        speak(never_run, **given)


def test_a_model_that_is_not_fetched_names_the_fix(mac, never_run):
    with pytest.raises(UserError, match="missing.*pmag models fetch voice"):
        speak(never_run)


def test_off_apple_silicon_a_recording_is_offered(monkeypatch, never_run):
    monkeypatch.setattr(localmodel, "runs_here", lambda: False)
    with pytest.raises(UserError, match="Apple silicon.*pmag sounds add"):
        speak(never_run)


def test_the_voices_are_the_pinned_ones_with_their_accent():
    found = {each.voice: each.accent for each in say.voices()}
    assert next(iter(found)) == "af_heart"
    assert (found["am_puck"], found["bm_george"]) == ("US", "UK")


def test_the_pinned_files_are_safe_ones_to_load():
    files = say.model_list().files
    assert files
    assert all(name.endswith((".onnx", ".bin", ".json")) for name in files)


class FakeKokoro:
    def __init__(self, model, voices):
        self.voices = np.load(voices)

    def create(self, text, voice, speed, lang):
        assert self.voices[voice].shape == (2, 1, 256)
        return np.full(2400 * len(text), 0.1, np.float32), 24000


def test_the_program_joins_sentences_with_pauses_at_the_wanted_peak(
    tmp_path, monkeypatch
):
    package = ModuleType("kokoro_onnx")
    package.Kokoro = FakeKokoro
    monkeypatch.setitem(sys.modules, "kokoro_onnx", package)
    copied = shutil.copy(say.ENGINE, tmp_path / "engine_under_test.py")
    spec = importlib.util.spec_from_file_location("engine_under_test", copied)
    engine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(engine)
    voices = tmp_path / "voices"
    voices.mkdir()
    np.zeros(512, np.float32).tofile(voices / "af_heart.bin")
    request, target, reply = (tmp_path / name for name in ("q.json", "o.wav", "r.json"))
    request.write_text(
        json.dumps(
            {
                "model": str(tmp_path),
                "voice": "af_heart",
                "lang": "en-us",
                "speed": 1,
                "peak_decibels": -6,
                "sentences": [
                    {"text": "ab", "pause": 0},
                    {"text": "abc", "pause": 0.5},
                ],
            }
        )
    )
    engine.say(request, target, reply)
    assert json.loads(reply.read_text())["lines"] == [
        {"start": 0, "end": 0.2, "text": "ab"},
        {"start": 0.7, "end": 1.0, "text": "abc"},
    ]
    with wave.open(io.BytesIO(target.read_bytes())) as made:
        assert made.getframerate() == 24000
        samples = np.frombuffer(made.readframes(made.getnframes()), "<i2")
    assert len(samples) == 24000
    assert np.abs(samples).max() == pytest.approx(32767 * 10 ** (-6 / 20), abs=2)
