import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest
from helpers import (
    PLAIN_HERTZ,
    cut,
    ffmpeg,
    loudest_hertz,
    make_trip,
    pmag,
    spatial_clip,
)

from pocketmagpie import captions
from pocketmagpie.assemble import Clip, load_revision
from pocketmagpie.captions import Segment, make_captions, pending
from pocketmagpie.library import record_file
from pocketmagpie.sound import Placed, Spoken, voice_check
from pocketmagpie.sound.library import SoundRecord, read_record, sounds, store_sound
from pocketmagpie.state import (
    Config,
    UserError,
    config_path,
    fingerprint,
    open_folder,
)
from pocketmagpie.tools import run_tool

MODEL = Path("/models/ggml-test.bin")


class Fake:
    name = "fake"

    def __init__(self, heard: dict[str, list[Segment]], model: Path = MODEL):
        self.heard = heard
        self.model = model
        self.calls: list[tuple[str, float, float, str | None]] = []
        self.checked = 0
        self.scratches: list[Path] = []

    def check_ready(self):
        self.checked += 1

    def transcribe(self, audio_source, start, end, language, scratch):
        self.calls.append((audio_source.name, start, end, language))
        self.scratches.append(scratch)
        return self.heard[audio_source.name]


def segments(*times: tuple[float, float, str]) -> list[Segment]:
    return [Segment(start=a, end=b, text=text) for a, b, text in times]


HEARD = {
    "a.mp4": segments((0.8, 1.2, "one"), (1.4, 2.0, "two"), (2.6, 3.0, "three")),
    "b.mov": segments((0.0, 0.4, "before"), (0.6, 1.0, "mid")),
}


@pytest.fixture(autouse=True)
def pinned_language_model(tmp_path, monkeypatch):
    source = tmp_path / "language-source.bin"
    source.write_bytes(b"small")
    model = tmp_path / "fetched/ggml-small-one.bin"
    monkeypatch.setattr(captions, "LANGUAGE_URL", source.as_uri())
    monkeypatch.setattr(captions, "LANGUAGE_MODEL", model)
    monkeypatch.setattr(
        captions, "LANGUAGE_SHA256", hashlib.sha256(b"small").hexdigest()
    )
    return model


@pytest.fixture(scope="module")
def trip(tmp_path_factory):
    made = make_trip(tmp_path_factory.mktemp("Trip"), 160)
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


def run(folder, fake, language=None, **more):
    return make_captions(folder, language, fake, **more)


@pytest.fixture
def voiceless(monkeypatch):
    names = set()
    monkeypatch.setattr(voice_check, "can_check", lambda: True)
    monkeypatch.setattr(
        voice_check,
        "has_no_voice",
        lambda source, duration, scratch: source.name in names,
    )
    return names


def test_a_clip_without_a_voice_is_not_heard_and_is_named(folder, voiceless):
    voiceless.add("b.mov")
    fake = Fake(HEARD)
    found = run(folder, fake)
    assert [call[0] for call in fake.calls] == ["a.mp4"]
    assert found.transcribed == 1
    assert found.captions.without_voice == ["c002"]
    assert [c.text for c in found.captions.captions] == ["one", "two", "three"]


def test_every_clip_can_be_heard_after_the_voice_check_skipped_one(folder, voiceless):
    voiceless.add("b.mov")
    fake = Fake(HEARD)
    run(folder, fake)
    assert pending(folder, None, fake) == []
    assert pending(folder, None, fake, every_clip=True) == ["c002"]
    again = run(folder, fake, every_clip=True)
    assert [call[0] for call in fake.calls] == ["a.mp4", "b.mov"]
    assert again.captions.without_voice == []
    assert "mid" in [c.text for c in again.captions.captions]


