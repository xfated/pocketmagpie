import json
import shutil
from functools import partial
from pathlib import Path

import numpy as np
import pytest
import torch
from typer.testing import CliRunner

from pocketmagpie import song, song_over, song_stems, songs
from pocketmagpie.cli import app
from pocketmagpie.engines import stems_torch
from pocketmagpie.song_join import SourceSong
from pocketmagpie.song_mix import (
    MixPlan,
    mix_checks,
    mix_filter,
    plan_mix,
    wanted_stems,
)
from pocketmagpie.state import CheckSettings
from tests import test_song_join
from tests.test_song_join import (
    FIRST_BEAT,
    SECTION_A,
    SECTION_B,
    add,
    beats,
    click_times,
    heard,
    library,
    pmag,
    sine,
    track,
)
from tests.test_song_stems import install

__all__ = ["beats"]

VOICE_PITCHES = (1200, 2500)
DRUM_PITCHES = (4000, 30000)


class SplitByPitch:
    voice_pitches = VOICE_PITCHES

    def __init__(self):
        self.calls = 0

    def __call__(self, command, **_):
        self.calls += 1

        def load(model, weights):
            def stems(sound):
                spectrum = torch.fft.rfft(sound)
                pitches = torch.fft.rfftfreq(sound.shape[-1], 1 / song_stems.SPLIT_RATE)

                def band(low, high):
                    kept = spectrum * ((pitches >= low) & (pitches < high))
                    return torch.fft.irfft(kept, sound.shape[-1])

                return {
                    "voice": band(*self.voice_pitches),
                    "drums": band(*DRUM_PITCHES),
                    "bass": band(0, 100),
                }

            return stems

        stems_torch.split(Path(command[-1]), load)


@pytest.fixture
def splitter(tmp_path, monkeypatch):
    install()
    (tmp_path / "Trip").mkdir()
    opened = CliRunner().invoke(app, ["open", str(tmp_path / "Trip")])
    assert opened.exit_code == 0
    fake = SplitByPitch()
    monkeypatch.setattr(songs, "split", partial(song_stems.split, run=fake))
    over = partial(song_over.find_places, run=fake)
    monkeypatch.setattr(songs, "find_places", over)
    return fake


def held(frequency, like, volume):
    return sine(frequency, len(like) / song.RATE)[: len(like)] * volume


def decibels(samples):
    return 20 * np.log10(np.sqrt(np.mean(np.square(samples))))


def layer(name, start, end, at_beat, **said):
    return {"song": name, "start": start, "end": end, "at_beat": at_beat} | said


def mix(*layers, ok=True, **plan):
    return pmag("mix", json.dumps({"layers": layers} | plan), ok=ok)


def bars(tempo, first, count):
    return (
        round(FIRST_BEAT + first * 60 / tempo, 3),
        round(FIRST_BEAT + (first + count) * 60 / tempo, 3),
    )


def off_grid(name, origin, tempo):
    beat = 60 / tempo
    clicks = click_times(heard(name)) - origin
    return clicks, np.abs(clicks - np.round(clicks / beat) * beat)


def amplitude(name, frequency, start, end):
    part = heard(name)[int(start * song.RATE) : int(end * song.RATE)]
    turns = np.exp(-2j * np.pi * frequency * np.arange(len(part)) / song.RATE)
    return 2 * np.abs(np.mean(part * turns))


def say_words(name, *lines):
    said = songs.Lyrics(
        transcriber="t",
        model="m",
        language="en",
        lines=[
            songs.LyricLine(
                start=start,
                end=end,
                text=text,
                words=[songs.Word(start=start, text=text)],
            )
            for start, end, text in lines
        ],
    )
    songs.edit_song(name, lambda record: record.model_copy(update={"lyrics": said}))


def tone(frequency, tempo=120):
    clicks = track(["C"] * 16, tempo=tempo, volume=0.3)
    return clicks + sine(frequency, len(clicks) / song.RATE)[: len(clicks)] * 0.2


