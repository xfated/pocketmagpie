import json
import shutil
from pathlib import Path

import pytest
from helpers import cut, make_trip, pmag

from pocketmagpie import captions
from pocketmagpie.assemble import Clip, load_revision
from pocketmagpie.captions import FfmpegWhisper, Segment, make_captions, parse_segments
from pocketmagpie.outings import load_outings
from pocketmagpie.state import Config, UserError, config_path, open_folder

SAMPLE = (
    '{"start":800,"end":1200,"text":" Hello there","language":"en"}\n'
    "\n"
    '{"start":1250,"end":1900,"text":" [Music]","language":"en"}\n'
    '{"start":2000,"end":2500,"text":"a \\"quote\\"","language":"en"}\n'
)


class Fake:
    def __init__(self, heard: dict[str, list[Segment]]):
        self.heard = heard
        self.calls: list[tuple[str, float, float, str | None]] = []

    def transcribe(self, audio_source, start, end, language):
        self.calls.append((audio_source.name, start, end, language))
        return self.heard[audio_source.name]


def segments(*times: tuple[float, float, str]) -> list[Segment]:
    return [Segment(start=a, end=b, text=text) for a, b, text in times]


HEARD = {
    "a.mp4": segments((0.8, 1.2, "one"), (1.4, 2.0, "two"), (2.6, 3.0, "three")),
    "b.mov": segments((0.0, 0.4, "before"), (0.6, 1.0, "mid")),
}
MODEL = Path("/models/ggml-test.bin")


@pytest.fixture(scope="module")
def trip(tmp_path_factory):
    made = make_trip(tmp_path_factory.mktemp("Trip"), 160)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
        open_folder(made)
    return made


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def folder(tmp_path, home, trip):
    folder = open_folder(shutil.copytree(trip, tmp_path / "Trip"))
    cut(folder, {})
    return folder


@pytest.fixture
def outing(folder):
    return load_outings(folder).find("day")


def run(folder, outing, fake, language=None):
    return make_captions(folder, outing, language, fake, MODEL)


def test_captions_are_placed_in_the_reel_across_clips_with_trims_and_speed(
    folder, outing
):
    found = run(folder, outing, Fake(HEARD)).captions.captions
    assert [(c.text, c.start, c.end, c.clip) for c in found] == [
        ("one", 0.0, 0.2, 1),
        ("two", 0.4, 0.5, 1),
        ("mid", 0.633, 1.167, 2),
        ("three", 1.6, 2.0, 3),
    ]


def clip(slot, file, in_, out, speed=1):
    return Clip(
        slot=slot, shot="s", file=file, **{"in": in_}, out=out, speed=speed, why=""
    )


@pytest.mark.parametrize(
    ("speed", "out", "expected"), [(0.5, 2, (2.0, 3.0)), (2, 3, (2.0, 2.25))]
)
def test_speed_stretches_or_squeezes_the_time_of_a_caption(speed, out, expected):
    clips = [clip(1, "x", 0, 2), clip(2, "x", 1, out, speed)]
    found = captions.to_reel(clips, {"x": segments((1.0, 1.5, "words"))})
    assert [(c.start, c.end) for c in found if c.clip == 2] == [expected]


def test_a_caption_is_cut_at_the_edges_of_its_clip():
    found = captions.to_reel([clip(1, "x", 1, 2)], {"x": segments((0.5, 2.5, "long"))})
    assert [(c.start, c.end) for c in found] == [(0.0, 1.0)]


def test_a_clip_is_heard_once_and_again_only_for_a_new_language(folder, outing):
    fake = Fake(HEARD)
    run(folder, outing, fake)
    assert sorted(call[0] for call in fake.calls) == ["a.mp4", "b.mov"]
    again = run(folder, outing, fake)
    assert again.reused and len(fake.calls) == 2
    run(folder, outing, fake, language="de")
    assert len(fake.calls) == 4
    assert fake.calls[-1][3] == "de"


