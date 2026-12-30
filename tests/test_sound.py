import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from helpers import (
    PLAIN_HERTZ,
    SPATIAL_HERTZ,
    build_two_shots,
    cut,
    ffmpeg,
    loudest_hertz,
    make_trip,
    pmag,
    prepare_two_shots,
    spatial_clip,
)
from typer.testing import CliRunner

from pocketmagpie import edit, render, song_stems, tools
from pocketmagpie.analyse import Scores, Shot, Shots, load_shots
from pocketmagpie.assemble import Clip, load_revision
from pocketmagpie.cli import app
from pocketmagpie.engines import stems_torch
from pocketmagpie.keys import Key
from pocketmagpie.presets import presets
from pocketmagpie.proxies import make_proxies
from pocketmagpie.render import render_step
from pocketmagpie.scan import library as scanned
from pocketmagpie.scan import scan
from pocketmagpie.sound import Placed, clip_voices, library, loudness, mix, yamnet
from pocketmagpie.sound.tracks import probe_sound
from pocketmagpie.state import (
    FolderSettings,
    UserError,
    file_hash,
    fingerprint,
    open_folder,
)
from pocketmagpie.tools import run_tool
from tests.test_clip_voices import SpeechByLevel
from tests.test_song_stems import FixedShareSplitter

RATE = 8000


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        make_trip(made, 640)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            folder = open_folder(made)
            make_proxies(folder)
            prepare_two_shots(made)

    return shared_template("sound", build)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def folder(tmp_path, home, trip):
    folder = open_folder(shutil.copytree(trip, tmp_path / "Trip"))
    cut(folder, {"look": {"preset": None}})
    return folder


def tone(path, seconds=0.2, frequency=440):
    ffmpeg("-y", "-f", "lavfi", "-i", f"sine=f={frequency}:d={seconds}", path)
    return path


def levels(video: str) -> dict[str, float]:
    raw = run_tool(
        "ffmpeg", "-i", Path(video), "-ac", "1", "-ar", str(RATE), "-f", "f32le"
    )
    samples = np.frombuffer(raw, np.float32)

    def window(start, end):
        return float(
            np.sqrt(np.mean(samples[int(start * RATE) : int(end * RATE)] ** 2))
        )

    return {
        "before": window(0.02, 0.15),
        "effect": window(0.22, 0.38),
        "between": window(0.43, 0.48),
        "clip": window(0.55, 1.05),
    }