def test_songs_of_two_tempos_meet_in_the_middle_on_one_grid(tmp_path):
    add(tmp_path, "slow", track(SECTION_A + SECTION_B + SECTION_A, tempo=130))
    add(tmp_path, "fast", track(SECTION_A + SECTION_B + SECTION_A, tempo=150))
    made = mix(
        layer("slow", *bars(130, 0, 20), 0), layer("fast", *bars(150, 4, 16), 20)
    )
    middle = (130 * 150) ** 0.5
    assert made["name"] == "slow_mix"
    assert made["tempo"] == pytest.approx(middle, abs=0.3)
    one, two = made["joined"]
    assert two["at"] - one["at"] == pytest.approx(20 * 60 / middle, abs=0.02)
    assert one["tempo_change"] == pytest.approx((middle / 130 - 1) * 100, abs=0.3)
    assert two["tempo_change"] == pytest.approx((middle / 150 - 1) * 100, abs=0.3)
    clicks, off = off_grid("slow_mix", one["at"], made["tempo"])
    assert len(clicks) >= 34
    assert off.max() < 0.02
    assert max(check["beats_off"] for check in made["checks"]) < 0.02


def test_levels_follow_the_loudness_of_the_mix(tmp_path):
    add(tmp_path, "a", tone(440))
    made = mix(
        layer("a", *bars(120, 0, 8), 0, gain_db=-12),
        layer("a", *bars(120, 0, 8), 16),
    )
    levels = made["levels"]
    assert [level["at_beat"] for level in levels] == [0, 8, 16]
    assert levels[2]["at"] == pytest.approx(made["joined"][1]["at"], abs=0.01)
    quiet, silent, loud = (level["level_db"] for level in levels)
    assert loud - quiet == pytest.approx(12, abs=0.7)
    assert silent < -40


def test_levels_start_where_the_mix_starts(tmp_path):
    add(tmp_path, "a", tone(440))
    levels = mix(layer("a", *bars(120, 0, 8), 16))["levels"]
    assert [level["at_beat"] for level in levels] == [16]
    assert levels[0]["level_db"] == pytest.approx(0, abs=0.5)


def test_one_song_can_leave_and_come_back(tmp_path):
    add(tmp_path, "a", track(SECTION_A + SECTION_A))
    add(tmp_path, "b", track(SECTION_B, tempo=120))
    made = mix(
        layer("a", *bars(120, 0, 8), 0),
        layer("b", *bars(120, 0, 8), 8),
        layer("a", *bars(120, 8, 8), 16),
    )
    assert [part["song"] for part in made["joined"]] == ["a", "b", "a"]
    listed = {row["name"]: row["joined_from"] for row in pmag("list")["songs"]}
    assert listed == {"a": [], "b": [], "a_mix": ["a", "b"]}
    ats = [part["at"] for part in made["joined"]]
    assert np.subtract(ats, ats[0]).tolist() == pytest.approx([0, 4, 8], abs=0.02)
    assert made["length"] == pytest.approx(ats[0] + 12, abs=0.03)


def test_an_overlay_is_heard_at_its_own_gain_without_clipping(tmp_path):
    add(tmp_path, "low", tone(440))
    add(tmp_path, "high", tone(1500))
    made = mix(
        layer("low", *bars(120, 0, 8), 0),
        layer("high", *bars(120, 0, 8), 2, gain_db=-12),
    )
    applied = 10 ** (made["joined"][1]["gain_db"] / 20)
    assert -16 < made["joined"][1]["gain_db"] <= -12
    alone = amplitude("low_mix", 440, 0.3, 0.8)
    assert alone == pytest.approx(0.2, rel=0.15)
    assert amplitude("low_mix", 1500, 0.3, 0.8) < 0.005
    assert amplitude("low_mix", 440, 2.3, 2.8) == pytest.approx(alone, rel=0.1)
    assert amplitude("low_mix", 1500, 2.3, 2.8) == pytest.approx(
        alone * applied, rel=0.1
    )
    assert np.abs(heard("low_mix")).max() <= 1


