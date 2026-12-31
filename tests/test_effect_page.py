import json

import pytest
from helpers import pmag
from test_effect_choices import GUIDE, keep_technique
from test_server import address, ask, post

from pocketmagpie import effect_choices, effect_examples
from pocketmagpie.state import activities, open_folder
from pocketmagpie.taste import VIDEO_TYPES

__all__ = ["address"]


@pytest.fixture
def trip(tmp_path):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def got(address, path):
    status, _, body = ask(address, path)
    assert status == 200, body
    return json.loads(body)


def sent(address, name, /, **details):
    status, answer = post(address, f"effects/{name}", **details)
    assert status == 200, answer
    return answer


def refused(address, name, /, **details):
    status, answer = post(address, f"effects/{name}", **details)
    assert status == 400, answer
    return answer["error"]


def answers(address):
    return {each["effect"]: each for each in got(address, "/api/effects")["answers"]}


def logged(folder):
    return [line.command for line in activities(folder)]


def test_the_list_says_what_each_effect_is_and_where_its_example_is(
    address, monkeypatch
):
    monkeypatch.setattr(effect_examples, "is_new", lambda added, _: added is not None)

    found = got(address, "/api/effects/list")["effects"]

    listed = {each["name"]: each for each in found}
    assert (listed["Whip"]["kind"], listed["Whip"]["kinds"]) == (
        "transition",
        ["transition"],
    )
    assert listed["Whip"]["transition_types"] == ["camera_move"]
    assert listed["Neon title"]["kind"] == "text"
    flash = listed["Flash"]
    assert flash["example"] == {
        "video": "/effect-example/flash.mp4",
        "still": "/effect-example/flash.jpg",
    }
    assert flash["ways"] == [
        {
            "name": "In two halves",
            "is_new": True,
            "video": "/effect-example/flash-in-two-halves.mp4",
            "still": "/effect-example/flash-in-two-halves.jpg",
        }
    ]
    assert {"name": "Flash on a beat", "variant": "inside a shot"} in flash["earlier"]
    assert listed["Rounded frame"]["example"] is None
    assert flash["plain"] and flash["moves"]
    is_new = [each["is_new"] for each in found]
    assert is_new == sorted(is_new, reverse=True) and flash["is_new"]


def test_the_page_taps_answers_and_forgets_and_each_change_is_logged(address, trip):
    assert sent(address, "tap", effect="Whip", choice="liked") == {"saved": True}
    assert sent(address, "tap", effect="Flash", choice="none") == {"saved": True}
    held = {"effect": "Whip", "choice": "sometimes", "condition": "On hard hits"}
    sent(address, "answer", **held, video_types=["cinematic"])
    assert sent(address, "tap", effect="Whip", choice="disliked") == {"saved": False}

    assert answers(address)["Whip"] == held | {
        "video_types": ["cinematic"],
        "guide": "",
        "is_own": False,
        "only_rules_out": False,
        "holds_more": True,
        "look": None,
    }
    sent(address, "forget", effect="Whip")
    sent(address, "forget", effect="Whip")
    assert answers(address) == {}
    assert logged(trip) == [
        "effect-choice like -- <text>",
        "effect-choice sometimes --condition <text> --video-type --",
        "effect-choice forget -- <text>",
    ]


def test_an_own_effect_keeps_its_guide_and_names_its_saved_look(address):
    keep_technique("wall_of_pictures", about=GUIDE)
    pmag(
        *("effect-choice", "like", "Picture wall", "--own-name", "--guide", GUIDE),
        *("--video-type", "slow mornings"),
    )

    sent(address, "answer", effect="Picture wall", choice="disliked")

    own = answers(address)["Picture wall"]
    assert (own["is_own"], own["guide"], own["look"]) == (
        True,
        GUIDE,
        "wall_of_pictures",
    )
    pmag(
        *("effect-choice", "like", "Picture wall", "--own-name"),
        *("--video-type", "slow mornings"),
    )
    offered = got(address, "/api/effects")["video_types"]
    assert offered == [*VIDEO_TYPES, "slow mornings"]


def test_every_kind_of_video_ticked_is_kept_as_every_video(address):
    every = [name.upper() for name in VIDEO_TYPES]

    sent(address, "answer", effect="Whip", choice="liked", video_types=every)

    assert effect_choices.every()[0].video_types == []


@pytest.mark.parametrize(
    "name, details",
    [
        ("tap", {"choice": "liked"}),
        ("answer", {"choice": "liked"}),
        ("answer", {"choice": "liked", "guide": GUIDE}),
    ],
)
def test_an_unknown_effect_is_refused(address, name, details):
    assert "no effect called Gold wall" in refused(
        address, name, effect="Gold wall", **details
    )
    assert effect_choices.every() == []


@pytest.mark.parametrize("name", ["tap", "answer", "forget"])
def test_a_change_without_the_key_is_refused(address, name):
    body = json.dumps({"effect": "Whip", "choice": "liked"})
    headers = {"Origin": f"http://{address}"}

    status = ask(address, f"/api/effects/{name}", "POST", body=body, **headers)[0]

    assert status == 403
    assert effect_choices.every() == []


def test_an_example_is_sent_from_the_disk_and_no_other_name(address, monkeypatch):
    kept = effect_examples.folder() / "flash.jpg"
    kept.parent.mkdir(parents=True)
    kept.write_bytes(b"a still")
    monkeypatch.setattr(effect_examples, "keep_pinned", lambda *_, **__: None)

    status, headers, body = ask(address, "/effect-example/flash.jpg")

    assert (status, headers["content-type"], body) == (200, "image/jpeg", b"a still")
    for name in ("other.mp4", "..%2Fconfig.json"):
        assert ask(address, f"/effect-example/{name}")[0] == 404
