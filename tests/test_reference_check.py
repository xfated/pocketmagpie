import json
from pathlib import Path

import pytest
import test_transitions
from helpers import pmag

from pocketmagpie import reference
from pocketmagpie.assemble import Clip, Revision
from pocketmagpie.cli import _print_json
from pocketmagpie.effects import find
from pocketmagpie.effects.base import Use
from pocketmagpie.effects.text import words_and_arrivals
from pocketmagpie.insets import Inset
from pocketmagpie.reference import OnScreenText, SameSong, references_folder
from pocketmagpie.reference_check import (
    PaceSide,
    ReferenceCheck,
    ShownWord,
    Transitions,
    WordCheck,
    WordOff,
    compare_words,
    draft_words,
    pace_side_by_side,
    reference_words,
)
from pocketmagpie.to_fix import reference_words_entry

trip = test_transitions.trip
folder = test_transitions.folder
two_shots = test_transitions.two_shots
pytestmark = pytest.mark.usefixtures("drawn")

TEXT = {"font": "DejaVu Sans", "size": 0.1, "colour": "white"}
PLACE = {"x": 0.5, "y": 0.5, "height": 0.1}


def arrivals(words: str, **settings):
    valid = find("text").settings.model_validate(TEXT | settings | {"words": words})
    return [(word, pytest.approx(at)) for word, at in words_and_arrivals(dict(valid))]


@pytest.mark.parametrize(
    ("settings", "found"),
    [
        ({"piece": "word", "gap": 0.5, "delay": 0.1}, [0.1, 0.6, 1.1]),
        ({"piece": "word", "times": [0, 0.3, 0.9]}, [0, 0.3, 0.9]),
        ({"piece": "word", "gap": 0.5, "order": "backward"}, [1.0, 0.5, 0]),
        ({"piece": "line", "gap": 0.5}, [0, 0, 0.5]),
        ({"piece": "letter", "gap": 0.1}, [0, 0.4, 0.7]),
        ({"piece": "all", "delay": 0.2}, [0.2, 0.2, 0.2]),
    ],
)
def test_each_word_of_a_text_arrives_with_its_piece(settings, found):
    words = arrivals("WHEN YOU\nOLD", **settings)
    assert words == list(zip(["WHEN", "YOU", "OLD"], found, strict=True))


def test_pieces_in_a_random_order_arrive_as_the_page_draws_them():
    words = arrivals("A B C D E", piece="word", gap=1, order="random", seed=3)
    assert [at for _, at in words] == [3, 2, 0, 4, 1]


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
    found = reference_words(texts, 6)
    assert [(each.word, each.at) for each in found] == [
        ("WHEN", 0),
        ("YOU", 1),
        ("ARE", 2),
        ("WHEN", 4),
    ]


def a_clip(length: float, then: dict | None = None) -> Clip:
    return Clip(
        slot=1,
        shot="s",
        file="f",
        in_=0,
        out=length,
        why="",
        then=then or {"transition": "cut"},
    )


def a_revision(clips=(), effects=(), insets=()) -> Revision:
    return Revision.model_construct(
        clips=list(clips), effects=list(effects), insets=list(insets)
    )


def test_the_draft_shows_the_words_of_its_texts_and_text_cut_outs_in_the_reel():
    def text(start: float, words: str, y: float) -> Use:
        settings = TEXT | {"words": words, "y": y}
        return Use.model_validate(
            {"effect": "text", "from": start, "to": 9, "settings": settings}
        )

    inset = Inset.model_validate(
        {
            "shot": "s",
            "file": "f",
            "in": 0,
            "out": 1,
            "from": 0.5,
            "to": 1.5,
            "box": {"width": 1, "height": 1},
            "matte": {
                "matte": "text",
                "settings": {"words": "BIG", "font": "DejaVu Sans", "size": 0.3},
            },
        }
    )
    cut = a_revision(
        effects=[text(1, "BELOW", 0.8), text(1, "ABOVE", 0.2), text(7, "LATE", 0.5)],
        insets=[inset],
    )
    assert [(each.word, each.at) for each in draft_words(cut, 6)] == [
        ("BIG", 0.5),
        ("ABOVE", 1),
        ("BELOW", 1),
    ]


def words(*pairs):
    return [ShownWord(word, at, 0.5, 0.5) for word, at in pairs]