@pytest.mark.parametrize(("lead", "moved"), [((2, 0), 1.0), ((0, 2), 0.0)])
def test_a_lead_in_is_heard_and_only_an_early_one_moves_the_start(
    tmp_path, lead, moved
):
    add(tmp_path, "one", track(SECTION_A + SECTION_A))
    add(tmp_path, "two", track(SECTION_B + SECTION_B))
    made = mix(
        layer("one", *bars(120, 8, 4), 0, lead_in=lead[0]),
        layer("two", *bars(120, 8, 4), 8, lead_in=lead[1], tail=1),
    )
    one, two = made["joined"]
    assert one["at"] == pytest.approx(moved + 0.01, abs=0.005)
    assert two["at"] - one["at"] == pytest.approx(4, abs=0.02)
    assert made["length"] == pytest.approx(two["at"] + 2.5, abs=0.03)
    clicks, off = off_grid("one_mix", one["at"], 120)
    assert len(clicks[clicks < -0.4]) == lead[0]
    assert len(clicks[(clicks > 2.9) & (clicks < 3.9)]) == lead[1]
    assert off.max() < 0.02


@pytest.mark.parametrize(
    ("plan", "said"),
    [
        ("not json", "not JSON"),
        ({"layers": []}, "at least 1"),
        ({"layers": [layer("one", 0, 4, 0, volume=1)]}, "volume"),
        ({"layers": [layer("none", 0, 4, 0)]}, "no song called none"),
        ({"layers": [layer("one", 0, 99, 0)]}, "outside"),
        ({"layers": [layer("one", 3, 2, 0)]}, "before its end"),
        ({"layers": [layer("one", 0.2, 1.2, 0)]}, "fewer than 4 beats"),
        ({"layers": [layer("one", 0, 4, 0)], "tempo": 86}, "closer tempo"),
        ({"layers": [layer("one", 0, 4, 0)] * 41}, "at most 40"),
    ],
)
def test_a_mix_that_cannot_be_made_is_refused_with_a_fix(tmp_path, plan, said):
    add(tmp_path, "one", track(SECTION_A))
    text = plan if isinstance(plan, str) else json.dumps(plan)
    shown = pmag("mix", text, ok=False)
    assert said in shown
    assert "Fix:" in shown
    assert not (library() / "one_mix.flac").exists()


def test_checks_name_cut_words_two_voices_and_large_changes(tmp_path):
    add(tmp_path, "one", track(SECTION_A + SECTION_A))
    add(tmp_path, "two", track(SECTION_B + SECTION_B, tempo=140))
    say_words("one", (0.3, 0.9, "cut"), (1.0, 3.0, "held"))
    plan = (
        layer("one", *bars(120, 1, 8), 0),
        layer("two", *bars(140, 0, 8), 0, semitones=3),
    )
    before = mix(*plan, tempo=120)
    assert [check["sung_over"] for check in before["checks"]] == [None, None]
    assert before["checks"][1]["cut_words"] is None
    say_words("two", (0.2, 2.0, "other"))
    made = mix(*plan, tempo=120)
    one, two = made["checks"]
    assert (made["name"], made["new"]) == ("one_mix", False)
    assert one["cut_words"] == ["cut"]
    assert two["cut_words"] == []
    assert one["sung_over"]["two"] == pytest.approx(2.0, abs=0.05)
    assert two["sung_over"]["one"] == pytest.approx(2.0, abs=0.05)
    assert (two["tempo_change"], two["semitones"]) == (pytest.approx(-14.3, abs=0.3), 3)
    warnings = " ".join(made["warnings"])
    for said in ("tempo by -14", "+3 semitones", "1 sung words", "sing at once"):
        assert said in warnings
    assert warnings.count("sing at once") == 1
    assert all("Fix:" in warning for warning in made["warnings"])


def test_a_folder_setting_moves_a_warning_limit(tmp_path):
    (tmp_path / "Trip").mkdir()
    add(tmp_path, "one", track(SECTION_A))
    runner = CliRunner()
    assert runner.invoke(app, ["open", str(tmp_path / "Trip")]).exit_code == 0
    saved = tmp_path / "Trip/.pocketmagpie/folder.json"
    saved.parent.mkdir(exist_ok=True)
    saved.write_text(json.dumps({"checks": {"mix_key_move": 1}}))
    made = mix(layer("one", 0, 4, 0, semitones=2))
    assert "semitones" in " ".join(made["warnings"])


