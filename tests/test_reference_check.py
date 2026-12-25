import json
import shutil
import subprocess
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np
import pytest
import test_transitions
from helpers import pmag

from pocketmagpie import cli, reference, reference_check, sheets, to_fix
from pocketmagpie.assemble import Clip, Revision
from pocketmagpie.effects import Use
from pocketmagpie.ink import Ink
from pocketmagpie.project import ProjectSettings
from pocketmagpie.reference import OnScreenText, SameSong, SeenText, references_folder
from pocketmagpie.reference_check import (
    Place,
    Places,
    ReferenceCheck,
    ShownWord,
    Transitions,
    WordCheck,
    WordOff,
    compare_words,
    shown_words,
)
from pocketmagpie.state import CheckSettings, UserError, open_folder
from pocketmagpie.to_fix import reference_entries, reference_words_entry
from pocketmagpie.tools import find_tool

trip = test_transitions.trip
folder = test_transitions.folder
two_shots = test_transitions.two_shots
pytestmark = pytest.mark.usefixtures("drawn")

PLACE = {"x": 0.5, "y": 0.5, "height": 0.1, "width": 0.3}


def span(start: float, end: float, text: str, reel: float | None, y: float = 0.5):
    place = PLACE | {"y": y}
    return OnScreenText(start=start, end=end, text=text, reel=reel, **place)


def test_a_line_that_builds_up_is_read_word_by_word_at_its_reel_time():
    texts = [
        span(1, 2, "WHEN", 0),
        span(2, 3, "WHEN YOU", 1),
        span(3, 4, "WHEN YOU ARE", 2),
        span(5, 6, "WHEN", 4),
        span(6, 7, "OUTSIDE THE SONG", None),
        span(8, 9, "PAST THE REEL", 7),
        span(9, 10, reference.HIDDEN_PLACE, 5),
    ]
    found = shown_words(texts, 6, 30)
    assert [(each.word, each.at) for each in found] == [
        ("WHEN", 0),
        ("YOU", 1),
        ("ARE", 2),
        ("WHEN", 4),
    ]


def test_a_word_stays_up_until_no_text_carries_it_on():
    texts = [span(1, 2, "WHEN", 0), span(2, 3, "WHEN YOU", 1), span(4, 5, "WHEN", 3)]
    found = shown_words(texts, 9, 30)
    assert [(each.word, each.at, each.until) for each in found] == [
        ("WHEN", 0, 2),
        ("YOU", 1, 2),
        ("WHEN", 3, 4),
    ]


def test_a_line_that_builds_up_over_a_gap_of_two_frames_repeats_no_word():
    texts = [span(1, 1.933, "WHEN I", 1), span(2, 3, "I AM", 2)]
    assert [each.word for each in shown_words(texts, 6, 30)] == ["WHEN", "I", "AM"]


def test_a_word_sung_again_in_a_line_that_builds_up_counts_once_more():
    texts = [span(1, 2, "NA", 1), span(2, 3, "NA NA NA", 2)]
    assert [each.at for each in shown_words(texts, 6, 30)] == [1, 2, 2]


def test_a_word_already_up_when_the_reel_starts_is_compared_from_there():
    texts = [span(0.2, 0.8, "GONE", None), span(0.5, 1.5, "WHEN", None)]

    found = reference_check._on_the_reel(texts, -1, None)

    assert [(w.word, w.at, w.until) for w in shown_words(found, 6, 30)] == [
        ("WHEN", 0, 0.5)
    ]


def spans(*cuts: float, end: float = 9) -> list[reference.ShotSpan]:
    edges = [0, *cuts, end]
    return [reference.ShotSpan(a, b, b - a) for a, b in pairwise(edges)]


def a_run(first_shot: int, *clips: int) -> reference.Run:
    return reference.Run(
        start=0,
        end=1,
        first_shot=first_shot,
        shots=len(clips),
        length=1,
        beats=None,
        clips=list(clips),
    )


