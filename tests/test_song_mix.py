import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie import song, songs
from pocketmagpie.cli import app
from pocketmagpie.song_join import SourceSong
from pocketmagpie.song_mix import MixPlan, mix_checks, mix_filter, plan_mix
from pocketmagpie.state import CheckSettings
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

__all__ = ["beats"]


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