def quiet_song(folder):
    song = folder.artifacts / "audio/song.flac"
    ffmpeg("-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "3", song)


def test_a_clip_and_a_sound_effect_are_heard_only_at_their_time(
    folder, home, monkeypatch, tmp_path
):
    plan = {
        "clips": [
            {"clip": "c001", "in": 1, "until": 0.5},
            {"clip": "c002", "in": 0.5, "until": 1.1, "sound": 0},
        ],
        "sounds": [
            {"sound": "blip", "at": 0.2, "pan": [-0.5, 0.5]},
            {"sound": "blip", "at": 5},
        ],
    }
    two = {"formats": ["reels_vertical", "square"]}
    FolderSettings(presets={"defaults": two}).save(folder.state / "folder.json")
    build_two_shots(folder, monkeypatch)
    quiet_song(folder)
    assert CliRunner().invoke(app, ["sounds", "add", str(tone(tmp_path / "blip.wav"))])

    refused = CliRunner().invoke(
        app,
        ["build", json.dumps(plan | {"sounds": [{"sound": "nope", "at": 1}]})],
    )
    assert "There is no sound called nope" in refused.stderr

    assert pmag("build", json.dumps(plan))["sounds"] == 2
    shown = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    assert [use["at"] for use in shown["sounds"]] == [0.2, 5]
    assert [use.get("pan") for use in shown["sounds"]] == [[-0.5, 0.5], None]
    drafted = pmag("render", "--draft")
    assert (
        "Sound 2, blip is left out: it starts after the reel ends"
        in drafted["warnings"][0]
    )
    finals = pmag("render", "--final")
    assert len(finals["files"]) == 2
    assert len(finals["warnings"]) == len(set(finals["warnings"]))
    heard = levels(drafted["files"][0])
    assert heard["before"] < 0.002
    assert heard["between"] < 0.002
    assert heard["effect"] > 0.03
    assert heard["clip"] > 0.03
    final = levels(finals["files"][0])
    assert final["before"] < 0.002
    assert final["effect"] > 0.03
    assert final["clip"] > 0.03

    plan["clips"][1]["sound"] = -20
    del plan["sounds"]
    pmag("build", json.dumps(plan))
    quieter = levels(pmag("render", "--draft")["files"][0])
    assert quieter["clip"] / quieter["effect"] == pytest.approx(
        heard["clip"] / heard["effect"] / 10, rel=0.15
    )

    pmag("build", json.dumps(plan | {"sounds": []}))
    gone = levels(pmag("render", "--draft")["files"][0])
    assert gone["effect"] < 0.002


def test_a_sound_is_cut_at_the_end_of_the_reel_and_left_out_after_it(home, tmp_path):
    path = tone(tmp_path / "long.wav", seconds=2)
    library.sounds.add(path, "long")
    warnings = []
    uses = [Placed(sound="long", at=at) for at in (1, 2.5, 3)]
    reel = mix.Reel(None, tmp_path, {}, [], 3, 30)
    voices = mix.effect_voices(SimpleNamespace(sounds=uses), reel, warnings)
    assert len(voices.each) == 2
    assert [text.removesuffix(".") for text in warnings] == [
        "Sound 2, long is cut short at 3.00 s",
        "Sound 3, long is left out: it starts after the reel ends",
    ]


def test_a_cut_without_sound_has_the_fingerprint_it_had_before(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    found = load_revision(folder)
    assert "sounds" not in found.fingerprinted()
    assert all("sound" not in clip for clip in found.fingerprinted()["clips"])
    assert not [
        key
        for key in render_step(folder, final=True).inputs()
        if key.startswith("sounds/")
    ]
    found.clips[0].sound = -6
    assert found.fingerprinted()["clips"][0]["sound"] == -6
    assert fingerprint(found.fingerprinted()) != fingerprint(
        load_revision(folder).fingerprinted()
    )


def test_a_sound_is_added_only_when_ffmpeg_reads_it_as_sound(home, tmp_path):
    def add(path, *options):
        return CliRunner().invoke(app, ["sounds", "add", str(path), *options, "--json"])

    text = tmp_path / "words.wav"
    text.write_text("not audio")
    assert "can't be read as sound" in add(text).stderr
    video = tmp_path / "silent.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=d=0.2", video)
    assert add(video).exit_code != 0
    good = tone(tmp_path / "Good Hit.wav")
    assert "not allowed" in add(good, "--name", "Bad-Name").stderr

    made = json.loads(add(good).stdout)
    assert made["name"] == "good_hit"
    assert (home / ".pocketmagpie/sounds/good_hit.wav").exists()
    assert (
        "already used" in add(tone(tmp_path / "other.wav"), "--name", "good_hit").stderr
    )
    listed = json.loads(CliRunner().invoke(app, ["sounds", "--json"]).stdout)
    [row] = listed["sounds"]
    assert (row["name"], row["length"]) == ("good_hit", pytest.approx(0.2, abs=0.02))
    with pytest.raises(UserError, match="no sound called x"):
        library.sounds.check("x")


def test_a_sound_with_spatial_audio_first_keeps_only_the_track_that_plays(
    home, tmp_path
):
    spatial_clip(tmp_path / "memo.m4a", picture=False)
    pmag("sounds", "add", tmp_path / "memo.m4a")
    assert [row["name"] for row in pmag("sounds")["sounds"]] == ["memo"]
    kept = home / ".pocketmagpie/sounds/memo.m4a"
    assert len(probe_sound(kept)["streams"]) == 1
    assert loudest_hertz(kept) == pytest.approx(PLAIN_HERTZ, abs=2)


def test_a_sound_with_only_spatial_audio_is_refused_and_leaves_nothing(home, tmp_path):
    memo = tmp_path / "memo.m4a"
    spatial_clip(memo, (SPATIAL_HERTZ,), picture=False)
    refused = CliRunner().invoke(app, ["sounds", "add", str(memo), "--json"])
    assert "memo.m4a has no sound that can be used. Fix:" in refused.stderr
    assert list((home / ".pocketmagpie/sounds").iterdir()) == []


def test_a_sound_whose_tracks_all_play_is_kept_byte_for_byte(home, tmp_path):
    source = tmp_path / "blip.m4a"
    two_tracks = ["-map", "0:a", "-map", "0:a", "-c:a", "aac"]
    ffmpeg("-f", "lavfi", "-i", "sine=d=0.2", *two_tracks, source)
    pmag("sounds", "add", source)
    assert (home / ".pocketmagpie/sounds/blip.m4a").read_bytes() == source.read_bytes()


def beep_file(path, at=2, seconds=6):
    expression = f"if(between(t,{at},{at + 0.1}),sin(2*PI*1000*t),0)"
    ffmpeg(
        "-y", "-f", "lavfi", "-i", f"aevalsrc='{expression}':s=44100:d={seconds}", path
    )
    return path


def beep_time(raw: bytes) -> float:
    energy = np.frombuffer(raw, np.float32).astype(np.float64) ** 2
    return float(np.sum(energy * np.arange(len(energy))) / np.sum(energy)) / RATE


@pytest.mark.parametrize(
    ("speed", "tolerance"),
    [(1, 0.01), (2, 0.01), (0.75, 0.01), (0.5, 0.01), (0.25, 0.02), (0.125, 0.02)],
)
def test_the_sound_of_a_shot_lands_when_its_picture_does(tmp_path, speed, tolerance):
    lands_when_its_picture_does(tmp_path, speed, tolerance)


def lands_when_its_picture_does(tmp_path, speed, tolerance):
    source, start, first = beep_file(tmp_path / "beep.wav"), 1, 0.5
    end = first + 3 / speed
    inputs, chain = mix.clip_voice(source, 44100, start, speed, (first, end), 0)
    raw = run_tool(
        "ffmpeg",
        *inputs,
        "-af",
        ",".join(chain),
        "-ac",
        "1",
        "-ar",
        str(RATE),
        "-f",
        "f32le",
    )
    expected = first + (2.05 - start) / speed
    assert beep_time(raw) == pytest.approx(expected, abs=tolerance)


def test_a_clip_at_normal_speed_has_no_time_stretch():
    _, chain = mix.clip_voice(Path("/x/a.wav"), 44100, 0, 1, (0, 1), 0)
    assert "atempo" not in ",".join(chain)


def test_a_late_sound_is_trimmed_at_the_start_and_an_early_one_is_delayed(
    monkeypatch,
):
    monkeypatch.setattr(mix, "_lag", lambda speed, rate: -0.02)
    assert mix.play(0.5, 44100, 1)[-3:] == [
        "atrim=duration=1.020000",
        "asetpts=PTS-STARTPTS",
        "atrim=start=0.020000,asetpts=PTS-STARTPTS",
    ]
    monkeypatch.setattr(mix, "_lag", lambda speed, rate: 0.02)
    assert mix.play(0.5, 44100, 1)[-3:] == [
        "atrim=duration=0.980000",
        "asetpts=PTS-STARTPTS",
        "adelay=delays=20.000:all=1",
    ]


def test_loud_voices_never_go_over_the_limit_and_the_mix_fades_out(tmp_path):
    loud = tmp_path / "loud.wav"
    ffmpeg("-y", "-f", "lavfi", "-i", "sine=f=300:d=1", "-af", "volume=0dB", loud)
    voices = mix.Voices(
        [
            mix.Voice(["-i", loud], ["anull"], "a"),
            mix.Voice(["-i", loud], ["anull"], "b"),
        ]
    )
    raw = run_tool(
        "ffmpeg",
        *voices.inputs,
        *voices.filters(1, 0),
        *("-map", voices.output(0), "-ar", str(RATE), "-ac", "1", "-f", "f32le"),
    )
    samples = np.frombuffer(raw, np.float32)
    assert np.abs(samples).max() <= 10 ** (loudness.PEAK_LIMIT_DECIBELS / 20) + 0.01
    assert np.abs(samples[-8:]).max() < 0.05


def test_a_swapped_shot_keeps_its_sound_level(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    plan = {"clips": [{"clip": "c001", "in": 1, "until": 1.1, "sound": -9}]}
    pmag("build", json.dumps(plan))
    found = load_shots(folder)
    scores = Scores(steadiness=1, sharpness=1, exposure=1, motion=0)
    other = Shot(
        id="x1", file=list(found.lengths)[1], scores=scores, total=1, **{"in": 0}, out=1
    )
    Shots(shots=[other], lengths=found.lengths).save(folder.analysis / "shots.json")
    swapped = edit.swap(folder, 1, "x1")
    assert swapped.clips[0].shot == "x1"
    assert swapped.clips[0].sound == -9


def keep_the_level_of_the_mix(monkeypatch):
    monkeypatch.setattr(mix, "loudness", lambda *_: "")


def test_a_draft_of_a_cut_without_sound_has_the_name_it_had_before(folder, monkeypatch):
    keep_the_level_of_the_mix(monkeypatch)
    build_two_shots(folder, monkeypatch)
    made = []
    segment = render._segment

    def remember(*args, **kwargs):
        made.append(segment(*args, **kwargs))
        return made[-1]

    monkeypatch.setattr(render, "_segment", remember)
    drafted = Path(pmag("render", "--draft")["files"][0])
    found = load_revision(folder)
    length, song = 33 / 30, found.settings.song
    fade = min(song.fade_out, length)
    options = [
        *("-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy"),
        *("-af", f"afade=t=out:st={length - fade:.6f}:d={fade:.6f}"),
        *("-c:a", "aac", "-b:a", f"{presets(folder).audio.bitrate_kbps}k"),
        *("-movflags", "+faststart"),
    ]
    song_hash = file_hash(folder.artifacts / "audio/song.flac")
    sources = [song_hash, *(path.name for path in made)]
    old = fingerprint([*sources, *map(str, options), song.start])
    assert drafted.stem.endswith(old.removeprefix("b2:")[:8])
    assert "delay" not in found.fingerprinted()["settings"]["song"]


SONG_HERTZ = 220


def sine_song(folder, amplitude=0.5):
    song = folder.artifacts / "audio/song.flac"
    source = f"sine=f={SONG_HERTZ}:d=3,volume={amplitude}"
    ffmpeg("-y", "-f", "lavfi", "-i", source, "-ac", "2", "-ar", 44100, song)


def song_level(video: str, start: float, end: float) -> float:
    raw = run_tool(
        "ffmpeg", "-i", Path(video), "-ac", "1", "-ar", str(RATE), "-f", "f32le"
    )
    heard = np.frombuffer(raw, np.float32)[int(start * RATE) : int(end * RATE)]
    angle = 2 * np.pi * SONG_HERTZ * np.arange(len(heard)) / RATE
    return float(2 * abs(np.sum(heard * np.exp(-1j * angle))) / len(heard))


def song_over_clip(folder, monkeypatch, first_sounds=False, **mix):
    build_two_shots(folder, monkeypatch)
    sine_song(folder)
    pmag("set", "song.fade_out=0")
    clips = [
        {"clip": "c001", "in": 1, "until": 0.5},
        {"clip": "c002", "in": 0.5, "until": 1.1, "sound": 0},
    ]
    if first_sounds:
        clips = [
            {"clip": "c002", "in": 0.5, "until": 0.5, "sound": 0},
            {"clip": "c001", "in": 1, "until": 1.1},
        ]
    pmag("build", json.dumps({"clips": clips, "mix": mix} if mix else {"clips": clips}))
    return pmag("render", "--draft")["files"][0]


DUCK = {"threshold": -30, "ratio": 20, "attack": 0.01, "release": 0.4}


def test_the_song_is_ducked_only_while_a_shot_with_sound_plays(
    folder, home, monkeypatch
):
    plain = song_over_clip(folder, monkeypatch)
    assert song_level(plain, 0.7, 1.05) == pytest.approx(
        song_level(plain, 0.05, 0.4), rel=0.1
    )
    ducked = song_over_clip(folder, monkeypatch, duck=DUCK)
    assert song_level(ducked, 0.05, 0.4) == pytest.approx(
        song_level(plain, 0.05, 0.4), rel=0.1
    )
    assert song_level(ducked, 0.8, 1.05) < 0.5 * song_level(ducked, 0.05, 0.4)


def song_level_under_a_voice(tmp_path, at, until, lead, shape="anull", speed=1):
    song, voice = tmp_path / "song.wav", tmp_path / "voice.wav"
    ffmpeg("-y", "-f", "lavfi", "-i", f"sine={SONG_HERTZ}:r={RATE}:d=5", song)
    tone = ["-f", "lavfi", "-i", f"sine=3000:r={RATE}:d={(until - at) * speed}"]
    ffmpeg("-y", *tone, "-af", shape, voice)
    over = mix.Voice(*mix.clip_voice(voice, RATE, 0, speed, (at, until), 0), "voice")
    duck = mix.Duck(threshold=-40, ratio=20, attack=0.2, release=0.5, lead=lead)
    under = mix.Voice(["-i", song], ["anull"], "song")
    voices = mix.Voices([under, over], duck, (over,))
    reel = tmp_path / "reel.wav"
    made = voices.filters(5, 0)
    ffmpeg("-y", *voices.inputs, *made, "-map", voices.output(0), reel)
    before_any_dip = song_level(reel, 0.1, 0.3)
    return lambda start, end: song_level(reel, start, end) / before_any_dip


@pytest.mark.parametrize("until", [2.3, 3])
def test_a_dip_with_a_lead_starts_early_and_holds_until_the_sound_ends(until, tmp_path):
    level = song_level_under_a_voice(tmp_path, 2, until, lead=0.5)
    assert level(1.1, 1.3) > 0.95
    for start in (1.75, 1.9, until - 0.1):
        assert level(start, start + 0.1) < 0.35
    assert level(until + 1, until + 1.2) > 0.9


def test_a_voice_at_another_speed_dips_the_song_early_and_lets_it_come_back(tmp_path):
    level = song_level_under_a_voice(tmp_path, 2, 3, lead=0.5, speed=1.37)
    assert level(1.75, 1.85) < 0.5
    assert level(4, 4.2) > 0.9


def test_a_dip_without_a_lead_starts_with_the_sound(tmp_path):
    assert song_level_under_a_voice(tmp_path, 2, 3, lead=0)(1.8, 1.95) > 0.95


def test_a_sound_that_starts_sooner_than_the_lead_still_dips_the_song(tmp_path):
    level = song_level_under_a_voice(tmp_path, 0.6, 1, lead=1.5)
    assert level(0.7, 0.9) < 0.35 * level(4, 4.2)
    assert level(0.3, 0.5) < 0.35 * level(4, 4.2)


@pytest.mark.parametrize(
    "shape",
    [
        pytest.param("volume='if(lt(t,0.2),0.2,1)':eval=frame", id="quiet first word"),
        pytest.param("pan=stereo|c0=c0|c1=-1*c0", id="sides in opposite phase"),
    ],
)
def test_a_voice_gets_the_whole_lead(shape, tmp_path):
    assert song_level_under_a_voice(tmp_path, 2, 3, 0.5, shape)(1.75, 1.85) < 0.5


def test_a_word_that_starts_softly_after_a_pause_gets_the_whole_lead(tmp_path):
    rising_after_a_pause = "volume='if(between(t,0.2,1.8),0,0.2+0.3*t)':eval=frame"
    level = song_level_under_a_voice(tmp_path, 1.5, 4, 0.5, rising_after_a_pause)
    assert level(2.6, 2.7) > 0.95
    assert level(3, 3.1) < 0.5


def test_a_click_does_not_dip_the_song_early(tmp_path):
    click = "aeval='if(eq(n,0),0.1,0)'"
    assert song_level_under_a_voice(tmp_path, 2, 3, 0.5, click)(1.7, 1.9) > 0.95


def test_a_sound_past_the_end_of_the_reel_does_not_dip_the_song(tmp_path):
    late = "volume='if(lt(t,3),0,1)':eval=frame"
    assert song_level_under_a_voice(tmp_path, 2, 6, 1.5, late)(4.5, 4.8) > 0.95


def test_the_song_keeps_playing_after_the_last_shot_with_sound(
    folder, home, monkeypatch
):
    keep_the_level_of_the_mix(monkeypatch)
    plain = song_over_clip(folder, monkeypatch, first_sounds=True)
    ducked = song_over_clip(folder, monkeypatch, first_sounds=True, duck=DUCK)
    assert song_level(ducked, 0.8, 1.05) == pytest.approx(
        song_level(plain, 0.8, 1.05), rel=0.1
    )


def test_the_song_and_its_key_reach_the_compressor_in_frames_of_one_size():
    duck = mix.Duck(threshold=-30, ratio=20, attack=0.01, release=0.4)
    song, clip = (
        mix.Voice(["-i", "s"], ["anull"], "s"),
        mix.Voice(["-i", "c"], ["anull"], "c"),
    )
    voices = mix.Voices([song, clip], duck, keys=(clip,))
    graph = voices.filters(1.1, 1)[1]
    size = f"asetnsamples=n={mix.DUCK_FRAME_SAMPLES}:p=0"
    assert f"[key_sound]{size}[key]" in graph
    assert f"[v1]{size}[song];[song][key]sidechaincompress=" in graph


def test_the_song_level_keys_reach_their_level_at_their_time(folder, home, monkeypatch):
    keys = [{"at": 0.4, "value": 0}, {"at": 0.6, "value": -20}]
    keyed = song_over_clip(folder, monkeypatch, song_volume=keys)
    before = song_level(keyed, 0.05, 0.35)
    assert song_level(keyed, 0.7, 1.05) == pytest.approx(before / 10, rel=0.1)
    assert song_level(keyed, 0.2, 0.3) == pytest.approx(before, rel=0.1)


@pytest.mark.parametrize("clip_sound", [False, True])
def test_a_delayed_song_is_heard_only_after_the_silence(
    folder, home, monkeypatch, clip_sound
):
    keys = [{"at": 0.7, "value": 0}, {"at": 0.8, "value": -20}]
    clips = [
        {"clip": "c001", "in": 1, "until": 0.5},
        {"clip": "c002", "in": 0.5, "until": 1.1}
        | ({"sound": 0} if clip_sound else {}),
    ]
    build_two_shots(folder, monkeypatch)
    sine_song(folder)
    pmag("set", "song.fade_out=0", "song.delay=0.4")
    pmag("build", json.dumps({"clips": clips, "mix": {"song_volume": keys}}))
    video = pmag("render", "--draft")["files"][0]
    before = song_level(video, 0.05, 0.35)
    loud = song_level(video, 0.45, 0.65)
    assert before < 0.002
    assert loud > 0.05
    assert song_level(video, 0.85, 1.05) == pytest.approx(loud / 10, rel=0.15)

    pmag("build", json.dumps({"clips": clips, "song_delay": 2}))
    late = pmag("render", "--final")
    assert "The song is not heard: it comes in after the reel ends." in late["warnings"]


def test_a_mix_is_kept_by_a_later_command(folder, home, monkeypatch):
    song_over_clip(folder, monkeypatch, duck=DUCK, song_volume=-6)
    pmag("edit", "trim", 1, "--out", "-0.05")
    shown = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    assert shown["mix"] == {"song_volume": -6, "duck": DUCK}
    assert load_revision(folder).mix.song_volume == -6


def test_the_status_shows_the_mix(folder, home, monkeypatch):
    song_over_clip(folder, monkeypatch, duck=DUCK, song_volume=-6)
    assert pmag("status")["sounds"] == [
        "clip 2: 0 dB",
        "song level: -6 dB",
        "song ducked: threshold -30 dB, ratio 20",
    ]


def test_an_empty_mix_is_dropped_and_a_song_level_out_of_range_is_refused(
    folder, home, monkeypatch
):
    song_over_clip(folder, monkeypatch, duck=DUCK, song_volume=-6)
    pmag("build", json.dumps({"mix": {}}))
    assert "mix" not in json.loads(CliRunner().invoke(app, ["build"]).stdout)
    refused = CliRunner().invoke(
        app, ["build", json.dumps({"mix": {"song_volume": 7}})]
    )
    assert "must be from -60 to 6" in refused.stderr


def test_a_cut_without_mix_or_clean_has_the_fingerprint_it_had_before(
    folder, monkeypatch
):
    build_two_shots(folder, monkeypatch)
    found = load_revision(folder)
    assert "mix" not in found.fingerprinted()
    assert all(
        {"clean", "low_cut", "voices"}.isdisjoint(clip)
        for clip in found.fingerprinted()["clips"]
    )
    found.clips[0].clean = 12
    found.clips[0].low_cut = 120
    assert found.fingerprinted()["clips"][0]["clean"] == 12
    assert found.fingerprinted()["clips"][0]["low_cut"] == 120


def test_clean_takes_noise_out_of_the_sound_of_a_shot(tmp_path):
    source = tmp_path / "noise.wav"
    ffmpeg("-f", "lavfi", "-i", "anoisesrc=d=3:c=white:a=0.004:r=44100", source)

    def level(clean):
        inputs, chain = mix.clip_voice(source, 44100, 0, 1, (0, 2), 0, clean)
        raw = run_tool(
            "ffmpeg",
            *inputs,
            *("-filter_complex", f"[0:a]{','.join(chain)}[out]"),
            *("-map", "[out]", "-ac", "1", "-f", "f32le"),
        )
        return float(np.sqrt(np.mean(np.frombuffer(raw, np.float32)[44100:] ** 2)))

    assert level(20) < level(None) / 5


def test_low_cut_takes_out_rumble_and_keeps_a_voice(tmp_path):
    source = tmp_path / "rumble.wav"
    tones = "aevalsrc='0.2*sin(2*PI*40*t)+0.2*sin(2*PI*1000*t)':s=44100:d=2"
    ffmpeg("-f", "lavfi", "-i", tones, source)

    def levels(low_cut):
        inputs, chain = mix.clip_voice(source, 44100, 0, 1, (0, 2), 0, low_cut=low_cut)
        raw = run_tool(
            "ffmpeg",
            *inputs,
            *("-filter_complex", f"[0:a]{','.join(chain)}[out]"),
            *("-map", "[out]", "-ac", "1", "-f", "f32le"),
        )
        heard = np.frombuffer(raw, np.float32)[44100:]
        found = np.abs(np.fft.rfft(heard)) / len(heard)
        hertz = len(heard) / 44100
        return found[round(40 * hertz)], found[round(1000 * hertz)]

    rumble, voice = levels(None)
    cut_rumble, kept_voice = levels(120)
    assert cut_rumble < rumble / 30
    assert kept_voice == pytest.approx(voice, rel=0.02)


def test_clean_keeps_the_sound_at_its_time(tmp_path):
    source = tmp_path / "beep.wav"
    beep = "aevalsrc='if(between(t,0.5,0.6),sin(2*PI*1000*t),0)':s=44100:d=2"
    ffmpeg("-f", "lavfi", "-i", beep, source)

    def heard_at(clean):
        inputs, chain = mix.clip_voice(source, 44100, 0, 1, (0, 1.5), 0, clean)
        raw = run_tool(
            "ffmpeg",
            *inputs,
            *("-filter_complex", f"[0:a]{','.join(chain)}[out]"),
            *("-map", "[out]", "-ac", "1", "-f", "f32le"),
        )
        energy = np.frombuffer(raw, np.float32).astype(np.float64) ** 2
        return np.sum(energy * np.arange(len(energy))) / np.sum(energy) / 44100

    assert heard_at(12) == pytest.approx(heard_at(None), abs=0.002)


def test_a_song_level_key_holds_the_level_until_its_time(tmp_path):
    ffmpeg("-f", "lavfi", "-i", "sine=f=220:d=1:r=8000", tmp_path / "song.wav")
    keys = [Key(at=0, value=0), Key(at=0.5, value=-60, ease="hold")]
    chain = ",".join(mix._song_level(keys, 10))
    raw = run_tool(
        "ffmpeg",
        *("-i", tmp_path / "song.wav", "-af", chain, "-ac", "1", "-f", "f32le"),
    )
    heard = np.frombuffer(raw, np.float32)
    assert np.abs(heard[int(0.46 * 8000) : int(0.49 * 8000)]).max() > 0.1
    assert np.abs(heard[int(0.52 * 8000) :]).max() < 0.01


TONE_INSET = {
    "clip": "c002",
    "in": 0.5,
    "from": 0.2,
    "to": 0.6,
    "box": {"width": 0.5, "height": 0.5},
}


def plan_with_insets(*insets, **mix):
    clips = [
        {"clip": "c001", "in": 1, "until": 0.5},
        {"clip": "c002", "in": 0.5, "until": 1.1},
    ]
    return json.dumps(
        {"clips": clips, "insets": list(insets)} | ({"mix": mix} if mix else {})
    )


def rms(video, start, end):
    raw = run_tool(
        "ffmpeg", "-i", Path(video), "-ac", "1", "-ar", str(RATE), "-f", "f32le"
    )
    samples = np.frombuffer(raw, np.float32)[int(start * RATE) : int(end * RATE)]
    return float(np.sqrt(np.mean(samples**2)))


def test_a_tone_inset_over_silent_shots_is_heard_only_for_its_frames(
    folder, home, monkeypatch
):
    build_two_shots(folder, monkeypatch)
    quiet_song(folder)
    pmag("build", plan_with_insets(TONE_INSET | {"sound": 0}))
    video = pmag("render", "--draft")["files"][0]
    assert rms(video, 0.02, 0.15) < 0.002
    assert rms(video, 0.27, 0.53) > 0.03
    assert rms(video, 0.7, 1.05) < 0.002


def test_a_frozen_inset_is_silent(folder, home, monkeypatch):
    build_two_shots(folder, monkeypatch)
    quiet_song(folder)
    pmag("build", plan_with_insets(TONE_INSET | {"sound": 0, "freeze": True}))
    video = pmag("render", "--draft")["files"][0]
    assert rms(video, 0.27, 0.53) < 0.002


def test_inset_sound_is_part_of_the_key_that_ducks_the_song(folder, home, monkeypatch):
    build_two_shots(folder, monkeypatch)
    sine_song(folder)
    pmag("set", "song.fade_out=0")
    loud = TONE_INSET | {"from": 0.7, "to": 1.1, "sound": 0}
    pmag("build", plan_with_insets(loud))
    plain = pmag("render", "--draft")["files"][0]
    pmag("build", plan_with_insets(loud, duck=DUCK))
    ducked = pmag("render", "--draft")["files"][0]
    assert song_level(ducked, 0.05, 0.4) == pytest.approx(
        song_level(plain, 0.05, 0.4), rel=0.1
    )
    assert song_level(ducked, 0.85, 1.05) < 0.5 * song_level(plain, 0.85, 1.05)


def inset_reel(folder, spans, length):
    files = {file.id: file for file in scanned(folder).files}
    song = folder.artifacts / "audio/song.flac"
    return mix.Reel(folder, song, files, spans, length, 30)


def test_two_insets_and_a_shot_are_heard_at_once(folder, home, monkeypatch):
    build_two_shots(folder, monkeypatch)
    each = [
        TONE_INSET | {"sound": 0, "box": {"x": x, "width": 0.4, "height": 0.4}}
        for x in (0.25, 0.75)
    ]
    plan = json.loads(plan_with_insets(*each))
    plan["clips"][1]["sound"] = 0
    pmag("build", json.dumps(plan))
    found = load_revision(folder)
    reel = inset_reel(folder, [(0, 0.5), (0.5, 1.1)], 1.1)
    voices = mix.voices(found, reel, [])
    assert len(voices.each) == 4
    assert len(voices.keys) == 3


def test_a_cut_without_inset_sound_keeps_the_names_it_had(folder, home, monkeypatch):
    build_two_shots(folder, monkeypatch)
    pmag("build", plan_with_insets(TONE_INSET))
    [shown] = load_revision(folder).fingerprinted()["insets"]
    assert not {"sound", "clean", "low_cut", "voices"} & shown.keys()


def test_low_cut_is_kept_in_the_printed_edit_of_a_shot_and_an_inset(
    folder, home, monkeypatch
):
    build_two_shots(folder, monkeypatch)
    plan = json.loads(plan_with_insets(TONE_INSET | {"sound": 0, "low_cut": 120}))
    plan["clips"][1] |= {"sound": 0, "low_cut": 90}
    pmag("build", json.dumps(plan))
    shown = pmag("build")
    assert shown["clips"][1]["low_cut"] == 90
    assert shown["insets"][0]["low_cut"] == 120
    chains = [
        voice.chain
        for voice in mix.voices(
            load_revision(folder), inset_reel(folder, [(0, 0.5), (0.5, 1.1)], 1.1), []
        ).each
    ]
    assert sum("highpass=f=120" in chain for chain in chains) == 1
    assert sum("highpass=f=90" in chain for chain in chains) == 1


def test_voices_needs_its_model_and_is_kept_in_the_edit_of_a_shot_and_an_inset(
    folder, home, monkeypatch
):
    build_two_shots(folder, monkeypatch)
    plan = json.loads(plan_with_insets(TONE_INSET | {"sound": 0, "voices": "out"}))
    plan["clips"][1] |= {"sound": 0, "voices": "only"}
    refused = CliRunner().invoke(app, ["build", json.dumps(plan), "--json"]).stderr
    assert "pmag models fetch stems" in refused
    assert "pmag models fetch sounds" in refused
    for weights in song_stems.weights().values():
        weights.parent.mkdir(parents=True, exist_ok=True)
        weights.touch()
    pmag("build", json.dumps(plan))
    shown = pmag("build")
    assert shown["clips"][1]["voices"] == "only"
    assert shown["insets"][0]["voices"] == "out"
    assert load_revision(folder).fingerprinted()["clips"][1]["voices"] == "only"
    assert "voices" in render.render_inputs(folder, load_revision(folder))
    splitter = FixedShareSplitter()
    monkeypatch.setattr(tools, "run_program", splitter)
    monkeypatch.setattr(yamnet, "MODEL", folder.root / "missing.tflite")
    warnings = []
    reel = inset_reel(folder, [(0, 0.5), (0.5, 1.1)], 1.1)
    heard = mix.voices(load_revision(folder), reel, warnings).each
    assert {model for asked in splitter.asked for model, *_ in asked} == {
        "kim",
        "deepfilter",
    }
    treated = {path.stem for path in folder.state.glob("cache/clip-voices/*.wav")}
    assert len(treated) == 2 and treated <= {voice.hash for voice in heard}
    assert "wasn't checked" in " ".join(warnings)


def test_an_inset_without_sound_adds_no_voice(folder, home, monkeypatch):
    build_two_shots(folder, monkeypatch)
    pmag("build", plan_with_insets(TONE_INSET))
    reel = inset_reel(folder, [(0, 0.5), (0.5, 1.1)], 1.1)
    assert len(mix.voices(load_revision(folder), reel, []).each) == 1


def test_an_inset_at_0_db_differs_from_one_without_sound(folder, home, monkeypatch):
    build_two_shots(folder, monkeypatch)
    pmag("build", plan_with_insets(TONE_INSET))
    silent = load_revision(folder).fingerprinted()
    pmag("build", plan_with_insets(TONE_INSET | {"sound": 0}))
    unity = load_revision(folder).fingerprinted()
    assert unity["insets"][0]["sound"] == 0
    assert unity != silent


def test_a_cut_short_reversed_inset_plays_the_sound_of_its_picture(
    folder, home, monkeypatch
):
    build_two_shots(folder, monkeypatch)
    reversed_inset = TONE_INSET | {"sound": 0, "reverse": True, "from": 0.8, "to": 1.4}
    long = [
        {"clip": "c001", "in": 1, "until": 0.5},
        {"clip": "c002", "in": 0.5, "until": 1.5},
    ]
    pmag("build", json.dumps({"clips": long, "insets": [reversed_inset]}))
    whole = mix.voices(
        load_revision(folder), inset_reel(folder, [(0, 0.5), (0.5, 1.5)], 1.4), []
    )
    pmag("build", json.dumps({"clips": [long[0], long[1] | {"until": 1.1}]}))
    shortened = mix.voices(
        load_revision(folder), inset_reel(folder, [(0, 0.5), (0.5, 1.1)], 1.1), []
    )
    assert shortened.each[-1].inputs == whole.each[-1].inputs
    assert shortened.each[-1].chain == whole.each[-1].chain


def test_a_draft_warns_of_an_uncleared_sound_and_gives_the_credit_of_a_by_sound(
    folder, home, monkeypatch, tmp_path
):
    build_two_shots(folder, monkeypatch)
    quiet_song(folder)
    credit = "Blip by Ann, CC BY 4.0, https://example.org/blip"
    pmag(
        "sounds",
        "add",
        tone(tmp_path / "blip.wav"),
        "--licence",
        "by",
        "--credit",
        credit,
    )
    pmag("sounds", "add", tone(tmp_path / "guide.wav"), "--not-cleared")
    pmag("sounds", "add", tone(tmp_path / "plain.wav"))
    uses = [{"sound": name, "at": 0.2} for name in ["blip", "guide", "plain", "blip"]]
    pmag("build", json.dumps({"sounds": uses}))
    drafted = pmag("render", "--draft")
    assert drafted["credits"] == [credit]
    [warning] = [line for line in drafted["warnings"] if "cleared" in line]
    assert warning.startswith("guide is reference only")
    assert "fine for drafts, not for posting" in warning
    assert "Fix: swap it for a cleared sound" in warning


def test_measuring_the_loudness_of_the_mix_may_be_slow(tmp_path, monkeypatch):
    calls = []

    def fake(*args, **options):
        calls.append(options)
        return b"lavfi.r128.I=-14.0"

    monkeypatch.setattr(loudness, "run_tool", fake)
    voices = mix.Voices([mix.Voice(["-i", tmp_path / "song.flac"], [], "song")])
    mix.loudness(voices, 8, -14)
    assert [options.get("while_working") for options in calls] == [True]


def sound_shot(**fields):
    return {"clip": "c002", "in": 0.5, "until": 1.1, "sound": 0} | fields


def silent_shot(until, start=1):
    return {"clip": "c001", "in": start, "until": until}


def test_the_sound_of_a_shot_is_heard_before_and_after_its_picture(
    folder, home, monkeypatch
):
    build_two_shots(folder, monkeypatch)
    quiet_song(folder)
    heard = sound_shot(sound_before=0.3, sound_after=0.2)
    clips = [silent_shot(0.5), heard, silent_shot(1.6)]
    pmag("build", json.dumps({"clips": clips}))
    video = pmag("render", "--draft")["files"][0]
    assert rms(video, 0.02, 0.15) < 0.002
    assert rms(video, 0.25, 0.45) > 0.03
    assert rms(video, 1.15, 1.27) > 0.03
    assert rms(video, 1.38, 1.55) < 0.002


def test_the_song_is_ducked_while_a_sound_leads_its_picture(folder, home, monkeypatch):
    build_two_shots(folder, monkeypatch)
    sine_song(folder)
    pmag("set", "song.fade_out=0")

    def song_in_the_lead(**fields):
        clips = [silent_shot(0.7), sound_shot(until=1.3, **fields)]
        pmag("build", json.dumps({"clips": clips, "mix": {"duck": DUCK}}))
        return song_level(pmag("render", "--draft")["files"][0], 0.45, 0.65)

    assert song_in_the_lead(sound_before=0.4) < 0.5 * song_in_the_lead()


def splitter_that_hears_no_voice_to_take_out_and_only_voice_to_keep(monkeypatch):
    for model in ["kim", "deepfilter"]:
        path = song_stems.weights()[model]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    def split(command, **_):
        def load(model, weights):
            share = {"kim": 0, "deepfilter": 1}[model]
            return lambda sound: {"voice": sound * share}

        stems_torch.split(Path(command[-1]), load)

    monkeypatch.setattr(tools, "run_program", split)
    monkeypatch.setattr(clip_voices, "chosen_classifier", SpeechByLevel)


BEEP_AT_2_SECONDS = "if(between(t,2,2.1),sin(2*PI*1000*t),0)"


def footage_with_sound(folder, sound, sound_from=0, sound_until=4):
    source = f"aevalsrc='{sound}':s=48000:d={sound_until - sound_from}"
    ffmpeg(
        *("-f", "lavfi", "-i", "color=s=64x36:r=30:d=4"),
        *("-itsoffset", str(sound_from), "-f", "lavfi", "-i", source),
        *("-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", folder / "x.mov"),
    )


def heard_alone(folder, reel_span=(2, None), **facts):
    facts = {"in": 1.5, "out": 2.8} | facts
    folder = open_folder(folder)
    scan(folder)
    [file] = scanned(folder).files
    clip = Clip(slot=3, shot="s", file=file.id, sound=0, why="", **facts)
    start = reel_span[0]
    end = reel_span[1] or start + clip.length
    reel = mix.Reel(folder, folder.root, {file.id: file}, [(start, end)], 6, 30)
    warnings = []
    [voice] = mix.clip_voices(SimpleNamespace(clips=[clip]), reel, warnings).each
    raw = run_tool(
        "ffmpeg",
        *voice.inputs,
        *("-filter_complex", f"[0:a]{','.join([*voice.chain, mix.STEREO])}[out]"),
        *("-map", "[out]", "-ac", "1", "-ar", str(RATE), "-f", "f32le"),
    )
    return np.frombuffer(raw, np.float32).astype(np.float64), warnings


def heard_centre(samples):
    energy = samples**2
    return float(np.sum(energy * np.arange(len(energy))) / np.sum(energy)) / RATE


@pytest.mark.parametrize(
    ("speed", "reverse", "beep_in_the_reel"),
    [(1, False, 2.55), (0.5, False, 3.1), (1, True, 2.75), (0.5, True, 3.5)],
)
def test_a_sound_stays_in_sync_with_its_picture(
    tmp_path, home, monkeypatch, speed, reverse, beep_in_the_reel
):
    splitter_that_hears_no_voice_to_take_out_and_only_voice_to_keep(monkeypatch)
    footage_with_sound(tmp_path, BEEP_AT_2_SECONDS)
    facts = {"speed": speed, "reverse": reverse}
    plain, _ = heard_alone(tmp_path, **facts)
    wider, warnings = heard_alone(tmp_path, sound_before=0.4, sound_after=0.6, **facts)
    assert warnings == []
    assert heard_centre(plain) == pytest.approx(beep_in_the_reel, abs=0.02)
    assert heard_centre(wider) == pytest.approx(heard_centre(plain), abs=0.005)
    assert len(wider) - len(plain) == pytest.approx(0.6 * RATE, abs=0.02 * RATE)
    for voices in ["out", "only"]:
        split, _ = heard_alone(
            tmp_path, sound_before=0.4, sound_after=0.6, voices=voices, **facts
        )
        assert len(split) == len(wider)
        assert heard_centre(split) == pytest.approx(heard_centre(wider), abs=0.005)
        assert np.sum(split**2) == pytest.approx(np.sum(wider**2), rel=0.05)


@pytest.mark.parametrize(
    ("sound", "facts", "edges", "beep_in_the_reel"),
    [
        pytest.param(
            {"sound": "if(between(t,1.5,1.6),sin(2*PI*1000*t),0)", "sound_from": 0.5},
            {"in": 0.8},
            {"sound_before": 0.6},
            3.25,
            id="sound starts late",
        ),
        pytest.param(
            {"sound": BEEP_AT_2_SECONDS, "sound_until": 3},
            {"reverse": True},
            {"sound_before": 0.6},
            2.75,
            id="sound ends early, reversed",
        ),
    ],
)
def test_a_sound_stays_in_sync_where_the_file_has_no_sound_for_part_of_the_picture(
    tmp_path, sound, facts, edges, beep_in_the_reel
):
    footage_with_sound(tmp_path, **sound)
    plain, _ = heard_alone(tmp_path, **facts)
    wider, warnings = heard_alone(tmp_path, **facts, **edges)
    assert warnings == []
    assert heard_centre(plain) == pytest.approx(beep_in_the_reel, abs=0.02)
    assert heard_centre(wider) == pytest.approx(beep_in_the_reel, abs=0.02)


@pytest.mark.parametrize(
    ("facts", "reel_span", "cut_short"),
    [
        pytest.param(
            {"in": 0.2, "sound_before": 1},
            (2, None),
            ["sound_before is cut from 1 to 0.20 s"],
            id="footage before",
        ),
        pytest.param(
            {"out": 3.7, "sound_after": 1},
            (2, None),
            ["sound_after is cut from 1 to 0.30 s"],
            id="footage after",
        ),
        pytest.param(
            {"sound_before": 1},
            (0.25, None),
            ["sound_before is cut from 1 to 0.25 s"],
            id="reel start",
        ),
        pytest.param(
            {"sound_after": 1},
            (4.5, 5.8),
            ["sound_after is cut from 1 to 0.20 s"],
            id="reel end",
        ),
        pytest.param({"sound_before": 0.53}, (0.5, None), [], id="within a frame"),
        pytest.param(
            {"sound_before": 0.55},
            (0.5, None),
            ["sound_before is cut from 0.55 to 0.50 s"],
            id="just over a frame",
        ),
    ],
)
def test_a_sound_is_kept_within_its_file_and_the_reel(
    tmp_path, facts, reel_span, cut_short
):
    footage_with_sound(tmp_path, BEEP_AT_2_SECONDS)
    samples, warnings = heard_alone(tmp_path, reel_span, **facts)
    assert [text.partition(",")[0] for text in warnings] == [
        f"Clip 3: {each}" for each in cut_short
    ]
    start = facts.get("in", 1.5)
    assert heard_centre(samples) == pytest.approx(reel_span[0] + 2.05 - start, abs=0.02)


def test_the_sound_of_a_shot_fades_at_the_ends_of_what_is_heard(tmp_path):
    footage_with_sound(tmp_path, "sin(2*PI*1000*t)")

    def levels(**fades):
        samples, _ = heard_alone(tmp_path, sound_before=0.5, sound_after=0.2, **fades)

        def rms_at(start):
            window = samples[int(start * RATE) : int((start + 0.05) * RATE)]
            return float(np.sqrt(np.mean(window**2)))

        return [rms_at(1.5), rms_at(2.4), rms_at(3.45)]

    first, middle, last = levels()
    faded_first, faded_middle, faded_last = levels(
        sound_fade_in=0.4, sound_fade_out=0.4
    )
    assert faded_first < 0.2 * first
    assert faded_middle == pytest.approx(middle, rel=0.05)
    assert faded_last < 0.2 * last
    longer_than_heard = levels(sound_fade_in=9)
    assert longer_than_heard[1] == pytest.approx(middle * 0.925 / 2, rel=0.1)


@pytest.mark.parametrize(
    ("clips", "refused"),
    [
        pytest.param(
            [silent_shot(0.5), {"clip": "c002", "in": 0.5, "until": 1.1, name: 0.1}],
            f"Shot 2: {name} needs sound. Fix: set sound, or leave out {name}",
            id=name,
        )
        for name in (
            "sound_before",
            "sound_after",
            "sound_fade_in",
            "sound_fade_out",
        )
    ]
    + [
        pytest.param(
            [silent_shot(0.5), sound_shot(**{"in": 0.1}, sound_before=0.3)],
            "Shot 2: sound_before can be at most 0.10 s, because the clip has no more "
            "footage there. Fix: a shorter sound_before, or leave it out",
            id="footage before",
        ),
        pytest.param(
            [sound_shot(until=0.6, sound_before=0.3), silent_shot(1.1)],
            "Shot 1: sound_before can be at most 0.00 s, because the reel starts there",
            id="reel start",
        ),
        pytest.param(
            [silent_shot(0.5), sound_shot(sound_after=0.1)],
            "Shot 2: sound_after can be at most 0.00 s, because the reel ends there",
            id="reel end",
        ),
        pytest.param(
            [sound_shot(**{"in": 0.1}, until=0.6, reverse=True, sound_after=0.3)]
            + [silent_shot(1.1)],
            "Shot 1: sound_after can be at most 0.10 s, because the clip has no more "
            "footage there",
            id="reversed, footage after",
        ),
        pytest.param(
            [silent_shot(0.5), sound_shot(**{"in": 0.1}, speed=0.5, sound_before=0.3)],
            "Shot 2: sound_before can be at most 0.20 s",
            id="slowed",
        ),
    ],
)
def test_build_refuses_a_sound_it_cannot_play(
    folder, home, monkeypatch, clips, refused
):
    build_two_shots(folder, monkeypatch)
    result = CliRunner().invoke(app, ["build", json.dumps({"clips": clips})])
    assert refused in result.stderr


@pytest.mark.parametrize(
    ("way", "name"),
    [({}, "sound_after"), ({"reverse": True}, "sound_before")],
)
def test_build_refuses_a_sound_past_the_end_of_its_clip(
    folder, home, monkeypatch, way, name
):
    build_two_shots(folder, monkeypatch)
    clip = next(file.id for file in scanned(folder).files if file.clip == "c002")
    start = round(load_shots(folder).lengths[clip] - 0.7, 6)
    shot = sound_shot(**{"in": start, name: 0.3}, **way)
    clips = [silent_shot(0.5), shot, silent_shot(1.6)]
    result = CliRunner().invoke(app, ["build", json.dumps({"clips": clips})])
    assert f"Shot 2: {name} can be at most 0.10 s, because the clip" in result.stderr


def test_build_takes_a_sound_that_just_fits(folder, home, monkeypatch):
    build_two_shots(folder, monkeypatch)
    fits = sound_shot(**{"in": 0.1}, sound_before=0.1)
    pmag("build", json.dumps({"clips": [silent_shot(0.5), fits]}))


def test_the_edges_of_a_shots_sound_are_printed_and_kept(folder, home, monkeypatch):
    build_two_shots(folder, monkeypatch)
    assert not any(
        name.startswith("sound")
        for clip in load_revision(folder).fingerprinted()["clips"]
        for name in clip
    )
    edges = {
        "sound_before": 0.3,
        "sound_after": 0.2,
        "sound_fade_in": 0.1,
        "sound_fade_out": 0.15,
    }
    clips = [silent_shot(0.5), sound_shot(**edges), silent_shot(1.6)]
    built = pmag("build", json.dumps({"clips": clips}))
    shown = pmag("build")
    assert edges.items() <= shown["clips"][1].items()
    assert not edges.keys() & shown["clips"][0].keys()
    assert pmag("build", json.dumps(shown))["revision"] == built["revision"]
    assert edges.items() <= load_revision(folder).fingerprinted()["clips"][1].items()
    assert pmag("status")["sounds"] == [
        "clip 2: 0 dB",
        "clip 2: sound starts 0.3 s before the picture",
        "clip 2: sound carries on 0.2 s after the picture",
        "clip 2: sound fades in over 0.1 s",
        "clip 2: sound fades out over 0.15 s",
    ]
    without = [silent_shot(0.5), sound_shot(), silent_shot(1.6)]
    [warning] = pmag("build", json.dumps({"clips": without}))["warnings"]
    assert warning.startswith(
        "Shot 2 loses its sound_before, sound_after, sound_fade_in and sound_fade_out."
    )


def test_a_moved_shot_whose_sound_no_longer_fits_is_cut_short_with_a_warning(
    folder, home, monkeypatch
):
    build_two_shots(folder, monkeypatch)
    quiet_song(folder)
    clips = [silent_shot(0.5), sound_shot(sound_before=0.3)]
    pmag("build", json.dumps({"clips": clips}))
    pmag("edit", "move", 2, "--to", 1)
    [warning] = [
        line for line in pmag("render", "--draft")["warnings"] if "sound_" in line
    ]
    assert warning.startswith("Clip 1: sound_before is cut from 0.3 to 0.00 s")


def test_a_sound_of_one_beat_fits_a_reel_cut_on_beats(folder, home, monkeypatch):
    build_two_shots(folder, monkeypatch)
    quiet_song(folder)
    beat = 60 / 128
    beats = [index * beat for index in range(6)]
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: (beats, [0]))
    pmag("song", str(folder.artifacts / "audio/song.flac"))
    heard = sound_shot(until="3b", sound_before="1 beat", sound_after="1 beat")
    clips = [silent_shot("1b"), heard, silent_shot("4b")]
    built = pmag("build", json.dumps({"clips": clips}))
    assert built["cuts"][0] < beat
    assert built["cuts"][2] - built["cuts"][1] < beat


@pytest.mark.parametrize(("others", "tail"), [(0, 0), (0, 0.5), (1, 0)])
def test_a_clip_is_heard_on_the_track_beside_spatial_audio(
    tmp_path, home, monkeypatch, others, tail
):
    splitter_that_hears_no_voice_to_take_out_and_only_voice_to_keep(monkeypatch)
    spatial_clip(tmp_path / "s.mov")
    folder = open_folder(tmp_path)
    scan(folder)
    [file] = scanned(folder).files
    clip = mix.footage_source("Clip 1", folder, file, 0, 1, 0, None, (0, 1.5), [])
    silence = ["-f", "lavfi", "-t", "1.5", "-i", "anullsrc"]
    song = [mix.Voice(silence, ["anull"], "song")] * others
    voices = mix.Voices([*song, *clip.each], tail=tail)
    heard = tmp_path / "heard.wav"
    graph = voices.filters(1.5 + tail, 0)
    ffmpeg(*voices.inputs, *graph, "-map", voices.output(0), heard)
    assert loudest_hertz(heard) == pytest.approx(PLAIN_HERTZ, abs=2)
    mix.footage_source(
        "Clip 1", folder, file, 0, 1, 0, None, (0, 1.5), [], voices="only"
    )
    [kept] = folder.state.glob("cache/clip-voices/*.wav")
    assert loudest_hertz(kept) == pytest.approx(PLAIN_HERTZ, abs=2)


def heard_at(video: str, hertz: int, start: float, end: float) -> float:
    raw = run_tool(
        "ffmpeg", "-i", Path(video), "-ac", "1", "-ar", str(RATE), "-f", "f32le"
    )
    heard = np.frombuffer(raw, np.float32)[int(start * RATE) : int(end * RATE)]
    angle = 2 * np.pi * hertz * np.arange(len(heard)) / RATE
    return float(2 * abs(np.sum(heard * np.exp(-1j * angle))) / len(heard))


def test_a_muffled_song_loses_its_highs_while_the_clip_stays_clear(
    folder, home, monkeypatch
):
    low, high = 200, 3000
    keys = [{"at": 0.3, "value": 1}, {"at": 0.7, "value": 0, "ease": "hold"}]
    build_two_shots(folder, monkeypatch)
    two_tones = f"aevalsrc=0.2*sin(2*PI*{low}*t)+0.2*sin(2*PI*{high}*t):d=3"
    song = folder.artifacts / "audio/song.flac"
    ffmpeg("-y", "-f", "lavfi", "-i", two_tones, "-ac", "2", "-ar", 44100, song)
    pmag("set", "song.fade_out=0")
    clips = [
        {"clip": "c001", "in": 1, "until": 0.5},
        {"clip": "c002", "in": 0.5, "until": 1.1},
    ]
    pmag("build", json.dumps({"clips": clips, "mix": {"song_muffled": keys}}))

    video = pmag("render", "--draft")["files"][0]

    assert heard_at(video, high, 0.05, 0.6) < 0.01 * heard_at(video, high, 0.8, 1.05)
    assert heard_at(video, low, 0.05, 0.6) == pytest.approx(
        heard_at(video, low, 0.8, 1.05), rel=0.1
    )
    assert pmag("status")["sounds"] == ["song muffled: keyed above 500 Hz"]
    cut = load_revision(folder)
    reel = render.draft_reel(folder, cut)
    muffled = [
        "acrossover" in ",".join(voice.chain)
        for voice in mix.voices(cut, reel, []).each
    ]
    assert muffled == [True]
