import json

import pytest
from helpers import every_page
from test_moments import add, make_folder, pmag

from pocketmagpie import presets, tags
from pocketmagpie.moments import add_moment
from pocketmagpie.notes import set_note
from pocketmagpie.state import UserError, activities
from pocketmagpie.watch import ClipNotes, ClipResult, Event, Queue, StillShape


@pytest.fixture
def folder(tmp_path):
    return make_folder(tmp_path)


@pytest.fixture
def watched(monkeypatch):
    found = {}

    def saved_parts(folder, files):
        assert folder.root
        return {file.clip: found[file.clip] for file in files if file.clip in found}

    monkeypatch.setattr(tags, "saved_parts", saved_parts)
    return found


def part(arc="", start=0.0, end=7.504, events=(), shapes=(), camera_in="", sounds=None):
    notes = ClipNotes(
        action_arc=arc,
        camera="",
        mood="",
        events=[Event(what=what, sure=sure) for what, sure in events],
        shapes=[StillShape(what=what, where="upper left") for what in shapes],
        camera_in=camera_in,
        sound_sources=sounds,
    )
    return ClipResult(clip="c001", start=start, end=end, watched=False, notes=notes)


def tags_of(folder, clip="c001"):
    [found] = tags.tagged_clips(folder, [clip]) or [None]
    return [tag.tag for tag in found.tags] if found else []


def spans_of(folder, tag, clip="c001"):
    [found] = tags.tagged_clips(folder, [clip])
    [spans] = [each.spans for each in found.tags if each.tag == tag]
    return [(span.start, span.end) for span in spans]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Two cars pass a waterfall.", ["car", "waterfall"]),
        ("A cable car climbs.", ["cable car"]),
        ("An ice cream by the rainforest under a rainbow.", ["rainbow", "forest"]),
        ("Trails of smoke, and a view of the skyline.", []),
        ("A trail of lights.", []),
        ("A couple of ducks swim.", ["bird", "animal"]),
        ("People watch birds sing.", ["bird", "animal", "people"]),
        ("Sunlight streams through a window.", []),
        ("A man sits by the running river.", ["river", "people"]),
        ("A woman presents a cake.", ["cake", "people"]),
        ("This isn't a whale, it's a balloon.", ["balloon"]),
        ("Not a whale but a balloon.", ["balloon"]),
        ("No way! A balloon.", ["balloon"]),
        ("A passenger train runs past.", ["train"]),
        ("A child runs down a trail.", ["running", "trail", "people"]),
        ("People wait by a trail. They walk.", ["walking", "trail", "people"]),
        (
            "Two dogs play near people. The dogs sit. They run.",
            ["dog", "animal", "people"],
        ),
        ("A bird's-eye view of a train car and light trails.", ["train"]),
        ("A waterfall fills a pool.", ["waterfall"]),
        ("A bird searches for food.", ["bird", "animal"]),
        ("There is no car, and nobody sees a boat.", ["boat"]),
        ("A lake without boats. A river.", ["lake", "river"]),
        ("A dog walks.", ["dog", "animal"]),
        ("A dog walks beside a man.", ["dog", "animal", "people"]),
        ("A man waits. A dog walks.", ["dog", "animal", "people"]),
        ("A person in light shoes walks.", ["walking", "people"]),
        ("Hikers on a path.", ["walking", "trail", "people"]),
        ("A man stands by running water.", ["people"]),
        ("A sea lion and a hot dog.", ["seal", "animal"]),
    ],
)
def test_text_gives_the_tags_it_speaks_of(folder, watched, text, expected):
    watched["c001"] = [part(text)]
    assert sorted(tags_of(folder)) == sorted(expected)


def test_events_count_only_when_sure_and_shapes_count(folder, watched):
    watched["c001"] = [
        part(events=[("A train passes", True), ("A boat", False)], shapes=["a bridge"])
    ]
    assert tags_of(folder) == ["train", "bridge"]


def test_walking_when_the_camera_on_foot_moves_forward_on_a_trail(folder, watched):
    arc = "The camera moves slowly forward along a path."
    watched["c001"] = [part(arc, camera_in="on foot")]
    watched["c002"] = [part(arc, camera_in="standing still")]
    watched["c003"] = [
        part("The camera moves forward along a road.", camera_in="on foot")
    ]
    assert [tags_of(folder, clip) for clip in ("c001", "c002", "c003")] == [
        ["walking", "trail"],
        ["trail"],
        ["road"],
    ]


