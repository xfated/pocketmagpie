import fcntl
import hashlib
import io
import json
import os
import shutil
import threading
import time
import urllib.error

import pytest
from helpers import fails, ffmpeg, make_trip, pmag, prepare_two_shots

from pocketmagpie import cli, effect_examples, question_media
from pocketmagpie import questions as asked
from pocketmagpie.assemble import load_revision
from pocketmagpie.render import partial_drafts
from pocketmagpie.state import FolderSettings, is_locked, open_folder
from pocketmagpie.tools import run_tool

SMALL = {"proxy": {"long_edge": 192}, "draft": {"long_edge": 192}}
WHOLE_EDIT = {
    "clips": [
        {"clip": "c001", "in": 1, "until": 0.5},
        {"clip": "c002", "in": 0.5, "until": 1.1},
    ]
}
LOOKS = {
    "ask": "Which look do you like?",
    "edit": WHOLE_EDIT,
    "options": [
        {"label": "Plain", "show": [{"edit": {}, "at": 0.2}]},
        {
            "label": "Washed",
            "show": [
                {
                    "edit": {
                        "effects": [{"effect": "flat", "settings": {"colour": "white"}}]
                    },
                    "at": 0.2,
                }
            ],
        },
    ],
}


@pytest.fixture(scope="module")
def two_shots(shared_template):
    def build(made):
        make_trip(made, 192)
        FolderSettings(presets=SMALL).save(open_folder(made).state / "folder.json")
        prepare_two_shots(made)
        pmag("proxies")

    return shared_template("questions_two_shots", build)


@pytest.fixture
def folder(tmp_path, two_shots):
    return open_folder(shutil.copytree(two_shots, tmp_path / "Trip"))


def ask(question, *more):
    return pmag("ask", json.dumps(question), *more)


def saved(folder):
    return {
        path.relative_to(folder.state): path.read_bytes()
        for path in folder.artifacts.rglob("*")
        if path.is_file()
        and path.name != "questions.json"
        and path.suffix not in (".lock", ".wait")
    }


def media_file(folder, media):
    [found] = asked.questions(folder)
    return asked.media_path(folder, found.media, media.file)


def probed(path):
    shown = ["-show_format", "-show_streams", "-show_chapters", "-of", "json"]
    return json.loads(run_tool("ffprobe", *shown, path))


def test_a_still_of_a_clip_is_saved_and_seen_in_the_sheet(folder):
    made = ask({"ask": "This one?", "show": [{"clip": "c001"}]})
    assert made["state"] == "open"
    [still] = asked.question(folder, made["id"]).media.show
    assert still.kind == "picture"
    assert media_file(folder, still).is_file()
    assert made["sheet"].endswith("question-1.jpg")


def test_a_stretch_is_a_video_without_metadata(folder):
    tagged = folder.state / "references"
    tagged.mkdir()
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc=s=160x90:r=30:d=2",
        "-metadata",
        "title=secret",
        "-pix_fmt",
        "yuv420p",
        tagged / "liked.mp4",
    )
    ask({"ask": "Like this?", "show": [{"reference": "liked", "from": 0, "to": 1}]})
    [video] = asked.question(folder, 1).media.show
    found = probed(media_file(folder, video))
    assert video.kind == "video"
    assert "title" not in found["format"].get("tags", {})
    assert found["streams"][0]["pix_fmt"] == "yuv420p"
    assert float(found["format"]["duration"]) == pytest.approx(1, abs=0.1)


def test_a_trial_leaves_the_project_as_it_was(folder):
    before = saved(folder)
    cut = load_revision(folder)
    ask(LOOKS)
    assert saved(folder) == before
    assert load_revision(folder) == cut
    assert not list((folder.output).glob("*"))
    assert not list((folder.state / "cache/trials").glob("*/*"))


def test_an_options_edit_is_laid_over_the_shared_one(folder):
    ask(LOOKS)
    [plain], [washed] = asked.question(folder, 1).media.options
    assert (
        media_file(folder, plain).read_bytes()
        != media_file(folder, washed).read_bytes()
    )


def test_a_trial_needs_no_song_even_with_a_start_in_it(folder):
    shutil.rmtree(folder.artifacts / "audio")
    (folder.artifacts / "beats.json").unlink()
    ask({"ask": "This cut?", "show": [{"edit": WHOLE_EDIT | {"song_start": 30}}]})
    [video] = asked.question(folder, 1).media.show
    kinds = {
        each["codec_type"] for each in probed(media_file(folder, video))["streams"]
    }
    assert kinds == {"video", "audio"}


