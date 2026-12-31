# ruff: noqa: F811
import json
import re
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
from pocketmagpie.tools import ToolError, stream_values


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
    in_short_only()
    assert "ffmpeg broke" in fails("highlights")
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


def in_short_only():
    pmag("set-folder", "highlights.picture_tokens=1")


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


def add_photo(folder):
    blue_strip_photo(folder.root / "z.jpg")
    scan(folder)
    make_proxies(folder)
    return next(each.clip for each in library(folder).files if each.kind == "photo")


def captions_of_each_sheet(monkeypatch):
    drawn = []
    draw = sheets._cells

    def keep(cells, *args, **options):
        drawn.append([caption for caption, _ in cells])
        return draw(cells, *args, **options)

    monkeypatch.setattr(sheets, "_cells", keep)
    return drawn


def test_every_usable_clip_is_in_short_once_and_on_the_sheet_it_names(
    folder, monkeypatch
):
    add_clips(folder, u="108x192")
    photo = add_photo(folder)
    words = "A very long line about water " * 10
    part = watch.ClipResult(
        clip="c002", start=0, end=2, watched=False, notes=notes(words)
    )
    monkeypatch.setattr(highlights, "saved_parts", lambda *_: {"c002": [part]})
    rate(folder, ("c002", 0.9), ("c001", 0.5))
    pmag("moments", "add", "c002", "--start", 1, "--end", 2, "--tags", "sea", "A wave")
    pmag("notes", "set", "c002", "Waves.")
    pmag("picks", "tick", "c001")
    in_short_only()
    captions = captions_of_each_sheet(monkeypatch)

    found = pmag("highlights")

    clips = [file.clip for file in sorted(library(folder).files, key=lambda f: f.clip)]
    assert [row["clip"] for row in found["in_short"]] == clips
    assert found["clips"] == []
    assert len(found["sheets"]) == len(captions)
    for row in found["in_short"]:
        on = {
            number
            for number, sheet in enumerate(captions, 1)
            if any(caption.split()[0] == row["clip"] for caption in sheet)
        }
        assert on == {row["sheet"]}
    assert all(
        re.fullmatch(r"c\d+ \d+\.\ds", each) for sheet in captions for each in sheet
    )
    assert [each for sheet in captions for each in sheet if "c001 " in each] == [
        "c001 0.5s"
    ]
    by_clip = {row["clip"]: row for row in found["in_short"]}
    assert by_clip["c001"]["must_use"]
    marked = by_clip["c002"]
    assert marked["note"] == "Waves."
    assert marked["moments"] == [{"start": 1, "end": 2, "what": "A wave"}]
    assert marked["what"].startswith("A very long line")
    assert len(marked["what"]) <= 120
    sheet = by_clip[photo]["sheet"]
    assert by_clip[photo] == {"clip": photo, "kind": "photo", "sheet": sheet}
    [video] = [each for each in library(folder).files if each.clip == "c001"]
    assert video.video
    assert by_clip["c001"]["kind"] == "video"
    assert by_clip["c001"]["seconds"] == round(video.video.duration, 2)
    pmag("picks", "dont-use", "c001", "--part", "0-1")
    assert pmag("highlights")["in_short"][0]["dont_use"] == [[0, 1]]


def test_every_clip_is_shown_large_while_the_pictures_fit(folder):
    add_clips(folder, u="108x192")
    add_photo(folder)
    large = pmag("highlights")
    assert "in_short" not in large and "sheets" not in large
    assert not list((folder.state / "cache/sheets").glob("*-strip-*"))
    assert not list(folder.artifacts.glob("sheets/all-clips-*"))
    sizes = [cv2.imread(row["file"]).shape for row in large["clips"]]
    tokens = sum(sheets.picture_tokens(width, height) for height, width, _ in sizes)
    assert sheets.picture_tokens(1200, 1320) == 43 * 48

    pmag("set-folder", f"highlights.picture_tokens={tokens}")
    assert pmag("highlights") == large
    pmag("set-folder", f"highlights.picture_tokens={tokens - 1}")
    short = pmag("highlights")
    assert short["clips"] == []
    assert len(short["in_short"]) == len(large["clips"])


