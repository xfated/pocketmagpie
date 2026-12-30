import json
import shutil
import tarfile
import threading
import time
import wave
from pathlib import Path

import numpy as np
import pytest
import torch
from typer.testing import CliRunner

from pocketmagpie import cli, download, song_stems
from pocketmagpie.engines import stems_torch
from pocketmagpie.localmodel import ModelList
from pocketmagpie.song_stems import SongSound, Wanted
from pocketmagpie.sound import clip_voices
from pocketmagpie.state import HealthSettings, UserError, file_sha256, open_folder
from pocketmagpie.tools import run_tool

RATE = song_stems.SPLIT_RATE
SHARES = {"voice": 0.3, "drums": 0.2, "bass": 0.1, "other": 0.0}


def install():
    for model in song_stems.SONG_MODELS:
        path = song_stems.weights()[model]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()


class FixedShareSplitter:
    def __init__(self, seconds=0.0):
        self.asked: list[list[tuple[str, int, list[str]]]] = []
        self.seconds = seconds

    def __call__(self, command, **_):
        request = Path(command[-1])
        asked = json.loads(request.read_text())
        self.asked.append(
            [
                (run["model"], cell["number"], sorted(cell["files"]))
                for run in asked["runs"]
                for cell in run["cells"]
            ]
        )
        time.sleep(self.seconds)

        def load(model, weights):
            return lambda sound: {stem: sound * share for stem, share in SHARES.items()}

        stems_torch.split(request, load)


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


@pytest.fixture
def two_songs(tmp_path):
    songs = {}
    for seed, name in enumerate(("one", "two")):
        noise = np.random.default_rng(seed).uniform(-0.5, 0.5, (RATE * 20, 2))
        path = tmp_path / f"{name}.wav"
        with wave.open(str(path), "wb") as out:
            out.setnchannels(2)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes((noise * 32767).astype("<i2").tobytes())
        songs[name] = SongSound(path, f"sha256:{name}")
    return songs


def split(folder, wanted, songs, run):
    return song_stems.split(folder, wanted, songs, HealthSettings(), run)


def decoded(path, tmp_path):
    out = tmp_path.resolve() / f"{path.stem}.f32"
    run_tool(
        *("ffmpeg", "-i", path, "-f", "f32le"), output=out, folder=tmp_path.resolve()
    )
    return np.fromfile(out, np.float32).reshape(-1, 2)


def test_one_song_never_starts_a_model(folder, two_songs):
    install()
    fake = FixedShareSplitter()
    alone = {"one": two_songs["one"]}
    copy = two_songs["two"]._replace(made_from=frozenset({two_songs["one"].sound_hash}))
    for songs in (alone, alone | {"one_cut": copy}):
        with pytest.raises(UserError, match="two or more. Fix:"):
            split(folder, [Wanted("one", "voice", 0, 1)], songs, fake)
    assert not fake.asked


def test_only_cells_that_are_not_kept_are_made(folder, two_songs):
    install()
    fake = FixedShareSplitter()
    wanted = [Wanted("one", "voice", 0, 7)]
    split(folder, wanted, two_songs, fake)
    split(folder, wanted, two_songs, fake)
    assert fake.asked == [[("kim", 0, ["voice"]), ("kim", 1, ["voice"])]]
    split(folder, [Wanted("one", "voice", 3, 11)], two_songs, fake)
    assert fake.asked[1:] == [[("kim", 2, ["voice"])]]
    place = song_stems.cache_place(folder, "sha256:one", "kim")
    (place / "voice-00001.wav").write_bytes(b"cut short")
    split(folder, wanted, two_songs, fake)
    assert fake.asked[2:] == [[("kim", 1, ["voice"])]]
    assert not list(place.glob(".partial-*"))
    others = [("sha256:two", "kim"), ("sha256:one", "spleeter")]
    assert place not in [song_stems.cache_place(folder, *each) for each in others]


