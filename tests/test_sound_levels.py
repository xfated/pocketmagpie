from types import SimpleNamespace

import numpy as np
import pytest
import test_transitions
from helpers import build_two_shots, ffmpeg, pmag
from test_captions import Fake, segments, spoken
from test_sound import splitter_that_hears_no_voice_to_take_out_and_only_voice_to_keep
from typer.testing import CliRunner

from pocketmagpie import captions
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.sound import standing, voice_check
from pocketmagpie.sound.library import edit_sound
from pocketmagpie.state import CheckSettings, Config, Word, config_path
from pocketmagpie.to_fix import to_fix

trip = test_transitions.trip
folder = test_transitions.folder

SECOND = standing.RATE


def tone(hertz, amplitude, seconds=1.0):
    times = np.arange(round(seconds * SECOND)) / SECOND
    return amplitude * np.sin(2 * np.pi * hertz * times)


def noise_below(hertz, seconds=3.0):
    white = np.random.default_rng(1).normal(scale=0.1, size=round(seconds * SECOND))
    spectrum = np.fft.rfft(white)
    spectrum[np.fft.rfftfreq(len(white), 1 / SECOND) > hertz] = 0
    return np.fft.irfft(spectrum, len(white))


def at(sound, seconds, length=3.0):
    placed = np.zeros(round(length * SECOND))
    start = round(seconds * SECOND)
    part = sound[: len(placed) - start]
    placed[start : start + len(part)] = part
    return placed


def compared(effect, under):
    return standing.compare(
        standing.band_powers(effect, len(under)),
        standing.band_powers(under, len(under)),
    )


def amplitude_below_its_band(noise, low, high, decibels):
    spectrum = np.abs(np.fft.rfft(noise)) ** 2
    hertz = np.fft.rfftfreq(len(noise), 1 / SECOND)
    band = 2 * spectrum[(hertz >= low) & (hertz < high)].sum() / len(noise) ** 2
    return float(np.sqrt(2 * band * 10 ** (decibels / 10)))


def test_a_tone_far_under_noise_of_its_band_is_buried_and_not_in_an_empty_band():
    under = noise_below(2400)
    amplitude = amplitude_below_its_band(under, 600, 1200, -20)
    buried, _ = compared(at(tone(900, amplitude), 1), under)
    clear, _ = compared(at(tone(7000, amplitude), 1), under)
    assert buried == pytest.approx(-20, abs=3)
    assert clear > 0
    assert standing.problem(buried, -20, CheckSettings()) == "buried"
    assert standing.problem(clear, -20, CheckSettings()) is None


def test_a_sound_far_over_what_is_under_it_is_loud():
    under = noise_below(2400)
    stands_out, louder = compared(at(tone(900, 1.0), 1), under)
    assert louder == pytest.approx(25, abs=1)
    assert standing.problem(stands_out, louder, CheckSettings()) == "loud"


@pytest.mark.parametrize("seconds", [0, 2.99])
def test_over_silence_a_short_sound_at_either_end_has_finite_numbers(seconds):
    stands_out, louder = compared(
        at(tone(900, 0.5, 0.01), seconds), np.zeros(3 * SECOND)
    )
    assert stands_out > 40
    assert louder is None


def test_many_uses_of_a_sound_with_one_problem_are_one_entry(folder):
    ticks = [
        standing.SoundLevel(
            number=number,
            sound="tick",
            at=number / 10,
            stands_out=-10 - number,
            louder=0,
            problem="buried",
        )
        for number in range(1, 10)
    ]
    loud = ticks[0].model_copy(
        update={"sound": "boom", "louder": 14, "problem": "loud"}
    )
    fine = ticks[0].model_copy(update={"sound": "pop", "problem": None})
    near = [
        standing.VoiceLevel(
            sound=sound,
            shot=shot,
            at=moment,
            over_song=over_song,
            problem="song_near_voice",
        )
        for sound, shot, moment, over_song in [
            (None, 2, 0.7, 8.3),
            ("our_year", None, 0.2, 12),
        ]
    ]
    clear = near[0].model_copy(update={"over_song": 18.7, "problem": None})
    cut = load_revision(folder)
    found = to_fix(
        cut,
        30,
        {clip.file: 60 for clip in cut.clips},
        CheckSettings(),
        beat=0.5,
        warnings=[],
        song_parts=[],
        cut_short=[],
        open_comments=[],
        sound_levels=[*ticks, loud, fine],
        voice_levels=[*near, clear],
    )
    [voices] = [each for each in found if each.what == "song_near_voice"]
    assert (voices.at, voices.shots) == (0.2, [2])
    assert voices.detail.startswith("2 voices: ")
    assert "8.3 dB at worst, 15 wanted" in voices.detail
    assert voices.detail.endswith("or say why.")
    buried, boom = [each for each in found if each.what.startswith("sound_")]
    assert (buried.what, buried.at) == ("sound_buried", 0.1)
    assert "tick, 9 uses" in buried.detail and "-19 dB" in buried.detail
    assert (boom.what, boom.at) == ("sound_loud", 0.1)
    assert "boom, 1 use:" in boom.detail and "14 dB" in boom.detail


