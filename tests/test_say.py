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
from pocketmagpie.tools import run_tool

TEXT = "Now arriving. Sydney!\nMind the gap at 3.5 metres."
RATE = 48000
ENGINE_RATE = 24000
PEAK_LIMIT = 10 ** (-1 / 20)
LOW_HZ, MIDDLE_HZ = 80, 1000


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


def speak(run, text=TEXT, name="hello", voice="emma", **given):
    return say.say_sound(text, name, voice, limits=HealthSettings(), run=run, **given)


def engine_of(spoken):
    def engine(command, **options):
        request, target, reply = map(Path, command[-3:])
        asked = json.loads(request.read_text())
        with wave.open(str(target), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(ENGINE_RATE)
            out.writeframes((spoken * 32767).astype("<i2").tobytes())
        lines = [
            {"start": number * 0.25, "end": (number + 1) * 0.25, "text": each["text"]}
            for number, each in enumerate(asked["sentences"])
        ]
        reply.write_text(json.dumps({"lines": lines}))

    return engine


def two_tones(level):
    time = np.arange(ENGINE_RATE) / ENGINE_RATE
    both = np.sin(2 * np.pi * LOW_HZ * time) + np.sin(2 * np.pi * MIDDLE_HZ * time)
    return level * both / 2


silent_engine = engine_of(np.zeros(ENGINE_RATE))
tone_engine = engine_of(two_tones(0.5))


def samples(made):
    raw = run_tool("ffmpeg", "-i", made.path, "-f", "f32le")
    return np.frombuffer(raw, "<f4").astype(float)


def part(sound, start, end):
    return sound[round(start * RATE) : round(end * RATE)]


def low_against_middle(sound):
    power = np.abs(np.fft.rfft(sound * np.hanning(len(sound))))
    hertz = np.fft.rfftfreq(len(sound), 1 / RATE)
    low, middle = (
        power[np.abs(hertz - each) < 10].max() for each in (LOW_HZ, MIDDLE_HZ)
    )
    return low / middle


def test_speech_is_asked_sentence_by_sentence_and_stored_with_its_lines(ready):
    seen = {}

    def program(command, **options):
        seen.update(command=command, asked=json.loads(Path(command[-3]).read_text()))
        silent_engine(command)

    made = speak(program)
    assert seen["command"][-4] == "say"
    asked = seen["asked"]
    assert (asked["voice"], asked["lang"], asked["speed"]) == ("bf_emma", "en-gb", 0.9)
    assert asked["model"] == str(say.model_path())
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


def test_a_short_form_of_a_title_does_not_end_a_sentence():
    said = [
        each.text for each in say.sentences("Next stop, St. Kilda. Dr. Lee is here.")
    ]
    assert said == ["Next stop, St. Kilda.", "Dr. Lee is here."]


def test_the_announcer_adds_a_chime_and_a_room_that_plain_has_not(ready):
    plain = speak(tone_engine, name="plain", text="Hello.")
    announcer = speak(tone_engine, name="station", text="Hello.", style="announcer")
    assert [(line.start, line.end) for line in plain.lines] == [(0.1, 0.35)]
    assert [(line.start, line.end) for line in announcer.lines] == [(1.35, 1.6)]
    assert read_record(announcer.path).lines == announcer.lines
    dry, wet = samples(plain), samples(announcer)
    assert not part(dry, 0, 0.099).any()
    assert np.abs(part(wet, 0.05, 1.3)).max() > 0.05
    assert not part(dry, 1.11, 1.4).any()
    assert part(wet, 2.4, 2.6).any()
    assert low_against_middle(part(dry, 0.3, 0.9)) == pytest.approx(1, abs=0.05)
    assert low_against_middle(part(wet, 1.55, 2.15)) < 0.4


def test_speed_and_chime_given_by_hand_override_the_style(ready):
    asked = []

    def program(command, **options):
        asked.append(json.loads(Path(command[-3]).read_text())["speed"])
        tone_engine(command)

    quiet = speak(program, name="a", style="announcer", speed=1.2, chime=False)
    rung = speak(program, name="b", chime=True)
    assert asked == [1.2, 0.9]
    assert quiet.lines[0].start == 0.1
    assert not part(samples(quiet), 0, 0.099).any()
    assert rung.lines[0].start == 1.35
    assert np.abs(part(samples(rung), 0.05, 1.3)).max() > 0.05


@pytest.mark.parametrize("style", ["plain", "announcer"])
def test_a_full_scale_voice_is_stored_under_the_peak_limit(ready, style):
    made = speak(engine_of(two_tones(1.0)), style=style)
    loudness = np.abs(samples(made))
    assert loudness.max() <= PEAK_LIMIT + 1e-6
    assert np.sum(loudness > loudness.max() - 1e-5) < 100


def test_a_taken_name_is_refused_before_the_model_runs(ready, never_run):
    speak(silent_engine)
    with pytest.raises(UserError, match="hello is already used"):
        speak(never_run)


@pytest.mark.parametrize(
    ("given", "message"),
    [
        ({"voice": "bf_emma"}, "no voice bf_emma.*emma, isabella, heart"),
        ({"style": "shout"}, "no style shout.*plain, announcer"),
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


def test_the_voice_model_is_asked_for_off_apple_silicon_too(monkeypatch, never_run):
    monkeypatch.setattr(localmodel, "on_apple_silicon", lambda: False)
    with pytest.raises(UserError, match="missing.*pmag models fetch voice"):
        speak(never_run)


def test_each_preset_voice_is_pinned_and_nothing_else_is():
    voices = say.presets().voices
    assert list(voices) == [
        "emma",
        "isabella",
        "heart",
        "bella",
        "george",
        "michael",
        "fenrir",
    ]
    wanted = {f"voices/{each.model}.bin" for each in voices.values()}
    files = say.model_list().files
    assert set(files) == wanted | {"onnx/model.onnx"}


class FakeKokoro:
    def __init__(self, model, voices):
        self.voices = np.load(voices)

    def create(self, text, voice, speed, lang):
        assert self.voices[voice].shape == (2, 1, 256)
        return np.full(2400 * len(text), 0.1, np.float32), 24000


def test_the_program_joins_sentences_with_pauses_at_full_scale(tmp_path, monkeypatch):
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
    assert samples[0] == 0 and samples[-1] == 0
    assert np.abs(samples).max() == 32767
