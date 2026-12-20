import json
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie import reference
from pocketmagpie.captions import Segment
from pocketmagpie.cli import app
from pocketmagpie.reference import (
    Look,
    ReferenceShot,
    Transition,
    find_onsets,
    find_transitions,
    heard_sounds,
    measure,
    pace,
    rhythm,
    shots_between,
    text_spans,
)
from pocketmagpie.song import RATE
from pocketmagpie.state import ReferenceSettings, open_folder
from pocketmagpie.tools import find_tool

FIXTURES = Path(__file__).parent / "synthetic"
FPS = 30
PLAIN = Look(light=0, contrast=0, saturation=0, warmth=0)


def texture(seed: int, tint: tuple[float, float, float], shift: int = 0) -> np.ndarray:
    grain = np.random.default_rng(seed).integers(40, 215, (9, 40), np.uint8)
    wall = np.kron(grain, np.ones((6, 6), np.uint8))[:, shift : shift + 96]
    return (np.stack([wall] * 3, -1) * np.array(tint)).astype(np.uint8)


def shot(
    seed: int, tint: tuple[float, float, float], frames: int, every: int = 4
) -> list[np.ndarray]:
    return [texture(seed, tint, shift=n // every) for n in range(frames)]


def found(pictures: list[np.ndarray]) -> list[tuple[str, float, float]]:
    made = find_transitions(measure(np.stack(pictures)), FPS, ReferenceSettings())
    return [(each.kind, each.start, each.end) for each in made]


WARM, COOL, GREEN = (1, 0.7, 0.4), (0.4, 0.7, 1), (0.5, 1, 0.5)


def test_cuts_mixes_dips_and_flashes_are_told_apart():
    a, d, e = shot(1, WARM, 20), shot(4, WARM, 20), shot(5, COOL, 20)
    b, c = shot(2, COOL, 40, every=20), shot(3, GREEN, 40, every=20)
    mix = [
        ((1 - (k + 1) / 11) * b[30 + k] + (k + 1) / 11 * c[k]).astype(np.uint8)
        for k in range(10)
    ]
    dip = [(c[-1] * level).astype(np.uint8) for level in (0.5, 0.2, 0, 0, 0.2, 0.5)]
    flash = [np.full_like(a[0], 255)] * 2
    pictures = [*a, *b[:30], *mix, *c[10:], *dip, *d, *flash, *e]
    [cut, mix_, dip_, flash_] = found(pictures)
    assert cut == ("cut", 0.667, 0.667)
    assert mix_[0] == "mix" and 1.6 <= mix_[1] < mix_[2] <= 2.0
    assert dip_ == ("dip", 3.0, 3.2)
    assert flash_ == ("flash", 3.867, 3.933)


def test_a_pan_or_a_flash_inside_one_shot_is_no_transition():
    panned = shot(1, WARM, 60, every=1)
    lit = [(frame * 1.6).clip(0, 255).astype(np.uint8) for frame in panned[30:32]]
    assert found(panned) == []
    assert found([*panned[:30], *lit, *panned[32:]]) == []


def test_a_cut_between_shots_of_the_same_colours_is_found():
    assert found([*shot(1, WARM, 20), *shot(2, WARM, 20)]) == [("cut", 0.667, 0.667)]


def test_a_cut_between_still_pictures_is_found():
    for second in (COOL, WARM):
        stills = [texture(1, WARM)] * 20 + [texture(2, second)] * 20
        assert found(stills) == [("cut", 0.667, 0.667)]


def tile_steps(switch_frames: list[int], total: int = 12) -> list[np.ndarray]:
    before, after = texture(1, WARM), texture(2, COOL)
    steps = []
    for frame in range(total):
        picture = before.copy()
        for tile, switched_at in enumerate(switch_frames):
            top, left = tile // 3 * 18, tile % 3 * 32
            if switched_at <= frame:
                picture[top : top + 18, left : left + 32] = after[
                    top : top + 18, left : left + 32
                ]
        steps.append(picture)
    return steps


def test_tiles_that_switch_in_a_random_order_are_one_tile_change():
    order = np.random.default_rng(3).permutation(9).tolist()
    pictures = [
        *[texture(1, WARM)] * 20,
        *tile_steps(order, 12),
        *[texture(2, COOL)] * 20,
    ]
    [(kind, start, end)] = found(pictures)
    assert kind == "tiles"
    assert start == pytest.approx((20 + min(order)) / FPS, abs=0.001)
    assert end == pytest.approx((20 + max(order)) / FPS, abs=0.001)


def test_a_wipe_across_the_picture_is_one_wipe():
    before, after = texture(1, WARM), texture(2, COOL)
    steps = []
    for frame in range(10):
        picture = before.copy()
        edge = 96 * (frame + 1) // 10
        picture[:, :edge] = after[:, :edge]
        steps.append(picture)
    [(kind, start, end)] = found([*[before] * 20, *steps, *[after] * 20])
    assert kind == "wipe"
    assert 20 / FPS <= start < end <= 30 / FPS


def zoom_blur(picture: np.ndarray, strength: float) -> np.ndarray:
    height, width = picture.shape[:2]
    scaled = []
    for step in np.linspace(1.0, 1 + strength, 5):
        big = cv2.resize(picture, None, fx=step, fy=step)
        top, left = (big.shape[0] - height) // 2, (big.shape[1] - width) // 2
        scaled.append(big[top : top + height, left : left + width].astype(float))
    return np.mean(scaled, axis=0).astype(np.uint8)


def side_blur(picture: np.ndarray, strength: float) -> np.ndarray:
    return cv2.blur(picture, (15, 1))


@pytest.mark.parametrize(("blur", "kind"), [(zoom_blur, "zoom"), (side_blur, "whip")])
def test_a_cut_hidden_in_heavy_blur_is_a_zoom_or_a_whip(blur, kind):
    before, after = shot(1, WARM, 40, every=1000), shot(2, COOL, 40, every=1000)
    blurred = [
        blur(before[-1], 0.4),
        blur(before[-1], 0.4),
        blur(after[0], 0.4),
        blur(after[0], 0.4),
    ]
    [(found_kind, start, end)] = found([*before, *blurred, *after])
    assert found_kind == kind
    assert start == pytest.approx(40 / FPS, abs=0.001)
    assert end == pytest.approx(44 / FPS, abs=0.001)


def cut_out_of(pictures: list[np.ndarray]):
    return shots_between([], len(pictures) / FPS, np.stack(pictures), FPS)[0].cut_out


def test_a_flat_colour_behind_an_irregular_subject_is_a_cut_out():
    picture = np.full((54, 96, 3), (200, 30, 30), np.uint8)
    mask = np.zeros((54, 96), np.uint8)
    cv2.circle(mask, (30, 20), 12, 1, -1)
    cv2.fillPoly(mask, [np.array([[36, 30], [75, 52], [20, 52]])], 1)
    picture[mask == 1] = texture(7, (1, 1, 1))[mask == 1]
    found_cut_out = cut_out_of([picture] * 5)
    assert found_cut_out is not None
    assert found_cut_out.colour == "#c81e1e"
    assert 0.3 <= found_cut_out.flat <= 0.9
    assert (found_cut_out.start, found_cut_out.end) == (
        0,
        pytest.approx(5 / FPS, abs=0.001),
    )


def test_boxes_on_black_and_plain_texture_are_no_cut_out():
    grid = np.zeros((54, 96, 3), np.uint8)
    for row in range(3):
        for column in range(3):
            top, left = 3 + row * 18, 4 + column * 32
            grid[top : top + 12, left : left + 24] = texture(5, (1, 1, 1))[
                top : top + 12, left : left + 24
            ]
    assert cut_out_of([grid] * 5) is None
    assert cut_out_of(shot(1, WARM, 5)) is None


def quiet() -> np.ndarray:
    return np.zeros(8 * RATE, np.float32)


def place(samples: np.ndarray, at: float, sound: np.ndarray) -> None:
    first = round(at * RATE)
    samples[first : first + len(sound)] += sound[: len(samples) - first]


def band_noise(seconds: float, low: float, high: float, seed: int) -> np.ndarray:
    spectrum = np.fft.rfft(
        np.random.default_rng(seed).normal(size=round(seconds * RATE))
    )
    freqs = np.fft.rfftfreq(round(seconds * RATE), 1 / RATE)
    spectrum[(freqs < low) | (freqs > high)] = 0
    heard = np.fft.irfft(spectrum)
    return (heard / np.abs(heard).max()).astype(np.float32)


def thump(seconds: float, pitch: float) -> np.ndarray:
    times = np.arange(round(seconds * RATE)) / RATE
    return (np.sin(2 * np.pi * pitch * times) * np.exp(-times * 60)).astype(np.float32)


@pytest.fixture
def song():
    samples = quiet()
    for beat in np.arange(0.5, 8, 0.5):
        place(samples, beat, thump(0.15, 55) * 0.8)
    place(samples, 2.27, band_noise(0.03, 5000, 9000, 1) * 0.6)
    place(samples, 3.27, band_noise(0.03, 5000, 9000, 2) * 0.6)
    place(samples, 5.2, thump(0.2, 70))
    swell = band_noise(0.25, 800, 3000, 3) * np.linspace(0, 0.8, round(0.25 * RATE))
    place(samples, 6.8, swell.astype(np.float32))
    return samples


def test_onsets_are_found_with_their_band_and_how_long_they_swell(song):
    onsets = {round(each.at, 1): each for each in find_onsets(song)}
    assert [onsets[at].band for at in (2.3, 3.3, 5.2)] == ["high", "high", "low"]
    assert onsets[6.8].band == "mid" and onsets[6.8].rise >= 0.12
    assert all(onsets[at].rise < 0.12 for at in (2.3, 3.3, 5.2))


def test_sounds_off_the_beat_that_line_up_with_a_change_get_a_role(song):
    shots = [
        a_shot(1, 0, 1.0, "cut"),
        a_shot(2, 1.0, 3.3, "cut"),
        a_shot(3, 3.3, 5.22, "cut"),
        a_shot(4, 5.22, 7.05, "cut"),
        a_shot(5, 7.05, 8, None),
    ]
    beats = [round(n * 0.5, 3) for n in range(1, 16)]
    heard = heard_sounds(find_onsets(song), shots, beats, ReferenceSettings())
    assert [(h.role, h.shot, h.change) for h in heard] == [
        ("tick", 3, "cut"),
        ("hit", 4, "cut"),
        ("whoosh", 5, "cut"),
    ]
    assert heard[0].from_beat == pytest.approx(-0.23, abs=0.05)
    assert [
        h.shot
        for h in heard_sounds(find_onsets(song), shots, None, ReferenceSettings())
    ][:1] == [2]


def a_shot(number: int, start: float, end: float, then: str | None) -> ReferenceShot:
    into = then and Transition(kind=then, start=end, end=end, sure=1)
    return ReferenceShot(
        shot=number,
        start=start,
        end=end,
        length=end - start,
        look=PLAIN,
        then=into or None,
    )


SHOTS = [
    a_shot(1, 0, 4, "cut"),
    a_shot(2, 4, 4.5, "cut"),
    a_shot(3, 4.5, 5, "cut"),
    a_shot(4, 5, 7, None),
]


def test_the_pace_counts_cuts_and_averages_shots_in_each_part():
    parts = pace(SHOTS, 7, 5)
    assert [(p.start, p.end, p.cuts, p.average_shot) for p in parts] == [
        (0, 5, 2, pytest.approx(1.667, abs=0.001)),
        (5, 7, 1, 2),
    ]


def test_each_cut_is_measured_from_the_nearest_beat():
    found = rhythm(SHOTS, [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.1], 0.07)
    assert found is not None
    assert found.tempo == 120
    assert [(c.shot, c.at, c.from_beat, c.on_beat) for c in found.cuts] == [
        (2, 4, 0, True),
        (3, 4.5, 0, True),
        (4, 5, -0.1, False),
    ]
    assert found.on_beat == 0.67
    assert rhythm(SHOTS, [1.0], 0.07) is None


def test_text_is_kept_while_it_shows_and_a_location_is_hidden():
    seen = [["HELLO"], ["HELLO", "1.2345, 103.8765"], [], ["HELLO"]]
    spans = text_spans(seen, 0.5)
    assert [(s.start, s.end, s.text) for s in spans] == [
        (0, 1.0, "HELLO"),
        (0.5, 1.0, reference.HIDDEN_PLACE),
        (1.5, 2.0, "HELLO"),
    ]


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


@pytest.fixture
def reel(tmp_path):
    made = tmp_path / "My Reel.mov"
    tags = ["-metadata", "location=+12.3456+103.8765/"]
    tags += ["-metadata:s:v", "location=+12.3456+103.8765/"]
    subprocess.run(
        [find_tool("ffmpeg"), "-v", "error", "-i", FIXTURES / "two_scenes.mp4"]
        + ["-f", "lavfi", "-i", "sine=f=440:r=48000:d=6", "-c:v", "copy"]
        + ["-c:a", "aac", *tags, made],
        check=True,
    )
    assert b"12.3456" in made.read_bytes()
    return made


class Fake:
    name = "fake"
    model = Path("/nowhere/model.bin")

    def __init__(self) -> None:
        self.calls = 0

    def check_ready(self):
        pass

    def transcribe(self, audio_source, start, end, language, scratch):
        self.calls += 1
        return [
            Segment(start=1, end=2, text="hi"),
            Segment(start=2, end=3, text="at 1.2345, 103.8765"),
        ]


def pmag(*args):
    return CliRunner().invoke(app, args)


def test_a_reference_is_kept_without_its_location_and_read(folder, reel, monkeypatch):
    heard = Fake()
    beats = []
    monkeypatch.setattr(reference, "chosen_transcriber", lambda: heard)
    monkeypatch.setattr(
        reference, "find_beats", lambda samples: beats.append(1) or ([1, 2, 3], [1])
    )
    assert pmag("reference", "add", str(reel)).output.endswith(
        "Added my_reel. To read it: pmag reference my_reel\n"
    )
    [copy] = (folder.state / "references").iterdir()
    assert b"12.3456" not in copy.read_bytes()
    assert "is used" in pmag("reference", "add", str(reel)).output
    assert "not allowed" in pmag("reference", "add", str(reel), "--name", "add").output
    listed = json.loads(pmag("reference", "--json").output)
    assert listed["references"][0]["name"] == "my_reel"

    for _ in range(2):
        read = json.loads(pmag("reference", "my_reel", "--json").output)
    assert [(s["start"], s["end"]) for s in read["shots"]] == [(0, 3), (3, 6)]
    assert read["shots"][0]["then"]["kind"] == "cut"
    assert read["rhythm"]["cuts"] == [
        {"shot": 2, "at": 3, "from_beat": 0, "on_beat": True}
    ]
    assert [line["text"] for line in read["speech"]] == ["hi", reference.HIDDEN_PLACE]
    assert len(read["loudness"]) == 6
    assert read["stills"] == 2 and Path(read["storyboard"]).is_file()
    assert heard.calls == 1 and beats == [1]
    assert "text" in read["missing"] or read["text"] is not None


def test_only_the_user_adds_a_reference(folder, reel, monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    assert (
        "Only the user adds a reference" in pmag("reference", "add", str(reel)).output
    )
    assert not (folder.state / "references").exists()


def test_an_unknown_reference_is_refused_with_the_names_to_choose_from(folder):
    shown = pmag("reference", "nothing").output
    assert "There is no reference called nothing" in shown and "none yet" in shown
    assert "There is no reference" in pmag("brief", "set", "--reference", "x").output


def test_the_brief_keeps_the_reference_and_what_to_take(folder, reel):
    pmag("reference", "add", str(reel), "--name", "liked")
    pmag("brief", "set", "--reference", "liked", "--from-reference", "its pacing")
    shown = json.loads(pmag("brief", "--json").output)
    assert shown["reference"] == "liked" and shown["from_reference"] == "its pacing"