def test_each_clip_of_a_run_is_shown_at_the_middle_of_its_first_shot_on_the_reel():
    edges = [-3, -1, 2, 4, 6, 9, 12]
    theirs = [reference.ShotSpan(a, b, b - a) for a, b in pairwise(edges)]

    found = reference_check._run_moments(
        [a_run(1, 1, 2), a_run(3, 1, 2, 1), a_run(6, 3)], theirs, 6
    )

    assert [each.reel for each in found] == [1, 3, 5]


@pytest.mark.parametrize("late", [1 / 30, 0.05])
@pytest.mark.parametrize("apart", [2, 3, 4])
def test_cuts_that_are_all_a_little_late_are_all_matched(apart, late):
    theirs = [round(1 + n * apart / 30, 3) for n in range(8)]
    ours = [at + late for at in theirs]

    found = reference_check.compare_cuts(spans(*theirs), spans(*ours), (0, 9), 0.05)

    assert (found.matched, found.missing, found.extra) == (8, [], [])


@pytest.mark.parametrize(
    ("align", "first"), [("before", 30), ("centre", 38), ("after", 45)]
)
def test_the_cut_of_a_drafts_transition_is_the_middle_of_its_window(align, first):
    then = {"transition": "mix", "length": 0.5, "align": align}
    mixed = a_clip(1.5)
    mixed = mixed.model_copy(update={"then": type(mixed.then).model_validate(then)})
    cut = Revision.model_construct(
        clips=[mixed, a_clip(1.5)], settings=ProjectSettings()
    )

    one, _ = reference_check._draft_shots(cut, 30)

    assert one.end == pytest.approx((first + 7.5) / 30)


def test_a_shot_that_runs_past_the_overlap_counts_by_its_part_inside():
    theirs = spans(1, end=9)

    found = reference_check._run_side(theirs, [1, 2], (0, 2), 0, 2)

    assert (found.shots, found.average_shot, found.clips) == (2, 1, [1, 2])


def test_a_reference_placed_off_the_reel_is_said_to_be(looped):
    found = against(looped, 100)

    assert (found.cuts, found.runs, found.words) == (None, None, None)
    assert "--from" in found.missing["overlap"]
    assert found.missing["words"] == found.missing["overlap"]


def test_a_long_comparison_comes_in_pages_with_nothing_left_out(capsys):
    check = a_check([(f"WORD{n}", 0.5) for n in range(600)], 600)
    assert check.words is not None
    check.words.left_out = ["A"] * 600
    check.cuts = reference_check.CutsCompared(
        matched=1, missing=[1.5] * 400, extra=[2.5] * 400
    )

    def page(number):
        cli._print_comparison(check, as_json=True, page=number)
        printed = capsys.readouterr().out
        assert len(printed) <= cli.PAGE_LIMIT + 1
        return json.loads(printed)

    first = page(1)
    pages = [first, *(page(number) for number in range(2, first["pages"] + 1))]
    whole = check.model_dump(mode="json")
    for part, names in {
        "words": ["off", "left_out", "added"],
        "cuts": ["missing", "extra"],
    }.items():
        for name in names:
            rows = [row for each in pages for row in each[part][name]]
            assert rows == whole[part][name]
    assert first["words"]["matched"] == 600


def test_a_pair_is_taken_from_the_first_draft_frame_from_the_word_on():
    moments = [reference_check.Moment(0.517, "WHEN"), reference_check.Moment(1, "YOU")]

    assert sheets._one_for_each_frame(moments, 30) == [
        (16, 0.517, ["WHEN"]),
        (30, 1, ["YOU"]),
    ]


def test_a_repeated_word_is_paired_with_the_one_nearest_in_time():
    theirs = words(("NA", 1, 2, 0.5), ("NA", 3, 4, 0.5), ("NA", 5, 6, 0.5))
    ours = words(("NA", 3, 4, 0.5), ("NA", 5, 6, 0.5))

    found = compare_words(theirs, ours, 0.05, 10)

    assert (found.matched, found.off, found.left_out) == (2, [], ["NA"])