def test_words_that_another_workflow_heard_replace_a_skip(folder, voiceless):
    voiceless.add("b.mov")
    fake = Fake(HEARD)
    run(folder, fake)
    skipped = (folder.artifacts / "captions.json").read_bytes()
    run(folder, fake, every_clip=True)
    (folder.artifacts / "captions.json").write_bytes(skipped)
    again = run(folder, fake).captions
    assert again.without_voice == []
    assert "mid" in [c.text for c in again.captions]
    assert len(fake.calls) == 2


def test_known_skips_need_no_transcriber_and_no_second_hearing(folder, voiceless):
    voiceless.add("b.mov")
    fake = Fake(HEARD)
    run(folder, fake)
    assert run(folder, fake).reused
    (folder.artifacts / "captions.json").unlink()
    again = run(folder, fake)
    assert again.captions.without_voice == ["c002"]
    assert again.transcribed == 0 and fake.checked == 1


def test_stored_captions_with_a_skip_are_reused_after_cleaning(folder, voiceless):
    voiceless.add("b.mov")
    fake = Fake(HEARD)
    run(folder, fake)
    shutil.rmtree(folder.analysis / "captions")
    assert run(folder, fake).reused and len(fake.calls) == 1


def test_a_clip_is_checked_for_a_voice_once_for_all_languages(folder, monkeypatch):
    checked = []

    def check(source, duration, scratch):
        checked.append(source.name)
        return True

    monkeypatch.setattr(voice_check, "can_check", lambda: True)
    monkeypatch.setattr(voice_check, "has_no_voice", check)
    run(folder, Fake(HEARD))
    run(folder, Fake(HEARD), language="de")
    assert sorted(checked) == ["a.mp4", "b.mov"]


def test_captions_are_placed_in_the_reel_across_clips_with_trims_and_speed(folder):
    found = run(folder, Fake(HEARD)).captions.captions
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


def test_a_clip_is_heard_once_and_again_only_for_a_new_language(folder):
    fake = Fake(HEARD)
    run(folder, fake)
    assert sorted(call[0] for call in fake.calls) == ["a.mp4", "b.mov"]
    again = run(folder, fake)
    assert again.reused and len(fake.calls) == 2
    run(folder, fake, language="de")
    assert len(fake.calls) == 4
    assert fake.calls[-1][3] == "de"


def test_a_changed_cut_makes_the_captions_stale_but_hears_nothing_new(folder):
    fake = Fake(HEARD)
    run(folder, fake)
    assert captions.stored(folder)
    path = folder.artifacts / "edits/a/r0001.json"
    revision = json.loads(path.read_text())
    revision["clips"][2]["out"] = 2.8
    path.write_text(json.dumps(revision))
    assert captions.stored(folder) is None
    changed = run(folder, fake)
    assert not changed.reused and len(fake.calls) == 2
    assert [c.end for c in changed.captions.captions][-1] == 1.8


def test_transcripts_are_kept_in_the_cache_by_file_model_and_language(folder):
    run(folder, Fake(HEARD), language="en")
    names = sorted(p.name for p in (folder.analysis / "captions").iterdir())
    assert len(names) == 2
    assert all(n.endswith("-en.json") for n in names)


def test_another_model_path_or_transcriber_hears_the_clips_again(folder):
    fake = Fake(HEARD)
    run(folder, fake)
    other = Fake(HEARD, Path("/elsewhere/ggml-test.bin"))
    assert not run(folder, other).reused
    assert len(other.calls) == 2
    named = Fake(HEARD)
    named.name = "other"
    assert len(run(folder, named).captions.captions) == 4
    assert len(named.calls) == 2


def test_a_mac_hears_again_what_was_heard_with_the_shorter_window(folder, monkeypatch):
    fake = Fake(HEARD)
    monkeypatch.setattr(sys, "platform", "linux")
    run(folder, fake)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert not run(folder, fake).reused
    assert len(fake.calls) == 4


