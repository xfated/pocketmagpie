# ruff: noqa: F811
import json
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from helpers import blue_strip_photo, cut, fails, ffmpeg, pmag
from test_lyrics import fake, keep_song  # noqa: F401
from test_pitches import folder, pitch, trip, unlooked_folder  # noqa: F401

from pocketmagpie import analyse, cli, highlights, lyrics, picks, sheets, watch
from pocketmagpie.analyse import RoughStretch, Scores, ScoresOfEachSecond, Shot, Shots
from pocketmagpie.colour import Tone
from pocketmagpie.lyrics import lyrics_of_placed_song
from pocketmagpie.notes import set_brief
from pocketmagpie.project import change_settings
from pocketmagpie.proxies import make_proxies, proxy_path
from pocketmagpie.scan import library, scan
from pocketmagpie.song import Bar, Song
from pocketmagpie.song_changes import ReelChange
from pocketmagpie.songs import read_kept, songs
from pocketmagpie.sound import onsets
from pocketmagpie.sound.onsets import Onset
from pocketmagpie.state import (
    Director,
    FolderSettings,
    HighlightsSettings,
    UserError,
)
from pocketmagpie.tools import ToolError


def notes(words):
    return watch.ClipNotes(action_arc=words, camera="static", mood="calm")


def clip(found, name):
    return next(each for each in found["clips"] if each["clip"] == name)


def test_each_clip_comes_with_one_picture_and_all_that_is_known_of_it(
    folder,
    monkeypatch,
):
    pmag("notes", "set", "c001", "Waves.")
    pmag("moments", "add", "c001", "--start", 1, "--end", 2, "--tags", "sea", "A wave")
    pmag("picks", "tick", "c001")
    part = watch.ClipResult(
        clip="c001", start=0, end=2, watched=False, notes=notes("Water moves.")
    )
    monkeypatch.setattr(highlights, "saved_parts", lambda *_: {"c001": [part]})

    first = clip(pmag("highlights"), "c001")

    assert first["file"].endswith(".jpg")
    assert first["note"] == "Waves."
    assert first["must_use"]
    assert first["moments"] == [{"start": 1, "end": 2, "what": "A wave"}]
    assert first["seen"] == [
        {"start": 0, "end": 2, "what": "Water moves.", "camera": "static"}
    ]


def forbid_ffmpeg(monkeypatch):
    def refuse(*args, **options):
        raise AssertionError(f"ran {args}")

    monkeypatch.setattr(sheets, "run_tool", refuse)


def test_a_sheet_drawn_before_is_not_drawn_again(folder, monkeypatch):
    first = pmag("highlights")
    forbid_ffmpeg(monkeypatch)
    assert pmag("highlights") == first


def test_another_workflow_reuses_the_sheets_that_the_first_one_drew(
    folder, monkeypatch
):
    first = pmag("highlights")
    pmag("workflow", "new", "Second")
    forbid_ffmpeg(monkeypatch)
    second = pmag("highlights")
    assert [each["file"] for each in second["clips"]] == [
        each["file"] for each in first["clips"]
    ]


def test_a_cached_sheet_is_named_after_its_file_and_the_editors_copy_after_the_clip(
    folder, monkeypatch
):
    [shown] = pmag("highlights", "c001")["clips"]
    file = next(each for each in library(folder).files if each.clip == "c001")
    assert Path(shown["file"]).name.startswith(f"{file.id}-")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    [copied] = pmag("highlights", "c001")["clips"]
    assert "c001-" in Path(copied["file"]).name
    assert file.id not in Path(copied["file"]).name


def test_other_stills_are_drawn_anew(folder):
    [few] = pmag("highlights", "c001")["clips"]
    pmag("set-folder", "highlights.fewest_stills=9", "highlights.most_stills=9")
    [more] = pmag("highlights", "c001")["clips"]
    assert more["file"] != few["file"]
    assert Path(few["file"]).is_file()


def test_another_proxy_of_the_clip_is_drawn_anew(folder):
    [before] = pmag("highlights", "c001")["clips"]
    smaller = FolderSettings(presets={"proxy": {"long_edge": 160}})
    smaller.save(folder.state / "folder.json")
    make_proxies(folder)
    [after] = pmag("highlights", "c001")["clips"]
    assert after["times"] == before["times"]
    assert after["file"] != before["file"]


