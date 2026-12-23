import json
import math
from types import SimpleNamespace

import numpy as np
import pytest
from helpers import ffmpeg, pmag
from pydantic import ValidationError
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.sound import Placed, mix
from pocketmagpie.sound.facts import MEASURED_SECONDS, RATE, decode, measure
from pocketmagpie.sound.levels import Duck
from pocketmagpie.sound.library import read_sound, sounds
from pocketmagpie.sound.make import (
    KINDS,
    LOUDEST_PEAK,
    SHORTEST_SECONDS,
    Settings,
    kinds_by_group,
    render,
    wav_bytes,
)
from pocketmagpie.sound.make import RATE as MADE_RATE
from pocketmagpie.sound.synth import LONGEST_SECONDS, band, reverbed_round
from pocketmagpie.sound.tracks import best_track, probe_sound
from pocketmagpie.tools import run_tool

STEP = 0.01
MIXED_RATE = 48000
LOW_HZ = 300
SEAM_SAMPLES = 60
SWELL_SAMPLES = MADE_RATE // 4
PHONE_LOWEST_HZ = 150


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return tmp_path / "home"


def make(kind, name, *options):
    return pmag("sounds", "make", kind, "--name", name, *options)


def test_a_kind_of_each_group_makes_a_sound_that_can_be_used(home):
    for kind in [next(iter(kinds)) for kinds in kinds_by_group().values()]:
        made = make(kind, f"s_{kind}")
        assert made["kind"] == kind
        assert sounds.check(made["name"])


def test_the_same_seed_makes_the_same_sound_and_another_makes_another(home):
    for name, seed in [("a", 1), ("b", 1), ("c", 2)]:
        make("whoosh", name, "--seed", str(seed))
    first, same, other = (decode(sounds.check(name)) for name in "abc")
    assert np.array_equal(first, same)
    assert not np.array_equal(first, other)


def test_a_made_sound_has_its_length_and_a_name_is_never_reused(home):
    make("tick", "t", "--length", "0.25")
    assert read_sound(sounds.check("t")) == pytest.approx(0.25, abs=0.01)
    refused = CliRunner().invoke(app, ["sounds", "make", "tick", "--name", "t"])
    assert "already used" in refused.stderr
    assert (
        "no sound kind"
        in CliRunner().invoke(app, ["sounds", "make", "nope", "--name", "x"]).stderr
    )


def test_the_list_gives_facts_so_a_sound_can_be_chosen_without_listening(home):
    make("whoosh", "w")
    make("tick", "t")
    make("sparkle", "s", "--brightness", "1")
    make("boom", "b", "--brightness", "0")
    rows = {row["name"]: row for row in pmag("sounds", "list")["sounds"]}
    assert rows["w"]["role"] == "whoosh"
    assert rows["w"]["peak"] > 0.15
    assert rows["w"]["rise"] > 0.15
    assert rows["t"]["length"] < 0.1
    assert rows["s"]["brightness"] > rows["b"]["brightness"]
    assert rows["b"]["tail"] > rows["t"]["tail"]


def test_a_role_can_be_set_by_hand(home):
    make("hit", "h")
    pmag("sounds", "tag", "h", "impact")
    assert pmag("sounds", "list")["sounds"][0]["role"] == "impact"
    assert (
        "not allowed"
        in CliRunner().invoke(app, ["sounds", "tag", "h", "No Way"]).stderr
    )


@pytest.fixture
def linked(home, tmp_path):
    victim = tmp_path / "victim.json"
    victim.write_text('{"role": "mine"}')
    (home / ".pocketmagpie/sounds").mkdir(parents=True)
    return victim


def test_a_made_sound_replaces_a_link_and_never_writes_through_it(home, linked):
    (home / ".pocketmagpie/sounds/z.json").symlink_to(linked)
    make("tick", "z")
    assert linked.read_text() == '{"role": "mine"}'


def test_a_role_replaces_a_link_and_never_reads_or_writes_through_it(home, linked):
    make("hit", "h")
    sidecar = home / ".pocketmagpie/sounds/h.json"
    sidecar.unlink()
    sidecar.symlink_to(linked)
    pmag("sounds", "tag", "h", "impact")
    assert linked.read_text() == '{"role": "mine"}'
    assert json.loads(sidecar.read_text()) == {"role": "impact"}