def test_the_work_folder_is_in_the_cache_and_the_transcriber_is_checked_once(folder):
    fake = Fake(HEARD)
    run(folder, fake)
    assert fake.checked == 1
    assert {s.parent for s in fake.scratches} == {folder.analysis / "captions"}
    assert not any(s.exists() for s in fake.scratches)
    run(folder, fake, language="de")
    assert fake.checked == 2


def test_a_saved_config_has_no_caption_settings_unless_they_were_set(home):
    Config().save(config_path())
    assert "captions" not in config_path().read_text()
    assert "whisper" not in config_path().read_text()
    Config(captions_language="en").save(config_path())
    assert json.loads(config_path().read_text()) == {"captions_language": "en"}


def test_a_language_that_is_not_a_code_is_refused_also_in_a_dry_run(
    folder, monkeypatch
):
    monkeypatch.setitem(captions.TRANSCRIBERS, "fake", lambda settings: Fake(HEARD))
    Config(active_folder=folder.root, captions_transcriber="fake").save(config_path())
    with pytest.raises(UserError, match="not a language code"):
        captions.pending(folder, "English")
    with pytest.raises(UserError, match="not a language code"):
        run(folder, Fake(HEARD), language="English")


def word(text, start, *more):
    return {"text": text, "t_dtw": round(start * 100), "offsets": {"from": 0, "to": 0}}


def segment(*tokens):
    return {"offsets": {"from": 0, "to": 0}, "text": "", "tokens": list(tokens)}


def words_file(*segments, language="en"):
    done = {"result": {"language": language}, "transcription": list(segments)}
    return json.dumps(done, ensure_ascii=False).encode("utf-8", "surrogateescape")


SPECIAL = {"text": "[_BEG_]", "t_dtw": -1, "offsets": {"from": 0, "to": 0}}

SUNG = words_file(
    segment(
        SPECIAL,
        word(" Lon", 0.5),
        word("don", 0.9),
        word(",", 1.0),
        word(" calling", 1.2),
        word(" hold", 3.0),
        word(" on", 3.4),
    ),
    segment(word(" [", 6.0), word("Music", 6.1), word("]", 6.2)),
    segment(word(" .", 6.5)),
    segment(word(" Bye", 7.0)),
)


def probe_answer(*streams):
    return json.dumps({"streams": streams}).encode()


ONE_TRACK = probe_answer(
    {
        "sample_fmt": "fltp",
        "sample_rate": "48000",
        "channels": 2,
        "disposition": {"default": 1},
    }
)


class Calls:
    def __init__(self, *words: bytes | None, log: str = ""):
        self.words = list(words)
        self.log = log
        self.calls = []

    def __call__(self, name, *args, **more):
        self.calls.append((name, args, more))
        if name == "ffprobe":
            return ONE_TRACK
        if "-dl" in args:
            return self.log.encode()
        if name == "whisper-cli" and self.words[0] is not None:
            heard = self.words.pop(0) if len(self.words) > 1 else self.words[0]
            Path(args[args.index("-of") + 1] + ".json").write_bytes(heard)
        return b""


def whisper_cli(tmp_path, run, name="ggml-base.en.bin", found=lambda tool: "/bin/w"):
    model = tmp_path / name
    model.write_bytes(b"x")
    return captions.WhisperCli(model, run=run, find=found)


def scratch_of(tmp_path):
    scratch = tmp_path / "work"
    scratch.mkdir()
    return scratch


def test_the_tool_the_model_and_its_name_must_be_right(tmp_path):
    model = tmp_path / "ggml-base.bin"
    with pytest.raises(UserError, match="no whisper-cli.*Fix: brew install whisper"):
        captions.WhisperCli(model, find=lambda tool: None).check_ready()
    with pytest.raises(UserError, match="model is missing.*pmag models fetch whisper"):
        captions.WhisperCli(model, find=lambda tool: "/bin/w").check_ready()
    model.write_bytes(b"x")
    captions.WhisperCli(model, find=lambda tool: "/bin/w").check_ready()
    odd = tmp_path / "model.bin"
    odd.write_bytes(b"x")
    with pytest.raises(UserError, match="model.bin.*Fix: use a model named ggml-"):
        captions.WhisperCli(odd, find=lambda tool: "/bin/w").check_ready()