def test_words_are_paired_past_those_that_only_one_side_shows():
    theirs = words(*[(w, n, n + 1, 0.5) for n, w in enumerate("ABCDEF")])
    ours = words(*[(w, n, n + 1, 0.5) for n, w in enumerate("AXCYZF")])

    found = compare_words(theirs, ours, 0.05, 10)

    assert (found.matched, found.left_out, found.added) == (
        3,
        ["B", "D", "E"],
        ["X", "Y", "Z"],
    )


def test_the_words_left_out_and_a_caption_elsewhere_are_entries_of_their_own():
    check = a_check([], 2)
    assert check.words is not None
    check.words.left_out = ["FLAG", "OLDER"]
    check.words.place = Places(
        reference=Place(x=0.5, y=0.5, height=0.1),
        draft=Place(x=0.5, y=0.6, height=0.1),
    )

    found = reference_entries(check, CheckSettings())

    left_out, place = (each.line() for each in found)
    assert left_out == (
        "reference_left_out: 2 words of kai_reel that the draft doesn't show, or that "
        "can't be read in it: FLAG, OLDER"
    )
    assert place == (
        "reference_place: captions not where or as large as in kai_reel (x, y, height): "
        "0.5, 0.5, 0.1 there, 0.5, 0.6, 0.1 in the draft"
    )
    check.words.matched = 1
    assert reference_entries(check, CheckSettings()) == []


@pytest.mark.parametrize(
    ("x", "y", "height", "named"),
    [
        (0.54, 0.54, 0.119, False),
        (0.56, 0.5, 0.1, True),
        (0.5, 0.44, 0.1, True),
        (0.5, 0.5, 0.079, True),
    ],
)
def test_a_caption_is_named_only_beyond_the_allowed_place_and_size(x, y, height, named):
    check = a_check([], 2)
    assert check.words is not None
    check.words.place = Places(
        reference=Place(x=0.5, y=0.5, height=0.1),
        draft=Place(x=x, y=y, height=height),
    )
    assert bool(reference_entries(check, CheckSettings())) is named


def test_the_review_pack_is_printed_up_to_a_page(monkeypatch, tmp_path):
    class Pack:
        def model_dump(self, mode):
            return {"shots": ["a long reason"] * 600}

    monkeypatch.setattr(cli, "announced_folder", lambda: open_folder(tmp_path))
    monkeypatch.setattr(cli, "make_review_pack", lambda folder, events: Pack())
    monkeypatch.setattr(cli.watching, "event_actions", lambda folder: [])
    printed = []
    monkeypatch.setattr(cli, "say", lambda text="", err=False: printed.append(text))

    cli.review_pack_(as_json=True)

    assert "left_out" not in json.loads(printed[0])


def a_clip(length: float) -> Clip:
    clip = {"slot": 1, "shot": "s", "file": "f", "why": "", "in": 0, "out": length}
    return Clip.model_validate(clip | {"then": {"transition": "cut"}})


def words(*rows):
    return [ShownWord(word, at, until, 0.5, y, 0.1) for word, at, until, y in rows]


def test_words_are_paired_in_order_and_those_off_their_start_or_end_are_named():
    theirs = words(
        ("NA,", 1, 1.5, 0.2),
        ("OLDER", 2, 2.5, 0.2),
        ("NA", 3, 3.5, 0.4),
        ("GONE", 4, 4.5, 0.2),
        ("LAST", 5, 7, 0.2),
    )
    ours = words(
        ("na", 1.03, 1.53, 0.6),
        ("OLDER", 2.43, 2.5, 0.7),
        ("NA", 3, 3.8, 0.8),
        ("LAST", 5, 6, 0.7),
        ("NEW", 5.5, 6, 0.1),
    )
    found = compare_words(theirs, ours, 0.05, 6)
    assert found.matched == 4
    assert [tuple(dict(each).values()) for each in found.off] == [
        ("OLDER", 2, 2.43, 0.43, 0),
        ("NA", 3, 3, 0, 0.3),
    ]
    assert (found.left_out, found.added) == (["GONE"], ["NEW"])
    assert found.place is not None
    assert (found.place.reference.y, found.place.draft.y) == (0.2, 0.7)