def test_a_broken_role_file_is_not_replaced_by_a_new_role(home):
    make("hit", "h")
    record = home / ".pocketmagpie/sounds/h.json"
    record.write_text("[not a role")
    failed = CliRunner().invoke(app, ["sounds", "tag", "h", "impact"])
    assert (failed.exit_code, record.read_text()) == (1, "[not a role")


def peak_time(path, at, align, lead):
    use = Placed(sound="w", at=at, align=align)
    chain = ",".join(
        mix.effect_voice(
            use,
            1.0 - max(lead - at, 0),
            max(lead - at, 0),
            max(at - lead, 0),
        )
    )
    raw = run_tool(
        "ffmpeg", "-i", path, "-t", "2", "-af", f"{chain},apad=whole_dur=2",
        "-ac", "1", "-ar", str(RATE), "-f", "f32le",
    )  # fmt: skip
    samples = np.frombuffer(raw, np.float32) ** 2
    window = int(0.005 * RATE)
    envelope = np.convolve(samples, np.ones(window), mode="same")
    return envelope.argmax() / RATE


@pytest.mark.parametrize("at", [0.8, 0.1])
def test_aligned_to_the_peak_a_sound_peaks_on_its_time(home, at):
    make("whoosh", "w")
    path = sounds.check("w")
    peak = measure(path).peak
    assert peak > 0.2
    started = peak_time(path, at, "start", 0)
    assert started == pytest.approx(at + peak, abs=STEP * 3)
    aligned = peak_time(path, at, "peak", peak)
    assert aligned == pytest.approx(at, abs=STEP * 3)


def test_an_edit_keeps_the_align_of_a_sound(home):
    assert (
        json.loads(Placed(sound="w", at=1, align="peak").model_dump_json())["align"]
        == "peak"
    )
    assert Placed(sound="w", at=1).align == "start"


def test_a_sound_whose_peak_is_after_its_length_is_left_out_with_a_reason(home):
    make("whoosh", "w")
    uses = [Placed(sound="w", at=0.1, align="peak", length=0.2)]
    warnings = []
    voices = mix.effect_voices(
        SimpleNamespace(sounds=uses), SimpleNamespace(length=5), warnings
    )
    assert not voices.each
    assert "peak is after" in warnings[0]


def test_a_sound_that_is_too_short_to_make_is_refused(home):
    refused = CliRunner().invoke(
        app, ["sounds", "make", "tick", "--name", "t", "--length", "0.001"]
    )
    assert refused.exit_code != 0


def test_an_old_record_reads_as_made_and_cleared_and_a_tag_keeps_the_rest(home):
    make("whoosh", "w")
    path = sounds.check("w")
    path.with_suffix(".json").write_text(json.dumps({"role": "whoosh", "made": True}))
    row = pmag("sounds", "list")["sounds"][0]
    assert (row["source"], row["cleared"], row["licence"]) == ("made", True, None)
    pmag("sounds", "tag", "w", "hit")
    kept = json.loads(path.with_suffix(".json").read_text())
    assert kept == {"role": "hit", "source": "made"}


def test_a_sound_added_as_not_cleared_lists_as_added_and_uncleared(home, tmp_path):
    source = tmp_path / "blip.wav"
    ffmpeg("-f", "lavfi", "-i", "sine=d=0.2", source)
    pmag("sounds", "add", source, "--licence", "terms", "--not-cleared")
    [row] = pmag("sounds", "list")["sounds"]
    assert (row["source"], row["licence"], row["cleared"]) == ("added", "terms", False)
    assert (row["credit"], row["clip"]) == (None, None)


def test_only_the_start_of_a_long_sound_is_measured(tmp_path):
    long = tmp_path / "long.wav"
    long.write_bytes(wav_bytes(np.full((MEASURED_SECONDS + 10) * MADE_RATE, 0.5)))
    assert len(decode(long)) == MEASURED_SECONDS * RATE


def rms(samples):
    return float(np.sqrt(np.mean(samples**2)))


