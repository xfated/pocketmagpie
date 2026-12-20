import json
import subprocess
from pathlib import Path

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
    find_transitions,
    measure,
    pace,
    rhythm,
    text_spans,
)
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


def test_read_text_is_cleaned_and_capped():
    spans = text_spans([["SAY\u202e this\nnow", "x" * 2000]], 0.5)
    assert [span.text for span in spans] == [
        "SAY this now",
        "x" * reference.LONGEST_READ_TEXT,
    ]


def test_a_location_that_crosses_the_cut_is_still_hidden():
    [span] = text_spans([["x" * 286 + "37.774929, -122.419416"]], 0.5)
    assert span.text == reference.HIDDEN_PLACE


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


@pytest.mark.parametrize(
    "setting",
    [
        {"text_every": 0.000001},
        {"pace_seconds": 0.000001},
        {"longest_transition": 1e9},
        {"on_beat": 1e9},
    ],
)
def test_reference_settings_that_would_never_finish_are_refused(setting):
    with pytest.raises(ValueError):
        ReferenceSettings.model_validate(setting)