def test_a_word_the_reference_keeps_past_the_reel_is_not_judged_on_its_end():
    theirs = words(("ONE", 1, 9, 0.5))
    [found] = compare_words(theirs, words(("ONE", 1.2, 4, 0.5)), 0.05, 6).off
    assert (found.off, found.until) == (0.2, None)


def a_check(off: list[tuple[str, float]], matched: int = 9) -> ReferenceCheck:
    named = [
        WordOff(word=w, reference=1, draft=1 + by, off=by, until=None) for w, by in off
    ]
    return ReferenceCheck(
        name="kai_reel",
        same_song=True,
        words=WordCheck(matched=matched, off=named, left_out=[], added=[], place=None),
        transitions=Transitions(reference={}, draft={}),
    )


def inked(ink: tuple[str, str | None] | None, *names: str) -> list[ShownWord]:
    drawn = ink and Ink(kind=ink[0], colour=ink[1])
    return [
        ShownWord(name, n, n + 1, 0.5, 0.5, 0.1, drawn) for n, name in enumerate(names)
    ]


def test_the_ink_of_each_video_is_the_most_common_of_its_matched_words():
    theirs = inked(("inverts", "#90b0a0"), "ONE", "TWO") + [
        each._replace(at=each.at + 2) for each in inked(("solid", "#ffffff"), "THREE")
    ]
    theirs[1] = theirs[1]._replace(ink=Ink(kind="inverts", colour="#a0c0b0"))
    ours = inked(None, "ONE", "TWO", "THREE")

    found = compare_words(theirs, ours, 0.05, 9).ink

    assert found.reference == Ink(kind="inverts", colour="#98b8a8")
    assert found.draft is None


@pytest.mark.parametrize(
    ("theirs", "ours", "line"),
    [
        (
            ("inverts", "#93baaa"),
            ("solid", "#ffffff"),
            (
                "reference_ink: the words of kai_reel invert what is behind them (text colour "
                "#93baaa, blend difference); the draft's are solid #ffffff"
            ),
        ),
        (
            ("see_through", None),
            ("solid", "#ffffff"),
            (
                "reference_ink: the words of kai_reel let the picture through; the draft's "
                "are solid #ffffff"
            ),
        ),
        (("solid", "#000000"), ("solid", "#ffffff"), None),
        (("inverts", "#93baaa"), None, None),
    ],
)
def test_captions_drawn_another_way_than_the_references_are_an_entry(
    theirs, ours, line
):
    words = inked(theirs, "ONE", "TWO")
    check = a_check([])
    check.words = compare_words(words, inked(ours, "ONE", "TWO"), 0.05, 9)

    found = [
        each.line()
        for each in reference_entries(check, CheckSettings())
        if each.what == "reference_ink"
    ]

    assert found == ([line] if line else [])


def test_the_words_off_their_times_are_one_entry_with_the_largest_first():
    entry = reference_words_entry(a_check([("WHEN", 0.24), ("OLDER", -0.43)]))
    assert entry is not None
    assert entry.line() == (
        "reference_words at 0.57 s: 2 of 9 words shown off the times of kai_reel: "
        "OLDER -0.43 s, WHEN +0.24 s"
    )


def test_an_entry_says_when_it_is_the_end_of_a_word_that_is_off():
    check = a_check([("WHEN", 0.1)])
    assert check.words is not None
    late = WordOff(word="FLAG", reference=2, draft=2, off=0, until=-0.5)
    check.words.off.append(late)
    entry = reference_words_entry(check)
    assert entry is not None
    assert entry.detail.endswith(": FLAG ends -0.5 s, WHEN +0.1 s")
    assert entry.at == 2


def test_an_entry_names_as_many_words_as_fit():
    entry = reference_words_entry(a_check([(f"WORD{n}", 0.5) for n in range(40)], 40))
    assert entry is not None
    assert entry.detail.startswith("40 of 40 words") and entry.detail.endswith(" s")
    assert len(entry.detail) <= 160


