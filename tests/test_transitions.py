import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from contracts.checks import rgb_frames
from helpers import build_two_shots, cut, make_trip, pmag, prepare_two_shots
from pydantic import ValidationError
from test_cutouts import finder_finds, follower_keeps_the_first_outline
from typer.testing import CliRunner

from pocketmagpie import render, transitions
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.proxies import make_proxies
from pocketmagpie.render import _dip_out, render_step
from pocketmagpie.scan import library
from pocketmagpie.sheets import first_frame, whole_frames, whole_grid
from pocketmagpie.state import FolderSettings, open_folder
from pocketmagpie.tools import run_tool
from pocketmagpie.transitions import Then, Window, graph
from pocketmagpie.transitions.reveal import MINIMUM_HALF_LINE, MatteUse, _line_pixels

FPS = 30
SIZE = 320 * 180
EDGE = 192


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        make_trip(made, EDGE)
        FolderSettings(presets={"draft": {"long_edge": 320}}).save(
            open_folder(made).state / "folder.json"
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(open_folder(made))
            prepare_two_shots(made)

    return shared_template("transitions", build)


@pytest.fixture
def folder(tmp_path, trip):
    folder = open_folder(shutil.copytree(trip, tmp_path / "Trip"))
    cut(folder, {"look": {"preset": None}})
    return folder


def middles(kind="draft"):
    [video] = pmag("render", f"--{kind}")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "gray", "-f", "rawvideo")
    return np.frombuffer(raw, np.uint8).reshape(-1, SIZE).mean(axis=1)


def two_shots(folder, monkeypatch, first, second=None):
    plan = [
        {"clip": "c001", "in": 1, "until": 0.5, "then": first},
        {
            "clip": "c002",
            "in": 0.5,
            "until": 1.1,
            **({"then": second} if second else {}),
        },
    ]
    build_two_shots(folder, monkeypatch)
    return pmag("build", json.dumps({"clips": plan}))


@pytest.mark.parametrize(
    "name",
    [
        "drops",
        "planet",
        "silk",
        "tide",
        "outlines",
        "pass_light",
        "dive",
        "over",
        "lights",
        "lift",
        "turn_over",
    ],
)
def test_a_warped_transition_keeps_every_frame_of_the_reel(folder, monkeypatch, name):
    two_shots(folder, monkeypatch, {"transition": "cut"})
    plain = middles()
    two_shots(folder, monkeypatch, {"transition": name, "length": 0.2})
    joined = middles()
    assert len(joined) == len(plain)
    assert np.abs(joined[-8:] - plain[-8:]).max() < 2


def test_every_shot_has_a_then_and_the_printed_edit_builds_again(folder, monkeypatch):
    matte = {"matte": "shape", "settings": {"shape": "box"}}
    then = {"transition": "reveal", "length": 0.2, "settings": {"matte": matte}}
    first = two_shots(folder, monkeypatch, then)
    text = CliRunner().invoke(app, ["build"]).stdout
    shown = json.loads(text)["clips"]
    assert shown[0]["then"] == {
        "transition": "reveal",
        "length": 0.2,
        "align": "centre",
        "settings": {
            "matte": {
                "matte": "shape",
                "settings": {"shape": "box", "x": 0.5, "y": 0.5},
            }
        },
    }
    assert shown[1]["then"] == {"transition": "cut"}
    assert pmag("build", text)["revision"] == first["revision"]


def test_an_edit_without_transitions_has_the_inputs_it_had_before(folder, monkeypatch):
    two_shots(folder, monkeypatch, {"transition": "cut"})
    found = render_step(folder, final=False).inputs()
    assert set(found) == {"revision", "audio/song.flac", "presets", "clips"}


def segments(folder):
    return {path.name for path in (folder.state / "cache/segments").glob("*.mp4")}