def test_closed_answers_give_tags_and_the_unreliable_ones_none(folder, watched):
    sounds = [
        "a train",
        "cars or road traffic",
        "a boat",
        "birds",
        "people walking",
        "fire",
        "a plane or helicopter",
    ]
    watched["c001"] = [part(sounds=sounds)]
    watched["c002"] = [part(camera_in="a train")]
    watched["c003"] = [part(camera_in="a boat"), part(camera_in="a car or bus")]
    assert sorted(tags_of(folder)) == [
        "animal",
        "bird",
        "boat",
        "car",
        "train",
        "walking",
    ]
    assert tags_of(folder, "c002") == ["train"]
    assert tags_of(folder, "c003") == []


@pytest.mark.parametrize(
    ("word", "tag"),
    [
        (" Trails ", "trail"),
        ("hiking", "walking"),
        ("hikers", "walking"),
        ("person", "people"),
        ("bride", "bride"),
        ("ducks", "bird"),
        ("Grandma", "grandma"),
    ],
)
def test_a_word_has_one_spelling(word, tag):
    assert tags.canonical(word) == tag


def test_spans_that_touch_merge_and_a_note_of_claude_keeps_them(
    folder, watched, monkeypatch
):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    watched["c001"] = [
        part("A car.", 0, 2),
        part("A car.", 2, 4),
        part("A car.", 5, 6),
    ]
    add_moment(folder, "c001", 5.5, 7, "Trails", "", "Gravel.")
    set_note(folder, "c001", "A car on a beach.")
    assert spans_of(folder, "car") == [(0, 4), (5, 6)]
    assert spans_of(folder, "trail") == [(5.5, 7)]
    assert spans_of(folder, "beach") == []
    listed = json.loads(pmag("tags", "list", "--json").stdout)["clips"]
    assert {"tag": "beach"} in listed[0]["tags"]


def test_added_tags_come_first_then_subject_setting_broad_then_time(folder, watched):
    watched["c001"] = [
        part("People on a beach see a boat.", 0, 1),
        part("A car.", 1, 5),
    ]
    add_moment(folder, "c001", 1, 2, "toasting grandpa", "", "Glasses.")
    tags.add_tags(folder, "sunset, Grandma", ["c001"])
    assert tags_of(folder) == [
        "grandma",
        "sunset",
        "car",
        "boat",
        "toasting grandpa",
        "beach",
        "people",
    ]


def test_a_removed_tag_stays_away_until_it_is_added_again(folder, watched):
    watched["c001"] = [part("A car.")]
    tags.remove_tags(folder, "cars", ["c001"])
    assert tags_of(folder) == []
    assert tags.find_clips(folder, ["car"]) == []
    tags.add_tags(folder, "car", ["c001"])
    assert tags_of(folder) == ["car"]
    tags.remove_tags(folder, "car", ["c001"])
    assert tags_of(folder) == []
    saved = json.loads((folder.analysis / "tags.json").read_text())
    assert saved == {"clips": {"a": {"added": [], "removed": ["car"]}}}


def test_a_removed_word_of_the_owner_is_not_found_in_the_text(folder, watched):
    set_note(folder, "c001", "Grandma waves.")
    tags.add_tags(folder, "grandma", ["c001"])
    tags.remove_tags(folder, "grandma", ["c001"])
    assert tags.find_clips(folder, ["grandma"]) == []
    assert [each.clip for each in tags.find_clips(folder, ["waves"])] == ["c001"]


def test_nothing_is_removed_when_one_clip_lacks_the_tag(folder, watched):
    watched["c001"] = [part("A car.")]
    with pytest.raises(UserError, match="c002 doesn't have all"):
        tags.remove_tags(folder, "car", ["c001", "c002"])
    assert not (folder.analysis / "tags.json").exists()


@pytest.mark.parametrize("given", ["41.40338 2.17403", " , ", "x" * 41])
def test_a_tag_is_checked_like_a_moment_tag(folder, watched, given):
    with pytest.raises(UserError):
        tags.add_tags(folder, given, ["c001"])
    assert not (folder.analysis / "tags.json").exists()