@pytest.mark.parametrize(
    ("off", "matched"), [([], 9), ([("ONE", 0.5)], 1)], ids=["none off", "one match"]
)
def test_there_is_no_entry_without_words_off_and_two_matches(off, matched):
    assert reference_words_entry(a_check(off, matched)) is None


def draft_with_a_reference(folder, monkeypatch):
    two_shots(folder, monkeypatch, {"transition": "mix", "length": 0.2})
    kept = references_folder(folder) / "kai_reel.mp4"
    kept.parent.mkdir(parents=True)
    kept.write_bytes((Path(__file__).parent / "synthetic/two_scenes.mp4").read_bytes())
    theirs = [span(0, 0.6, "HELLO", None), span(2, 3, "THERE", None)]
    ours = [span(0.5, 1, "Hello", None), span(0.8, 1, "friend", None)]
    monkeypatch.setattr(
        reference.Parts,
        "text",
        lambda self, video, every, shots: list(theirs if self.path == kept else ours),
    )
    return kept


def test_the_review_pack_compares_the_draft_with_the_reference_of_the_brief(
    folder, monkeypatch
):
    kept = draft_with_a_reference(folder, monkeypatch)
    assert pmag("review-pack")["reference"] is None
    pmag("brief", "set", "--reference", "kai_reel")
    monkeypatch.setattr(sheets, "_draws_words", lambda cut: True)
    place = SameSong(at=0, start=0, end=6, reel=0)
    monkeypatch.setattr(reference.Parts, "song", lambda self, *given: place)

    found = pmag("review-pack")["reference"]

    assert (found["name"], found["same_song"]) == ("kai_reel", True)
    assert found["words"]["matched"] == 1
    assert [each["word"] for each in found["words"]["off"]] == ["HELLO"]
    assert found["words"]["left_out"] == []
    assert found["words"]["added"] == ["friend"]
    assert found["transitions"] == {"reference": {"cut": 1}, "draft": {"mix": 1}}
    assert [Path(sheet).is_file() for sheet in found["sheets"]] == [True]
    kept.unlink()
    assert pmag("review-pack")["reference"] is None


def brief_comparison(folder, draft: Path, *effects: Use, follow="exactly"):
    pmag("brief", "set", "--reference", "kai_reel", "--follow", follow)
    cut = Revision.model_construct(
        clips=[a_clip(3)], settings=ProjectSettings(), effects=list(effects)
    )
    return sheets._brief_comparison(folder, cut, draft, 30, 3.0)


A_TITLE = Use.model_construct(effect="text", from_=0, to=1, settings={})


@pytest.fixture
def same_song(monkeypatch):
    place = SameSong(at=0, start=0, end=3, reel=0)
    monkeypatch.setattr(reference.Parts, "song", lambda self, *given: place)


def test_no_picture_is_read_for_words_when_the_edit_draws_none(
    two_videos, same_song, monkeypatch
):
    monkeypatch.setattr(reference, "recognise_text", None)

    found = brief_comparison(*two_videos)

    assert found.words is None and "draws no words" in found.missing["words"]
    assert found.cuts is not None


@pytest.mark.parametrize("follow", ["feel", "scenes"])
def test_no_picture_is_read_for_words_when_only_the_feel_or_the_scenes_are_followed(
    two_videos, same_song, monkeypatch, follow
):
    monkeypatch.setattr(reference, "recognise_text", None)

    found = brief_comparison(*two_videos, A_TITLE, follow=follow)

    assert found.words is None and follow in found.missing["words"]


def test_a_sign_in_the_scene_is_not_compared():
    caption = span(0, 1, "RUN", None)
    sign = span(0, 1, "FINISH", None).model_copy(update={"moves": True})

    assert reference_check._on_the_reel([caption, sign], 0, None) == [
        caption.model_copy(update={"reel": 0})
    ]


def test_the_draft_check_gives_up_on_words_that_take_too_long_to_read(
    two_videos, same_song, monkeypatch
):
    assert brief_comparison(*two_videos, A_TITLE).words.matched == 3
    folder, _ = two_videos
    shutil.rmtree(folder.state / "cache/references")
    now = iter(range(0, 10_000, 40))
    monkeypatch.setattr(reference, "monotonic", lambda: next(now))
    monkeypatch.setattr(sheets, "monotonic", lambda: 0)

    found = brief_comparison(*two_videos, A_TITLE)

    assert found.words is None and "too long" in found.missing["words"]
    assert next(now) < 200