def test_a_window_is_its_own_segment_and_nothing_else_moves(folder, monkeypatch):
    built = two_shots(folder, monkeypatch, {"transition": "cut"})
    plain, shots = middles(), segments(folder)
    assert len(shots) == 2
    mixed = two_shots(folder, monkeypatch, {"transition": "mix", "length": 0.2})
    blended = middles()
    assert mixed["cuts"] == built["cuts"] == [0.5, 1.1]
    assert len(blended) == len(plain) == 33
    outside = [*range(12), *range(18, 33)]
    assert blended[outside] == pytest.approx(plain[outside], abs=1.5)
    assert blended[12] == pytest.approx(plain[12], abs=1.5)
    assert blended[17] == pytest.approx(plain[18] - 2, abs=2.5)
    assert plain[14] < blended[14] < plain[15] - 20
    assert blended[13] < blended[14] < blended[15] < blended[16]
    assert len(segments(folder) - shots) == 3


def test_a_reveal_is_its_own_segment_and_keeps_the_cuts(folder, monkeypatch):
    built = two_shots(folder, monkeypatch, {"transition": "cut"})
    shots = segments(folder)
    revealed = two_shots(
        folder,
        monkeypatch,
        {
            "transition": "reveal",
            "length": 0.2,
            "settings": {"matte": {"matte": "wipe"}},
        },
    )
    assert revealed["cuts"] == built["cuts"]
    middles()
    assert len(segments(folder) - shots) == 3


def test_align_places_the_window_around_the_cut(folder, monkeypatch):
    two_shots(folder, monkeypatch, {"transition": "cut"})
    plain = middles()
    after = {"transition": "mix", "length": 0.2, "align": "after"}
    two_shots(folder, monkeypatch, after)
    later = middles()
    assert later[:15] == pytest.approx(plain[:15], abs=1.5)
    assert later[15] == pytest.approx(plain[14] + 1, abs=2.5)
    assert later[20] == pytest.approx(plain[20], abs=2.5)


def test_a_dip_goes_through_its_colour_and_reads_no_spare_footage(folder, monkeypatch):
    two_shots(folder, monkeypatch, {"transition": "dip", "length": 0.2})
    dipped = middles()
    assert dipped[14] < 2 < dipped[16]
    assert dipped[17] > 90
    two_shots(
        folder, monkeypatch, {"transition": "cut"}, {"transition": "dip", "length": 0.2}
    )
    ending = middles()
    assert len(ending) == 33
    assert ending[-1] < 2 < ending[-4]


def test_a_reveal_shows_the_next_shot_where_the_matte_is_white(folder, monkeypatch):
    settings = {"matte": {"matte": "wipe", "settings": {"angle": 0}}}
    then = {"transition": "reveal", "length": 0.4, "settings": settings}
    two_shots(folder, monkeypatch, then)
    [video] = pmag("render", "--draft")["files"]
    middle_frame = "select=eq(n\\,15)"
    show = ["-vf", f"format=gray,{middle_frame}", "-frames:v", "1", "-f", "rawvideo"]
    raw = run_tool("ffmpeg", "-i", Path(video), *show)
    picture = np.frombuffer(raw, np.uint8).reshape(320, 180)
    assert picture[:, :60].mean() > picture[:, 120:].mean() + 20