def test_a_trial_is_checked_in_the_format_it_is_drawn_in(folder):
    grid = {"from": 0, "to": 1, "columns": 1, "rows": 4, "gap": 0.2}
    grid["cells"] = [{"clip": "c001", "in": 1}]
    shown = {"edit": WHOLE_EDIT | {"collages": [grid]}, "at": 0.2}
    question = {"ask": "This grid?", "format": "landscape_1080", "show": [shown]}
    assert "gaps leave no room" in fails("ask", json.dumps(question))


def test_the_trial_scratch_is_locked_where_every_workflow_sees_it(folder):
    with partial_drafts(folder):
        assert is_locked(folder.artifacts / "stamps/video.lock")


@pytest.mark.parametrize(
    ("given", "value"),
    [
        ({"show": [{"reference": "51.50722, -0.12758"}]}, "51.50722"),
        ({"show": [{"sample": "/home/someone/a"}]}, "someone"),
        ({"show": [{"effect": "/home/someone/a"}]}, "someone"),
        ({"show": [{"sound": "/home/someone/a.wav"}]}, "someone"),
        ({"show": [{"technique": "/home/someone/a"}]}, "someone"),
        ({"show": [{"draft": "51.50722, -0.12758"}]}, "51.50722"),
        ({"options": [{"label": "A", "show": [{"clip": "~someone"}]}] * 2}, "someone"),
        ({"format": "/home/someone"}, "someone"),
    ],
)
def test_a_place_or_path_as_a_name_is_neither_repeated_nor_logged(folder, given, value):
    message = fails("ask", json.dumps({"ask": "Which?"} | given))
    assert "Fix:" in message
    assert value not in message
    assert value not in (folder.state / "activity.jsonl").read_text()


def test_a_blank_label_is_refused_with_a_fix(folder):
    question = {"ask": "Which?", "options": [{"label": "  "}, {"label": "B"}]}
    assert "Fix:" in fails("ask", json.dumps(question))


def test_a_sheet_that_can_not_be_shared_leaves_no_open_question(folder, monkeypatch):
    def full(*args):
        raise OSError("No space left")

    monkeypatch.setattr(question_media, "share_sheet", full)
    with pytest.raises(OSError, match="No space"):
        question_media.ask(folder, '{"ask": "This?", "show": [{"clip": "c001"}]}')
    [found] = asked.questions(folder)
    assert found.state == "withdrawn"


def test_other_is_refused_as_an_option(folder):
    for label in ("Other", "none of these", "Something else (type it)"):
        question = {"ask": "Which?", "options": [{"label": "A"}, {"label": label}]}
        assert "adds Other itself" in fails("ask", json.dumps(question))
    assert not asked.questions(folder)


@pytest.fixture
def site(monkeypatch, tmp_path):
    video = tmp_path / "example.mp4"
    colour = "color=c=teal:s=90x136:r=10:d=1"
    ffmpeg("-f", "lavfi", "-i", colour, "-pix_fmt", "yuv420p", video)
    body = video.read_bytes()
    pin = effect_examples.Pinned(len(body), hashlib.sha256(body).hexdigest())
    pins = effect_examples.pins() | {"paper-tear.mp4": pin}
    is_up = [True]

    def urlopen(url, timeout):
        if not is_up[0]:
            raise urllib.error.URLError("No internet")
        return io.BytesIO(body)

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    monkeypatch.setattr(effect_examples, "pins", lambda: pins)
    monkeypatch.setattr(effect_examples, "_paused_until", 0.0)
    return is_up


def showing(effect, **times):
    return {
        "ask": "Which do you want?",
        "options": [
            {"label": "Ripped open", "show": [{"effect": effect, **times}]},
            {"label": "Real laughs"},
        ],
        "several": True,
    }


def test_an_effects_example_is_shown_and_its_listed_name_comes_with_the_answer(
    folder, site
):
    ask(showing("paper-tear"))

    (question,) = asked.questions(folder)
    (media,) = question.media.options[0]
    assert media.kind == "video" and media.is_effect_example
    assert probed(media_file(folder, media))["streams"]
    pmag("questions", "answer", question.id, "--pick", 1, "--pick", 2)
    (row,) = pmag("questions", "--all", "--json")["questions"]
    assert row["answer"]["picked"] == [
        {"number": 1, "label": "Ripped open", "effect": "Paper tear"},
        {"number": 2, "label": "Real laughs"},
    ]


@pytest.mark.parametrize(
    "question, is_up, said",
    [
        (showing("Paper tear", at=0.5), True, "takes no times"),
        (showing("Torn map"), True, "has no example video"),
        (showing("Paper tear"), False, "need the internet"),
    ],
)
def test_an_effect_that_can_not_be_shown_saves_nothing_and_says_what_to_do(
    folder, site, question, is_up, said
):
    site[0] = is_up

    error = fails("ask", json.dumps(question))

    assert said in error and "Fix:" in error
    assert said == "takes no times" or "leave out show for it" in error
    assert not asked.questions(folder)