def test_the_draft_alone_is_compared_from_the_reel_second_that_is_given(
    folder, monkeypatch
):
    draft_with_a_reference(folder, monkeypatch)

    unplaced = pmag("reference", "kai_reel", "--draft")
    assert unplaced["words"] is None and "--from" in unplaced["missing"]["words"]

    found = pmag("reference", "kai_reel", "--draft", "--from", "0.2")

    assert found["same_song"] is False
    [late] = found["words"]["off"]
    assert (late["word"], late["off"], late["until"]) == ("HELLO", 0.3, 0.2)


WORDS_OF_COLOURS = {0: "WHEN", 1: "OLDER", 2: "FLAG"}


def colour_reader(picture):
    lit = [channel for channel, level in enumerate(picture.mean((0, 1))) if level > 128]
    return [SeenText(WORDS_OF_COLOURS[each], 0.5, 0.5, 0.1, 0.3) for each in lit]


def a_video_of_words(path: Path, shown: list[tuple[int, int, int]]) -> None:
    pictures = np.zeros((90, 96, 54, 3), np.uint8)
    for channel, first, stop in shown:
        pictures[first:stop, :, :, channel] = 255
    path.parent.mkdir(parents=True, exist_ok=True)
    command = [find_tool("ffmpeg"), "-f", "rawvideo", "-pix_fmt", "rgb24"]
    command += ["-s", "54x96", "-r", "30", "-i", "-", "-pix_fmt", "yuv420p", path]
    subprocess.run(command, input=pictures.tobytes(), check=True, capture_output=True)


@pytest.fixture
def two_videos(tmp_path, monkeypatch):
    monkeypatch.setattr(reference, "can_read_text", lambda: True)
    monkeypatch.setattr(reference, "recognise_text", colour_reader)
    folder = open_folder(tmp_path)
    theirs = references_folder(folder) / "kai_reel.mp4"
    a_video_of_words(theirs, [(0, 15, 30), (1, 30, 45), (2, 60, 75)])
    ours = tmp_path / "draft.mp4"
    a_video_of_words(ours, [(0, 24, 39), (1, 39, 54), (2, 69, 87)])
    return folder, ours


def compared(folder, draft: Path):
    cut = Revision.model_construct(clips=[a_clip(3)], settings=ProjectSettings())
    return sheets._against_reference(folder, cut, draft, 30, 3.0, "kai_reel", 0)


def test_the_words_of_a_rendered_draft_are_timed_as_those_of_the_reference(two_videos):
    found = compared(*two_videos)

    assert found.words is not None
    assert [
        (w.word, w.reference, w.draft, w.off, w.until) for w in found.words.off
    ] == [
        ("WHEN", 0.5, 0.8, 0.3, 0.3),
        ("OLDER", 1.0, 1.3, 0.3, 0.3),
        ("FLAG", 2.0, 2.3, 0.3, 0.4),
    ]


def test_only_words_in_the_part_that_is_the_song_are_compared(two_videos, monkeypatch):
    place = SameSong(at=0, start=0, end=1.5, reel=0)
    monkeypatch.setattr(reference.Parts, "song", lambda self, *given: place)
    cut = Revision.model_construct(clips=[a_clip(3)], settings=ProjectSettings())
    folder, draft = two_videos

    found = sheets._against_reference(folder, cut, draft, 30, 3.0, "kai_reel", None)

    assert found.words is not None
    assert (found.words.matched, found.words.added) == (2, ["FLAG"])


def test_without_a_text_reader_the_comparison_says_why_there_are_no_words(
    two_videos, monkeypatch
):
    monkeypatch.setattr(reference, "can_read_text", lambda: False)

    found = compared(*two_videos)

    assert found.words is None and "Fix: just setup" in found.missing["words"]


def lit_channels(picture) -> list[bool]:
    return (picture.mean((0, 1)) > 128).tolist()


