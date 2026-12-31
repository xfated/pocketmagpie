import threading

import pytest
from test_server import add_cut, keep_pitches

from pocketmagpie import wishes
from pocketmagpie.notes import brief, set_brief
from pocketmagpie.plans import save_plan
from pocketmagpie.state import Director, open_folder
from pocketmagpie.wishes import permit_first_draft, shown_wishes


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "you-ui")
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def test_light_nobody_chose_shows_as_on_only_before_the_first_cut(folder):
    before = shown_wishes(folder)
    assert (before.guiding_light, before.has_cut, before.begun) == (True, False, False)
    assert (before.next_draft, before.song, before.inspo) == (1, None, None)
    add_cut(folder, 1)
    after = shown_wishes(folder)
    assert (after.guiding_light, after.has_cut, after.begun) == (False, True, True)
    set_brief(folder, {"guiding_light": True})
    assert shown_wishes(folder).guiding_light
    assert shown_wishes(folder).waiting == ["guiding_light"]


def test_make_my_video_permits_one_draft_once(folder):
    permit_first_draft(folder)
    saved = brief(folder)
    assert (saved.one_pass, saved.paths, saved.guiding_light) == (True, 1, True)
    assert saved.from_page == ["guiding_light", "director"]
    assert saved.director is Director.story_first
    assert not saved.waiting
    permit_first_draft(folder)
    assert brief(folder).at == saved.at
    set_brief(folder, {"director": Director.movie, "guiding_light": False})
    permit_first_draft(folder)
    saved = brief(folder)
    assert (saved.director, saved.guiding_light) == (Director.movie, False)


@pytest.mark.parametrize(
    "already",
    [
        lambda folder: set_brief(folder, {"paths": 2}),
        lambda folder: keep_pitches(folder, 1),
        lambda folder: save_plan(folder, "The sea, then the town."),
        lambda folder: add_cut(folder, 1),
    ],
    ids=["paths", "pitches", "plan", "cut"],
)
def test_make_my_video_changes_nothing_once_more_was_agreed(folder, already):
    already(folder)
    before = brief(folder)
    permit_first_draft(folder)
    assert brief(folder) == before


def test_a_director_saved_while_the_first_draft_is_permitted_is_kept(
    folder, monkeypatch
):
    other = threading.Thread(
        target=set_brief, args=[folder, {"director": Director.movie}]
    )

    def meanwhile(_):
        other.start()
        other.join(0.2)
        return []

    monkeypatch.setattr(wishes, "pitches", meanwhile)
    permit_first_draft(folder)
    other.join()
    assert brief(folder).director is Director.movie