@pytest.mark.parametrize("seed", range(4))
def test_a_rain_loop_has_no_seam_and_its_swell_joins_up(seed):
    samples = render("rain", Settings(length=3, seed=seed))
    edges = np.concatenate([samples[-SEAM_SAMPLES:], samples[:SEAM_SAMPLES]])
    assert rms(edges) / rms(samples) > 0.4
    before, after = samples[-SWELL_SAMPLES:], samples[:SWELL_SAMPLES]
    assert rms(before) == pytest.approx(rms(after), rel=0.15)


def test_thunder_can_be_fifteen_seconds_long():
    assert len(render("thunder", Settings(length=15))) == 15 * MADE_RATE


def test_rain_can_be_longer_than_five_seconds_while_a_whoosh_cannot(home):
    make("rain", "r", "--length", "8")
    assert read_sound(sounds.check("r")) == pytest.approx(8, abs=0.01)
    refused = CliRunner().invoke(
        app, ["sounds", "make", "whoosh", "--name", "w", "--length", "8"]
    )
    assert refused.exit_code != 0
    assert "at most 5 s" in refused.stderr
    assert "Fix:" in refused.stderr


def test_thunder_has_most_of_its_energy_low_and_is_sharper_when_near():
    near, far = (
        render("thunder", Settings(brightness=brightness)) for brightness in (1, 0)
    )
    for samples in (near, far):
        power = np.abs(np.fft.rfft(samples)) ** 2
        low = np.fft.rfftfreq(len(samples), 1 / MADE_RATE) < LOW_HZ
        assert power[low].sum() > 0.7 * power.sum()
    attack = slice(0, MADE_RATE // 10)
    assert np.abs(np.diff(near[attack])).max() > np.abs(np.diff(far[attack])).max()


LOOPS = [name for name, kind in KINDS.items() if kind.loops]


def centroid_hz(samples):
    power = np.abs(np.fft.rfft(samples)) ** 2
    return float((np.fft.rfftfreq(len(samples), 1 / MADE_RATE) * power).sum()) / float(
        power.sum()
    )


def loudest_share(samples):
    window = MADE_RATE // 200
    steps = len(samples) // window
    envelope = (samples[: steps * window].reshape(steps, window) ** 2).mean(axis=1)
    return envelope.argmax() / steps


@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_is_sound_at_its_shortest_and_default_lengths(kind):
    for length in (SHORTEST_SECONDS, KINDS[kind].length):
        samples = render(kind, Settings(length=length))
        assert len(samples) == round(length * MADE_RATE)
        assert np.isfinite(samples).all()
        assert 0 < np.abs(samples).max() <= LOUDEST_PEAK + 1e-9


@pytest.mark.parametrize("kind", KINDS)
def test_a_brighter_setting_moves_every_kind_up(kind):
    dark, bright = (
        render(kind, Settings(brightness=brightness)) for brightness in (0, 1)
    )
    assert centroid_hz(bright) > centroid_hz(dark)


@pytest.mark.parametrize("kind", LOOPS)
@pytest.mark.parametrize("length", [1.3, 6.1])
def test_a_loop_joins_up_with_no_step_at_its_seam(kind, length):
    for seed in range(3):
        samples = render(kind, Settings(length=length, seed=seed))
        usual_steps = np.quantile(np.abs(np.diff(samples)), 0.999)
        assert abs(samples[0] - samples[-1]) <= usual_steps


def onsets_seconds(samples):
    loud = np.flatnonzero(np.abs(samples) > 0.1 * np.abs(samples).max())
    quiet_before = np.diff(loud, prepend=-MADE_RATE) > MADE_RATE // 20
    return loud[quiet_before] / MADE_RATE


@pytest.mark.parametrize(("kind", "per_beat"), [("heartbeat", 2), ("clock", 1)])
def test_a_beat_keeps_its_time_across_the_seam(kind, per_beat):
    samples = render(kind, Settings(length=5))
    twice = onsets_seconds(np.concatenate([samples, samples]))
    gaps = twice[per_beat:] - twice[:-per_beat]
    assert gaps == pytest.approx(gaps[0], abs=0.005)
    if kind == "clock":
        assert len(onsets_seconds(samples)) % 2 == 0


@pytest.mark.parametrize("kind", ["reverse_cymbal", "riser"])
def test_a_build_is_loudest_at_its_end(kind):
    assert loudest_share(render(kind, Settings())) > 0.85


def measured_peaks(kind, length, folder):
    path = folder / "peak.wav"
    for seed in range(4):
        path.write_bytes(wav_bytes(render(kind, Settings(length=length, seed=seed))))
        yield measure(path).peak


@pytest.mark.parametrize("length", [3, 10])
def test_a_tonal_riser_is_loudest_on_its_last_moment(length, tmp_path):
    assert min(measured_peaks("tonal_riser", length, tmp_path)) >= length - 0.06


@pytest.mark.parametrize(
    ("kind", "length", "latest"),
    [("braam", 3, 0.25), ("braam", 8, 0.25), ("sting", 2, 0.3), ("ping", 3, 0.05)],
)
def test_an_attack_is_the_loudest_moment(kind, length, latest, tmp_path):
    assert max(measured_peaks(kind, length, tmp_path)) <= latest


def test_an_impact_is_loud_early():
    assert loudest_share(render("impact", Settings())) < 0.04


@pytest.mark.parametrize(
    ("kind", "least"),
    [("impact", 0.15), ("sub_drop", 0.1), ("heartbeat", 0.12), ("drone", 0.12)],
)
def test_a_low_sound_is_heard_on_a_phone_speaker(kind, least):
    samples = render(kind, Settings())
    power = np.abs(np.fft.rfft(samples)) ** 2
    heard = np.fft.rfftfreq(len(samples), 1 / MADE_RATE) > PHONE_LOWEST_HZ
    assert power[heard].sum() > least * power.sum()


@pytest.mark.parametrize("seed", range(4))
def test_a_waves_loop_keeps_its_level_across_the_seam(seed):
    samples = render("waves", Settings(seed=seed))
    before, after = samples[-SWELL_SAMPLES:], samples[:SWELL_SAMPLES]
    assert rms(before) == pytest.approx(rms(after), rel=0.25)


def test_applause_thins_out():
    quarters = np.array_split(render("applause", Settings()), 4)
    assert rms(quarters[3]) < 0.6 * rms(quarters[1])


def test_a_shimmer_rises():
    fifths = np.array_split(render("shimmer", Settings()), 5)
    assert centroid_hz(fifths[2]) > centroid_hz(fifths[0])


STEADY_KINDS = {"beep", "buzzer", "sub_drop", "tape_stop", "sparkle", "ting", "chime"}


@pytest.mark.parametrize("kind", [name for name in KINDS if name not in STEADY_KINDS])
def test_another_seed_is_another_take(kind):
    first, other = (render(kind, Settings(seed=seed)) for seed in (0, 1))
    assert not np.array_equal(first, other)


def silent_song(folder, rate):
    song = folder / "song.wav"
    ffmpeg("-f", "lavfi", "-i", f"anullsrc=r={rate}:cl=stereo:d=1", song)
    return mix.Voice(["-i", song], ["volume=0dB"], "song")


def placed(path, at, heard):
    chain = mix.effect_voice(Placed(sound="bed", at=at), heard)
    return mix.Voice(["-i", path], chain, "bed")


def mixed(voices, length, channels=1):
    joined = mix.Voices(voices)
    out = ["-map", joined.output(0), *joined.filters(length, 0), "-ac", str(channels)]
    raw = run_tool(
        "ffmpeg", *joined.inputs, *out, "-ar", str(MIXED_RATE), "-f", "f32le"
    )
    return np.frombuffer(raw, np.float32)


@pytest.mark.parametrize("at", [1.0, 3.37, 7.7777])
def test_two_beds_placed_back_to_back_have_no_gap_and_no_doubling(at, tmp_path):
    bed_seconds, level = 20, 0.25
    bed = tmp_path / "bed.wav"
    bed.write_bytes(wav_bytes(np.full(bed_seconds * MADE_RATE, level)))
    beds = [placed(bed, start, bed_seconds) for start in (at, at + bed_seconds)]
    samples = mixed(
        [silent_song(tmp_path, MIXED_RATE), *beds], at + 2 * bed_seconds + 1
    )
    seam = round((at + bed_seconds) * MIXED_RATE)
    around = samples[seam - MIXED_RATE : seam + MIXED_RATE]
    assert np.ptp(around) < 0.05


@pytest.mark.parametrize("ducked", [False, True])
def test_a_mix_never_pads_after_amix_which_can_hang_ffmpeg(ducked, tmp_path):
    song, bed = silent_song(tmp_path, MIXED_RATE), placed(tmp_path / "bed.wav", 1, 1)
    duck = Duck(threshold=-30, ratio=4, attack=0.02, release=0.3) if ducked else None
    graph = mix.Voices([song, bed], duck, (bed,)).filters(5, 0)[1]
    after_amix = [line.partition("amix")[2] for line in graph.split(";")]
    assert not any("apad" in rest for rest in after_amix)


@pytest.mark.parametrize("song_rate", [44100, 48000])
@pytest.mark.parametrize("sound_rate", [44100, 48000])
def test_a_sound_lands_on_its_time_whatever_the_rates(song_rate, sound_rate, tmp_path):
    beep = tmp_path / "beep.wav"
    ffmpeg("-f", "lavfi", "-i", f"sine=1000:r={sound_rate}:d=0.5", beep)
    samples = mixed([silent_song(tmp_path, song_rate), placed(beep, 10, 0.5)], 12)
    first = np.flatnonzero(np.abs(samples) > 0.01)[0] / MIXED_RATE
    assert first == pytest.approx(10, abs=0.001)


def test_a_whip_is_loudest_on_its_crack():
    assert loudest_share(render("whip", Settings())) == pytest.approx(0.65, abs=0.05)


@pytest.mark.parametrize("kind", ["sub_drop", "downer", "tape_stop"])
def test_a_drop_ends_lower_than_it_starts(kind):
    samples = render(kind, Settings())
    third = len(samples) // 3
    assert centroid_hz(samples[third : 2 * third]) < centroid_hz(samples[:third])


def test_a_beep_at_the_middle_brightness_is_a_thousand_hertz():
    samples = render("beep", Settings(length=1))
    assert np.abs(np.fft.rfft(samples)).argmax() == 1000


def test_the_kinds_command_lists_every_kind_with_its_facts():
    listed = pmag("sounds", "kinds")
    assert "left_out" not in listed
    facts = {
        name: kind | {"group": group}
        for group, kinds in listed["groups"].items()
        for name, kind in kinds.items()
    }
    assert set(facts) == set(KINDS)
    assert facts["braam"] == {
        "group": "cinematic",
        "about": KINDS["braam"].about,
        "length": 3,
        "longest": 8,
        "loops": False,
    }


def test_no_kind_can_be_longer_than_a_length_may_be_set():
    assert max(kind.longest for kind in KINDS.values()) <= LONGEST_SECONDS


BED_LEVEL = 0.25
UPMIXED_LEVEL = BED_LEVEL * math.sqrt(0.5)
WINDOW = MIXED_RATE // 100


def left_gain(position):
    return math.sqrt(2) * math.cos((position + 1) * math.pi / 4)


def right_gain(position):
    return math.sqrt(2) * math.sin((position + 1) * math.pi / 4)


def library_sound(home, name, seconds, channels=1):
    path = home / ".pocketmagpie/sounds" / f"{name}.wav"
    path.parent.mkdir(parents=True, exist_ok=True)
    if channels == 1:
        path.write_bytes(wav_bytes(np.full(seconds * MADE_RATE, BED_LEVEL)))
    else:
        levels = f"{BED_LEVEL}|{BED_LEVEL / 2}"
        ffmpeg(
            "-f", "lavfi", "-i", f"aevalsrc={levels}:s={MADE_RATE}:d={seconds}", path
        )
    return path


def stereo_levels(voices, length):
    samples = mixed(voices, length, channels=2).reshape(-1, 2)

    def at(seconds):
        start = round(seconds * MIXED_RATE)
        return tuple(np.abs(samples[start : start + WINDOW]).mean(axis=0))

    return at


def heard_in_reel(folder, use, length):
    reel = SimpleNamespace(length=length)
    voices = mix.effect_voices(SimpleNamespace(sounds=[use]), reel, [])
    return stereo_levels([silent_song(folder, MIXED_RATE), *voices.each], length)


def assert_panned(levels, position, source=(UPMIXED_LEVEL, UPMIXED_LEVEL)):
    expected = (source[0] * left_gain(position), source[1] * right_gain(position))
    assert levels == pytest.approx(expected, abs=0.004)


@pytest.mark.parametrize(
    ("channels", "source"),
    [(1, (UPMIXED_LEVEL, UPMIXED_LEVEL)), (2, (BED_LEVEL, BED_LEVEL / 2))],
)
@pytest.mark.parametrize(
    ("pan", "positions"),
    [
        (0, (0, 0, 0)),
        (-1, (-1, -1, -1)),
        (0.5, (0.5, 0.5, 0.5)),
        ([-1, 1], (-0.9, 0, 0.9)),
        ([0.8, 0], (0.76, 0.4, 0.04)),
    ],
)
def test_a_panned_sound_is_where_its_pan_says(
    home, tmp_path, channels, source, pan, positions
):
    library_sound(home, "bed", 2, channels)
    levels = heard_in_reel(tmp_path, Placed(sound="bed", at=0.5, pan=pan), 3)
    for seconds, position in zip((0.6, 1.5, 2.4), positions, strict=True):
        assert_panned(levels(seconds - 0.005), position, source)


def test_a_sound_cut_by_the_reels_end_keeps_its_whole_path(home, tmp_path):
    library_sound(home, "bed", 4)
    levels = heard_in_reel(tmp_path, Placed(sound="bed", at=1, pan=[-1, 1]), 3)
    assert_panned(levels(1.995), -0.5)
    assert_panned(levels(2.795), -0.1)


def test_a_sound_cut_by_the_reels_start_keeps_its_whole_path(home, tmp_path):
    path = home / ".pocketmagpie/sounds/late.wav"
    path.parent.mkdir(parents=True)
    samples = np.full(4 * MADE_RATE, BED_LEVEL)
    samples[2 * MADE_RATE : 2 * MADE_RATE + MADE_RATE // 100] = 2 * BED_LEVEL
    path.write_bytes(wav_bytes(samples))
    head = measure(path).peak - 1
    use = Placed(sound="late", at=1, align="peak", pan=[-1, 1])
    levels = heard_in_reel(tmp_path, use, 4)
    for seconds in (0.2, 2.5):
        assert_panned(levels(seconds - 0.005), -1 + (seconds + head) / 2)


def test_a_sound_in_the_middle_is_the_same_as_one_with_no_pan():
    plain = Placed(sound="w", at=1)
    for middle in (0, 0.0, [0, 0]):
        use = Placed(sound="w", at=1, pan=middle)
        assert mix.effect_voice(use, 1) == mix.effect_voice(plain, 1)
    centred = Placed(sound="w", at=1, pan=0)
    assert centred.model_dump() == plain.model_dump()
    assert "pan" not in centred.model_dump_json()
    assert Placed(sound="w", at=1, pan=[-1, 0.5]).model_dump()["pan"] == [-1, 0.5]


@pytest.mark.parametrize(
    "pan", [1.5, -2, [0, 1.5], [1, 0, -1], [0.5], "0.5", ["0", 1], True, None]
)
def test_a_pan_that_is_not_one_or_two_places_is_refused(pan):
    with pytest.raises(ValidationError, match="pan is a number from -1"):
        Placed(sound="w", at=1, pan=pan)


def test_the_rate_of_a_file_with_replaygain_tags_is_read(tmp_path):
    tagged = tmp_path / "tagged.mp3"
    ffmpeg(
        "-f", "lavfi", "-i", "sine=r=44100:d=0.2",
        "-metadata", "REPLAYGAIN_TRACK_GAIN=-6.0 dB", tagged,
    )  # fmt: skip
    assert best_track(probe_sound(tagged)).rate == 44100


def test_birds_call_in_phrases_with_silence_between_and_more_than_one_pitch():
    samples = render("birds", Settings())
    window = MADE_RATE // 20
    spectra = np.abs(
        np.fft.rfft(samples[: len(samples) // window * window].reshape(-1, window))
    )
    hz = np.fft.rfftfreq(window, 1 / MADE_RATE)
    calls = spectra[:, (hz > 2000) & (hz < 8000)]
    loudness = np.sqrt((calls**2).sum(axis=1))
    sounding = loudness > 0.1 * loudness.max()
    assert 0.2 < sounding.mean() < 0.85
    assert np.std(hz[hz > 2000][calls[sounding].argmax(axis=1)]) > 400


def crest(samples):
    window = MADE_RATE // 200
    envelope = np.sqrt(
        (samples[: len(samples) // window * window].reshape(-1, window) ** 2).mean(1)
    )
    return np.quantile(envelope, 0.99) / np.median(envelope)


def test_a_stream_is_made_of_short_events_and_a_waterfall_is_not():
    stream, fall = (render(kind, Settings()) for kind in ("stream", "waterfall"))
    assert crest(stream) > 2 * crest(fall)


def test_the_bubbles_stand_out():
    assert crest(band(render("underwater", Settings()), 400, 1800)) > 2.7


def test_the_echo_of_a_loops_end_is_heard_at_its_start():
    click = np.zeros(MADE_RATE)
    click[-1] = 1
    echoed = reverbed_round(click, 0.5, np.random.default_rng(0), 1)
    assert rms(echoed[: MADE_RATE // 10]) > 0.001


def test_only_a_placed_voice_keys_the_ducking_of_the_song(home, tmp_path):
    path = home / "w.wav"
    path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg("-f", "lavfi", "-i", "sine=f=440:d=0.2", path)
    sounds.add(path, "w")
    uses = [Placed(sound="w", at=0, voice=True), Placed(sound="w", at=1)]
    reel = mix.Reel(None, tmp_path, {}, [], 3, 30)
    found = mix.effect_voices(SimpleNamespace(sounds=uses), reel, [])
    assert found.keys == (found.each[0],)


def test_a_sound_without_voice_or_treatment_is_saved_as_before():
    assert set(Placed(sound="w", at=1).model_dump()) == {
        "sound",
        "at",
        "volume",
        "fade_in",
        "fade_out",
        "length",
        "align",
    }


def treated(tmp_path, source, length, **treatment):
    path = tmp_path / "bed.wav"
    ffmpeg("-y", "-f", "lavfi", "-i", source, path)
    use = Placed(sound="bed", at=0, **treatment)
    voice = mix.Voice(["-i", path], mix.effect_voice(use, read_sound(path)), "bed")
    return mixed([voice], length)


@pytest.mark.parametrize(
    ("cut", "hertz"), [({"low_cut": 800}, 100), ({"high_cut": 1500}, 8000)]
)
def test_a_cut_takes_out_what_is_past_it(cut, hertz, tmp_path):
    tone = f"sine=f={hertz}:d=1:r=48000"
    plain = treated(tmp_path, tone, 1)
    cut_off = treated(tmp_path, tone, 1, **cut)
    assert np.abs(cut_off[12000:36000]).max() < np.abs(plain[12000:36000]).max() / 10


def test_an_echo_repeats_fainter_and_the_sound_is_longer_by_its_repeats(tmp_path):
    click = "aevalsrc='0.5*lt(t,0.01)':s=48000:d=0.1"
    heard = treated(tmp_path, click, 2, echo={"delay": 0.2, "strength": 0.5})
    at = [heard[round((0.2 * number + 0.005) * MIXED_RATE)] for number in range(5)]
    assert np.array(at) / at[0] == pytest.approx(
        [1, 0.5, 0.25, 0.125, 0.0625], abs=0.01
    )
    assert len(heard) / MIXED_RATE == pytest.approx(0.1 + 0.8, abs=0.02)
    assert Placed(sound="w", at=0, echo={"delay": 0.2, "strength": 0.5}).tail == 0.8
    assert Placed(sound="w", at=0, echo={"delay": 0.1, "strength": 0.9}).tail == 0.8


@pytest.mark.parametrize(
    "given",
    [
        {"low_cut": 10},
        {"high_cut": 500},
        {"low_cut": 1500, "high_cut": 1200},
        {"echo": {"delay": 2, "strength": 0.5}},
        {"echo": {"delay": 0.2, "strength": 1}},
    ],
)
def test_treatment_out_of_range_is_refused(given):
    with pytest.raises(ValidationError):
        Placed(sound="w", at=0, **given)


def test_a_chime_is_two_notes_that_fall():
    made = render("chime", Settings())
    half = len(made) // 4

    def strongest(samples):
        return np.argmax(np.abs(np.fft.rfft(samples, MADE_RATE)))

    assert strongest(made[:half]) > strongest(made[2 * half : 3 * half]) * 1.1