def test_a_sheet_shows_the_reference_left_of_the_draft_at_the_same_reel_time(
    two_videos,
):
    folder, draft = two_videos
    cut = Revision.model_construct(clips=[a_clip(3)], settings=ProjectSettings())

    [file] = sheets._against_reference(
        folder, cut, draft, 30, 3.0, "kai_reel", 0.2
    ).sheets

    sheet = cv2.imread(file)[..., ::-1]
    cell = sheet.shape[1] // 6
    row = [
        lit_channels(sheet[sheets.CAPTION_PIXELS + 40 :][:40, left + 40 :][:, :40])
        for left in range(0, 6 * cell, cell)
    ]
    red, nothing = [True, False, False], [False, False, False]
    assert row == [nothing, nothing, red, nothing, red, red]


def test_a_word_up_when_the_reference_ends_is_not_judged_on_its_end(two_videos):
    folder, draft = two_videos
    theirs = references_folder(folder) / "kai_reel.mp4"
    theirs.unlink()
    a_video_of_words(theirs, [(0, 15, 30), (2, 60, 90)])
    a_video_of_words(draft.with_name("longer.mp4"), [(0, 15, 30), (2, 66, 80)])

    found = compared(folder, draft.with_name("longer.mp4"))

    assert found.words is not None
    assert [(w.word, w.off, w.until) for w in found.words.off] == [("FLAG", 0.2, None)]


def test_shots_of_the_reference_that_cant_be_read_are_said_so(two_videos, monkeypatch):
    def unreadable(*given):
        raise UserError("broken")

    monkeypatch.setattr(reference, "find_shots", unreadable)

    found = compared(*two_videos)

    assert found.missing["shots"] == "broken"
    assert (found.cuts, found.runs) == (None, None)
    assert found.transitions.reference is None


def textured(seed: int) -> np.ndarray:
    grain = np.random.default_rng(seed).integers(30, 230, (16, 9), np.uint8)
    wall = np.kron(grain, np.ones((6, 6), np.uint8))
    return np.stack([wall] * 3, -1)