def test_a_smaller_budget_gives_fewer_stills_and_never_drops_a_clip(
    folder, monkeypatch
):
    [video, *_] = library(folder).files
    assert video.video
    longer = video.video.model_copy(update={"duration": 30})
    files = [
        video.model_copy(update={"clip": f"c{number:04}", "video": longer})
        for number in range(1000)
    ]
    known = highlights.Known(set(), {}, {}, {}, {}, {}, {})

    def laid_out(budget):
        settings = HighlightsSettings(picture_tokens=budget)
        layout = highlights._short_layout(files, known, settings)
        strips = [strip for sheet in layout for strip in sheet.strips]
        assert [strip.clip for strip in strips] == [file.clip for file in files]
        [stills] = {len(strip.times) for strip in strips}
        return stills, sum(sheet.tokens for sheet in layout)

    stills, tokens = laid_out(10_000_000)
    assert stills == 6
    fewer, fewer_tokens = laid_out(tokens - 1)
    assert fewer == 5
    assert fewer_tokens < tokens
    assert laid_out(fewer_tokens) == (5, fewer_tokens)
    assert laid_out(1)[0] == 1

    def stills_of_the_first(files, known=known, **settings):
        [sheet] = highlights._short_layout(files, known, HighlightsSettings(**settings))
        return sheet.strips[0].times

    for seconds, count in {1: 3, 5: 4, 8: 5, 10: 6}.items():
        video_of_that_length = video.video.model_copy(update={"duration": seconds})
        files = [video.model_copy(update={"video": video_of_that_length})]
        assert len(stills_of_the_first(files)) == count
    two = stills_of_the_first(files, fewest_small_stills=1, most_small_stills=2)
    assert len(two) == 2
    with_a_best_shot = known._replace(best_shot={video.id: 3.5})
    assert 3.5 in stills_of_the_first(files, with_a_best_shot)
    pmag("analyse")
    ranked = analyse.load_shots(folder)
    best = next(shot for shot in ranked.shots if shot.file == video.id)
    worse = best.model_copy(update={"in_": best.in_ + 6, "out": best.out + 6})
    both = ranked.model_copy(update={"shots": [best, worse]})
    monkeypatch.setattr(highlights, "load_shots", lambda _: both)
    middle = (best.in_ + best.out) / 2
    assert highlights._known(folder, [video]).best_shot == {video.id: middle}