def test_a_clip_must_match_every_word_by_tag_or_saved_text(folder, watched):
    watched["c001"] = [part("A red kite over a cable car.", 0, 2)]
    watched["c002"] = [part("A car.")]
    set_note(folder, "c003", "Grandmas and a car.")

    def found(*words):
        return [each.clip for each in tags.find_clips(folder, list(words))]

    assert found("car") == ["c002", "c003"]
    assert found("Cars", "grandma") == ["c003"]
    assert found("red") == ["c001"]
    assert found("reds") == ["c001"]
    assert found("re") == []
    [red] = tags.find_clips(folder, ["red", "Kites", "kite"])
    assert [(t.tag, [(s.start, s.end) for s in t.spans]) for t in red.tags] == [
        ("red", [(0, 2)]),
        ("kite", [(0, 2)]),
    ]


def test_groups_come_with_the_most_clips_first(folder, watched):
    watched["c001"] = [part("A car and a train.")]
    watched["c002"] = [part("A car and a boat.")]
    groups = [(g.tag, g.clips) for g in tags.tag_groups(folder)]
    assert groups == [
        ("car", ["c001", "c002"]),
        ("boat", ["c002"]),
        ("train", ["c001"]),
    ]


def test_left_out_and_unknown_clips_are_refused(folder, watched):
    assert pmag("set", "exclude_clips=c002").exit_code == 0
    watched["c002"] = [part("A car.")]
    assert tags.tag_groups(folder) == []
    with pytest.raises(UserError, match="c002 is left out"):
        tags.add_tags(folder, "car", ["c002"])
    with pytest.raises(UserError, match="c009 isn't a clip"):
        tags.tagged_clips(folder, ["c009"])


def test_a_clip_whose_file_is_missing_is_refused(folder, watched):
    path = folder.analysis / "library.json"
    path.write_text(path.read_text().replace('"missing": false', '"missing": true', 1))
    for change in (tags.add_tags, tags.remove_tags):
        with pytest.raises(UserError, match="The file of c001 is missing"):
            change(folder, "car", ["c001"])


def test_commands_print_lines_and_say_how_many_are_not_watched(folder, watched):
    empty = pmag("tags").stdout
    assert "Fix: pmag watch --all --background" in empty
    assert "3 clips aren't watched yet" in empty
    watched["c001"] = [part("A car.", 0, 2)]
    add("c002", 1, 2, "cake", "Candles.")
    assert "c001  car 0-2 s" in pmag("tags", "list").stdout
    assert "2 clips aren't watched yet" in pmag("tags", "groups").stdout
    assert "cake  1 clip: c002" in pmag("tags", "groups").stdout
    assert "c001  car 0-2 s" in pmag("tags", "find", "cars").stdout
    add("c003", 1, 2, "cake", "Cake.")
    assert "cake  2 clips: c002, c003" in pmag("tags", "groups").stdout
    assert "Fix: pmag tags groups" in pmag("tags", "find", "zebra").stdout
    added = pmag("tags", "add", "Secretword", "c003", "--json")
    assert json.loads(added.stdout) == {"added": ["secretword"], "clips": ["c003"]}
    assert "c003  secretword; cake 1-2 s\n" in pmag("tags", "list", "c003").stdout
    removed = pmag("tags", "remove", "secretword", "c003", "--json")
    assert json.loads(removed.stdout) == {"removed": ["secretword"], "clips": ["c003"]}
    groups = json.loads(pmag("tags", "groups", "--json").stdout)
    assert groups["not_watched"] == 2
    assert {"tag": "car", "clips": ["c001"]} in groups["tags"]
    found = json.loads(pmag("tags", "find", "car", "--json").stdout)
    assert found["clips"] == [
        {"clip": "c001", "tags": [{"tag": "car", "spans": [{"start": 0, "end": 2}]}]}
    ]
    assert every_page("tags", "list")[0]["not_watched"] == 2
    watched["c002"] = [part("A car.")]
    assert "1 clip isn't watched yet" in pmag("tags", "groups").stdout
    Queue(failed={"c003": "?"}).save(folder.state / "watch-queue.json")
    assert "watched yet" not in pmag("tags", "groups").stdout
    assert "Secretword" not in pmag("tags", "remove", "Secretword", "c003").stderr
    assert not any("ecretword" in (a.result or "") for a in activities(folder))
    logged = [a.command for a in activities(folder) if a.command.startswith("tags")]
    assert "tags add <text> c003 --json" in logged
    assert "tags find <text>" in logged
    assert not any("ecretword" in c or "zebra" in c for c in logged)