@pytest.mark.parametrize(
    ("file", "preset"),
    [
        ("ggml-large-v3-turbo-q5_0.bin", "large.v3.turbo"),
        ("ggml-base.en.bin", "base.en"),
        ("ggml-small-q8_0.bin", "small"),
        ("ggml-large-v1.bin", "large.v1"),
    ],
)
def test_the_dtw_preset_comes_from_the_model_file_name(tmp_path, file, preset):
    runner = Calls(SUNG)
    scratch = scratch_of(tmp_path)
    whisper_cli(tmp_path, runner, file).transcribe(
        tmp_path / "a.mov", 0, 9, None, scratch
    )
    args = runner.calls[-1][1]
    assert args[args.index("-dtw") + 1] == preset


def test_it_cuts_the_sound_and_runs_whisper_cli_for_word_times(tmp_path):
    runner = Calls(SUNG)
    scratch = scratch_of(tmp_path)
    source = tmp_path / "clip.mov"
    found = whisper_cli(tmp_path, runner).transcribe(source, 0.5, 9.5, "en", scratch)
    (_, cut, cut_more), (_, call, call_more) = runner.calls[-2:]
    wav = scratch.resolve() / "audio.wav"
    assert cut[:6] == ("-ss", "0.500000", "-t", "9.000000", "-i", source)
    assert "aresample=async=1:first_pts=0" in cut
    assert cut[-4:] == ("-ar", "16000", "-ac", "1")
    assert cut_more["output"] == wav and cut_more["folder"] == scratch.resolve()
    assert call[call.index("-f") + 1] == wav
    assert call[call.index("-l") + 1] == "en"
    assert call[call.index("-of") + 1] == str(scratch.resolve() / "words")
    assert {"-ojf", "-nfa", "-np"} <= set(call)
    assert call[call.index("-mc") + 1] == "0"
    assert call_more["timeout"] > 9
    assert [(s.start, s.end, s.text) for s in found] == [
        (0.5, 1.2 + 1.7, "London, calling"),
        (3.0, 3.4 + 1.7, "hold on"),
        (7.0, 7.0 + 1.7, "Bye"),
    ]
    assert [(w.start, w.text) for w in found[0].words] == [
        (0.5, "London,"),
        (1.2, "calling"),
    ]


@pytest.mark.parametrize(
    ("platform", "length", "steps"),
    [
        *(("linux", 1, 300), ("linux", 11, 800), ("linux", 24.9, 1495)),
        *(("linux", 25, 0), ("linux", 60, 0), ("darwin", 1, 0)),
    ],
)
def test_only_linux_hears_a_short_sound_with_a_shorter_window(
    tmp_path, monkeypatch, platform, length, steps
):
    monkeypatch.setattr(sys, "platform", platform)
    runner = Calls(SUNG)
    whisper_cli(tmp_path, runner).transcribe(
        tmp_path / "a.mov", 3, 3 + length, "en", scratch_of(tmp_path)
    )
    args = runner.calls[-1][1]
    assert args[args.index("-ac") + 1] == str(steps)


def said_again(times):
    return words_file(
        segment(word(" oh", 1.0), *(word(" no", 2.0) for _ in range(times))),
        language="id",
    )