def noise_song(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    song = folder.artifacts / "audio/song.flac"
    song.unlink()
    ffmpeg("-f", "lavfi", "-i", "anoisesrc=r=48000:a=0.2:d=10:seed=1", song)
    pmag("set", "song.fade_out=0")


def build_with_tick(folder, monkeypatch, volume, pan=0, **mix):
    sounds = [{"sound": "tick", "at": 0.6, "volume": volume, "pan": pan}]
    build_two_shots(folder, monkeypatch, sounds=sounds, mix=mix)


def test_wide_and_panned_sounds_count_with_all_their_power(
    folder, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    pmag("sounds", "make", "tick", "--name", "tick")
    noise_song(folder, monkeypatch)
    build_with_tick(folder, monkeypatch, -20)
    [middle] = pmag("sound-levels")["sounds"]
    build_with_tick(folder, monkeypatch, -20, pan=1)
    [right] = pmag("sound-levels")["sounds"]
    assert right["louder"] == pytest.approx(middle["louder"], abs=0.3)

    song = folder.artifacts / "audio/song.flac"
    song.unlink()
    opposite = "aevalsrc=0.2*sin(5000*t)|-0.2*sin(5000*t):s=48000:d=10"
    ffmpeg("-f", "lavfi", "-i", opposite, song)
    [over_opposite] = pmag("sound-levels")["sounds"]
    assert over_opposite["louder"] is not None


def test_a_shot_sound_nobody_hears_leaves_a_sound_at_the_end_as_it_was(
    folder, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    pmag("sounds", "make", "reverse_cymbal", "--name", "swell")
    noise_song(folder, monkeypatch)
    placed = {"sounds": [{"sound": "swell", "at": 0.1, "volume": -10}]}
    build_two_shots(folder, monkeypatch, **placed)
    [alone] = pmag("sound-levels")["sounds"]
    clips = [
        {"clip": "c001", "in": 1, "until": 0.5},
        {"clip": "c002", "in": 0.5, "until": 1.1, "sound": -60},
    ]
    build_two_shots(folder, monkeypatch, clips=clips, **placed)
    [with_shot] = pmag("sound-levels")["sounds"]
    assert with_shot["stands_out"] == pytest.approx(alone["stands_out"], abs=0.3)
    assert alone["problem"] == with_shot["problem"] == "buried"


def test_placed_sounds_do_not_cover_each_other(folder, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for kind in ("tick", "impact"):
        pmag("sounds", "make", kind, "--name", kind)
    noise_song(folder, monkeypatch)
    build_two_shots(folder, monkeypatch)
    assert pmag("sound-levels") == {"sounds": [], "voices": [], "warnings": []}

    tick = {"sound": "tick", "at": 0.6}
    build_two_shots(folder, monkeypatch, sounds=[tick])
    [alone] = pmag("sound-levels")["sounds"]
    over = {"sound": "impact", "at": 0.4, "volume": 12}
    late = {"sound": "tick", "at": 9}
    build_two_shots(folder, monkeypatch, sounds=[tick, over, late])
    found = pmag("sound-levels")
    assert found["sounds"][0] == alone
    assert found["sounds"][1]["problem"] == "loud"
    assert found["warnings"][-1].startswith("Sound 3, tick is left out")


def test_a_faint_part_of_a_sound_in_an_empty_band_does_not_save_it():
    under = 20 * noise_below(2400)
    amplitude = amplitude_below_its_band(under, 600, 1200, -10)
    sound = tone(900, amplitude) + tone(7000, amplitude / 50)
    stands_out, _ = compared(at(sound, 1), under)
    assert stands_out == pytest.approx(-10, abs=3)


def test_a_sound_too_quiet_to_hear_is_buried_in_silence_too():
    stands_out, _ = compared(at(tone(900, 0.0001), 1), np.zeros(3 * SECOND))
    assert standing.problem(stands_out, None, CheckSettings()) == "buried"


def test_a_sound_lost_under_the_song_is_named_by_the_command_and_the_review_pack(
    folder, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    pmag("sounds", "make", "tick", "--name", "tick")
    noise_song(folder, monkeypatch)

    build_with_tick(folder, monkeypatch, 0)
    [heard] = pmag("sound-levels")["sounds"]
    assert heard["problem"] != "buried"

    build_with_tick(folder, monkeypatch, -60)
    [lost] = pmag("sound-levels")["sounds"]
    assert (lost["number"], lost["sound"], lost["at"]) == (1, "tick", 0.6)
    assert lost["problem"] == "buried"
    assert lost["stands_out"] < heard["stands_out"] - 50
    plain = CliRunner().invoke(app, ["sound-levels"]).stdout
    assert "1 tick at 0.6 s" in plain and "buried" in plain
    entries = pmag("review-pack")["to_fix"]
    assert "sound_buried" in [entry["what"] for entry in entries]

    build_with_tick(
        folder,
        monkeypatch,
        -60,
        song_volume=[{"at": 0.4, "value": 0}, {"at": 0.5, "value": -40}],
    )
    [uncovered] = pmag("sound-levels")["sounds"]
    assert uncovered["stands_out"] > lost["stands_out"] + 30


def test_a_voice_is_measured_against_the_song_that_dips_under_it(
    folder, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    pmag("sounds", "make", "beep", "--name", "said", "--length", "0.5")
    noise_song(folder, monkeypatch)
    duck = {"threshold": -30, "ratio": 20, "attack": 0.01, "release": 0.1}
    found = {}
    for name, voice, mix in (
        ("plain", False, {"duck": duck}),
        ("dipped", True, {"duck": duck}),
        ("flat", True, {}),
    ):
        use = {"sound": "said", "at": 0.3, "volume": -6, "voice": voice}
        build_two_shots(folder, monkeypatch, sounds=[use], mix=mix)
        found[name] = pmag("sound-levels")
    assert found["plain"]["voices"] == []
    [plain], [voiced] = found["plain"]["sounds"], found["dipped"]["sounds"]
    assert voiced["stands_out"] > plain["stands_out"] + 6
    assert voiced["louder"] > CheckSettings().sound_loud
    assert voiced["problem"] is None

    [dipped], [flat] = found["dipped"]["voices"], found["flat"]["voices"]
    assert dipped["over_song"] > flat["over_song"] + 6
    assert (dipped["problem"], flat["problem"]) == (None, "song_near_voice")
    assert (flat["sound"], flat["shot"]) == ("said", None)
    entries = pmag("review-pack")["to_fix"]
    [entry] = [each for each in entries if each["what"] == "song_near_voice"]
    assert entry["detail"].startswith("said: ")


def test_the_words_of_a_shot_are_measured_once_captions_has_listened_to_it(
    folder, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(voice_check, "can_check", lambda: True)
    monkeypatch.setattr(
        voice_check, "has_no_voice", lambda source, *_: source.name == "a.mp4"
    )
    pmag("sounds", "make", "beep", "--name", "said", "--length", "0.5")
    hello = captions.Segment(
        start=0.7, end=1.05, text="hello", words=[Word(start=0.7, text="hello")]
    )
    heard_in = {"b.mov": [hello]}
    heard_in["said.wav"] = segments((0.1, 0.2, "hi"))
    fake = Fake(heard_in)
    monkeypatch.setitem(captions.TRANSCRIBERS, "fake", lambda settings: fake)
    Config(active_folder=folder.root, captions_transcriber="fake").save(config_path())
    noise_song(folder, monkeypatch)
    splitter_that_hears_no_voice_to_take_out_and_only_voice_to_keep(monkeypatch)

    def build(start=0.5, sounds=(), voices=None, first=("c001", 1), **mix):
        kept = {"voices": voices} if voices else {}
        clips = [
            {"clip": first[0], "in": first[1], "until": 0.5, "sound": -20},
            {"clip": "c002", "in": start, "until": 1.1, "sound": 0, **kept},
        ]
        more = {"clips": clips, "sounds": list(sounds), "mix": mix}
        build_two_shots(folder, monkeypatch, **more)
        return pmag("sound-levels")

    unheard = build()
    assert unheard["voices"] == []
    assert "sound of shots 1 and 2." in unheard["warnings"][0]
    assert "sound of shot 1." in build(voices="out")["warnings"][0]
    build()

    pmag("captions", "--language", "en")
    heard = pmag("sound-levels")
    assert heard["warnings"] == []
    [shot] = heard["voices"]
    assert (shot["sound"], shot["shot"], shot["at"]) == (None, 2, 0.7)
    plain = CliRunner().invoke(app, ["sound-levels"]).stdout
    assert "shot 2 at 0.7 s: over_song" in plain and "no sound" not in plain
    [same_clip_with_its_voice] = build(voices="out", first=("c002", 0.5))["voices"]
    assert same_clip_with_its_voice["shot"] == 1
    [only_the_voice] = build(voices="only")["voices"]
    assert only_the_voice["shot"] == 2

    dip = [(0.55, 0), (0.6, -40), (1.05, -40), (1.1, 0)]
    [keyed] = build(song_volume=[{"at": at, "value": v} for at, v in dip])["voices"]
    assert keyed["over_song"] > shot["over_song"] + 30

    duck = {"threshold": -40, "ratio": 20, "attack": 0.01, "release": 0.1}
    [dipped] = build(duck=duck)["voices"]
    assert dipped["over_song"] > shot["over_song"] + 6

    [trimmed] = build(start=0.55)["voices"]
    assert (trimmed["shot"], trimmed["at"]) == (2, 0.65)

    [inside_its_only_word] = build(start=0.75)["voices"]
    assert (inside_its_only_word["shot"], inside_its_only_word["at"]) == (2, 0.5)

    just_after = build(start=1.02)
    assert (just_after["voices"], just_after["warnings"]) == ([], [])

    said = {"sound": "said", "at": 0.2, "volume": -6, "voice": True}
    build(sounds=[said])
    pmag("captions", "--language", "en")
    [placed, _] = pmag("sound-levels")["voices"]
    assert (placed["sound"], placed["at"]) == ("said", 0.2)
    dip = [(0.2, 0), (0.25, -40), (0.45, -40), (0.5, 0)]
    keys = [{"at": at, "value": v} for at, v in dip]
    [under_line, _] = build(sounds=[said], song_volume=keys)["voices"]
    assert under_line["over_song"] > placed["over_song"] + 30

    before_the_words = {**said, "at": 0.35, "length": 0.05}
    twice = build(sounds=[said, before_the_words])["voices"]
    assert [each["at"] for each in twice if each["sound"]] == [0.2]

    edit_sound(
        "said",
        lambda record: record.model_copy(update={"lines": spoken((0, 0.05, "hi"))}),
    )
    dip = [(0.1, 0), (0.12, -40), (0.3, -40), (0.32, 0)]
    keys = [{"at": at, "value": v} for at, v in dip]
    first, second, _ = build(sounds=[said, {**said, "at": 0.3504}], song_volume=keys)[
        "voices"
    ]
    assert (first["at"], second["at"]) == (0.2, 0.3504)
    assert first["over_song"] > second["over_song"] + 30


def test_the_pauses_between_words_do_not_count():
    voice = np.array([[1.0], [1e-4], [1e-2]])
    song = np.array([[0.1], [10.0], [0.1]])
    assert standing.over_song(voice, song, []) == pytest.approx(7.0, abs=0.1)
    between_windows = captions.Caption(start=0.01, end=0.04, text="hi")
    assert standing.over_song(voice, song, [between_windows]) is None
    assert standing.over_song(voice * 0, song, []) is None


def test_the_insets_and_shots_nobody_listened_to_are_named_in_one_warning():
    insets = [
        SimpleNamespace(sound=sound, freeze=freeze, voices=voices)
        for sound, freeze, voices in [
            (0, False, None),
            (None, False, None),
            (0, True, None),
            (0, False, "out"),
        ]
    ]
    words = captions.KnownWords([], [2, 5], [])
    [warning] = standing._nobody_listened(SimpleNamespace(insets=insets), words)
    assert "sound of shots 2 and 5 and inset 1." in warning