def test_beats_that_miss_the_grid_are_measured(tmp_path, monkeypatch):
    add(tmp_path, "one", track(SECTION_A))

    def late(samples):
        found = [round(float(t) + 0.1, 3) for t in click_times(samples)]
        return found, found[::4]

    monkeypatch.setattr(song, "find_beats", late)
    made = mix(layer("one", 0, 4, 0))
    assert made["checks"][0]["beats_off"] == pytest.approx(0.1, abs=0.02)
    assert "off the grid" in " ".join(made["warnings"])


def test_the_songs_stay_and_the_mix_is_as_cleared_as_the_least(tmp_path, monkeypatch):
    monkeypatch.setattr("pocketmagpie.songs.refuse_claude", lambda message: None)
    add(tmp_path, "one", track(SECTION_A), licence="cc0")
    add(tmp_path, "two", track(SECTION_B), licence="by")
    pmag("set", "one", "--cleared")
    before = [(library() / f"{name}.flac").read_bytes() for name in ("one", "two")]
    plan = {"layers": [layer("one", 0, 4, 0), layer("two", 0, 4, 8)]}
    made = pmag("mix", json.dumps(plan), "--name", "both")
    assert (made["name"], made["cleared"], made["licence"]) == (
        "both",
        None,
        "cc0 + by",
    )
    after = [(library() / f"{name}.flac").read_bytes() for name in ("one", "two")]
    assert after == before


def test_a_mix_prints_its_parts_and_warnings(tmp_path):
    add(tmp_path, "one", track(SECTION_A))
    plan = json.dumps({"layers": [layer("one", 0, 4, 0, semitones=3)]})
    shown = CliRunner().invoke(app, ["songs", "mix", plan])
    assert "At 0" in shown.output
    assert "Fix: move it less" in " ".join(shown.output.split())


def test_songs_are_evened_out_and_edges_fade(tmp_path):
    add(tmp_path, "loud", tone(440))
    add(tmp_path, "soft", tone(440) * 0.25)
    made = mix(
        layer("loud", *bars(120, 0, 8), 0, fade_out=2),
        layer("soft", *bars(120, 0, 8), 8),
    )
    assert made["joined"][1]["gain_db"] == pytest.approx(12, abs=0.5)
    held = amplitude("loud_mix", 440, 2.3, 2.8)
    assert amplitude("loud_mix", 440, 4.3, 4.8) == pytest.approx(held, rel=0.1)
    assert amplitude("loud_mix", 440, 3.8, 3.98) < 0.5 * held


def test_voices_and_cut_words_follow_the_sound_that_is_heard(tmp_path):
    add(tmp_path, "one", track(SECTION_A + SECTION_A))
    add(tmp_path, "two", track(SECTION_B + SECTION_B, tempo=140))
    add(tmp_path, "none", track(SECTION_A))
    say_words("one", (1.6, 2.0, "before"), (2.0, 3.0, "a"), (2.5, 3.5, "b"))
    say_words("two", (0.3, 0.9, "after"), (4.9, 5.5, "end"))
    made = mix(
        layer("one", *bars(120, 4, 8), 0, lead_in=1),
        layer("two", *bars(140, 2, 8), 0, tail=2),
        layer("none", 0, 4, 40),
        tempo=120,
    )
    one, two, none = made["checks"]
    assert one["cut_words"] == ["before"]
    assert two["cut_words"] == ["end"]
    assert one["sung_over"] == {}
    assert two["sung_over"] == {}
    assert (none["cut_words"], none["sung_over"]) == (None, None)
    over = mix(
        layer("one", *bars(120, 4, 8), 0), layer("one", *bars(120, 4, 8), 0), tempo=120
    )
    assert over["checks"][0]["sung_over"]["one"] == pytest.approx(1.3, abs=0.05)


def wandering_beats():
    periods = 0.5 * (1 + 0.02 * np.sin(np.pi * np.arange(148) / 128))
    return (0.3 + np.cumsum(periods)).round(2).tolist()