@pytest.mark.parametrize(
    ("times", "length", "heard_with"),
    [
        (5, 9, [("auto", "700"), ("id", "0")]),
        (4, 9, [("auto", "700")]),
        (5, 40, [("auto", "0")]),
    ],
)
def test_a_short_sound_whose_words_repeat_is_heard_again_with_the_whole_window(
    tmp_path, monkeypatch, times, length, heard_with
):
    monkeypatch.setattr(sys, "platform", "linux")
    runner = Calls(said_again(times), SUNG)
    found = whisper_cli(tmp_path, runner).transcribe(
        tmp_path / "a.mov", 0, length, None, scratch_of(tmp_path)
    )
    asked = [args for name, args, _ in runner.calls if name == "whisper-cli"]
    assert [
        (args[args.index("-l") + 1], args[args.index("-ac") + 1]) for args in asked
    ] == heard_with
    assert ("calling" in found[0].text) is (len(heard_with) == 2)


@pytest.fixture
def language_model(pinned_language_model):
    pinned_language_model.parent.mkdir()
    pinned_language_model.write_bytes(b"small")
    return pinned_language_model


@pytest.mark.parametrize(
    ("asked", "log", "length", "heard_in"),
    [
        (None, "x: auto-detected language: ja (p = 0.850000)\n", 9, "ja"),
        ("auto", "x: auto-detected language: ja (p = 0.990000)\n", 30, "ja"),
        (None, "x: auto-detected language: ja (p = 0.849999)\n", 9, "auto"),
        (None, "no such line", 9, "auto"),
        (None, "x: auto-detected language: ja (p = 0.990000)\n", 31, "auto"),
        ("de", "x: auto-detected language: ja (p = 0.990000)\n", 9, "de"),
    ],
)
def test_the_small_model_names_the_language_of_a_short_sound_when_it_is_sure(
    tmp_path, language_model, asked, log, length, heard_in
):
    runner = Calls(SUNG, log=log)
    whisper_cli(tmp_path, runner).transcribe(
        tmp_path / "a.mov", 0, length, asked, scratch_of(tmp_path)
    )
    args = runner.calls[-1][1]
    assert args[args.index("-l") + 1] == heard_in
    looked = [args for _, args, _ in runner.calls if "-dl" in args]
    assert [args[args.index("-m") + 1] for args in looked] == [language_model] * (
        length <= 30 and asked != "de"
    )


def test_without_the_small_model_the_large_one_finds_the_language(tmp_path):
    runner = Calls(SUNG)
    whisper_cli(tmp_path, runner).transcribe(
        tmp_path / "a.mov", 0, 9, None, scratch_of(tmp_path)
    )
    assert [name for name, _, _ in runner.calls].count("whisper-cli") == 1


def test_a_line_ends_where_the_next_starts_or_at_the_audio_end(tmp_path):
    close = words_file(
        segment(word(" a", 1.0), word(" b", 1.5)), segment(word(" c", 2.0))
    )
    found = whisper_cli(tmp_path, Calls(close)).transcribe(
        tmp_path / "a.mov", 0, 2.5, None, scratch_of(tmp_path)
    )
    assert [(s.start, s.end) for s in found] == [(1.0, 2.0), (2.0, 2.5)]


def test_sound_where_nothing_was_heard_has_no_lines():
    assert captions.lines_of_words(words_file(), 9) == []


def test_a_held_note_starts_a_new_line_inside_a_segment(tmp_path):
    held = words_file(segment(word(" la", 1.0), word(" la", 2.6), word(" la", 4.4)))
    found = whisper_cli(tmp_path, Calls(held)).transcribe(
        tmp_path / "a.mov", 0, 9, None, scratch_of(tmp_path)
    )
    assert [(s.start, s.text) for s in found] == [(1.0, "la la"), (4.4, "la")]


def test_a_character_split_over_two_tokens_is_one_character(tmp_path):
    half = words_file(
        segment(word("\udce4\udcbd", 1.0), word("\udca0", 1.1), word("好", 1.5)),
        language="zh",
    )
    found = whisper_cli(tmp_path, Calls(half)).transcribe(
        tmp_path / "a.mov", 0, 9, None, scratch_of(tmp_path)
    )
    assert [(w.start, w.text) for w in found[0].words] == [(1.0, "你"), (1.5, "好")]
    assert found[0].text == "你好"