def test_an_unknown_name_is_refused(folder):
    question = {"ask": "Which?", "show": [{"reference": "nowhere"}]}
    assert "Fix:" in fails("ask", json.dumps(question))
    assert not asked.questions(folder)


def test_a_failed_picture_saves_nothing(folder):
    question = {"ask": "Which?", "show": [{"clip": "c001"}, {"clip": "c999"}]}
    fails("ask", json.dumps(question))
    assert not asked.questions(folder)
    assert not list((folder.state / "cache/questions").iterdir())


def open_question(several=False):
    options = [{"label": "Warm"}, {"label": "Cool"}]
    return ask({"ask": "Which colours?", "options": options, "several": several})


def test_one_pick_unless_several(folder):
    open_question()
    assert "takes one pick" in fails("questions", "answer", 1, "--pick", 1, "--pick", 2)
    assert "no option 3" in fails("questions", "answer", 1, "--pick", 3)
    open_question(several=True)
    found = pmag("questions", "answer", 2, "--pick", 2, "--pick", 1)
    assert [each["label"] for each in found["answer"]["picked"]] == ["Warm", "Cool"]


def test_words_alone_answer_and_only_once(folder):
    open_question()
    found = pmag("questions", "answer", 1, "--words", "  Something\n greener ")
    assert found["answer"]["words"] == "Something greener"
    assert "already answered" in fails("questions", "answer", 1, "--pick", 1)
    assert "already answered" in fails("questions", "withdraw", 1)


def test_waiting_sees_an_answer_saved_meanwhile(folder):
    open_question()
    later = threading.Timer(0.7, asked.answer_question, [folder, 1, [2], None])
    later.start()
    found = pmag("questions", "wait", 1, "--seconds", 20)
    later.join()
    assert found["state"] == "answered"


def test_an_answer_is_to_read_until_claude_reads_it(folder, monkeypatch):
    open_question()
    assert pmag("status")["questions"] == {"open": [1], "answers_to_read": []}
    asked.answer_question(folder, 1, [1], None)
    pmag("questions")
    assert pmag("status")["questions"] == {"open": [], "answers_to_read": [1]}
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    assert pmag("questions")["questions"][0]["answer"]["picked"][0]["number"] == 1
    assert pmag("questions")["questions"] == []
    assert "questions" not in pmag("status")


def test_the_log_keeps_no_words(folder):
    open_question()
    pmag("questions", "answer", 1, "--words", "my secret")
    log = (folder.state / "activity.jsonl").read_text()
    assert "secret" not in log
    assert "Which colours" not in log


def test_two_projects_of_a_folder_keep_their_pictures_apart(folder):
    question = {"ask": "This one?", "show": [{"clip": "c001"}]}
    ask(question)
    [first] = asked.questions(folder)
    (folder.artifacts / "questions.json").unlink()
    ask(question)
    [second] = asked.questions(folder)
    assert first.id == second.id
    assert first.media.folder != second.media.folder
    assert asked.media_path(folder, first.media, "1.jpg").is_file()


@pytest.mark.parametrize("command", [["wait", 1], ["list"]])
def test_an_answer_stays_unread_when_it_can_not_be_printed(
    folder, monkeypatch, command
):
    open_question()
    asked.answer_question(folder, 1, [1], None)
    monkeypatch.setenv("PMAG_ACTOR", "claude")

    def gone(result):
        raise BrokenPipeError

    monkeypatch.setattr(cli, "_print_json", gone)
    fails("questions", *command)
    assert not asked.question(folder, 1).read


def test_a_wait_whose_parent_has_gone_stops_without_reading(folder, monkeypatch):
    open_question()
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    parents = iter([100])
    monkeypatch.setattr(os, "getppid", lambda: next(parents, 1))
    began = time.monotonic()
    assert "Fix:" in fails("questions", "wait", 1, "--seconds", 20)
    assert time.monotonic() - began < 5
    assert asked.question(folder, 1).state == "open"


@pytest.mark.parametrize(("who", "held"), [("claude", True), ("you-terminal", False)])
def test_only_claude_says_that_it_waits(folder, monkeypatch, who, held):
    open_question()
    monkeypatch.setenv("PMAG_ACTOR", who)
    seen = []

    def look_then_answer():
        seen.append(is_locked(asked.wait_lock(folder, 1), fcntl.LOCK_EX))
        asked.answer_question(folder, 1, [1], None)

    later = threading.Timer(0.2, look_then_answer)
    later.start()
    asked.wait_for(folder, 1, 20, os.getppid())
    later.join()
    assert seen == [held]
