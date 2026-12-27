import hashlib
from pathlib import Path

import numpy as np
import pytest
from helpers import ffmpeg

from pocketmagpie.sound import voice_check
from pocketmagpie.sound.timeline import Window, YamnetClassifier
from pocketmagpie.state import UserError


def windows(**scores):
    return [Window(0, 1, {"wind": 0.9}), Window(1, 2, scores)]


@pytest.mark.parametrize(
    ("heard", "chances", "voiceless"),
    [
        (windows(speech=0.09), [0.1, 0.29], True),
        (windows(speech=0.1), [0.1], False),
        (windows(singing=0.5), [0.1], False),
        (windows(crowd=0.5), [0.1], False),
        (windows(rapping=0.5), [0.1], False),
        (windows(bird=0.9), [0.3, 0.1], False),
        ([], [], True),
    ],
)
def test_a_clip_has_no_voice_only_when_both_checks_say_so(heard, chances, voiceless):
    assert voice_check.both_hear_no_voice(heard, chances) is voiceless


def test_the_sound_is_read_in_steps_that_begin_with_the_end_of_the_step_before(
    monkeypatch,
):
    seen = []

    def scorer(model):
        def score(window, state):
            seen.append((window.copy(), state))
            return float(len(seen)), state + 1

        return score

    monkeypatch.setattr(voice_check, "_speech_scorer", scorer)
    samples = np.arange(1, 1025 + 1, dtype=np.float32)
    assert voice_check.speech_chances(samples) == [1.0, 2.0, 3.0]
    first, second, third = (window for window, _ in seen)
    assert {len(window) for window, _ in seen} == {576}
    assert not first[:64].any() and first[64] == 1 and first[-1] == 512
    assert (second[:64] == first[-64:]).all() and second[64] == 513
    assert third[64] == 1025 and not third[65:].any()
    assert [state.max() for _, state in seen] == [0, 1, 2]


@pytest.mark.parametrize("chance", [0.0, 0.9])
def test_both_checks_hear_the_sound_of_the_clip(tmp_path, monkeypatch, chance):
    clip = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", "sine=duration=2:sample_rate=48000", clip)
    heard = {}

    def classify(self, wav):
        heard["wav"] = wav
        return []

    def chances(samples):
        heard["samples"] = len(samples)
        return [chance]

    monkeypatch.setattr(YamnetClassifier, "classify", classify)
    monkeypatch.setattr(voice_check, "speech_chances", chances)
    scratch = tmp_path / "work"
    scratch.mkdir()
    assert voice_check.has_no_voice(clip, 2, scratch) is (chance == 0.0)
    assert heard["samples"] == pytest.approx(2 * 16000, abs=2048)
    assert heard["wav"].parent == scratch.resolve()


def test_a_clip_without_a_sound_track_has_no_voice(tmp_path):
    clip = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=duration=1", clip)
    assert voice_check.has_no_voice(clip, 1, tmp_path)


def test_the_check_needs_both_models_and_what_runs_them(tmp_path, monkeypatch):
    voice, sounds = tmp_path / "voice.onnx", tmp_path / "sounds.tflite"
    monkeypatch.setattr(voice_check, "MODEL", voice)
    monkeypatch.setattr(voice_check.yamnet, "MODEL", sounds)
    monkeypatch.setattr(voice_check, "find_spec", lambda name: object())
    voice.touch()
    assert not voice_check.can_check()
    sounds.touch()
    assert voice_check.can_check()
    monkeypatch.setattr(
        voice_check, "find_spec", lambda name: None if "onnx" in name else object()
    )
    assert not voice_check.can_check()


def test_the_voice_check_is_fetched_only_as_pinned(tmp_path, monkeypatch):
    source = tmp_path / "source.onnx"
    source.write_bytes(b"genuine")
    target = tmp_path / "models/voice.onnx"
    monkeypatch.setattr(voice_check, "MODEL", target)
    monkeypatch.setattr(voice_check, "MODEL_URL", source.as_uri())
    monkeypatch.setattr(voice_check, "MODEL_BYTES", 7)
    with pytest.raises(UserError, match="Fix:"):
        voice_check.fetch_model()
    assert not target.exists()
    monkeypatch.setattr(
        voice_check, "MODEL_SHA256", hashlib.sha256(b"genuine").hexdigest()
    )
    voice_check.fetch_model()
    assert target.read_bytes() == b"genuine"


def test_a_long_clip_gets_more_time_to_be_read(tmp_path, monkeypatch):
    clip = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", "sine=duration=1", clip)
    limits = []

    def reading(*args, timeout, **more):
        limits.append(timeout)
        raise UserError("stop here")

    monkeypatch.setattr(voice_check, "run_tool", reading)
    for duration in (10, 600):
        with pytest.raises(UserError, match="stop here"):
            voice_check.has_no_voice(clip, duration, tmp_path)
    assert limits == [70, 660]


def test_the_extra_voices_are_names_that_yamnet_has():
    classes = (Path(__file__).parent / "yamnet_sound_classes.txt").read_text()
    known = {voice_check.yamnet.apple_name(each) for each in classes.splitlines()}
    assert known >= voice_check.VOICES_OUTSIDE_THE_KINDS