@pytest.mark.parametrize(
    ("language", "tokens", "expected"),
    [
        (
            "en",
            [(" me", 1.0), (" '", 1.5), ("cause", 1.6), (" $", 2.0), ("50", 2.1)],
            [(1.0, "me"), (1.5, "'cause"), (2.0, "$50")],
        ),
        (
            "zh",
            [
                ("（", 0.9),
                ("我", 1.0),
                ("i", 1.5),
                ("Phone", 1.7),
                ("，", 1.9),
                ("好", 2.0),
            ],
            [(0.9, "（我"), (1.5, "iPhone，"), (2.0, "好")],
        ),
    ],
)
def test_marks_and_word_pieces_join_the_word_they_belong_to(language, tokens, expected):
    heard = words_file(segment(*(word(*each) for each in tokens)), language=language)
    (line,) = captions.lines_of_words(heard, 9)
    assert [(w.start, w.text) for w in line.words] == expected


def test_a_clip_without_sound_has_no_words_and_starts_no_transcription(tmp_path):
    calls = []

    def runner(name, *args, **more):
        calls.append(name)
        return probe_answer()

    silent = whisper_cli(tmp_path, runner)
    assert silent.transcribe(tmp_path / "a.mp4", 0, 3, None, tmp_path) == []
    assert calls == ["ffprobe"]


def test_the_words_are_heard_on_the_track_beside_spatial_audio(tmp_path):
    source = tmp_path / "s.mov"
    spatial_clip(source)
    heard = []

    def run(name, *args, **more):
        if name != "whisper-cli":
            return run_tool(name, *args, **more)
        heard.append(loudest_hertz(args[args.index("-f") + 1]))
        Path(args[args.index("-of") + 1] + ".json").write_bytes(SUNG)
        return b""

    whisper_cli(tmp_path, run).transcribe(source, 0, 2, None, scratch_of(tmp_path))
    assert heard == [pytest.approx(PLAIN_HERTZ, abs=2)]


def test_a_missing_words_file_is_an_error_not_an_empty_clip(tmp_path):
    with pytest.raises(UserError, match="wrote no speech text.*brew upgrade whisper"):
        whisper_cli(tmp_path, Calls(None)).transcribe(
            tmp_path / "a.mp4", 0, 3, None, scratch_of(tmp_path)
        )


def test_only_one_whole_mark_is_noise(tmp_path):
    marks = words_file(
        segment(
            word(" [", 1.0),
            word("a", 1.1),
            word("]", 1.2),
            word(" and", 1.3),
            word(" [b]", 1.4),
        ),
        segment(word(" (", 5.0), word("music", 5.1), word(")", 5.2)),
    )
    found = whisper_cli(tmp_path, Calls(marks)).transcribe(
        tmp_path / "a.mov", 0, 9, None, scratch_of(tmp_path)
    )
    assert [s.text for s in found] == ["[a] and [b]"]


def test_the_command_prints_the_captions_from_the_chosen_transcriber(
    folder, monkeypatch
):
    fake = Fake(HEARD)
    monkeypatch.setitem(captions.TRANSCRIBERS, "fake", lambda settings: fake)
    Config(
        active_folder=folder.root, captions_transcriber="fake", whisper_model=MODEL
    ).save(config_path())
    would = pmag("captions", "--dry-run")
    assert would == {"would_transcribe": ["c001", "c002"]}
    shown = pmag("captions", "--language", "en")
    assert shown["transcribed"] == 2 and shown["model"] == "ggml-test"
    assert [c["text"] for c in shown["captions"]] == ["one", "two", "mid", "three"]
    assert pmag("captions", "--language", "en")["reused"]
    assert load_revision(folder)


