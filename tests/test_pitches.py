import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import cv2
import pytest
from helpers import blue_strip_photo, look_at_every_clip, make_trip
from typer.testing import CliRunner

from pocketmagpie import sheets, techniques
from pocketmagpie.cli import app
from pocketmagpie.comments import Comment, Comments, Sort, sorted_since
from pocketmagpie.looks import Look, Looks, record_looks
from pocketmagpie.moments import checked_since, footage
from pocketmagpie.presets import change_folder
from pocketmagpie.project import change_settings
from pocketmagpie.proxies import make_proxies, proxy_fps
from pocketmagpie.scan import File, Library, Video, library, scan
from pocketmagpie.state import Moments, activities, open_folder
from pocketmagpie.taste import add_taste, changed_since, remove_tastes, taste_rows

cv2.setNumThreads(1)  # Its threads crash in the processes that mutmut forks.


@pytest.fixture(scope="module")
def trip(tmp_path_factory):
    made = make_trip(tmp_path_factory.mktemp("Trip"), 192)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("pocketmagpie.presets.HARDWARE", False)
        make_proxies(open_folder(made))
    return made


@pytest.fixture
def unlooked_folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


@pytest.fixture
def folder(unlooked_folder):
    look_at_every_clip(unlooked_folder)
    return unlooked_folder


@pytest.fixture
def listed_folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    facts = {"rotation": 0, "fps": 30, "nominal_fps": 30, "start": 0, "bit_depth": 8}
    colours = dict.fromkeys(("primaries", "transfer", "matrix"))
    video = Video(width=1920, height=1080, duration=7.504, **facts, **colours)
    files = [
        File(id=id, path=f"{id}.mp4", copies=[], kind="video", video=video, clip=clip)
        for id, clip in (("a", "c001"), ("b", "c002"))
    ]
    Library(files=files).save(folder.analysis / "library.json")
    look_at_every_clip(folder)
    return folder


def run(*args):
    return CliRunner().invoke(app, [*map(str, args)])


def pitch(**changes):
    shots = [
        {
            "clip": "c001",
            "start": 0.5,
            "end": 1.5,
            "still": 1.0,
            "see": "A",
            "why": "x",
        },
        {
            "clip": "c002",
            "start": 0,
            "end": 1,
            "see": "B",
            "why": "y",
            "link": "the same water",
            "tools": ["fade"],
        },
        {
            "clip": "c001",
            "start": 2,
            "end": 3,
            "see": "C",
            "why": "z",
            "link": "the same way",
        },
    ]
    draft = {
        "title": "Tide",
        "idea": "Waves, then people.",
        "shape": "slow, then fast",
        "length": 30,
        "formats": ["reels_vertical"],
        "storyboard": shots,
    }
    return draft | changes


def add(draft, *more):
    return run("pitch", "add", *more, json.dumps(draft), "--json")


def added(draft):
    result = add(draft)
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


def proxy_level(folder, number, time):
    [proxy] = (folder.analysis / "proxies").glob(
        f"{library(folder).files[number].id}-*.mp4"
    )
    video = cv2.VideoCapture(str(proxy))
    video.set(cv2.CAP_PROP_POS_FRAMES, round(time * video.get(cv2.CAP_PROP_FPS)))
    frame = video.read()[1]
    height, width = frame.shape[:2]
    return frame[
        height // 2 - 4 : height // 2 + 4, width // 2 - 4 : width // 2 + 4
    ].mean()