def test_stills_that_finish_out_of_order_stay_in_the_order_of_their_times(
    folder, monkeypatch
):
    def later_stills_finish_first(video, at, size):
        time.sleep((2 - at) / 10)
        width, height = size
        return np.full((height, width, 3), round(20 + 100 * at), np.uint8)

    monkeypatch.setattr(sheets, "_thumbnail", later_stills_finish_first)
    made = pmag("frames", "c001", "--end", 2, "--count", 3)
    picture = cv2.imread(made["file"])
    middle_row = picture[picture.shape[0] // 2]
    middles = [len(middle_row) * n // 6 for n in (1, 3, 5)]
    levels = [middle_row[x].mean() for x in middles]
    assert len(made["times"]) == 3
    assert levels == sorted(levels)
    assert levels[2] - levels[0] > 100


def test_a_still_that_fails_fails_the_sheet(folder, monkeypatch):
    def fail(*args, **options):
        raise ToolError("ffmpeg broke")

    monkeypatch.setattr(sheets, "run_tool", fail)
    assert "ffmpeg broke" in fails("frames", "c001")
    assert not list((folder.state / "cache/sheets").glob("*.jpg"))


def test_a_photo_is_one_still_with_no_length(folder):
    blue_strip_photo(folder.root / "z.jpg")
    scan(folder)
    make_proxies(folder)
    photo = next(each.clip for each in library(folder).files if each.kind == "photo")
    [only] = pmag("highlights", photo)["clips"]
    assert (only["kind"], only["times"]) == ("photo", [0])
    assert "seconds" not in only or only["seconds"] is None


def test_only_a_clip_nobody_wants_is_left_out_unless_it_is_named(folder, monkeypatch):
    def shown_clips():
        return {each["clip"] for each in pmag("highlights")["clips"]}

    pmag("picks", "untick", "c001")
    assert "c001" in shown_clips()
    cut(folder, {})
    pmag("picks", "untick", "c001")
    assert "c001" not in shown_clips()
    pmag("picks", "tick", "c001")
    pmag("picks", "dont-use", "c001")
    assert "c001" not in shown_clips()

    def two_scenes(folder, file, setup):
        halves = [(0, 1), (1, file.video.duration)]
        return [SimpleNamespace(start=start, end=end) for start, end in halves]

    monkeypatch.setattr(picks, "saved_scenes", two_scenes)
    pmag("picks", "untick", "c002")
    assert "c002" in shown_clips()
    pmag("picks", "dont-use", "c002", "--part", "1-2")
    assert "c002" not in shown_clips()
    [only] = pmag("highlights", "c001")["clips"]
    assert (only["clip"], only["must_use"]) == ("c001", False)
    [[start, end]] = only["dont_use"]
    assert start == 0 and end > 0


def test_the_stills_follow_the_length_within_the_limits(folder):
    limits = ("highlights.fewest_stills=1", "highlights.most_stills=3")
    pmag("set-folder", "highlights.gap=1", *limits)
    [only] = pmag("highlights", "c001")["clips"]
    assert len(only["times"]) == min(3, int(only["seconds"]) + 1)
    pmag("set-folder", "highlights.fewest_stills=5", "highlights.most_stills=9")
    [only] = pmag("highlights", "c001")["clips"]
    assert len(only["times"]) == 5


def rate(folder, *totals):
    ids = {file.clip: file.id for file in library(folder).files}
    scores = Scores(steadiness=1, sharpness=1, exposure=1, motion=0)
    shots = [
        Shot(id=clip, file=ids[clip], **{"in": 0}, out=1, scores=scores, total=total)
        for clip, total in sorted(totals, key=lambda each: -each[1])
    ]
    path = folder.state / "project/shots.json"
    Shots(shots=shots, lengths={}).save(path)


def shown(found):
    return [each["clip"] for each in found["clips"]]


def test_too_many_clips_are_cut_to_the_ticked_then_marked_then_best(folder):
    blue_strip_photo(folder.root / "z.jpg")
    scan(folder)
    make_proxies(folder)
    rate(folder, ("c001", 0.2), ("c002", 0.9), ("c002", 0.1))
    pmag("set-folder", "highlights.most_clips=2")
    assert shown(pmag("highlights")) == ["c001", "c002"]
    pmag("set-folder", "highlights.most_clips=1")
    assert shown(pmag("highlights")) == ["c002"]
    pmag("moments", "add", "c001", "--start", 1, "--end", 2, "--tags", "sea", "A wave")
    assert shown(pmag("highlights")) == ["c001"]
    pmag("picks", "tick", "c002")
    assert shown(pmag("highlights")) == ["c002"]


def test_each_clip_left_out_gets_a_line_and_no_picture_of_its_own(folder, monkeypatch):
    part = watch.ClipResult(
        clip="c002", start=0, end=2, watched=False, notes=notes("Water moves.")
    )
    monkeypatch.setattr(highlights, "saved_parts", lambda *_: {"c002": [part]})
    drawn = []
    draw = highlights.frame_sheet
    monkeypatch.setattr(
        highlights,
        "frame_sheet",
        lambda of, clip, **how: drawn.append(clip) or draw(of, clip, **how),
    )
    pmag("set-folder", "highlights.most_clips=1")
    pmag("picks", "tick", "c001")

    [left] = pmag("highlights")["left_out"]

    assert left == {
        "clip": "c002",
        "must_use": False,
        "dont_use": [],
        "what": "Water moves.",
        "rough": [],
        "sheet": 1,
    }
    assert drawn == ["c001"]
    pmag("moments", "add", "c002", "--start", 1, "--end", 2, "--tags", "sea", "A wave")
    assert pmag("highlights")["left_out"][0]["what"] == "A wave"
    pmag("notes", "set", "c002", "Waves.")
    assert pmag("highlights")["left_out"][0]["what"] == "Waves."
    pmag("picks", "tick", "c002")
    [left] = pmag("highlights")["left_out"]
    assert left == {
        "clip": "c001",
        "must_use": True,
        "dont_use": [],
        "what": None,
        "rough": [],
        "sheet": 1,
    }


def test_left_out_clips_are_paged_with_the_clips(folder, monkeypatch):
    pmag("set-folder", "highlights.most_clips=1")
    monkeypatch.setattr(cli, "PAGE_LIMIT", 1)
    first, second = pmag("highlights"), pmag("highlights", "--page", 2)
    assert (len(first["clips"]), len(first["left_out"])) == (1, 0)
    assert (len(second["clips"]), len(second["left_out"])) == (0, 1)
    assert first["left_out_sheets"] == second["left_out_sheets"]
    assert len(first["left_out_sheets"]) == 1


def add_clips(folder, **sizes):
    for number, (name, size) in enumerate(sizes.items()):
        colour = f"color=c=0x{40 + 40 * number:02x}3080:s={size}:r=30:d=1"
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            colour,
            "-pix_fmt",
            "yuv420p",
            folder.root / f"{name}.mp4",
        )
    scan(folder)
    make_proxies(folder)


def test_every_left_out_clip_is_on_a_sheet_of_its_shape(folder):
    sizes = {"t": "108x192", "u": "108x192", "v": "108x192"}
    add_clips(folder, w="192x108", x="108x108", **sizes)
    pmag("set-folder", "highlights.most_clips=1", "highlights.small_still=400")
    by_clip = {file.clip: file for file in library(folder).files}

    found = pmag("highlights")

    on_sheet = {}
    for row in found["left_out"]:
        video = by_clip[row["clip"]].video
        assert video
        on_sheet.setdefault(row["sheet"], []).append(video.height > video.width)
    assert sorted(on_sheet) == list(range(1, len(found["left_out_sheets"]) + 1))
    assert [Path(each).name for each in found["left_out_sheets"]] == [
        f"left-out-{number}.jpg" for number in sorted(on_sheet)
    ]
    assert all(len(set(shapes)) == 1 for shapes in on_sheet.values())
    assert all(len(shapes) <= 2 for shapes in on_sheet.values())
    heights = {
        shapes[0]: cv2.imread(found["left_out_sheets"][number - 1]).shape[0]
        for number, shapes in on_sheet.items()
        if len(shapes) == 2
    }
    assert heights == {
        False: 2 * (sheets.CAPTION_PIXELS + 400),
        True: sheets.CAPTION_PIXELS + 712,
    }
    panorama = sheets._small_box([10.0], 400)
    assert panorama == (sheets.SHEET_PIXELS - sheets.GAP_PIXELS, 400)


def small_stills(folder):
    return set((folder.state / "cache/sheets").glob("*-small-*.jpg"))


def test_a_small_still_is_drawn_once_and_cached_for_its_clip_alone(folder, monkeypatch):
    pmag("set-folder", "highlights.most_clips=1")
    first = pmag("highlights")
    [drawn] = small_stills(folder)
    ids = [file.id for file in library(folder).files]
    # The hosted app deletes and restores a cached sheet by the clip id it starts with.
    assert all(
        path.name.split("-")[0] in ids
        for path in (folder.state / "cache/sheets").iterdir()
    )
    with monkeypatch.context() as patch:
        forbid_ffmpeg(patch)
        assert pmag("highlights") == first
        pmag("workflow", "new", "Second")
        assert pmag("highlights")["left_out"] == first["left_out"]

    elsewhere = folder.root.parent / "elsewhere.jpg"
    cv2.imwrite(str(elsewhere), np.zeros((4, 4, 3), np.uint8))
    linked = elsewhere.read_bytes()
    drawn.unlink()
    drawn.symlink_to(elsewhere)
    pmag("highlights")
    assert not drawn.is_symlink()
    assert elsewhere.read_bytes() == linked
    drawn.write_bytes(b"broken")
    pmag("highlights")
    assert cv2.imread(str(drawn)) is not None

    pmag("set-folder", "highlights.small_still=100")
    pmag("highlights")
    assert len(small_stills(folder)) == 2
    smaller = FolderSettings.load(folder.state / "folder.json")
    smaller.presets = {"proxy": {"long_edge": 160}}
    smaller.save(folder.state / "folder.json")
    make_proxies(folder)
    pmag("highlights")
    assert len(small_stills(folder)) == 3


def test_nothing_is_drawn_small_when_no_clip_is_left_out(folder):
    assert "left_out_sheets" not in pmag("highlights")
    pmag("set-folder", "highlights.most_clips=1")
    assert "left_out_sheets" not in pmag("highlights", "c001")
    assert not small_stills(folder)


def test_the_small_still_is_from_a_moment_the_best_shot_or_the_middle(
    folder, monkeypatch
):
    [file, *_] = library(folder).files
    assert file.video
    middle = file.video.duration / 2

    def at(best_shot=None, moments=(), dont_use=()):
        known = highlights.Known(
            ticked=set(),
            dont_use={file.id: list(dont_use)},
            notes={},
            moments={
                file.id: [
                    highlights.MomentSeen(start=a, end=b, what="") for a, b in moments
                ]
            },
            seen={},
            rough={},
        )
        return highlights._still_time(file, known, best_shot)

    assert at(best_shot=0.4, moments=[(1, 2)]) == 1.5
    assert at(best_shot=0.4) == 0.4
    assert at() == middle
    assert at(best_shot=0.4, moments=[(1, 2), (0, 0.5)], dont_use=[(1, 2)]) == 0.25
    assert at(best_shot=0.4, moments=[(1, 2)], dont_use=[(1, 2)]) == 0.4
    assert at(best_shot=0.4, dont_use=[(0.3, 0.5)]) == middle
    assert at(best_shot=0.4, dont_use=[(0, 9)]) == middle
    assert at(best_shot=0.4, dont_use=[(0.4, 0.5)]) == middle
    assert at(best_shot=0.4, dont_use=[(0.3, 0.4)]) == middle
    photo = file.model_copy(update={"kind": "photo"})
    assert (
        highlights._still_time(photo, highlights.Known(set(), {}, {}, {}, {}, {}), None)
        == 0
    )

    drawn = []

    def draw(folder, stills, shorter_side):
        drawn.extend(stills)
        return [("sheet.jpg", [each.clip for each in stills])]

    monkeypatch.setattr(highlights, "small_stills_sheets", draw)
    rate(folder, ("c001", 0.9), ("c002", 0.2))
    pmag("set-folder", "highlights.most_clips=1")
    pmag("highlights")
    assert drawn == [("c002", 0.5)]


def test_too_many_named_clips_are_refused(folder):
    pmag("set-folder", "highlights.most_clips=1")
    assert "name at most 1" in fails("highlights", "c001", "c002")


def test_the_song_is_told_in_seconds_of_the_video(folder, monkeypatch):
    heard = Song(
        duration=12,
        beats=[1, 3, 5, 7, 9, 11],
        downbeats=[1, 5],
        bars=[
            Bar(start=0, end=2, energy=0.9, band="low"),
            Bar(start=2, end=6, energy=0.1, band="low"),
            Bar(start=6, end=8, energy=0.2, band="high"),
            Bar(start=8, end=12, energy=0.8, band="mid"),
        ],
    )
    change = {"strength": 9, "level": 4, "low": 1, "mid": 2, "high": 3, "notes": 0}
    changes = [ReelChange(at=at, reel=None, beat=None, **change) for at in (2, 6, 9.5)]
    monkeypatch.setattr(highlights, "analysis_of_placed_song", lambda _: heard)
    monkeypatch.setattr(highlights, "reel_changes", lambda _: changes)
    struck = [
        Onset(at=at, strength=20, band="low", rise=0)
        for at in (2.9, 3.2, 5.07, 6.91, 7.5, 8.1)
    ]
    monkeypatch.setattr(onsets, "song_hits", lambda _: struck)
    change_settings(folder, {"length": 5, "song": {"start": 3}})

    song = pmag("highlights", "c001")["song"]

    assert "Fix:" in song.pop("no_lyrics")
    assert song.pop("lyrics") is None
    assert song == {
        "ends_at": 5,
        "beats": [0, 2, 4],
        "hits": [
            {"at": 0.2, "strength": 20, "band": "low", "between_beats": True},
            {"at": 2.07, "strength": 20, "band": "low", "between_beats": False},
            {"at": 3.91, "strength": 20, "band": "low", "between_beats": True},
            {"at": 4.5, "strength": 20, "band": "low", "between_beats": True},
        ],
        "bars": [
            {"start": 0, "loudness": 0.5, "band": "low"},
            {"start": 3, "loudness": 1, "band": "high"},
        ],
        "changes": [{"at": 3, "louder": 4, "low": 1, "high": 3}],
    }


def place_a_kept_song(tmp_path):
    keep_song(tmp_path)
    pmag("song", "--kept", "tune")


def test_the_words_are_told_in_seconds_of_the_video_and_clipped_to_it(
    folder,
    tmp_path,
    fake,
):
    place_a_kept_song(tmp_path)
    pmag("set", "song.start=1.2", "length=3")

    assert pmag("highlights", "c001")["song"]["lyrics"] == [
        {
            "start": 0,
            "end": 0.8,
            "text": "sailing on the sea",
            "words": [{"start": 0.3, "text": "on"}],
        },
        {"start": 1.8, "end": 2.8, "text": "hold my hand", "words": []},
    ]


def test_the_words_wait_for_a_song_that_comes_in_late(folder, tmp_path, fake):
    place_a_kept_song(tmp_path)
    pmag("set", "song.start=1.2", "song.delay=1", "length=5")
    first = pmag("highlights", "c001")["song"]["lyrics"][0]
    assert (first["start"], first["end"]) == (1, 1.8)
    assert first["words"] == [{"start": 1.3, "text": "on"}]


def test_a_line_whose_words_were_sung_before_the_video_is_left_out(
    folder, tmp_path, fake
):
    place_a_kept_song(tmp_path)
    pmag("set", "song.start=1.6", "length=2")
    lines = pmag("highlights", "c001")["song"]["lyrics"]
    assert [line["text"] for line in lines] == ["hold my hand"]


def test_planners_that_start_together_write_the_words_down_once(folder, tmp_path, fake):
    place_a_kept_song(tmp_path)
    fake.during = lambda _: time.sleep(0.2)
    with ThreadPoolExecutor() as planners:
        found = list(planners.map(lyrics_of_placed_song, [folder, folder]))
    assert found[0] == found[1]
    assert fake.calls == 1


def test_the_words_of_the_song_are_written_down_once(folder, tmp_path, fake):
    place_a_kept_song(tmp_path)
    first = pmag("highlights", "c001")["song"]["lyrics"]
    assert pmag("highlights", "c001")["song"]["lyrics"] == first
    assert fake.calls == 1


def forget_the_song_library():
    shutil.rmtree(songs.folder)


def test_a_new_machine_reuses_the_words_that_another_workflow_wrote_down(
    folder, tmp_path, fake
):
    place_a_kept_song(tmp_path)
    first = pmag("highlights", "c001")["song"]["lyrics"]
    forget_the_song_library()
    pmag("workflow", "new", "Second")
    place_a_kept_song(tmp_path)
    assert pmag("highlights", "c001")["song"]["lyrics"] == first
    assert pmag("songs", "lyrics", "tune")["lyrics"]["lines"]
    assert fake.calls == 1


def test_words_that_were_known_before_are_shared_too(folder, tmp_path, fake):
    keep_song(tmp_path)
    pmag("songs", "lyrics", "tune")
    pmag("song", "--kept", "tune")
    pmag("highlights", "c001")
    forget_the_song_library()
    place_a_kept_song(tmp_path)
    pmag("highlights", "c001")
    assert fake.calls == 1


def test_a_song_replaced_during_the_wait_never_gets_the_words_of_the_old_one(
    folder, tmp_path, fake, monkeypatch
):
    place_a_kept_song(tmp_path)
    pmag("highlights", "c001")
    forget_the_song_library()
    place_a_kept_song(tmp_path)

    @contextmanager
    def replaced_while_waiting(*args, **options):
        forget_the_song_library()
        (tmp_path / "tune.flac").unlink()
        keep_song(tmp_path, frequency=550)
        yield

    monkeypatch.setattr(lyrics, "locked", replaced_while_waiting)
    with pytest.raises(UserError, match="not in the song library as it was placed"):
        lyrics_of_placed_song(folder)
    assert read_kept(songs.path("tune")).lyrics is None


def test_words_in_one_language_are_not_reused_for_another(folder, tmp_path, fake):
    keep_song(tmp_path)
    pmag("songs", "lyrics", "tune", "--language", "sv")
    pmag("song", "--kept", "tune")
    pmag("highlights", "c001")
    forget_the_song_library()
    place_a_kept_song(tmp_path)
    pmag("highlights", "c001")
    assert fake.calls == 2


def test_another_song_gets_words_of_its_own(folder, tmp_path, fake):
    place_a_kept_song(tmp_path)
    pmag("highlights", "c001")
    keep_song(tmp_path, "other", frequency=550)
    pmag("song", "--kept", "other")
    pmag("highlights", "c001")
    assert fake.calls == 2


def test_without_a_speech_model_the_song_is_told_with_the_reason(
    folder,
    tmp_path,
    fake,
):
    place_a_kept_song(tmp_path)
    fake.ready = False
    song = pmag("highlights", "c001")["song"]
    assert song["beats"]
    assert song["lyrics"] is None
    assert "pmag models fetch whisper" in song["no_lyrics"]


def test_the_brief_is_told_without_what_is_empty(folder):
    pmag("brief", "set", "--mood", "warm", "--one-pass")
    found = pmag("highlights", "c001")
    assert found["brief"] == {"mood": "warm"}
    assert found["song"] is None


def test_the_brief_tells_the_light_colours_and_only_a_movies_story(folder, monkeypatch):
    story = "The road home."
    pmag("brief", "set", "--director", "movie", "--story", story)
    pmag("brief", "set", "--guiding-light", "--colours", "warm_and_cool")
    told = {"guiding_light": True, "colours": "warm_and_cool"}
    assert pmag("highlights", "c001")["brief"] == told | {"story": story}
    pmag("brief", "set", "--one-pass")
    monkeypatch.setenv("PMAG_ACTOR", "you-ui")
    assert set_brief(folder, {"director": Director.ad}).waiting
    assert pmag("highlights", "c001")["brief"] == told


def test_looking_at_the_highlights_checks_no_moment(folder):
    (folder.state / "looks.json").unlink()
    pmag("set-folder", "highlights.gap=0.1", "highlights.most_stills=40")
    pmag("highlights")
    assert "wasn't checked" in fails("pitch", "add", json.dumps(pitch()))


def test_a_clip_without_a_small_copy_is_named_and_left_out(folder):
    proxy_path(folder, library(folder).files[0]).unlink()
    gone = library(folder).files[0].clip
    found = pmag("highlights")
    assert found["unreadable"] == [gone]
    assert gone not in {each["clip"] for each in found["clips"]}
    assert "pmag proxies" in fails("highlights", gone)


def test_a_song_that_starts_after_its_end_has_no_beats(folder, monkeypatch):
    bars = [Bar(start=0, end=12, energy=1, band="low")]
    heard = Song(duration=12, beats=[1], downbeats=[1], bars=bars)
    monkeypatch.setattr(highlights, "analysis_of_placed_song", lambda _: heard)
    monkeypatch.setattr(highlights, "reel_changes", lambda _: [])
    monkeypatch.setattr(onsets, "song_hits", lambda _: [])
    change_settings(folder, {"song": {"start": 20}})
    found = pmag("highlights", "c001")["song"]
    del found["no_lyrics"]
    del found["lyrics"]
    assert found == {"ends_at": 0, "beats": [], "hits": [], "bars": [], "changes": []}


def test_a_long_plan_is_shown_whole(folder):
    long = "One shot becomes the next. " * 600
    pmag("plan", "save", long)
    assert pmag("plan", "show")["text"] == long.strip()


def test_plans_are_kept_and_a_pitch_names_one(folder):
    assert "pmag plan save" in fails("plan", "show")
    assert pmag("plan", "save", "# The tide\n\n0-2 s: it rises.")["id"] == 1
    assert pmag("plan", "save", "Another")["id"] == 2
    assert pmag("plan", "show")["text"] == "Another"
    assert pmag("plan", "show", 1)["text"].endswith("it rises.")
    assert pmag("plan")["plans"] == [
        {"id": 1, "title": "The tide"},
        {"id": 2, "title": "Another"},
    ]
    assert "no plan 3" in fails("pitch", "add", json.dumps(pitch(plan=3)))
    made = pmag("pitch", "add", json.dumps(pitch(plan=1)))
    assert pmag("pitch", "show", made["id"])["plan"] == 1


def test_a_short_film_is_planned_only_once_its_story_is_agreed(folder):
    pmag("brief", "set", "--director", "movie")
    assert "pmag brief set --story" in fails("plan", "save", "The road home")
    assert "pmag brief set --story" in fails("pitch", "add", json.dumps(pitch()))
    longest = "The road home. ".ljust(2000, "a")
    pmag("brief", "set", "--story", longest)
    assert pmag("highlights")["brief"]["story"] == longest
    assert pmag("plan", "save", "The road home")["id"] == 1
    assert pmag("pitch", "add", json.dumps(pitch()))["id"] == 1


def measured(looks_of, length):
    scores = ScoresOfEachSecond(
        by_file={
            id: [
                Scores(
                    steadiness=0.01 if look == "shaky" else 0.9,
                    sharpness=0.1 if look == "soft" else 0.9,
                    exposure=0.9,
                    motion=0,
                )
                for look in looks
            ]
            for id, looks in looks_of.items()
        }
    )
    shots = Shots(
        shots=[],
        lengths=dict.fromkeys(looks_of, length),
        tones={
            id: [
                Tone(light=0.1 if look == "dark" else 0.5, black=0, white=1)
                for look in looks
            ]
            for id, looks in looks_of.items()
        },
    )
    return shots, scores


def stretch(start, end, look):
    return RoughStretch(start=start, end=end, look=look)


def test_like_seconds_are_one_rough_stretch(folder):
    file = library(folder).files[0]
    looks = ["dark", "dark", "fine", "soft", "shaky", "shaky"]
    shots, scores = measured({file.id: looks}, length=5.5)
    settings = HighlightsSettings()
    assert analyse.rough_stretches(shots, scores, file, settings) == [
        stretch(0, 2, "dark"),
        stretch(3, 4, "soft"),
        stretch(4, 5.5, "shaky"),
    ]
    shots.lengths[file.id] = 4
    assert analyse.rough_stretches(shots, scores, file, settings)[-1].look == "soft"
    settings.dark_below = 0.05
    assert analyse.rough_stretches(shots, scores, file, settings)[0] == stretch(
        3, 4, "soft"
    )


def test_a_photo_and_a_clip_that_is_not_measured_have_no_rough_stretch(folder):
    file = library(folder).files[0]
    shots, scores = measured({file.id: ["dark"]}, length=1)
    settings = HighlightsSettings()
    photo = file.model_copy(update={"kind": "photo"})
    assert analyse.rough_stretches(shots, scores, photo, settings) == []
    new = file.model_copy(update={"id": "new"})
    assert analyse.rough_stretches(shots, scores, new, settings) == []


def test_rough_and_best_clips_share_the_places_that_ticked_and_marked_leave(folder):
    [video] = [each for each in library(folder).files if each.clip == "c001"]
    ids = ["ranked", "shaky", "dark", "soft", "longer_dark", "marked", "ticked"]
    files = [video.model_copy(update={"id": id}) for id in ids]
    known = highlights.Known(
        ticked={"ticked"},
        dont_use={},
        notes={},
        moments={"marked": []},
        seen={},
        rough={
            "shaky": [stretch(0, 9, "shaky")],
            "dark": [stretch(10, 12, "dark")],
            "soft": [stretch(0, 1, "soft")],
            "longer_dark": [stretch(0, 3, "dark")],
        },
    )

    def chosen(most):
        picked = highlights._best_clips(folder, files, known, [], most)
        return {file.id for file in picked}

    first = {"ticked", "marked"}
    assert chosen(3) == first | {"longer_dark"}
    assert chosen(4) == first | {"longer_dark", "ranked"}
    assert chosen(5) == first | {"longer_dark", "ranked", "soft"}
    pmag("set-folder", "highlights.rough_clips=1")
    assert chosen(4) == first | {"longer_dark", "ranked"}
    pmag("set-folder", "highlights.rough_clips=0")
    assert chosen(4) == first | {"ranked", "shaky"}
    pmag("set-folder", "highlights.best_clips=0")
    assert chosen(4) == first | {"ranked", "shaky"}
    pmag("set-folder", "highlights.best_clips=10", "highlights.rough_clips=10")

    many = [f"marked_{number}" for number in range(6)]
    known.moments.update({id: [] for id in many})
    files += [video.model_copy(update={"id": id}) for id in many]
    half = {"ticked", "marked", "marked_0", "marked_1"}
    assert chosen(7) == half | {"longer_dark", "ranked", "soft"}
    known.ticked.update(many)
    assert chosen(7) == {"ticked", *many}


def test_shown_and_left_out_clips_tell_their_three_longest_rough_stretches(folder):
    looks = ["soft", "fine", "dark", "dark", "fine", "shaky", "shaky", "fine"]
    looks += ["dark", "dark", "dark"]
    looks_of = {file.id: looks for file in library(folder).files}
    shots, scores = measured(looks_of, len(looks))
    shots.save(analyse._shots_path(folder))
    scores.save(analyse._seconds_path(folder))
    pmag("set-folder", "highlights.most_clips=1")
    pmag("picks", "tick", "c001")
    longest = [
        {"start": 2, "end": 4, "look": "dark"},
        {"start": 5, "end": 7, "look": "shaky"},
        {"start": 8, "end": 11, "look": "dark"},
    ]

    found = pmag("highlights")

    assert found["clips"][0]["rough"] == longest
    assert found["left_out"][0]["rough"] == longest

    analyse._seconds_path(folder).unlink()
    assert pmag("highlights")["clips"][0]["rough"] == []


def test_looking_at_a_clip_does_not_change_which_are_chosen(folder):
    pmag("set-folder", "highlights.most_clips=1", "highlights.soft_below=1")
    before = pmag("highlights")
    assert before["clips"][0]["rough"] == []
    assert pmag("highlights") == before
    pmag("analyse")
    after = pmag("highlights")
    assert after["clips"][0]["rough"]
    pmag("clean", "cache")
    pmag("frames", "c002", "--start", 0, "--end", 1, "--glance")
    assert pmag("highlights") == after


def test_a_glance_at_a_stretch_checks_no_moment(folder):
    (folder.state / "looks.json").unlink()
    pmag("moments", "add", "c001", "--start", 1, "--end", 2, "--tags", "sea", "A wave")
    stills = ("frames", "c001", "--start", 1, "--end", 2, "--count", 6)
    pmag(*stills, "--glance")
    assert not pmag("moments", "list")["moments"][0]["checked"]
    pmag(*stills)
    assert pmag("moments", "list")["moments"][0]["checked"]
    assert "--glance needs a clip" in fails("frames", "--edit", "--glance")