def test_the_whisper_models_are_fetched_once_and_must_match_their_hash(
    tmp_path, monkeypatch, pinned_language_model
):
    source = tmp_path / "source.bin"
    source.write_bytes(b"genuine")
    target = tmp_path / "models/whisper.bin"
    monkeypatch.setattr(captions, "DEFAULT_MODEL", target)
    monkeypatch.setattr(captions, "WHISPER_URL", source.as_uri())
    monkeypatch.setattr(
        captions, "WHISPER_SHA256", hashlib.sha256(b"genuine").hexdigest()
    )
    settings = Config(whisper_model=None)

    captions.fetch_model(settings)
    assert target.read_bytes() == b"genuine"
    assert pinned_language_model.read_bytes() == b"small"

    source.unlink()
    captions.fetch_model(settings)

    target.write_bytes(b"changed")
    with pytest.raises(UserError, match="Fix:"):
        captions.fetch_model(settings)
    assert not target.exists()


def test_a_download_that_is_not_the_pinned_model_is_refused(tmp_path, monkeypatch):
    source = tmp_path / "source.bin"
    source.write_bytes(b"other")
    target = tmp_path / "whisper.bin"
    monkeypatch.setattr(captions, "DEFAULT_MODEL", target)
    monkeypatch.setattr(captions, "WHISPER_URL", source.as_uri())
    with pytest.raises(UserError, match="not the pinned model"):
        captions.fetch_model(Config(whisper_model=None))
    assert not target.exists()


def test_a_model_the_user_chose_is_never_fetched_over(tmp_path, monkeypatch):
    chosen = tmp_path / "mine.bin"
    chosen.write_bytes(b"mine")
    monkeypatch.setattr(captions, "WHISPER_URL", (tmp_path / "none").as_uri())
    with pytest.raises(UserError, match="your own file"):
        captions.fetch_model(Config(whisper_model=chosen))
    assert chosen.read_bytes() == b"mine"


def test_a_broken_reply_is_explained(tmp_path, monkeypatch):
    import http.client

    def broken(*args, **kwargs):
        raise http.client.BadStatusLine("garbage")

    monkeypatch.setattr(captions, "DEFAULT_MODEL", tmp_path / "model.bin")
    monkeypatch.setattr("urllib.request.urlopen", broken)
    with pytest.raises(UserError, match="could not be downloaded"):
        captions.fetch_model(Config(whisper_model=None))


def test_a_link_at_the_model_path_is_refused_and_its_target_kept(tmp_path, monkeypatch):
    precious = tmp_path / "precious.txt"
    precious.write_text("mine")
    target = tmp_path / "models/whisper.bin"
    target.parent.mkdir()
    target.symlink_to(precious)
    monkeypatch.setattr(captions, "DEFAULT_MODEL", target)
    monkeypatch.setattr(captions, "WHISPER_URL", (tmp_path / "none").as_uri())
    with pytest.raises(UserError, match="is a link"):
        captions.fetch_model(Config(whisper_model=None))
    assert precious.read_text() == "mine"


def heard_clip(slot, file, in_, out, **sound):
    return clip(slot, file, in_, out).model_copy(update=sound)


def test_words_heard_before_or_after_the_picture_get_captions_at_their_time():
    clips = [
        heard_clip(1, "x", 1, 2, sound_before=0.5),
        heard_clip(2, "y", 5, 6, sound_before=0.4, sound_after=0.5),
        heard_clip(3, "z", 1, 2, sound_after=0.5),
    ]
    words = {
        "x": segments((0.6, 1.0, "before the reel")),
        "y": segments((4.7, 4.9, "lead"), (6.2, 6.4, "tail"), (7, 8, "unheard")),
        "z": segments((1.9, 2.4, "after the reel"), (2.0, 2.4, "past the end")),
    }
    found = captions.to_reel(clips, words)
    assert [(each.text, each.start, each.end, each.clip) for each in found] == [
        ("lead", 0.7, 0.9, 2),
        ("tail", 2.2, 2.4, 2),
        ("after the reel", 2.9, 3.0, 3),
    ]