def planned(found, first, count, tempo=None, **said):
    source = SourceSong(Path("x"), "h", found[-1] + 1, found, None)
    part = layer("x", found[first], found[first + count], 0, **said)
    return plan_mix(MixPlan(layers=[part], tempo=tempo), {"x": source})


def checked_against_its_own_beats(made):
    placed = made.layers[0]
    heard_at = [
        placed.at + (time - placed.piece.start) / placed.piece.stretch
        for time in placed.piece.source.beats
    ]
    checks, warnings = mix_checks(made, heard_at, {"x": None}, CheckSettings())
    return checks[0]["beats_off"], " ".join(warnings)


def test_a_wandering_part_is_counted_beat_by_beat_and_reported_off_the_grid():
    made = planned(wandering_beats(), 8, 128)
    piece = made.layers[0].piece
    assert round((piece.end - piece.start) / (piece.stretch * made.beat)) == 128
    off, warnings = checked_against_its_own_beats(made)
    assert off > 0.04
    assert "off the grid" in warnings


def test_a_passage_heard_on_the_off_beat_does_not_change_the_count():
    found = 0.3 + np.arange(150) * 60 / 124
    found[50:82] += 30 / 124
    made = planned(found.round(2).tolist(), 8, 128)
    assert 60 / made.beat == pytest.approx(124, abs=0.05)
    off, warnings = checked_against_its_own_beats(made)
    assert off > 0.04
    assert "or has no clear beat there" in warnings


def test_a_grid_at_half_the_heard_tempo_is_not_off():
    found = (0.3 + np.arange(48) * 60 / 130).round(2).tolist()
    off, warnings = checked_against_its_own_beats(planned(found, 4, 32, tempo=65))
    assert off < 0.02
    assert "off the grid" not in warnings


def test_a_huge_fade_is_as_long_as_the_sound():
    found = (0.3 + np.arange(20) * 0.5).tolist()
    made = planned(found, 0, 8, fade_in=1e306, fade_out=1e306)
    assert f"ns={made.layers[0].piece.samples}:" in mix_filter(made)


def test_a_missing_project_folder_does_not_block_a_mix(tmp_path):
    (tmp_path / "Trip").mkdir()
    add(tmp_path, "one", track(SECTION_A))
    assert CliRunner().invoke(app, ["open", str(tmp_path / "Trip")]).exit_code == 0
    shutil.rmtree(tmp_path / "Trip")
    assert mix(layer("one", 0, 4, 0))["name"] == "one_mix"


def test_a_plan_without_stems_gives_the_filter_it_always_gave():
    found = [0.5 * number + 0.2 for number in range(20)]
    made = planned(found, 0, 8, semitones=3, fade_in=2, tempo=110)
    assert mix_filter(made) == (
        "[0:a:0]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
        "atrim=start=0.200000:end=4.200000,asetpts=PTS-STARTPTS,"
        "rubberband=tempo=0.91666667:pitch=1.18920712,apad,atrim=end_sample=209455,"
        "afade=t=in:ns=52364:curve=qsin,afade=t=out:ss=208975:ns=480:curve=qsin,"
        "adelay=delays=0S:all=1[l0];[l0]amix=inputs=1:normalize=0,"
        "alimiter=limit=0dB:level=disabled:latency=1[out]"
    )


def test_a_mix_splits_only_two_songs_and_only_when_asked_for_a_stem(tmp_path, splitter):
    add(tmp_path, "one", track(SECTION_A))
    add(tmp_path, "two", track(SECTION_B))
    songs.cut("one", [(0, 1)], None, "one_cut")
    voice = layer("one", *bars(120, 0, 4), 0, stem="voice")
    for other in ([], [layer("one_cut", 0, 3, 0)]):
        assert "two or more. Fix:" in mix(voice, *other, ok=False)
    mix(layer("one", *bars(120, 0, 4), 0), layer("two", *bars(120, 0, 4), 0))
    assert splitter.calls == 0