def test_the_small_stills_of_a_cut_off_clip_end_where_it_does(folder, monkeypatch):
    whole = folder.root.parent / "whole.mp4"
    clip = folder.root / "z.mp4"
    source = ("-f", "lavfi", "-i", "testsrc=s=192x108:r=30:d=12", "-pix_fmt", "yuv420p")
    ffmpeg(*source, "-movflags", "+faststart", whole)
    clip.write_bytes(whole.read_bytes()[: whole.stat().st_size // 3])
    scan(folder)
    make_proxies(folder)
    cut_off = next(each for each in library(folder).files if each.path == "z.mp4")
    assert cut_off.video and cut_off.video.duration == pytest.approx(12, abs=0.1)
    held = float(stream_values(proxy_path(folder, cut_off), "duration")[0])
    assert held < 8
    pmag(
        "moments",
        "add",
        cut_off.clip,
        "--start",
        10,
        "--end",
        11,
        "--tags",
        "sea",
        "Gone",
    )
    in_short_only()
    captions = captions_of_each_sheet(monkeypatch)

    found = pmag("highlights")

    [row] = [row for row in found["in_short"] if row["clip"] == cut_off.clip]
    assert row["seconds"] == round(held, 2)
    seconds = [
        float(caption.split()[1].removesuffix("s"))
        for sheet in captions
        for caption in sheet
        if caption.startswith(f"{cut_off.clip} ")
    ]
    assert seconds and max(seconds) < held

    analyse.clip_features(folder, cut_off)
    probed = []

    def probe(path, entry):
        probed.append(path)
        return stream_values(path, entry)

    monkeypatch.setattr(highlights, "stream_values", probe)
    again = pmag("highlights")

    assert again["in_short"] == found["in_short"]
    assert probed and proxy_path(folder, cut_off) not in probed
    assert len(list((folder.analysis / "features").glob("*.json"))) == 1


def test_the_small_stills_spread_over_the_clip_and_take_in_what_matters(folder):
    [file, *_] = library(folder).files
    assert file.video
    file = file.model_copy(
        update={"video": file.video.model_copy(update={"duration": 12})}
    )

    def times(best_shot=None, moments=(), dont_use=(), count=4):
        found = [highlights.MomentSeen(start=a, end=b, what="") for a, b in moments]
        best = {} if best_shot is None else {file.id: best_shot}
        known = highlights.Known(
            set(), {file.id: list(dont_use)}, {}, {file.id: found}, {}, {}, best
        )
        return highlights._small_still_times(file, known, count)

    assert times() == [1.5, 4.5, 7.5, 10.5]
    assert times(best_shot=5, moments=[(6, 7)]) == [1.5, 5, 6.5, 10.5]
    assert times(best_shot=2, moments=[(8, 9)], count=1) == [8.5]
    assert times(moments=[(4, 5), (4, 5)]) == [1.5, 4.5, 7.5, 10.5]
    assert times(best_shot=4, moments=[(4, 5)], dont_use=[(3, 5)]) == pytest.approx(
        [1.5, 5.1, 7.5, 10.5]
    )
    assert times(moments=[(5, 5.4), (4.8, 5)]) == pytest.approx([1.5, 4.9, 5.2, 10.5])
    assert times(dont_use=[(4, 4.55), (4.6, 4.8)]) == pytest.approx(
        [1.5, 4.9, 7.5, 10.5]
    )
    assert times(dont_use=[(3.2, 4.5)]) == pytest.approx([1.5, 4.6, 7.5, 10.5])
    assert times(dont_use=[(4.5, 5.8)]) == pytest.approx([1.5, 4.4, 7.5, 10.5])
    assert times(dont_use=[(0, 4), (4.2, 12)]) == pytest.approx([4.1])
    assert times(dont_use=[(0, 12)]) == [6]
    photo = file.model_copy(update={"kind": "photo"})
    known = highlights.Known(set(), {}, {}, {}, {}, {}, {})
    assert highlights._small_still_times(photo, known, 6) == [0]


def strips_of(folder):
    return set((folder.state / "cache/sheets").glob("*-strip-*.jpg"))


def test_a_strip_is_drawn_once_and_cached_for_its_clip_alone(folder, monkeypatch):
    in_short_only()
    first = pmag("highlights")
    drawn_first = [Path(each).read_bytes() for each in first["sheets"]]
    drawn = strips_of(folder)
    ids = [file.id for file in library(folder).files]
    assert len(drawn) == len(ids)
    # The hosted app deletes and restores a cached sheet by the clip id it starts with.
    assert sorted(path.name.split("-")[0] for path in drawn) == sorted(ids)
    with monkeypatch.context() as patch:
        forbid_ffmpeg(patch)
        assert pmag("highlights") == first
        pmag("workflow", "new", "Second")
        second = pmag("highlights")
        assert second["in_short"] == first["in_short"]
        assert [Path(each).read_bytes() for each in second["sheets"]] == drawn_first

    strip = min(drawn)
    elsewhere = folder.root.parent / "elsewhere.jpg"
    elsewhere.write_bytes(strip.read_bytes())
    linked = elsewhere.read_bytes()
    strip.unlink()
    strip.symlink_to(elsewhere)
    pmag("highlights")
    assert not strip.is_symlink()
    assert elsewhere.read_bytes() == linked
    another_size = cv2.imencode(".jpg", np.zeros((4, 4, 3), np.uint8))[1].tobytes()
    for broken in (b"broken", another_size):
        strip.write_bytes(broken)
        pmag("highlights")
        assert cv2.imread(str(strip)).shape[1] > 4

    pmag("set-folder", "highlights.small_still=100")
    pmag("highlights")
    assert len(strips_of(folder)) == 2 * len(ids)
    smaller = FolderSettings.load(folder.state / "folder.json")
    smaller.presets = {"proxy": {"long_edge": 160}}
    smaller.save(folder.state / "folder.json")
    make_proxies(folder)
    pmag("highlights")
    assert len(strips_of(folder)) == 3 * len(ids)


def test_a_clips_stills_stay_on_one_sheet_of_its_shape(folder):
    add_clips(folder, w="192x108", t="108x192", u="108x192", x="108x108")
    files = sorted(library(folder).files, key=lambda file: file.clip or "")
    shapes = {
        file.clip: file.video.width >= file.video.height for file in files if file.video
    }
    wide = [clip for clip, is_wide in shapes.items() if is_wide]
    upright = [clip for clip, is_wide in shapes.items() if not is_wide]

    def laid_out(stills, shorter_side):
        strips = [
            sheets.ClipStrip(clip, [0.1 * n for n in range(stills.get(clip, 1))])
            for clip in shapes
        ]
        return sheets.strip_layout(strips, files, shorter_side)

    def on_each(layout):
        return [[strip.clip for strip in sheet.strips] for sheet in layout]

    assert on_each(laid_out({}, 130)) == [wide, upright]
    one_row_of_two = laid_out({upright[1]: 3}, 400)
    assert on_each(one_row_of_two) == [
        wide[:2],
        wide[2:],
        *([clip] for clip in upright),
    ]
    drawn = [each.file for each in sheets.strip_sheets(folder, one_row_of_two)]
    assert [Path(each).name for each in drawn] == [
        f"all-clips-{number}.jpg" for number in range(1, len(drawn) + 1)
    ]
    one_row = sheets.CAPTION_PIXELS + 712
    assert [cv2.imread(each).shape[0] for each in drawn[2:]] == [
        one_row,
        2 * one_row,
        one_row,
    ]
    panorama = sheets._small_box([10.0], 400)
    assert panorama == (sheets.SHEET_PIXELS - sheets.GAP_PIXELS, 400)
    assert sheets._small_box([10.0, 1.5, 1.5], 400) == (600, 400)


def test_each_small_still_shows_its_own_clip_at_the_second_above_it(
    folder, monkeypatch
):
    add_clips(folder, w="192x108")
    files = library(folder).files
    grey_of_clip = {file.clip: 20 + 80 * n for n, file in enumerate(files)}
    grey_of_proxy = {
        proxy_path(folder, file).stem: grey_of_clip[file.clip] for file in files
    }

    def grey_that_tells_clip_and_second(proxy, at, size):
        grey = round(grey_of_proxy[proxy.stem] + 20 * float(at))
        return np.full((size[1], size[0], 3), grey, np.uint8)

    monkeypatch.setattr(sheets, "_thumbnail", grey_that_tells_clip_and_second)
    shown = []
    draw = sheets._cells

    def keep(cells, *args, **options):
        shown.extend(cells)
        return draw(cells, *args, **options)

    monkeypatch.setattr(sheets, "_cells", keep)
    pmag("set-folder", "highlights.picture_tokens=4000")

    def check_every_still():
        shown.clear()
        pmag("highlights")
        assert len(shown) > len(grey_of_clip)
        for caption, picture in shown:
            clip_name, second = caption.split()
            expected = grey_of_clip[clip_name] + 20 * float(second.removesuffix("s"))
            assert picture.mean() == pytest.approx(expected, abs=3), caption

    check_every_still()
    pmag("moments", "add", "c001", "--start", 0, "--end", 0.2, "--tags", "sea", "Wave")
    check_every_still()


def test_rows_in_short_are_paged_and_each_page_names_the_sheets(folder, monkeypatch):
    in_short_only()
    monkeypatch.setattr(cli, "PAGE_LIMIT", 1)
    first, second = pmag("highlights"), pmag("highlights", "--page", 2)
    assert [row["clip"] for row in first["in_short"] + second["in_short"]] == [
        "c001",
        "c002",
    ]
    assert first["sheets"] == second["sheets"]
    assert first["sheets"]
    named = pmag("highlights", "c001", "c002")
    assert [row["clip"] for row in named["clips"]] == ["c001"]
    assert "in_short" not in named and "sheets" not in named


def test_a_folder_with_removed_settings_loads_and_they_cannot_be_set(folder):
    path = folder.state / "folder.json"
    old = {"highlights": {"most_clips": 40, "rough_clips": 10, "gap": 2}}
    path.write_text(json.dumps(old))
    assert FolderSettings.load(path).highlights.gap == 2
    assert pmag("highlights")["clips"]
    refused = fails("set-folder", "highlights.most_clips=60")
    assert "highlights.most_clips" in refused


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
    in_short_only()
    pmag("highlights")
    assert "wasn't checked" in fails("pitch", "add", json.dumps(pitch()))


def test_a_clip_that_cannot_be_drawn_is_named_and_hides_no_other(folder):
    add_clips(folder, t="4x4000", u="108x192", v="108x192")
    files = {file.clip: file for file in library(folder).files}
    missing, damaged, thin, whole, also_damaged = sorted(files)
    proxy_path(folder, files[missing]).unlink()
    found = pmag("highlights")
    assert found["unreadable"] == [missing]
    assert missing not in {each["clip"] for each in found["clips"]}
    for clip_name in (damaged, also_damaged):
        proxy_path(folder, files[clip_name]).write_bytes(b"damaged")
    in_short_only()
    found = pmag("highlights")
    assert found["unreadable"] == [missing, damaged, also_damaged]
    assert [(each["clip"], each["sheet"]) for each in found["in_short"]] == [
        (thin, 1),
        (whole, 1),
    ]
    assert len(found["sheets"]) == 1
    assert "pmag proxies" in fails("highlights", missing)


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


def test_large_and_small_clips_tell_their_three_longest_rough_stretches(folder):
    looks = ["soft", "fine", "dark", "dark", "fine", "shaky", "shaky", "fine"]
    looks += ["dark", "dark", "dark"]
    looks_of = {file.id: looks for file in library(folder).files}
    shots, scores = measured(looks_of, len(looks))
    shots.save(analyse._shots_path(folder))
    scores.save(analyse._seconds_path(folder))
    longest = [
        {"start": 2, "end": 4, "look": "dark"},
        {"start": 5, "end": 7, "look": "shaky"},
        {"start": 8, "end": 11, "look": "dark"},
    ]

    assert pmag("highlights")["clips"][0]["rough"] == longest
    in_short_only()
    assert pmag("highlights")["in_short"][0]["rough"] == longest
    pmag("set-folder", "highlights.picture_tokens=85000", "highlights.shaky_below=0")
    assert "shaky" not in {
        each["look"] for each in pmag("highlights")["clips"][0]["rough"]
    }

    analyse._seconds_path(folder).unlink()
    assert pmag("highlights")["clips"][0]["rough"] == []


def test_a_glance_at_a_stretch_checks_no_moment(folder):
    (folder.state / "looks.json").unlink()
    pmag("moments", "add", "c001", "--start", 1, "--end", 2, "--tags", "sea", "A wave")
    stills = ("frames", "c001", "--start", 1, "--end", 2, "--count", 6)
    pmag(*stills, "--glance")
    assert not pmag("moments", "list")["moments"][0]["checked"]
    pmag(*stills)
    assert pmag("moments", "list")["moments"][0]["checked"]
    assert "--glance needs a clip" in fails("frames", "--edit", "--glance")