def test_a_long_list_of_tags_comes_in_pages(folder, watched):
    many = ",".join(f"tag number {number:03d} of many" for number in range(600))
    for clip in ("c001", "c002", "c003"):
        tags.add_tags(folder, many, [clip])
    pages = every_page("tags", "list")
    assert len(pages) > 1
    assert [row["clip"] for page in pages for row in page["clips"]] == [
        "c001",
        "c002",
        "c003",
    ]


def test_nothing_is_said_about_watching_once_every_clip_is_watched(folder, watched):
    for clip in ("c001", "c002", "c003"):
        watched[clip] = [part("A car.")]
    assert "watched yet" not in pmag("tags", "groups").stdout
    assert "not_watched" not in json.loads(pmag("tags", "groups", "--json").stdout)


def test_a_mistyped_command_shows_its_use_and_an_empty_search_is_refused(folder):
    mistyped = pmag("tags", "add", "Secretword")
    assert "That isn't `tags [list]`" in mistyped.stderr
    assert "Secretword" not in mistyped.stderr
    with pytest.raises(UserError, match="Say what to find"):
        tags.find_clips(folder, [" "])


def test_the_owner_can_correct_what_the_model_said(folder, watched, monkeypatch):
    watched["c001"] = [part("A whale lies on yellow cloth in a field.")]
    set_note(folder, "c001", "A great clip.")
    assert tags_of(folder) == ["whale", "field", "animal"]
    set_note(folder, "c001", "A hot air balloon lies in a field.")
    assert tags_of(folder) == ["balloon", "field"]
    assert tags.find_clips(folder, ["cloth"]) == []
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    set_note(folder, "c001", "A hot air balloon.", asked=True)
    assert tags_of(folder) == ["balloon", "whale", "field", "animal"]


@pytest.mark.parametrize(
    ("note", "expected"),
    [
        ("Walking along the trail.", ["walking", "trail"]),
        ("Grandma walks on the trail.", ["walking", "trail", "people"]),
        ("The dog walks.", ["dog", "animal"]),
        ("We hiked to the cave.", ["walking", "cave"]),
    ],
)
def test_a_note_can_leave_out_who_does_it(folder, watched, note, expected):
    set_note(folder, "c001", note)
    add_moment(folder, "c002", 1, 2, expected[1], "", note)
    assert tags_of(folder, "c001") == tags_of(folder, "c002") == expected


def test_animal_leaves_with_the_last_animal(folder, watched):
    watched["c001"] = [part("A whale and a dog.", 0, 2)]
    watched["c002"] = [part("A dog.", 0, 2), part("An animal.", 4, 5)]
    assert spans_of(folder, "animal", "c002") == [(0, 2), (4, 5)]
    tags.remove_tags(folder, "whale", ["c001"])
    assert tags_of(folder) == ["dog", "animal"]
    assert spans_of(folder, "animal") == [(0, 2)]
    tags.remove_tags(folder, "dog", ["c001"])
    assert tags_of(folder) == []


def test_a_clip_without_tags_is_told_how_to_get_one(folder, watched):
    for clip in ("c001", "c002", "c003"):
        watched[clip] = [part("Nothing much.")]
    assert "Fix: pmag tags add" in pmag("tags", "list", "c001").stdout


def test_tagged_clips_checks_the_presets_once(folder, monkeypatch):
    loaded = []
    real = presets._checked
    monkeypatch.setattr(
        presets, "_checked", lambda merged: loaded.append(1) or real(merged)
    )
    tags.tagged_clips(folder)
    assert len(loaded) == 1


def test_many_clips_get_their_own_tags_at_once(folder, watched, tmp_path):
    tags.add_tags(folder, "boat", ["c001"])
    many = tmp_path / "tags.json"
    many.write_text(
        json.dumps({"clips": {"c001": "Cars,lamp", "c009": "sea", "c002": "sea"}})
    )

    made = json.loads(pmag("tags", "add-many", str(many), "--json").stdout)

    assert made["added"] == {"c001": ["car", "lamp"], "c002": ["sea"]}
    assert [each["clip"] for each in made["refused"]] == ["c009"]
    assert set(tags_of(folder)) == {"boat", "car", "lamp"}
    assert tags_of(folder, "c002") == ["sea"]