def test_words_are_paired_in_order_and_only_those_off_their_time_are_named():
    theirs = words(("NA,", 1), ("OLDER", 2), ("NA", 3), ("GONE", 4))
    ours = words(("na", 1.05), ("OLDER", 2.43), ("NA", 3.3), ("NEW", 5))
    found = compare_words(theirs, ours, 0.1)
    assert found.matched == 3
    assert [tuple(each) for each in (dict(each).values() for each in found.off)] == [
        ("OLDER", 2, 2.43, 0.43),
        ("NA", 3, 3.3, 0.3),
    ]
    assert (found.left_out, found.added) == (["GONE"], ["NEW"])


def a_check(off: list[tuple[str, float]], matched: int = 9) -> ReferenceCheck:
    named = [WordOff(word=w, reference=1, draft=1 + by, off=by) for w, by in off]
    return ReferenceCheck(
        name="kai_reel",
        same_song=True,
        words=WordCheck(matched=matched, off=named, left_out=[], added=[]),
        pace=[],
        transitions=Transitions(reference={}, draft={}),
    )


def test_the_words_off_their_times_are_one_entry_with_the_largest_first():
    entry = reference_words_entry(a_check([("WHEN", 0.24), ("OLDER", -0.43)]))
    assert entry is not None
    assert entry.line() == (
        "reference_words at 0.57 s: 2 of 9 words shown off the times of kai_reel: "
        "OLDER -0.43 s, WHEN +0.24 s"
    )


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


def test_the_pace_of_both_is_counted_in_the_same_parts_of_the_reel():
    def shot(start: float, end: float):
        return reference.ShotSpan(start, end, end - start)

    theirs = [shot(-2, 1), shot(1, 4), shot(4, 7)]
    ours = [shot(0, 6), shot(6, 8)]
    found = pace_side_by_side(theirs, ours, 8, 4)
    assert [(p.start, p.end, p.reference, p.draft) for p in found] == [
        (0, 4, PaceSide(cuts=1, average_shot=3), PaceSide(cuts=0, average_shot=6)),
        (4, 8, PaceSide(cuts=1, average_shot=3), PaceSide(cuts=1, average_shot=2)),
    ]


def test_the_review_pack_compares_the_draft_with_the_reference_of_the_brief(
    folder, monkeypatch
):
    two_shots(folder, monkeypatch, {"transition": "mix", "length": 0.2})
    kept = references_folder(folder) / "kai_reel.mp4"
    kept.parent.mkdir(parents=True)
    kept.write_bytes((Path(__file__).parent / "synthetic/two_scenes.mp4").read_bytes())
    assert pmag("review-pack")["reference"] is None
    pmag("brief", "set", "--reference", "kai_reel")
    texts = [span(0, 1, "HELLO", None), span(2, 3, "THERE", None)]
    monkeypatch.setattr(reference.Parts, "text", lambda self, video, every: list(texts))
    place = SameSong(at=0, start=0, end=6, reel=0)
    monkeypatch.setattr(reference.Parts, "song", lambda self, folder, at: place)
    edit = pmag("build")
    words = TEXT | {"words": "Hello there", "piece": "word", "times": [0, 0.3]}
    effect = {"effect": "text", "from": 0.5, "to": 1.0, "settings": words}
    pmag("build", json.dumps({"clips": edit["clips"], "effects": [effect]}))

    pack = pmag("review-pack")

    found = pack["reference"]
    assert (found["name"], found["same_song"]) == ("kai_reel", True)
    assert found["words"]["matched"] == 1
    assert [each["word"] for each in found["words"]["off"]] == ["HELLO"]
    assert found["words"]["left_out"] == []
    assert found["words"]["added"] == ["there"]
    assert found["transitions"] == {
        "reference": {"cut": 1},
        "draft": {"mix": 1},
    }
    assert [part["reference"]["cuts"] for part in found["pace"]] == [0]
    kept.unlink()
    assert pmag("review-pack")["reference"] is None


def test_a_long_review_pack_is_cut_elsewhere_before_its_comparison(capsys):
    _print_json(
        {
            "reference": {"left_out": ["word"] * 300, "name": "kai_reel"},
            "shots": [{"why": "a long reason"}] * 600,
        }
    )
    printed = json.loads(capsys.readouterr().out)
    assert len(printed["reference"]["left_out"]) == 300
    assert printed["left_out"].keys() == {"shots"}