@pytest.mark.parametrize("name", ["sound_before", "sound_after"])
def test_captions_are_stale_when_what_is_heard_changes(name):
    silent = clip(1, "x", 1, 2)
    assert captions._timing([silent]) != captions._timing(
        [silent.model_copy(update={name: 0.5})]
    )
    assert captions._timing([silent]) == captions._timing(
        [silent.model_copy(update={"sound_fade_in": 0.5})]
    )
    assert captions._timing([silent]) == fingerprint([[1, "x", 1.0, 2.0, 1.0]])


class NoModel(Fake):
    def check_ready(self):
        raise UserError("The speech model is missing")


def add_voice(name, lines=None, seconds=2.0):
    record = SoundRecord(lines=lines)
    sine = f"sine=d={seconds}"
    store_sound(name, record, lambda path: ffmpeg("-f", "lavfi", "-i", sine, path))


def place(folder, *uses):
    path = folder.artifacts / "edits/a/r0001.json"
    revision = load_revision(folder)
    sounds = [Placed(**use) for use in uses]
    revision.model_copy(update={"sounds": sounds}).save(path)


def spoken(*times):
    return [Spoken(start=a, end=b, text=text) for a, b, text in times]


def of_voices(found):
    return [(c.text, c.start, c.end, c.sound, c.clip) for c in found if c.sound]


def test_a_generated_voice_is_captioned_where_it_is_heard_with_no_speech_model(folder):
    add_voice("said", spoken((0, 0.4, "cut off"), (0.5, 0.9, "kept"), (1, 2, "long")))
    place(
        folder,
        {"sound": "said", "at": 0.2, "length": 1.5, "voice": True},
        {"sound": "said", "at": 1.5, "voice": True},
        {"sound": "said", "at": 0},
    )
    made = run(folder, NoModel(HEARD))
    assert of_voices(made.captions.captions) == [
        ("cut off", 0.2, 0.6, "said", None),
        ("kept", 0.7, 1.1, "said", None),
        ("long", 1.2, 1.7, "said", None),
        ("cut off", 1.5, 1.9, "said", None),
        ("kept", 2.0, 2.1, "said", None),
    ]
    assert made.not_heard == ["c001", "c002"]
    again = run(folder, Fake(HEARD))
    assert not again.reused and not again.not_heard
    assert [c.text for c in again.captions.captions if c.clip == 2] == ["mid"]


def test_a_voice_aligned_to_its_peak_is_captioned_as_early_as_it_starts(folder):
    add_voice("said", spoken((0.5, 0.75, "word")))
    store = read_record(sounds.check("said")).model_copy(update={"peak": 0.5})
    store.save(record_file(sounds.check("said")))
    place(folder, {"sound": "said", "at": 0.8, "align": "peak", "voice": True})
    found = run(folder, Fake(HEARD)).captions.captions
    assert of_voices(found) == [("word", 0.8, 1.05, "said", None)]


def test_a_recorded_voice_is_heard_once(folder):
    add_voice("mine")
    place(folder, {"sound": "mine", "at": 1, "voice": True})
    fake = Fake(HEARD | {"mine.wav": segments((0.25, 0.5, "hello"))})
    assert pending(folder, transcriber=fake) == ["c001", "c002", "mine"]
    first = run(folder, fake)
    assert of_voices(first.captions.captions) == [("hello", 1.25, 1.5, "mine", None)]
    assert first.transcribed == 3
    place(folder, {"sound": "mine", "at": 0.5, "voice": True})
    moved = run(folder, fake)
    assert not moved.reused and moved.transcribed == 0
    assert of_voices(moved.captions.captions) == [("hello", 0.75, 1.0, "mine", None)]
    assert [call[0] for call in fake.calls].count("mine.wav") == 1
    assert pending(folder, transcriber=fake) == []