def test_only_the_named_stems_are_heard_and_only_the_moved_one_changes_pitch(
    tmp_path, splitter
):
    one = track(["C"] * 16, volume=0.5)
    add(tmp_path, "one", one + held(6000, one, 0.1) + held(1800, one, 0.1))
    two = track(["G"] * 16, volume=0.5)
    add(tmp_path, "two", two + held(1500, two, 0.2))
    place = bars(120, 4, 8)
    made = mix(
        layer("two", *place, 0, stem="voice"),
        layer("one", *place, 0, stem="music_without_drums", semitones=2),
        layer("one", *place, 0, stem="drums"),
    )
    assert [part["stem"] for part in made["joined"]] == [
        "voice",
        "music_without_drums",
        "drums",
    ]
    assert [check["stem"] for check in made["checks"]] == [
        part["stem"] for part in made["joined"]
    ]

    def level(frequency):
        return amplitude("two_mix", frequency, 0.5, 3.5)

    heard_voice = level(1500)
    assert heard_voice > 0.15
    part = heard("two_mix")[int(0.5 * song.RATE) : int(3.5 * song.RATE)]
    spectrum = np.abs(np.fft.rfft(part * np.hanning(len(part))))
    pitches = np.fft.rfftfreq(len(part), 1 / song.RATE)
    band = pitches[(pitches > 200) & (pitches < 1000)]
    strongest = band[np.argsort(spectrum[(pitches > 200) & (pitches < 1000)])[::-1]]
    moved = 261.63 * 2 ** (np.array([2, 6, 9]) / 12)
    assert all(np.abs(moved - found).min() < 4 for found in strongest[:3])
    assert level(6000) > 0.02
    assert level(6000 * 2 ** (2 / 12)) < 0.005
    assert level(1800 * 2 ** (2 / 12)) < 0.005
    assert level(392.0) < 0.005


def test_the_band_comes_to_the_level_of_the_voices_own_band(tmp_path, splitter):
    own = track(["G"] * 16, volume=0.8)
    add(tmp_path, "singer", own + held(1500, own, 0.1))
    band = track(["C"] * 16, volume=0.25)
    add(tmp_path, "band", band + held(6000, band, 0.05))
    place = bars(120, 4, 8)
    voice = layer("singer", *place, 0, stem="voice", gain_db=-6)
    whole = mix(voice, layer("band", *place, 0))["joined"][1]["gain_db"]
    drums = layer("band", *place, 0, stem="drums")
    alone = mix(voice, drums)["joined"]
    assert alone[1]["gain_db"] == whole
    tonal = layer("band", *place, 0, stem="music_without_drums", gain_db=-3)
    made = mix(voice, tonal, drums)["joined"]
    sung_gain = made[0]["gain_db"] + 6
    music = band[int(place[0] * song.RATE) : int(place[1] * song.RATE)]
    home = own[int(place[0] * song.RATE) : int(place[1] * song.RATE)]
    with_drums = music + held(6000, music, 0.05)
    wanted = sung_gain + decibels(home) - decibels(with_drums)
    assert made[2]["gain_db"] == pytest.approx(wanted, abs=0.3)
    assert made[1]["gain_db"] == pytest.approx(made[2]["gain_db"] - 3, abs=0.01)


def test_a_band_follows_the_voice_of_another_song_that_it_shares_the_most_time_with():
    found = (0.3 + np.arange(60) * 0.5).tolist()
    sources = {name: SourceSong(Path(name), name, 30, found, None) for name in "abcd"}

    def beats_of(name, at, count, stem):
        return layer(name, found[0], found[count], at, stem=stem)

    plan = MixPlan(
        layers=[
            beats_of("a", 0, 6, "voice"),
            beats_of("b", 6, 10, "voice"),
            beats_of("c", 0, 40, "voice"),
            beats_of("c", 0, 16, "music_without_drums"),
            beats_of("c", 0, 16, "drums"),
            beats_of("a", 24, 8, "voice"),
            beats_of("d", 40, 8, "drums"),
            beats_of("d", 48, 8, "music"),
        ]
    )
    wanted = wanted_stems(plan_mix(plan, sources))
    assert [(each.song, each.stem) for each in wanted[len(plan.layers) :]] == [
        ("b", "music")
    ]