def a_video_of_shots(path: Path, *shots: tuple[int, int]) -> None:
    pictures = [
        np.roll(textured(seed), n // 4, axis=1)
        for seed, frames in shots
        for n in range(frames)
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    command = [find_tool("ffmpeg"), "-y", "-f", "rawvideo", "-pix_fmt", "rgb24"]
    command += ["-s", "54x96", "-r", "30", "-i", "-", "-pix_fmt", "yuv420p", path]
    subprocess.run(
        command, input=np.stack(pictures).tobytes(), check=True, capture_output=True
    )


@pytest.fixture
def looped(tmp_path):
    folder = open_folder(tmp_path)
    theirs = references_folder(folder) / "kai_reel.mp4"
    a_video_of_shots(theirs, (1, 15), (2, 15), (1, 15), (2, 15), (3, 60))
    ours = tmp_path / "draft.mp4"
    a_video_of_shots(ours, (4, 15), (5, 16), (4, 35), (5, 54))
    clips = [a_clip(frames / 30) for frames in (15, 16, 35, 54)]
    cut = Revision.model_construct(clips=clips, settings=ProjectSettings())
    return folder, cut, ours


def against(looped, starts_at: float | None = 0):
    folder, cut, draft = looped
    return sheets._against_reference(folder, cut, draft, 30, 4.0, "kai_reel", starts_at)


def test_each_cut_of_the_reference_is_looked_for_in_the_draft(looped):
    found = against(looped).cuts

    assert found is not None
    assert (found.matched, found.missing, found.extra) == (2, [1.5, 2.0], [2.2])


def test_cuts_are_compared_only_where_the_reference_and_the_reel_overlap(looped):
    found = against(looped, -2.0).cuts

    assert found is not None
    assert (found.matched, found.missing, found.extra) == (0, [], [0.5, 1.033])


def test_cuts_are_paired_nearest_first_and_only_when_near_enough():
    def shots(*cuts: float):
        edges = [0, *cuts, 9]
        return [reference.ShotSpan(a, b, b - a) for a, b in pairwise(edges)]

    found = reference_check.compare_cuts(
        shots(1, 1.08, 3), shots(1.05, 3.06), (0, 9), 0.05
    )

    assert (found.matched, found.missing, found.extra) == (1, [1, 3], [3.06])


def test_each_run_of_the_reference_is_set_beside_the_draft(looped):
    loop, held = against(looped).runs or []

    assert (loop.start, loop.end, loop.on_time) == (0, 2.0, 2)
    assert loop.reference.model_dump() == {
        "shots": 4,
        "average_shot": 0.5,
        "clips": [1, 2, 1, 2],
    }
    assert loop.draft.clips == [1, 2, 1] and loop.draft.shots == 3
    assert (held.start, held.end, held.reference.clips) == (2.0, 4.0, [3])
    assert held.draft.clips == [2] and held.on_time == 0


def test_cuts_and_runs_are_unknown_when_the_two_are_not_lined_up(looped):
    found = against(looped, None)

    assert (found.cuts, found.runs) == (None, None)
    assert found.look is not None and found.sheets


def test_the_look_of_each_video_is_a_median_and_a_spread_over_its_shots(looped):
    found = against(looped).look

    assert found is not None and found.reference is not None
    lights = [reference.look(textured(n)[None], 0, 1).light for n in (1, 2, 1, 2, 3)]
    assert found.reference.light.median == pytest.approx(np.median(lights), abs=0.02)
    assert found.draft.saturation.median == pytest.approx(0, abs=0.02)
    ours = [reference.look(textured(n)[None], 0, 1).light for n in (4, 5, 4, 5)]
    spread = np.subtract(*np.percentile(ours, [75, 25]))
    assert found.draft.light.spread == pytest.approx(spread, abs=0.02)


def test_the_sheets_show_each_clip_of_each_run(looped, monkeypatch):
    shown = []
    monkeypatch.setattr(
        sheets,
        "_side_by_side_sheet",
        lambda folder, found, video, fps, pairs, number: (
            shown.extend(each.reel for each in pairs) or "sheet.jpg"
        ),
    )

    against(looped)

    assert shown == [0.25, 0.75, 3.0]


def test_missing_cuts_are_an_entry_that_names_the_worst_run(looped):
    check = against(looped)

    [entry] = reference_entries(check, CheckSettings())

    assert entry.line() == (
        "reference_cuts at 0 s: 2 of 4 cuts of kai_reel have no cut in the draft "
        "within 0.05 s, 1 extra; most in 0.00-2.00 s: 4 shots there, 3 in the draft"
    )


def test_extra_cuts_alone_are_an_entry_without_a_run(looped):
    check = against(looped)
    assert check.cuts is not None
    check.cuts.missing = []

    [entry] = reference_entries(check, CheckSettings())

    assert entry.at is None and entry.detail.endswith("within 0.05 s, 1 extra")


@pytest.mark.parametrize(
    ("clips", "named"),
    [([1, 2, 1, 2], []), ([1, 2, 3, 4], [[1, 2]])],
    ids=["a loop", "no repeat"],
)
def test_footage_repeated_where_the_reference_loops_is_no_entry(looped, clips, named):
    check = against(looped)
    assert check.runs is not None
    check.runs[0].reference.clips = clips
    shots = [a_clip(0.5), a_clip(0.5)]

    looped_spans = to_fix._looped_spans(check, 0.05)
    found = to_fix._repeated(shots, [0, 0.5], 30, looped_spans)

    assert [each.shots for each in found] == named


def test_the_printed_comparison_names_cuts_and_runs(looped, capsys):
    cli._print_comparison(against(looped), as_json=False, page=1)

    printed = capsys.readouterr().out
    assert "Cuts: 2 matched; missing at 1.5 2 s; extra at 2.2 s" in printed
    assert (
        "Run 0-2 s: reference 4 shots of 0.5 s, clips 1 2 1 2; draft 3 shots of "
        "0.733 s, clips 1 2 1; 2 cuts on time"
    ) in printed