def test_too_little_spare_footage_is_refused_and_says_how_much(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    plan = [
        {"clip": "c001", "in": 1, "until": 0.5},
        {"clip": "c002", "in": 0, "until": 1.1},
    ]
    mix = {"transition": "mix", "length": 0.2, "align": "before"}
    plan[0]["then"] = mix
    result = CliRunner().invoke(app, ["build", json.dumps({"clips": plan})])
    assert result.exit_code != 0
    assert "0.20 s more of" in result.stderr
    assert "before shot 2" in result.stderr
    plan[0]["then"] = {"transition": "mix", "length": 0.2}
    plan[1]["in"] = 0.1
    assert pmag("build", json.dumps({"clips": plan}))["clips"] == 2


def test_the_last_shot_can_only_end_with_cut_or_dip(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    mix = {"transition": "mix", "length": 0.2}
    plan = [
        {"clip": "c001", "in": 1, "until": 0.5},
        {"clip": "c002", "in": 0.1, "until": 1.1, "then": mix},
    ]
    result = CliRunner().invoke(app, ["build", json.dumps({"clips": plan})])
    assert "last shot can only end with cut or dip" in result.stderr


def test_a_transition_is_checked_against_its_registry(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)

    def refused(then):
        plan = [{"clip": "c001", "in": 1, "until": 0.5, "then": then}]
        plan += [{"clip": "c002", "in": 0.5, "until": 1.1}]
        result = CliRunner().invoke(app, ["build", json.dumps({"clips": plan})])
        assert result.exit_code != 0
        return result.stderr

    assert "There is no transition 'spin'" in refused({"transition": "spin"})
    assert "cut has no length" in refused({"transition": "cut", "length": 1})
    assert "at least 2 frames" in refused({"transition": "mix", "length": 0.01})
    assert "align is only for" in refused(
        {"transition": "dip", "length": 0.2, "align": "after"}
    )


def test_a_transition_moves_with_its_shot_and_too_little_footage_becomes_a_cut(
    folder, monkeypatch
):
    build_two_shots(folder, monkeypatch)
    [end] = [f.video.duration for f in library(folder).files if f.clip == "c002"]
    mix = {"transition": "mix", "length": 0.2}
    plan = [
        {"clip": "c002", "in": round(end - 0.4, 3), "until": 0.3, "then": mix},
        {"clip": "c001", "in": 1, "until": 1.1},
    ]
    pmag("build", json.dumps({"clips": plan}))
    pmag("edit", "move", 1, "--to", 2)
    assert [clip.then.transition for clip in load_revision(folder).clips] == [
        "cut",
        "mix",
    ]
    pmag("edit", "move", 2, "--to", 1)
    assert load_revision(folder).clips[0].then.transition == "mix"
    assert pmag("render", "--draft")["warnings"] == []
    pmag("edit", "trim", 1, "--out", "+0.05")
    assert load_revision(folder).clips[0].then.transition == "mix"
    [warning] = pmag("render", "--draft")["warnings"]
    assert "more of" in warning
    assert warning.endswith("A cut is used instead.")


def test_an_effect_is_drawn_after_the_transition(folder, monkeypatch):
    fade = {"effect": "fade", "from": 0, "to": 1.1, "settings": {"way": "out"}}
    two_shots(folder, monkeypatch, {"transition": "cut"})
    pmag("build", json.dumps({"effects": [fade]}))
    faded_cut = middles()
    pmag("build", json.dumps({"effects": []}))
    bare_cut = middles()
    two_shots(folder, monkeypatch, {"transition": "mix", "length": 0.2})
    bare_mix = middles()
    pmag("build", json.dumps({"effects": [fade]}))
    faded_mix = middles()
    factor = faded_cut[1:-1] / bare_cut[1:-1]
    assert faded_mix[1:-1] == pytest.approx(bare_mix[1:-1] * factor, abs=2.5)


def test_a_long_window_graph_reaches_ffmpeg_in_a_file(folder, monkeypatch):
    calls = []

    def spy(*args, **options):
        if "join" not in options:
            calls.append(args)
        return run_tool(*args, **options)

    monkeypatch.setattr(render, "run_tool", spy)
    monkeypatch.setattr(render, "LONGEST_INLINE_FILTERS", 100)
    two_shots(folder, monkeypatch, {"transition": "mix", "length": 0.2})
    assert len(middles()) == 33
    assert not [args for args in calls if "-filter_complex" in args]
    from_files = {"-/filter_complex", "-filter_complex_script"}
    assert [args for args in calls if from_files & set(args)]


def test_stills_of_the_draft_are_in_reel_time(folder, monkeypatch):
    two_shots(folder, monkeypatch, {"transition": "mix", "length": 0.2})
    sheet = pmag("frames", "--draft", "--start", 0.4, "--end", 0.6, "--count", 6)
    assert sheet["times"] == [0.4, 0.433, 0.467, 0.5, 0.533, 0.567]
    assert Path(sheet["file"]).is_file()
    for arguments in (["frames"], ["frames", "c001", "--draft"]):
        assert CliRunner().invoke(app, arguments).exit_code != 0


def drafts(folder):
    return [path for path in folder.root.rglob("*.mp4") if "-draft-" in path.name]


def stills_of_the_edit(*arguments):
    sheet = pmag("frames", "--edit", *arguments)
    return sheet["times"], cv2.imread(sheet["file"], cv2.IMREAD_GRAYSCALE)


def still_at(at):
    [time], picture = stills_of_the_edit("--start", at, "--end", at)
    return time, picture[20:].astype(float)


def test_stills_of_the_edit_need_no_draft(folder, monkeypatch):
    two_shots(folder, monkeypatch, {"transition": "mix", "length": 0.2})
    times, picture = stills_of_the_edit("--start", 0.4, "--end", 0.6, "--count", 6)
    assert times == [0.4, 0.433, 0.467, 0.5, 0.533, 0.567]
    assert picture.shape == (20 + 426, 6 * 240)
    assert not drafts(folder)


def test_stills_to_judge_ask_for_a_viewer_and_others_do_not(folder, monkeypatch):
    two_shots(folder, monkeypatch, {"transition": "mix", "length": 0.2})
    pmag("render", "--draft")
    assert "start a new viewer" in pmag("frames", "--edit")["next"]
    assert "start a new viewer" in pmag("frames", "--draft", "--whole")["next"]
    assert "next" not in pmag("frames", "--draft")


def test_a_still_in_a_mix_is_both_shots_and_is_the_drafts(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    alone = []
    for clip in ({"clip": "c001", "in": 1}, {"clip": "c002", "in": 0}):
        pmag("build", json.dumps({"clips": [clip | {"until": 1.1}]}))
        alone.append(still_at(0.467)[1])
    two_shots(folder, monkeypatch, {"transition": "mix", "length": 0.2})
    time, mixed = still_at(0.467)
    before, after = alone
    apart = after - before
    share = np.sum((mixed - before) * apart) / np.sum(apart * apart)
    assert np.abs(apart).mean() > 10
    assert 0.1 < share < 0.9
    assert np.abs(mixed - before - share * apart).mean() < 4

    [video] = pmag("render", "--draft")["files"]
    frame = first_frame(Path(video), (round(time * FPS) - 0.5) / FPS, [], (180, 320))
    drafted = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (240, 426))
    assert np.abs(mixed - drafted).mean() < 4


def test_stills_of_the_edit_show_a_change_that_no_draft_has(folder, monkeypatch):
    two_shots(folder, monkeypatch, {"transition": "mix", "length": 0.2})
    pmag("render", "--draft")
    made = drafts(folder)
    _, mixed = still_at(0.467)
    pmag("build", "--changes", '[{"set": "clips/1/then", "to": {"transition": "cut"}}]')
    _, cut_over = still_at(0.467)
    assert np.abs(mixed - cut_over).mean() > 4
    assert drafts(folder) == made


@pytest.mark.parametrize(
    ("arguments", "says"),
    [
        (["c001", "--edit"], "give one of"),
        (["--edit", "--draft"], "give one of"),
        (["--edit", "--reference", "one"], "give one of"),
        (["--edit", "--whole"], "--whole needs --draft"),
    ],
)
def test_stills_of_the_edit_are_one_source_of_its_own(folder, arguments, says):
    result = CliRunner().invoke(app, ["frames", *arguments])
    assert result.exit_code != 0
    assert says in result.stderr


def test_stills_of_the_edit_without_an_edit_say_how_to_make_one(folder):
    (folder.artifacts / "edits/head.json").unlink()
    result = CliRunner().invoke(app, ["frames", "--edit"])
    assert result.exit_code == 1
    assert "Fix: pmag assemble" in str(result.exception) + result.stderr


def test_stills_of_the_edit_make_every_missing_cut_out(folder, monkeypatch):
    follower_keeps_the_first_outline(monkeypatch)
    finder_finds(monkeypatch, lambda picture: [(np.packbits(~picture), True)])
    around = {"around": {"at": [0.5, 0.5], "of": "people"}}
    traces = [
        {"effect": "trace", "from": start, "to": start + 0.3, "settings": around}
        for start in (0.1, 0.7)
    ]
    build_two_shots(folder, monkeypatch, effects=traces)

    assert len(pmag("frames", "--edit")["cutouts"]) == 2


def test_stills_of_the_whole_draft_are_eight_a_second_and_end_on_its_last_frame():
    assert whole_frames(1.1, 30) == [0, 3, 7, 11, 15, 18, 22, 26, 30, 32]
    assert whole_frames(38 / 30, 30) == [0, 3, 7, 11, 15, 18, 22, 26, 30, 33, 37]


@pytest.mark.parametrize(
    ("draft", "columns", "still"),
    [
        ((180, 320), 8, (240, 426)),
        ((1920, 1080), 4, (426, 240)),
        ((1080, 1080), 8, (240, 240)),
        ((1920, 200), 1, (2304, 240)),
    ],
)
def test_a_still_of_the_whole_draft_is_240_on_its_short_side(draft, columns, still):
    assert whole_grid(*draft) == (columns, still)


def test_the_whole_draft_comes_on_sheets_of_sixteen_stills(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    plan = [
        {"clip": "c001", "in": 0, "until": 3},
        {"clip": "c002", "in": 0.2, "until": 4.5},
    ]
    pmag("build", json.dumps({"clips": plan}))
    answer = pmag("frames", "--draft", "--whole")
    assert (answer["length"], answer["every"]) == (4.5, 0.125)
    sizes = [cv2.imread(file).shape[:2] for file in answer["files"]]
    full, last = (2 * (20 + 426), 8 * 240), (20 + 426, 8 * 240)
    assert sizes == [full, full, last]


@pytest.mark.parametrize(
    "arguments",
    [
        ["--whole"],
        ["c001", "--whole"],
        ["--draft", "--whole", "--start", "0"],
        ["--draft", "--whole", "--end", "1"],
        ["--draft", "--whole", "--count", "12"],
    ],
)
def test_the_whole_draft_takes_no_span_and_no_count(folder, arguments):
    result = CliRunner().invoke(app, ["frames", *arguments])
    assert result.exit_code == 1
    assert "--whole" in result.stderr


def test_a_start_goes_to_the_source_it_belongs_to():
    from pocketmagpie.render import _trimmed

    chains = (
        "[0:V:0]fps=30:start_time=0,null[a];"
        "movie=painted.mkv,null[p];"
        "[2:V:0]fps=30:start_time=0,null[b];[a][b]fps=30:start_time=0,null"
    )
    found = _trimmed(chains, [1.5, 2.0, 3.0])
    assert "[0:V:0]fps=30:start_time=0,trim=start=1.5" in found
    assert "[2:V:0]fps=30:start_time=0,trim=start=3.0" in found
    assert found.count("trim") == 2


def test_a_retry_plays_each_file_from_its_start_to_where_the_seek_was():
    chains = "[0:V:0]fps=30:start_time=0,pad;[1:V:0]fps=30:start_time=0,pad;[a][b]fps=30:start_time=0,out"
    from pocketmagpie.render import _trimmed

    found = _trimmed(chains, [1.5, 2.0])
    assert found.count("trim=start=1.500000") == 1
    assert found.count("trim=start=2.000000") == 1
    assert found.count("trim") == 2


def test_a_ramped_shot_shows_the_frames_that_its_speed_adds_up_to(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    keys = [{"at": 0, "value": 1}, {"at": 1, "value": 2}]
    ramped = {"clip": "c001", "in": 0, "until": 1, "speed": keys}
    second = {"clip": "c002", "in": 0.5, "until": 2}
    pmag("build", json.dumps({"clips": [ramped, second]}))
    shown = middles()
    assert len(shown) == 60
    for frame in range(30):
        numbered = 20 + round(frame + frame**2 / 60)
        assert shown[frame] == pytest.approx(numbered, abs=2)


@pytest.mark.parametrize("level", [87, 100, 107, 200])
def test_a_flat_shot_mixed_with_itself_keeps_its_level_on_every_frame(level):
    window = Window(32, 32, FPS, 12, Path("."))
    flat = (
        f"color=c=0x{level:02x}{level:02x}{level:02x}:s=32x32:r={FPS}:d=1,format=gbrp"
    )
    mixed = graph(Then(transition="mix", length=0.4), window)
    raw = run_tool(
        "ffmpeg",
        "-filter_complex",
        f"{flat},split[a][b];{mixed},format=gray",
        "-frames:v",
        "12",
        "-f",
        "rawvideo",
    )
    assert set(np.frombuffer(raw, np.uint8)) == {level}


def levels_through(then, before=0, after=255, frames=12, width=32, height=32):
    window = Window(width, height, FPS, frames, Path("."))
    flats = [
        f"color=c=0x{level:02x}{level:02x}{level:02x}:s={width}x{height}:r={FPS}:d=1,format=gbrp[{name}]"
        for name, level in (("a", before), ("b", after))
    ]
    raw = run_tool(
        "ffmpeg",
        "-filter_complex",
        f"{';'.join(flats)};{graph(then, window)},format=gray",
        "-frames:v",
        str(frames),
        "-f",
        "rawvideo",
    )
    return np.frombuffer(raw, np.uint8).reshape(frames, -1).mean(axis=1)


def test_a_mix_follows_its_ease():
    def mixed(**settings):
        return levels_through(Then(transition="mix", length=0.4, settings=settings))

    plain = mixed()
    slow_start = mixed(ease="cubic-in")
    assert slow_start[0] == 0 and slow_start[-1] == 255
    assert slow_start[5] == pytest.approx(255 * (5 / 11) ** 3, abs=1)
    assert plain[5] == pytest.approx(255 * 5 / 11, abs=1)


def test_a_dip_holds_its_colour_and_keeps_a_frame_of_fade_on_each_side():
    def dipped(hold):
        then = Then(transition="dip", length=0.4, settings={"hold": hold})
        return levels_through(then, before=100, after=200)

    assert (dipped(0) == 0).sum() == 2
    held = dipped(0.1)
    assert (held == 0).sum() == 5
    longest = dipped(5)
    assert (longest == 0).sum() == 8
    assert list(longest[:3]) == [100, 50, 0]
    assert list(longest[-3:]) == [0, 100, 200]


def test_a_mix_on_a_curve_that_overshoots_stops_at_the_next_shot():
    then = Then(transition="mix", length=0.4, settings={"ease": [0.3, 1.6, 0.6, 1]})
    levels = levels_through(then)
    assert (np.diff(levels) >= 0).all()
    assert levels[-4:].min() == 255


def test_a_dip_at_the_end_saved_before_hold_fades_out_as_before():
    then = Then(transition="dip", length=0.2, settings={"colour": "white"})
    [fade] = _dip_out(SimpleNamespace(then=then), 20, 31, FPS)
    assert (fade.effect, fade.from_, fade.to) == ("fade", 0.833333, 1.033333)
    assert fade.settings == {"way": "out", "colour": "white"}
    held = then.model_copy(update={"settings": {"colour": "white", "hold": 0.1}})
    faded, flat = _dip_out(SimpleNamespace(then=held), 20, 31, FPS)
    assert (faded.from_, faded.to, flat.from_, flat.to) == (
        0.833333,
        0.933333,
        0.933333,
        1.033333,
    )
    assert flat.effect == "flat" and flat.settings == {"colour": "white"}


def test_an_eased_zoom_in_renders_at_a_wide_frame():
    then = Then(transition="zoom", length=0.4, settings={"ease": "linear", "blur": 0})
    levels = levels_through(then, width=96, height=54)
    assert len(levels) == 12


@pytest.mark.parametrize(
    "timing", [{"way": "close"}, {"to": 0.5}, {"from": 0.5}], ids=str
)
def test_a_reveal_that_would_not_end_on_the_next_shot_is_refused(timing):
    with pytest.raises(ValidationError, match="must end on the next shot"):
        MatteUse(matte="wipe", settings=timing)


def test_a_reveal_may_ease_its_matte():
    use = MatteUse(matte="wipe", settings={"ease": "cubic-in"})
    assert use.settings["ease"] == "cubic-in"


def test_a_burn_renders_as_many_frames_as_a_cut(folder, monkeypatch):
    two_shots(folder, monkeypatch, {"transition": "burn", "length": 0.2})
    assert len(middles()) == round(1.1 * FPS)


def dipped_white(**settings):
    then = Then(transition="dip", length=0.4, settings={"colour": "white"} | settings)
    return levels_through(then, before=100, after=200)


@pytest.mark.parametrize(("hold", "colour_from"), [(0, 6), (0.1, 5)])
def test_a_dip_without_a_fade_out_jumps_to_its_colour(hold, colour_from):
    levels = dipped_white(fade_out=0, hold=hold)
    assert list(levels[:colour_from]) == [100] * colour_from
    assert levels[colour_from:7] == pytest.approx(255, abs=1)


def test_a_fade_out_takes_its_part_of_the_time_before_the_cut():
    levels = dipped_white(fade_out=0.4)
    assert list(levels[:4]) == [100] * 4
    assert 100 < levels[4] < levels[5] == pytest.approx(255, abs=1)


def test_an_ease_moves_both_fades_of_a_dip():
    linear, eased = dipped_white(), dipped_white(ease="cubic-out")
    assert eased[[0, 5, 6, 11]] == pytest.approx(linear[[0, 5, 6, 11]], abs=1)
    assert eased[2] > linear[2] + 20
    assert eased[8] < linear[8] - 10


def test_a_dip_left_at_its_defaults_saves_and_draws_what_it_did():
    assert transitions.check("dip", {}) == {"colour": "black", "hold": 0}
    drawn = graph(
        Then(transition="dip", length=0.4), Window(32, 32, FPS, 12, Path("."))
    )
    assert "maskedmerge" not in drawn
    assert "fade=t=out:s=0:n=5:color=black" in drawn


def test_a_dip_at_the_end_passes_on_its_ease_and_fade_out():
    def closing(**settings):
        then = Then(
            transition="dip", length=0.4, settings={"colour": "white"} | settings
        )
        return _dip_out(SimpleNamespace(then=then), 20, 30, FPS)

    [fade] = closing(ease="cubic-out", fade_out=0.5)
    assert (fade.from_, fade.to) == (0.766667, 1)
    assert fade.settings["ease"] == "cubic-out"
    [last_frame] = closing(fade_out=0)
    assert (last_frame.from_, last_frame.to) == (0.966667, 1)
    [flat] = closing(fade_out=0, hold=0.1)
    assert (flat.effect, flat.from_, flat.to) == ("flat", 0.9, 1)


@pytest.mark.parametrize(
    "name", [name for name in transitions.TRANSITIONS if name != "cut"]
)
def test_every_transition_but_cut_shows_its_default_length(name):
    default = transitions.default_length(name)
    shown = json.loads(CliRunner().invoke(app, ["transitions", name, "--json"]).stdout)
    assert shown["default_length"] == default > 0


def test_the_saved_and_printed_edit_hold_the_default_length(folder, monkeypatch):
    two_shots(folder, monkeypatch, {"transition": "mix"})
    assert load_revision(folder).clips[0].then.length == 0.5
    printed = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    assert printed["clips"][0]["then"]["length"] == 0.5


def test_an_eased_dip_keeps_every_frame_of_the_reel(folder, monkeypatch):
    flash = {"colour": "white", "fade_out": 0, "ease": "cubic-out"}
    two_shots(folder, monkeypatch, {"transition": "dip", "settings": flash})
    assert len(middles()) == round(1.1 * FPS)


@pytest.mark.parametrize("name", ["dip", "over", "lights"])
@pytest.mark.parametrize("frames", [2, 3])
def test_a_very_short_window_keeps_every_frame_of_the_reel(
    folder, monkeypatch, frames, name
):
    short = {"transition": name, "length": round(frames / FPS, 6)}
    two_shots(folder, monkeypatch, short)
    assert len(middles()) == round(1.1 * FPS)


TWO_TILES = {
    "matte": "tiles",
    "settings": {"columns": 2, "rows": 1, "order": "columns"},
}


def flashed(cache, frames, seconds=2 / FPS):
    flash = {"colour": "#00ff00", "seconds": seconds}
    then = Then(
        transition="reveal",
        length=frames / FPS,
        settings={"matte": TWO_TILES, "flash": flash},
    )
    drawn = graph(then, Window(64, 64, FPS, frames, cache))
    shots = [
        f"color=c={colour}:s=64x64:r={FPS},format=gbrp,trim=end_frame={frames}[{name}]"
        for name, colour in (("a", "red"), ("b", "blue"))
    ]
    pictures = rgb_frames(["-filter_complex", f"{';'.join(shots)};{drawn}"], 64, 64)
    names = {(1, 0, 0): "a", (0, 0, 1): "b", (0, 1, 0): "flash"}
    return [
        [names[tuple(int(level > 128) for level in row[x])] for x in (16, 48)]
        for row in pictures[:, 32]
    ]


def test_a_flashing_tile_shows_the_colour_before_the_next_shot(tmp_path):
    shown = flashed(tmp_path, 12)
    assert shown[0] == ["a", "a"]
    assert ["b", "flash"] in shown
    assert shown[-1] == ["b", "b"]


@pytest.mark.parametrize("frames", [2, 3])
def test_a_reveal_as_short_as_its_flash_still_ends_on_the_next_shot(frames, tmp_path):
    shown = flashed(tmp_path, frames, seconds=1)
    assert len(shown) == frames
    assert "flash" in shown[0] + shown[1]
    assert shown[-1] == ["b", "b"]


def test_a_reveal_without_flash_saves_and_draws_what_it_did():
    matte = {"matte": "wipe"}
    assert "flash" not in transitions.check("reveal", {"matte": matte})
    then = Then(transition="reveal", length=0.4, settings={"matte": matte})
    drawn = graph(then, Window(32, 32, FPS, 12, Path(".")))
    assert drawn.endswith(",format=gbrp[m];[a][b][m]maskedmerge")
    assert "tpad" not in drawn and "split" not in drawn


def test_a_grid_line_on_half_a_pixel_is_still_a_pixel_wide():
    widths = {
        stop - first
        for length, cells in ((270, 8), (270, 12), (900, 8))
        for first, stop in _line_pixels(length, cells, MINIMUM_HALF_LINE)
    }
    assert min(widths) == 1


@pytest.mark.parametrize(
    ("lines", "levels"), [({}, [0, 1, 1, 0]), ({"lines": False}, [0, 0, 0, 0])]
)
def test_a_reveal_of_cells_draws_their_grid_lines_between_its_ends(
    lines, levels, tmp_path
):
    then = Then(
        transition="reveal",
        length=4 / FPS,
        settings={
            "matte": {"matte": "wipe"},
            "cells": {"columns": 2, "rows": 1} | lines,
        },
    )
    drawn = graph(then, Window(64, 64, FPS, 4, tmp_path))
    shots = [
        f"color=c=red:s=64x64:r={FPS},format=gbrp,trim=end_frame=4[{name}]"
        for name in ("a", "b")
    ]
    pictures = rgb_frames(["-filter_complex", f"{';'.join(shots)};{drawn}"], 64, 64)
    assert [int(row[32, 1] > 60) for row in pictures[:, 32]] == levels
    assert pictures[:, 32, 16, 1].max() < 60


def test_the_lines_of_a_reveal_take_their_colour(tmp_path):
    then = Then(
        transition="reveal",
        length=4 / FPS,
        settings={
            "matte": {"matte": "wipe"},
            "cells": {"columns": 2, "rows": 1, "line_colour": "#00ff00"},
        },
    )
    drawn = graph(then, Window(64, 64, FPS, 4, tmp_path))
    shots = [
        f"color=c=black:s=64x64:r={FPS},format=gbrp,trim=end_frame=4[{name}]"
        for name in ("a", "b")
    ]
    pictures = rgb_frames(["-filter_complex", f"{';'.join(shots)};{drawn}"], 64, 64)
    red, green, blue = pictures[1, 32, 32].astype(int)
    assert green > 90 > max(red, blue)