def test_a_band_that_only_touches_a_voice_at_a_cut_keeps_its_own_level():
    found = (0.3 + np.arange(60) * 0.5).tolist()
    sources = {name: SourceSong(Path(name), name, 30, found, None) for name in "ab"}
    cut = [
        layer(name, found[4], found[12], at, stem=stem)
        for name, at in (("a", 0), ("b", 8))
        for stem in ("voice", "music")
    ]
    wanted = wanted_stems(plan_mix(MixPlan(layers=cut), sources))
    assert len(wanted) == len(cut)


def test_a_layer_without_a_voice_sings_nothing_and_drums_may_not_move_far():
    found = (0.3 + np.arange(40) * 0.5).tolist()
    sources = {name: SourceSong(Path(name), name, 30, found, None) for name in "ab"}
    stems = ["voice", "music", "drums", "music_without_drums", "bass", "rest"]
    plan = MixPlan(
        layers=[
            layer("a" if n == 0 else "b", found[0], found[8], 0, stem=stem, semitones=5)
            for n, stem in enumerate(stems)
        ]
    )
    made = plan_mix(plan, sources)
    checks, warnings = mix_checks(made, [], {"a": None, "b": None}, CheckSettings())
    assert [check["cut_words"] for check in checks] == [None, [], [], [], [], []]
    assert [check["sung_over"] for check in checks] == [None, {}, {}, {}, {}, {}]
    moved = [text.split()[1] for text in warnings if "semitones. Fix:" in text]
    assert moved == ["1", "2", "3"]
    assert "Fix: move music_without_drums" in warnings[1]
    words = {"a": [(0.0, 9.0, "x")], "b": [(0.0, 9.0, "y")]}
    assert not any(
        "sing at once" in w for w in mix_checks(made, [], words, CheckSettings())[1]
    )


@pytest.mark.parametrize(
    ("lead_in", "after", "warned"),
    [
        (0, [], ["starts", "ends"]),
        (1, [], ["ends"]),
        (1, [layer("one", *bars(120, 8, 4), 4, stem=None)], []),
    ],
)
def test_a_voice_that_starts_or_ends_while_singing_is_named(
    tmp_path, splitter, lead_in, after, warned
):
    one = track(["C"] * 16, volume=0.3)
    sung = held(1500, one, 0.2)
    pause = slice(*(int(t * song.RATE) for t in bars(120, 2.6, 0.8)))
    sung[pause] = 0
    add(tmp_path, "one", one + sung)
    add(tmp_path, "two", track(["G"] * 16, volume=0.3))
    made = mix(
        layer("one", *bars(120, 4, 4), 0, stem="voice", lead_in=lead_in),
        layer("two", *bars(120, 4, 4), 0, stem="drums"),
        *after,
    )
    named = [text for text in made["warnings"] if "voice is singing" in text]
    assert [text.split()[3] for text in named] == warned


@pytest.mark.parametrize("quiet", ["singer", "band"])
def test_a_nearly_silent_band_does_not_change_the_gain(
    tmp_path, splitter, monkeypatch, quiet
):
    def silent(name, seconds, semitones):
        return np.zeros(int(seconds * song.RATE))

    for name, chord, voice in (("singer", "G", 1500), ("band", "C", None)):
        backing = track([chord] * 16, volume=0.5)
        backing += held(200, backing, 0.4)
        if name == quiet:
            with monkeypatch.context() as patched:
                patched.setattr(test_song_join, "chord", silent)
                clicks = track([chord] * 16, volume=0.5)
            stretch = slice(*(int(t * song.RATE) for t in (1.9, 6.5)))
            backing[stretch] = clicks[stretch]
        add(tmp_path, name, backing + held(voice, backing, 0.1) if voice else backing)
    place = bars(120, 4, 8)
    voice = layer("singer", *place, 0, stem="voice")
    whole = mix(voice, layer("band", *place, 0))["joined"][1]["gain_db"]
    tonal = mix(voice, layer("band", *place, 0, stem="music_without_drums"))
    assert tonal["joined"][1]["gain_db"] == whole