def test_a_pitch_is_kept_with_one_still_per_shot_in_order(folder):
    made = added(pitch())
    assert (made["id"], made["shots"], made["needs"], made["state"]) == (
        1,
        3,
        [],
        "open",
    )
    picture = cv2.imread(made["file"])
    cell = 1200 // 3
    assert picture.shape[1] == 1200
    side = cell - 20
    middle = 20 + side // 2
    shown = [
        picture[middle - 4 : middle + 4, n * cell + side // 2].mean() for n in range(3)
    ]
    expected = [proxy_level(folder, *at) for at in ((0, 1.0), (1, 0.5), (0, 2.5))]
    assert shown == pytest.approx(expected, abs=3)
    assert picture[:20, :300].max() > 200
    assert b"Exif" not in Path(made["file"]).read_bytes()
    kept = json.loads(run("pitch", "show", 1, "--json").stdout)
    assert [shot["why"] for shot in kept["storyboard"]] == ["x", "y", "z"]
    assert kept["file"] == made["file"]


def test_a_pitch_without_links_is_kept(folder):
    shots = pitch()["storyboard"]
    del shots[1]["link"]
    shots[2]["link"] = "  "
    assert added(pitch(storyboard=shots))["id"] == 1
    kept = json.loads(run("pitch", "show", 1, "--json").stdout)
    assert [shot["link"].strip() for shot in kept["storyboard"]] == ["", "", ""]


def test_a_pitch_saved_without_links_still_loads(folder):
    added(pitch())
    path = folder.artifacts / "pitches/pitches.json"
    kept = json.loads(path.read_text())
    for shot in kept["pitches"][0]["storyboard"]:
        del shot["link"]
    path.write_text(json.dumps(kept))
    shown = json.loads(run("pitch", "show", 1, "--json").stdout)
    assert [shot["link"] for shot in shown["storyboard"]] == ["", "", ""]


def test_a_palette_colour_that_is_not_hex_is_refused(listed_folder, monkeypatch):
    monkeypatch.chdir(listed_folder.root)
    refused = run("pitch", "add", json.dumps(pitch(palette=["orange"])))
    assert "wrong at palette.0" in refused.stderr


def test_a_pitch_saved_without_a_palette_still_loads(folder):
    added(pitch(palette=["#c86414"]))
    path = folder.artifacts / "pitches/pitches.json"
    kept = json.loads(path.read_text())
    del kept["pitches"][0]["palette"]
    path.write_text(json.dumps(kept))
    assert json.loads(run("pitch", "show", 1, "--json").stdout)["palette"] == []


def test_a_pitch_says_which_clips_and_checked_moments_it_leaves_out(folder):
    for clip, start, end in (("c001", 0, 0.6), ("c001", 1.5, 2), ("c002", 0.5, 1.5)):
        when = ["--start", start, "--end", end, "--tags", "sea"]
        assert run("moments", "add", clip, *when, "Wave").exit_code == 0
    made = added(pitch())
    assert (made["clips_used"], made["usable_clips"]) == (2, 2)
    assert made["unused_moments"] == [
        {"id": "m2", "clip": "c001", "start": 1.5, "end": 2, "text": "Wave"}
    ]
    one_clip = pitch(storyboard=pitch()["storyboard"][:1])
    revised = run("pitch", "revise", 1, json.dumps(one_clip), "--changes", "Less")
    assert "Uses 1 of 2 clips. Unused checked moments: m2, m3" in revised.stdout


def joined_by(*tools, clips=("c001", "c002")):
    [first, second, _] = pitch()["storyboard"]
    shots = [
        [first, second][number % 2]
        | {"clip": clips[number % 2], "link": "so", "tools": [tool] if tool else []}
        for number, tool in enumerate([None, *tools])
    ]
    return added(pitch(storyboard=shots))["plain_runs"]


def test_a_pitch_names_its_runs_of_plain_cuts(folder):
    assert joined_by("cut", "text") == []
    assert joined_by("mix", "cut", None, "text", "push", "cut") == [[2, 3, 4, 5]]
    assert joined_by("cut", "cut", "cut", "path", "cut", "cut", "cut") == [
        [1, 2, 3, 4],
        [5, 6, 7, 8],
    ]
    assert joined_by("cut", "cut", "cut", clips=("c001", "c001")) == []


def test_a_revised_pitch_says_which_shots_have_only_plain_cuts(folder):
    change_folder(folder, {"checks": {"plain_joins": 1}})
    added(pitch())
    [first, second, third] = pitch()["storyboard"]
    plain = pitch(storyboard=[first, second | {"tools": []}, third])
    line = "Shots 1 to 3 are joined only by plain cuts."
    revised = run("pitch", "revise", 1, json.dumps(plain), "--changes", "Plain")
    assert line in revised.stdout.splitlines()
    assert line in run("pitch", "add", json.dumps(plain)).stdout


def test_a_freeze_uses_footage_but_left_out_clips_and_unchecked_moments_are_not_listed(
    listed_folder,
):
    for clip, start in (("c001", 0.5), ("c001", 5), ("c002", 0.5)):
        when = ["--start", start, "--end", start + 1, "--tags", "sea"]
        assert run("moments", "add", clip, *when, "Wave").exit_code == 0
    seen_to_three = Look(file="a", first=0, last=3, spacing=0.1)
    Looks(looks=[seen_to_three]).save(listed_folder.state / "looks.json")

    found = footage(listed_folder, [("a", 1, 1)])
    assert (found.clips_used, found.usable_clips, found.unused_moments) == (1, 2, [])

    when = ["--start", 2, "--end", 2.5, "--tags", "sea"]
    assert run("moments", "add", "c001", *when, "Wave").exit_code == 0
    assert [each.id for each in footage(listed_folder, []).unused_moments] == [
        "m1",
        "m4",
    ]

    change_settings(listed_folder, {"exclude_clips": ["c001"]})
    found = footage(listed_folder, [("a", 1, 1)])
    assert (found.clips_used, found.usable_clips, found.unused_moments) == (0, 1, [])
    assert footage(listed_folder, []).unused_moments == []


def test_what_a_pitch_leaves_out_may_be_longer_than_its_other_texts(folder):
    long = ("left " * 180).strip()
    added(pitch(left_out=long))
    assert json.loads(run("pitch", "show", 1, "--json").stdout)["left_out"] == long
    refused = add(pitch(left_out="two\nlines"))
    assert "The left_out of a pitch" in refused.stderr


def test_a_long_storyboard_is_shown_whole(folder):
    shot = {"clip": "c001", "start": 0.5, "end": 1.5, "see": "boat " * 30, "why": "x"}
    linked = shot | {"link": "the same boat " * 6}
    added(pitch(storyboard=[shot, *[linked] * 39]))
    shown = run("pitch", "show", 1, "--json").stdout
    assert len(json.loads(shown)["storyboard"]) == 40
    assert len(shown) < 30_000


def test_several_pitches_are_kept_and_one_is_chosen_at_a_time(folder):
    for changes in ({}, {"title": "Two"}, {"title": "Mix", "mixes": [1, 2]}):
        added(pitch(**changes))

    def state():
        return json.loads(run("pitch", "--json").stdout)

    kept = state()
    assert [p["state"] for p in kept["pitches"]] == ["open"] * 3
    assert kept["chosen"] is None
    assert kept["pitches"][2]["mixes"] == [1, 2]
    assert (kept["pitches"][0]["shots"], kept["pitches"][0]["needs"]) == (3, 0)
    assert run("pitch", "choose", 1).exit_code == 0
    assert run("pitch", "choose", 2).stdout.splitlines()[-1] == "Pitch 2 is chosen."
    kept = state()
    assert [p["state"] for p in kept["pitches"]] == ["open", "chosen", "open"]
    assert kept["chosen"] == 2
    assert run("pitch", "back", 3, "--why", "Too slow", "--json").exit_code == 0
    third = json.loads(run("pitch", "show", 3, "--json").stdout)
    assert (third["state"], third["answer"]) == ("sent_back", "Too slow")
    rows = state()["pitches"]
    assert [row["answer"] for row in rows] == [None, None, "Too slow"]
    assert add(pitch(mixes=[9])).exit_code == 1
    for result in (add(pitch(mixes=[9])), run("pitch", "choose", 9)):
        assert "Fix: pmag pitch" in result.stderr
    shown = run("pitch", "show", 1).stdout
    assert "1  c001 0.5-1.5 s" in shown
    assert "(link: the same water)" in shown
    assert "2 (chosen) Two, 30 s, 3 shots" in run("pitch").stdout


def test_a_shot_names_only_tools_that_exist_and_the_rest_are_needs(folder):
    shots = pitch()["storyboard"]
    shots[1]["tools"] = ["fade", "mix", "subject"]
    assert add(pitch(storyboard=shots)).exit_code == 0
    need = {"what": "Text that appears word by word", "shots": [2]}
    shots[1]["tools"] = ["word_by_word"]
    for needs in ([], [need]):
        refused = add(pitch(storyboard=shots, needs=needs))
        assert refused.exit_code == 1
        assert "needs" in refused.stderr
    shots[1]["tools"] = []
    made = added(pitch(storyboard=shots, needs=[need]))
    assert made["needs"] == [need]
    assert add(pitch(needs=[{"what": "x", "shots": [7]}])).exit_code == 1


def test_motifs_are_kept_and_name_only_tools_that_exist(folder):
    motif = {
        "name": "white flash on the downbeat",
        "tools": ["dip", "zoom_blur", "string"],
        "sound": "hit",
        "returns": "every chorus",
        "budget": 4,
    }
    made = added(pitch(motifs=[motif], accent="#ff3000"))
    kept = json.loads(run("pitch", "show", made["id"], "--json").stdout)
    assert kept["motifs"] == [motif]
    assert kept["accent"] == "#ff3000"
    assert json.loads(run("pitch", "show", 1, "--json").stdout)["motifs"] == [motif]
    refused = add(pitch(motifs=[motif | {"tools": ["spin_around"]}]))
    assert refused.exit_code == 1
    assert "motif 1" in refused.stderr
    assert add(pitch(motifs=[motif] * 6)).exit_code == 1


def test_a_motif_name_over_the_limit_names_its_field(folder):
    refused = add(pitch(motifs=[{"name": "x" * 61, "tools": ["dip"]}]))
    assert "wrong at motifs.0.name: String should have at most 60" in refused.stderr


def test_a_motif_names_only_a_saved_technique(folder):
    motif = {"name": "grid", "tools": ["dip"], "technique": "black_grid"}
    refused = add(pitch(motifs=[motif]))
    assert refused.exit_code == 1
    assert "no technique 'black_grid'" in refused.stderr
    techniques.folder().mkdir(parents=True)
    (techniques.folder() / "black_grid.json").write_text("{}")
    assert added(pitch(motifs=[motif]))["id"]


def test_a_pitch_without_motifs_has_none(folder):
    made = added(pitch())
    assert json.loads(run("pitch", "show", made["id"], "--json").stdout)["motifs"] == []


def test_a_refused_tool_or_key_that_is_not_a_plain_name_is_not_echoed(folder):
    shots = pitch()["storyboard"]
    shots[1]["tools"] = ["41.40338 2.17403"]
    for result in (
        add(pitch(storyboard=shots)),
        add(pitch() | {"41.40338 2.17403": 1}),
        add(pitch(needs=[{"what": "x", "41.40338 2.17403": 1}])),
    ):
        assert result.exit_code == 1
        assert "41.4" not in result.stderr
        assert "Fix:" in result.stderr
    shots[1]["tools"] = ["word_by_word"]
    assert "'word_by_word'" in add(pitch(storyboard=shots)).stderr
    assert "unknown key" in add(pitch() | {"nope": 1}).stderr
    assert "needs.0.what" in add(pitch(needs=[{"what": ""}])).stderr
    assert not any("41.4" in a.command + a.result for a in activities(folder))


def test_a_still_at_the_end_of_its_clip_shows_the_last_frame(folder):
    shot = {"clip": "c001", "start": 2, "end": 3, "still": 3, "see": "A", "why": "x"}
    made = added(pitch(storyboard=[shot]))
    picture = cv2.imread(made["file"])
    side = 400 - 20
    shown = picture[
        20 + side // 2 - 4 : 20 + side // 2 + 4, side // 2 - 4 : side // 2 + 4
    ].mean()
    assert shown == pytest.approx(proxy_level(folder, 0, 89 / 30), abs=3)
    assert shown > proxy_level(folder, 0, 0) + 40


def test_a_pitch_is_refused_when_a_shot_is_outside_its_clip_or_names_a_place(
    listed_folder,
):
    def changed(index, **more):
        shots = pitch()["storyboard"]
        shots[index] |= more
        return pitch(storyboard=shots)

    bad = [
        changed(0, end=8),
        changed(0, clip="c009"),
        changed(0, still=2),
        changed(0, why="41.40338, 2.17403"),
        pitch(formats=["nope"]),
    ]
    for draft in bad:
        result = add(draft)
        assert result.exit_code == 1
        assert "Fix:" in result.stderr or "Choose from" in result.stderr
    assert not (listed_folder.artifacts / "pitches/pitches.json").exists()
    commands = [a.command for a in activities(listed_folder)]
    assert not any("Waves" in c or "41.4" in c for c in commands)
    assert "pitch add <text> --json" in commands
    nothing = add(pitch(title="Waves"))
    assert nothing.exit_code == 1
    assert "pmag proxies" in nothing.stderr
    assert not (listed_folder.artifacts / "pitches/pitches.json").exists()


def saved_looks(folder):
    return json.loads((folder.state / "looks.json").read_text())["looks"]


def test_frames_record_a_look_and_a_draft_sheet_does_not(unlooked_folder):
    folder = unlooked_folder
    result = run("frames", "c001", "--start", 1, "--end", 2, "--count", 3, "--json")
    assert result.exit_code == 0, result.stderr
    [look] = saved_looks(folder)
    assert (look["first"], look["last"]) == (1, 1.967)
    assert look["spacing"] == pytest.approx(0.5, abs=0.02)
    run("frames", "--draft")
    assert len(saved_looks(folder)) == 1


def test_moments_check_makes_one_sheet_and_records_looks(unlooked_folder):
    folder = unlooked_folder
    run("moments", "add", "c001", "--start", 1, "--end", 2, "--tags", "a", "one")
    run("moments", "add", "c002", "--start", 0.5, "--end", 1.5, "--tags", "a", "two")
    result = run("moments", "check", "--json")
    assert result.exit_code == 0, result.stderr
    made = json.loads(result.stdout)
    assert [m["id"] for m in made["moments"]] == ["m1", "m2"]
    assert made["left"] == []
    assert made["moments"][0]["times"][0] == 1
    assert Path(made["file"]).name == "check-m1-m2-6.jpg"
    assert cv2.imread(made["file"]).shape[:2] == (800, 1200)
    assert len(saved_looks(folder)) == 2
    files = {file.id: file for file in library(folder).files}
    for look in saved_looks(folder):
        fps = proxy_fps(folder, files[look["file"]])
        assert look["frame_seconds"] == pytest.approx(1 / fps)
    assert "Every moment is checked." in run("moments", "check").stdout


def test_a_pitch_with_a_shot_that_was_not_checked_is_refused_with_the_command(
    unlooked_folder,
):
    result = add(pitch())
    assert result.exit_code == 1
    assert (
        "shot 1: c001 0.5-1.5 s wasn't checked on close stills. Fix: "
        "pmag frames c001 --start 0.5 --end 1.5 --count 3" in result.stderr
    )
    assert "shot 3: c001 2-3 s" in result.stderr
    run("frames", "c001", "--start", 0.5, "--end", 1.5, "--count", 3)
    run("frames", "c002", "--start", 0, "--end", 1, "--count", 3)
    run("frames", "c001", "--start", 2, "--end", 3, "--count", 3)
    assert add(pitch()).exit_code == 0


def test_a_moment_too_long_for_a_sheet_does_not_block_the_others(unlooked_folder):
    run("moments", "add", "c001", "--start", 0, "--end", 3, "--tags", "a", "long")
    run("moments", "add", "c002", "--start", 0.5, "--end", 1.5, "--tags", "a", "short")
    run("set-folder", "checks.gap=0.05")
    made = json.loads(run("moments", "check", "--json").stdout)
    assert [m["id"] for m in made["moments"]] == ["m2"]
    assert list(made["too_long"]) == ["m1"]
    assert made["too_long"]["m1"].startswith("pmag frames c001 --start 0 --end 1.5")
    assert (
        "m1 is too long for one picture. Fix: pmag frames c001"
        in run("moments", "check").stdout
    )


def test_checking_only_a_moment_too_long_for_a_sheet_fails_with_the_command(
    unlooked_folder,
):
    run("moments", "add", "c001", "--start", 0, "--end", 3, "--tags", "a", "long")
    run("set-folder", "checks.gap=0.05")
    result = run("moments", "check", "m1")
    assert result.exit_code == 1
    assert "m1 is too long for one picture. Fix: pmag frames c001" in result.stdout
    assert "Nothing could be shown" in result.stderr


def test_naming_a_checked_moment_checks_it_again_and_naming_none_skips_it(folder):
    run("moments", "add", "c001", "--start", 1, "--end", 2, "--tags", "a", "one")
    run("moments", "check")
    assert "Every moment is checked." in run("moments", "check").stdout
    again = json.loads(run("moments", "check", "m1", "--json").stdout)
    assert [m["id"] for m in again["moments"]] == ["m1"]


def test_a_moment_after_the_decoded_end_is_reported_and_the_others_are_shown(
    unlooked_folder, monkeypatch
):
    run("moments", "add", "c001", "--start", 2, "--end", 3, "--tags", "a", "late")
    run("moments", "add", "c002", "--start", 0.5, "--end", 1.5, "--tags", "a", "ok")
    real = sheets.clip_features

    def short_first_clip(folder, file):
        features = real(folder, file)
        if file.clip == "c001":
            return features.model_copy(update={"length": 1.0})
        return features

    monkeypatch.setattr(sheets, "clip_features", short_first_clip)
    result = run("moments", "check", "--json")
    assert result.exit_code == 0, result.stderr
    made = json.loads(result.stdout)
    assert [m["id"] for m in made["moments"]] == ["m2"]
    assert made["past_end"] == ["m1"]


def test_a_moment_that_runs_past_the_decoded_end_is_checked_by_stills_to_the_end(
    unlooked_folder, monkeypatch
):
    run("moments", "add", "c001", "--start", 0.5, "--end", 3, "--tags", "a", "long")
    real = sheets.clip_features

    def short_first_clip(folder, file):
        return real(folder, file).model_copy(update={"length": 1.5})

    monkeypatch.setattr(sheets, "clip_features", short_first_clip)
    assert run("moments", "check", "m1").exit_code == 0
    assert run("moments", "list").stdout.count("(not checked)") == 0


def test_naming_a_moment_whose_clip_is_gone_is_an_error(unlooked_folder):
    run("moments", "add", "c001", "--start", 0, "--end", 1, "--tags", "a", "one")
    library = Library.load(unlooked_folder.analysis / "library.json")
    library.files = [file for file in library.files if file.clip != "c001"]
    library.save(unlooked_folder.analysis / "library.json")
    result = run("moments", "check", "m1")
    assert result.exit_code == 1
    assert "The clip of m1 is gone" in result.stderr


def test_a_shot_keeps_what_its_own_sound_is_and_show_says_it(folder):
    shots = pitch()["storyboard"]
    shots[1]["sound"] = "The train going past, the song lowered under it"
    added(pitch(storyboard=shots))
    kept = json.loads(run("pitch", "show", 1, "--json").stdout)
    assert [shot["sound"] for shot in kept["storyboard"]] == [
        None,
        "The train going past, the song lowered under it",
        None,
    ]
    assert "Its own sound: The train going past" in run("pitch", "show", 1).stdout


def test_a_photo_shot_cannot_keep_a_sound(folder):
    blue_strip_photo(folder.root / "photo.jpg")
    scan(folder)
    shots = pitch()["storyboard"]
    shots[1] |= {"clip": "c003", "sound": "Waves"}
    result = add(pitch(storyboard=shots))
    assert "shot 2: c003 is a photo, so it has no sound" in result.stderr


def revised(number, changes="Slower pacing", **draft):
    return run(
        "pitch", "revise", number, json.dumps(pitch(**draft)), "--changes", changes
    )


def listing():
    return json.loads(run("pitch", "--json").stdout)


def test_a_revision_is_a_new_version_and_the_old_one_stays_as_history(folder):
    added(pitch())
    result = run(
        "pitch", "revise", 1, json.dumps(pitch(title="Tide 2")), "--changes", "Slower",
        "--json",
    )  # fmt: skip
    assert result.exit_code == 0, result.stderr
    made = json.loads(result.stdout)
    assert (made["id"], made["revises"], made["state"], made["shots"]) == (
        2, 1, "open", 3,
    )  # fmt: skip
    assert Path(made["file"]).name == "pitch-2.jpg"
    assert Path(made["file"]).exists()
    kept = json.loads(run("pitch", "show", 1, "--json").stdout)
    assert kept["state"] == "revised"
    newest = json.loads(run("pitch", "show", 2, "--json").stdout)
    assert (newest["revises"], newest["changes"]) == (1, "Slower")


def test_a_chosen_pitch_stays_chosen_when_it_is_revised(folder):
    added(pitch())
    run("pitch", "choose", 1)
    assert revised(1).exit_code == 0
    assert listing()["chosen"] == 2
    assert run("pitch", "show", 1, "--json").stdout.count('"revised"') == 1


def test_a_revised_or_sent_back_pitch_cannot_be_revised_chosen_or_sent_back(folder):
    added(pitch())
    added(pitch(title="Two"))
    revised(1)
    run("pitch", "back", 2)
    for command in ("revise", "choose", "back"):
        old = revised(1) if command == "revise" else run("pitch", command, 1)
        assert old.exit_code == 1
        assert (
            f"Pitch 1 was revised as pitch 3. Fix: pmag pitch {command} 3" in old.stderr
        )
    back = revised(2)
    assert "Pitch 2 was sent back. Fix: pmag pitch add a new one" in back.stderr


def test_pitching_says_how_many_watched_clips_are_still_unread(folder, monkeypatch):
    unread = ["c001", "c002"]
    monkeypatch.setattr("pocketmagpie.watch.unread_results", lambda _: unread)
    said = {"clips": 2, "read": "pmag watch --results --json"}
    line = "Not read yet: what the video model saw in 2 clips. Next: " + said["read"]

    assert added(pitch())["watched_unread"] == said
    made = run("pitch", "revise", 1, json.dumps(pitch()), "--changes", "x", "--json")
    assert json.loads(made.stdout)["watched_unread"] == said
    assert listing()["watched_unread"] == said
    for command in (
        ("add", json.dumps(pitch())),
        ("revise", 2, json.dumps(pitch()), "--changes", "y"),
        ("list",),
    ):
        assert line in run("pitch", *command).stdout.splitlines()
    unread.clear()
    assert "watched_unread" not in listing()
    assert "Not read yet" not in run("pitch").stdout


def test_a_revision_keeps_what_it_leaves_out_and_clears_what_it_gives_empty(folder):
    first = pitch(
        look="Warm",
        accent="red",
        unsure="The ending",
        motifs=[{"name": "Flash", "tools": ["fade"]}],
    )
    added(first)
    change = {"title": "Tide 2", "look": "", "motifs": [], "unsure": None}

    result = run(
        "pitch", "revise", 1, json.dumps(change), "--changes", "Plainer", "--json"
    )

    assert result.exit_code == 0, result.stderr
    kept = json.loads(result.stdout)["kept"]
    assert {"idea", "storyboard", "accent"} <= set(kept)
    assert not set(change) & set(kept) and "mixes" not in kept
    newest = json.loads(run("pitch", "show", 2, "--json").stdout)
    assert (newest["title"], newest["accent"]) == ("Tide 2", "red")
    assert (newest["look"], newest["motifs"], newest["unsure"]) == ("", [], "")
    assert [shot["clip"] for shot in newest["storyboard"]] == ["c001", "c002", "c001"]
    wrong = run("pitch", "revise", 2, '{"mood": ""}', "--changes", "x")
    assert "The pitch has an unknown key" in wrong.stderr
    listed = run("pitch", "revise", 2, "[]", "--changes", "x")
    assert "The pitch is wrong at the pitch" in listed.stderr


def test_a_new_storyboard_needs_the_needs_that_name_its_shots_again(folder):
    added(pitch(needs=[{"what": "Mask the boat", "shots": [2]}]))
    change = {"storyboard": pitch()["storyboard"][:1]}
    refused = run("pitch", "revise", 1, json.dumps(change), "--changes", "x")
    assert "The needs of pitch 1 name shots of its old storyboard" in refused.stderr
    run("pitch", "back", 1)
    back = run("pitch", "revise", 1, json.dumps(change), "--changes", "x")
    assert "Pitch 1 was sent back" in back.stderr
    added(pitch(needs=[{"what": "Mask the boat", "shots": [2]}]))
    change["needs"] = []
    made = run("pitch", "revise", 2, json.dumps(change), "--changes", "x")
    assert made.exit_code == 0, made.stderr


def test_a_revision_needs_words_on_what_changed(folder):
    added(pitch())
    empty = revised(1, "")
    assert (empty.exit_code, "What changed" in empty.stderr) == (1, True)
    assert revised(1, "x" * 601).exit_code == 1
    assert revised(1, "x").exit_code == 0


def test_a_revision_is_checked_like_a_new_pitch(folder):
    added(pitch())
    result = revised(1, mixes=[9])
    assert (result.exit_code, "there is no pitch 9" in result.stderr) == (1, True)
    assert listing()["pitches"][0]["id"] == 1


def test_the_list_shows_only_the_newest_versions_with_the_earlier_ones(folder):
    added(pitch())
    added(pitch(title="Other"))
    revised(1, "First change")
    revised(3, "Second change")
    rows = listing()["pitches"]
    assert [(row["id"], row["revises"], row["earlier"]) for row in rows] == [
        (2, None, []),
        (4, 3, [1, 3]),
    ]
    assert rows[1]["changes"] == "Second change"
    text = run("pitch").stdout
    assert "4 (v3) Tide" in text
    assert "1 Tide" not in text


def test_older_pitch_files_without_versions_still_load(folder):
    added(pitch())
    path = folder.artifacts / "pitches/pitches.json"
    kept = json.loads(path.read_text())
    for each in kept["pitches"]:
        each.pop("revises", None)
        each.pop("changes", None)
    path.write_text(json.dumps(kept))
    assert listing()["pitches"][0]["earlier"] == []


def test_a_pitch_is_behind_by_what_came_after_its_version(folder):
    add_taste("like", "before", "pacing")
    run("moments", "add", "c001", "--start", 0, "--end", 1, "--tags", "a", "old")
    added(pitch())
    assert listing()["pitches"][0]["behind"] == {
        "taste": [], "comments": [], "moments": [],
    }  # fmt: skip
    add_taste("like", "slower", "pacing")
    add_taste("like", "calmer", "sound")
    run("moments", "add", "c001", "--start", 1, "--end", 2, "--tags", "a", "new")
    at = datetime.now(UTC)
    sort = Sort(at=at, actor="kai", keep=True, tastes=[])
    comment = Comment(
        id=1, at=at, actor="kai", start=0, text="x", alternative="a", revision=1
    )
    sorted_comment = comment.model_copy(update={"id": 2, "sort": sort})
    comments = [comment, sorted_comment]
    Comments(comments=comments).save(folder.artifacts / "comments.json")
    assert listing()["pitches"][0]["behind"] == {
        "taste": ["t2", "t3"], "comments": [2], "moments": ["m2"],
    }  # fmt: skip
    assert "behind: 2 taste notes, 1 comment, 1 moment" in run("pitch").stdout
    revised(1)
    assert listing()["pitches"][0]["behind"] == {
        "taste": [], "comments": [], "moments": [],
    }  # fmt: skip


def test_a_pitch_sent_back_has_nothing_to_catch_up_on(folder):
    added(pitch())
    run("pitch", "back", 1)
    assert listing()["pitches"][0]["behind"] is None


def test_a_change_at_the_very_moment_of_a_version_is_not_behind(folder):
    add_taste("like", "slow", "pacing")
    run("moments", "add", "c001", "--start", 0, "--end", 1, "--tags", "a", "one")
    moment = json.loads(run("moments", "--json").stdout)["moments"][0]
    at = datetime.fromisoformat(taste_rows([])[0]["at"])
    assert changed_since(at) == []
    kept = Moments.load(folder.state / "moments.json").moments[0]
    assert checked_since(folder, kept.at) == []
    assert checked_since(folder, kept.at - timedelta(seconds=1)) == [moment["id"]]
    sorted_comment = Comment(
        id=1, at=at, actor="kai", start=0, text="x", alternative="a", revision=1,
        sort=Sort(at=at, actor="kai", keep=True, tastes=[]),
    )  # fmt: skip
    Comments(comments=[sorted_comment]).save(folder.artifacts / "comments.json")
    assert sorted_since(folder, at) == []


def test_a_moment_saved_before_a_pitch_and_checked_after_it_is_behind(unlooked_folder):
    run("moments", "add", "c001", "--start", 0, "--end", 1, "--tags", "a", "early")
    pitched_at = datetime.now(UTC)
    assert checked_since(unlooked_folder, pitched_at) == []
    file = library(unlooked_folder).files[0]
    look = Look(file=file.id, first=0, last=1, spacing=0.1, at=datetime.now(UTC))
    record_looks(unlooked_folder, [look])
    assert checked_since(unlooked_folder, pitched_at) == ["m1"]
    assert checked_since(unlooked_folder, datetime.now(UTC)) == []


def test_a_removed_taste_note_makes_a_pitch_behind(folder):
    add_taste("like", "slow", "pacing")
    added(pitch())
    assert listing()["pitches"][0]["behind"]["taste"] == []
    remove_tastes(["t1"])
    assert listing()["pitches"][0]["behind"]["taste"] == ["t1"]
    revised(1)
    assert listing()["pitches"][0]["behind"]["taste"] == []


def test_a_taste_note_merged_away_makes_a_pitch_behind(folder):
    add_taste("like", "slow", "pacing")
    add_taste("like", "calm", "pacing")
    added(pitch())
    add_taste("like", "slow", "pacing", replaces=["t2"])
    assert listing()["pitches"][0]["behind"]["taste"] == ["t2"]


@pytest.mark.parametrize(
    ("wall_time_from_file", "said"), [(True, "2026-03-14T14:20:00"), (False, None)]
)
def test_frames_say_when_a_clip_was_filmed_only_in_the_time_there(
    unlooked_folder, wall_time_from_file, said
):
    files = library(unlooked_folder)
    files.files[0].taken = datetime.fromisoformat("2026-03-14T14:20:00+11:00")
    files.files[0].wall_time_from_file = wall_time_from_file
    files.save(unlooked_folder.analysis / "library.json")
    result = run("frames", "c001", "--count", 2, "--json")
    assert json.loads(result.stdout).get("taken") == said