def test_two_workflows_at_once_split_once(folder, two_songs):
    install()
    fake = FixedShareSplitter(seconds=0.5)
    wanted = [Wanted("two", "drums", 0, 5)]
    threads = [
        threading.Thread(target=split, args=(folder, wanted, two_songs, fake))
        for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(fake.asked) == 1


def test_the_stems_add_up_to_the_song(folder, two_songs, tmp_path):
    install()
    start, end = -1.0, 21.0
    stems = ("voice", "drums", "bass", "rest", "music", "music_without_drums")
    found = split(
        folder,
        [
            *(Wanted("one", stem, start, end) for stem in stems),
            Wanted("two", "music", 9, 11),
        ],
        two_songs,
        FixedShareSplitter(),
    )
    part = {stem: found.samples("one", stem, start, end) for stem in stems}
    whole = decoded(two_songs["one"].path, tmp_path)
    song = np.zeros_like(part["voice"])
    song[RATE : RATE + len(whole)] = whole
    together = part["voice"] + part["drums"] + part["bass"] + part["rest"]
    assert np.abs(together - song).max() < 1e-4
    assert np.abs(part["voice"] - 0.3 * song).max() < 1e-4
    assert np.abs(part["music"] - (song - part["voice"])).max() < 1e-4
    without = song - part["voice"] - part["drums"]
    assert np.abs(part["music_without_drums"] - without).max() < 1e-4
    other = found.samples("two", "music", 9, 11)
    theirs = decoded(two_songs["two"].path, tmp_path)[9 * RATE : 11 * RATE]
    assert np.abs(other - 0.7 * theirs).max() < 1e-4


def test_spleeter_voices_of_whole_songs_keep_no_sound(folder, two_songs):
    install()
    found = song_stems.spleeter_voices(
        two_songs, HealthSettings(), FixedShareSplitter()
    )
    one = found["one"]
    assert np.abs(one.voice - 0.3 * one.song).max() < 1e-4
    assert not (folder.state / "cache/song-stems").exists()


def test_cells_of_both_grids_give_the_sound_back(tmp_path):
    calls = []

    def same(piece):
        calls.append(piece)
        return {"voice": piece}

    for window in stems_torch.WINDOW_SAMPLES.values():
        half = window // 2
        sound = np.random.default_rng(0).uniform(-0.5, 0.5, (half * 2 + 999, 2))
        sound = sound.astype(np.float32)
        calls.clear()
        cells = [
            {"number": n, "files": {"voice": str(tmp_path / f"{window}-{n}.wav")}}
            for n in range(3)
        ]
        stems_torch.make_cells(sound, window, same, cells)
        assert len(calls) == 4
        back = np.concatenate(
            [song_stems._read_cell(tmp_path / f"{window}-{n}.wav") for n in range(3)]
        )
        assert np.abs(back[: len(sound)] - sound).max() < 1e-4
        assert not back[len(sound) :].any()


def test_a_cell_crosses_from_one_window_to_the_next(tmp_path):
    levels = iter((0.25, 0.5))
    cell = tmp_path / "cell.wav"
    stems_torch.make_cells(
        np.zeros((2000, 2), np.float32),
        1000,
        lambda piece: {"voice": piece + next(levels)},
        [{"number": 1, "files": {"voice": str(cell)}}],
    )
    made = song_stems._read_cell(cell)[:, 0]
    assert made[[0, 250, -1]] == pytest.approx([0.25, 0.375, 0.5], abs=1e-3)
    assert np.all(np.diff(made) >= 0)


def test_a_stem_louder_than_full_scale_is_clipped_not_wrapped(tmp_path):
    loud = np.array([[1.5, 1.5], [-1.5, -1.5]], np.float32)
    stems_torch.write_cell(tmp_path / "cell.wav", loud)
    clip_voices._write_wav(str(tmp_path / "kept.wav"), loud.T)
    for name in ("cell.wav", "kept.wav"):
        assert song_stems._read_cell(tmp_path / name) == pytest.approx(
            np.array([[1, -1], [1, -1]]), abs=1e-3
        )


def test_a_sound_survives_the_trip_through_its_spectrum():
    noise = torch.rand(2, 10_001, generator=torch.Generator().manual_seed(0)) - 0.5
    spectrum = stems_torch.deepfilter_spectrum(noise)
    back = stems_torch.sound_of_spectrum(spectrum, noise.shape[-1])
    assert back.shape == noise.shape
    assert (back - noise).abs().max() < 1e-4


def test_the_networks_fit_their_weights():
    assert {
        model: window // 2 for model, window in stems_torch.WINDOW_SAMPLES.items()
    } == song_stems.CELL_FRAMES
    bands = stems_torch.frequency_bands()
    assert len(bands) == 60
    assert set(np.concatenate(bands)) == set(range(1025))
    shapes = stems_torch.spleeter_shapes().values()
    assert sum(int(np.prod(shape)) * 4 for shape in shapes) == 157_228_144


def test_missing_models_and_no_project_say_their_fix(folder, two_songs):
    wanted = [Wanted("one", "voice", 0, 1)]
    with pytest.raises(UserError, match="pmag models fetch stems"):
        split(folder, wanted, two_songs, FixedShareSplitter())
    with pytest.raises(UserError, match="pmag models fetch sounds"):
        song_stems.voice_of_part(
            *(folder, two_songs["one"].path, 0, "clip", "deepfilter", 0, 1),
            HealthSettings(),
        )
    install()
    with pytest.raises(UserError, match="pmag open"):
        split(None, wanted, two_songs, FixedShareSplitter())


def stand_in_downloads(monkeypatch, tmp_path):
    released = tmp_path / "released"
    released.mkdir()
    (released / song_stems.KIM_FILE).write_bytes(b"kim")
    (released / song_stems.SPLEETER_FILE).write_bytes(b"spleeter")
    (released / "model.meta").write_bytes(b"not wanted")
    with tarfile.open(released / "4stems.tar.gz", "w:gz") as packed:
        for name in (song_stems.SPLEETER_FILE, "model.meta"):
            packed.add(released / name, name)
    pinned = {path.name: file_sha256(path) for path in released.iterdir()}
    listed = ModelList(
        repo="someone/kim",
        revision="abc",
        files={song_stems.KIM_FILE: pinned[song_stems.KIM_FILE]},
    )
    monkeypatch.setattr(song_stems, "model_list", lambda: listed)
    monkeypatch.setattr(song_stems, "SPLEETER_ARCHIVE_SHA256", pinned["4stems.tar.gz"])
    monkeypatch.setattr(
        song_stems,
        "SPLEETER_ARCHIVE_BYTES",
        (released / "4stems.tar.gz").stat().st_size,
    )
    monkeypatch.setattr(song_stems, "SPLEETER_SHA256", pinned[song_stems.SPLEETER_FILE])

    def download_stand_in(url, target, longest=None):
        shutil.copy(released / url.rsplit("/", 1)[1], target)

    monkeypatch.setattr(download, "download", download_stand_in)


def test_fetching_keeps_one_file_of_the_archive(monkeypatch, tmp_path):
    stand_in_downloads(monkeypatch, tmp_path)
    result = CliRunner().invoke(cli.app, ["models", "fetch", "stems"])
    assert result.exit_code == 0, result.stderr
    kept = song_stems.weights()["kim"].parent.iterdir()
    assert sorted(path.name for path in kept) == sorted(
        [song_stems.KIM_FILE, song_stems.SPLEETER_FILE]
    )
    assert song_stems.models_ready()
    monkeypatch.setattr(download, "download", pytest.fail)
    song_stems.fetch_models()


@pytest.mark.parametrize("wrong", ["SPLEETER_ARCHIVE_SHA256", "SPLEETER_SHA256"])
def test_a_file_that_is_not_the_pinned_one_is_not_kept(monkeypatch, tmp_path, wrong):
    stand_in_downloads(monkeypatch, tmp_path)
    monkeypatch.setattr(song_stems, wrong, "0" * 64)
    with pytest.raises(UserError, match="not kept. Fix:"):
        song_stems.fetch_models()
    assert not song_stems.weights()["spleeter"].exists()