def test_a_changed_cut_makes_the_captions_stale_but_hears_nothing_new(folder, outing):
    fake = Fake(HEARD)
    run(folder, outing, fake)
    assert captions.stored(folder, outing)
    path = folder.state / "outings/day/edits/a/r0001.json"
    revision = json.loads(path.read_text())
    revision["clips"][2]["out"] = 2.8
    path.write_text(json.dumps(revision))
    assert captions.stored(folder, outing) is None
    changed = run(folder, outing, fake)
    assert not changed.reused and len(fake.calls) == 2
    assert [c.end for c in changed.captions.captions][-1] == 1.8


def test_transcripts_are_kept_in_the_cache_by_file_model_and_language(folder, outing):
    run(folder, outing, Fake(HEARD), language="en")
    names = sorted(p.name for p in (folder.state / "cache/captions").iterdir())
    assert len(names) == 2
    assert all(n.endswith("-ggml-test-en.json") for n in names)


def test_the_filter_and_the_model_must_be_there(tmp_path):
    model = tmp_path / "model.bin"

    def runner(filters):
        return lambda *args, **more: filters

    with pytest.raises(UserError, match="no whisper filter.*Fix: brew install"):
        FfmpegWhisper(model, runner(b" T. scale  V->V\n")).check_ready()
    with pytest.raises(UserError, match="model is missing.*pmag models fetch whisper"):
        FfmpegWhisper(model, runner(b" ... whisper  A->A\n")).check_ready()
    model.write_bytes(b"x")
    FfmpegWhisper(model, runner(b" ... whisper  A->A\n")).check_ready()


def test_ffmpeg_whisper_builds_its_command_and_reads_the_segments(tmp_path):
    model = tmp_path / "model.bin"
    model.write_bytes(b"x")
    calls = []

    def runner(name, *args, **more):
        calls.append((name, args, more))
        if "-filters" in args:
            return b" TSC whisper  A->A\n"
        if name == "ffprobe":
            return b"0\n"
        text = args[args.index("-af") + 1]
        written = dict(part.split("=", 1) for part in text.split("=", 1)[1].split(":"))
        Path(written["destination"]).write_text(SAMPLE)
        return b""

    source = tmp_path / "clip.mov"
    found = FfmpegWhisper(model, runner).transcribe(source, 0.5, 3.5, "en")
    name, args, more = calls[-1]
    assert name == "ffmpeg"
    assert args[:8] == (
        "-ss",
        "0.500000",
        "-t",
        "3.000000",
        "-i",
        source,
        "-map",
        "0:a:0",
    )
    text = args[args.index("-af") + 1]
    assert text.startswith(f"whisper=model={model}:language=en:destination=")
    assert text.endswith(":format=json")
    assert args[-2:] == ("-f", "null")
    assert more["timeout"] > 3
    assert [(s.start, s.end, s.text) for s in found] == [
        (0.8, 1.2, "Hello there"),
        (2.0, 2.5, 'a "quote"'),
    ]


def test_a_clip_without_sound_has_no_words_and_starts_no_transcription(tmp_path):
    model = tmp_path / "model.bin"
    model.write_bytes(b"x")
    calls = []

    def runner(name, *args, **more):
        calls.append(name)
        return b" whisper " if "-filters" in args else b""

    assert FfmpegWhisper(model, runner).transcribe(tmp_path / "a.mp4", 0, 3, None) == []
    assert "ffmpeg" not in calls[2:]


def test_unreadable_output_says_how_to_fix_it():
    with pytest.raises(UserError, match="Fix: update ffmpeg"):
        parse_segments("not json\n")


def test_the_command_prints_the_captions_from_the_chosen_transcriber(
    folder, outing, monkeypatch
):
    fake = Fake(HEARD)
    monkeypatch.setitem(captions.TRANSCRIBERS, "fake", lambda model: fake)
    Config(
        active_folder=folder.root, captions_transcriber="fake", whisper_model=MODEL
    ).save(config_path())
    would = pmag("captions", "--dry-run")
    assert would == {"would_transcribe": ["c001", "c002"]}
    shown = pmag("captions", "--language", "en")
    assert shown["transcribed"] == 2 and shown["model"] == "ggml-test"
    assert [c["text"] for c in shown["captions"]] == ["one", "two", "mid", "three"]
    assert pmag("captions", "--language", "en")["reused"]
    assert load_revision(folder, outing)
