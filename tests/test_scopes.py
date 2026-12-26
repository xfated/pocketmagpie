import json
import shutil
from threading import Barrier

import numpy as np
import pytest
from helpers import ffmpeg, pmag, song_and_lengths
from typer.testing import CliRunner

from pocketmagpie import cli, scopes
from pocketmagpie.cli import app
from pocketmagpie.colour import Grade, grade, neutralising_balance
from pocketmagpie.proxies import clips, make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.scopes import _balances
from pocketmagpie.state import open_folder

BLUE_GREY = (112, 120, 134)
GREY_POINT, WHITE_POINT, BLACK_POINT = "0.25,0.5", "0.6,0.5", "0.9,0.5"
WARM_FROM = 1.2


def test_the_balance_makes_a_cast_grey_neutral():
    grey = np.array((0.47, 0.5, 0.54))
    found = neutralising_balance(grey)
    assert found.reaches and found.warmth > 0
    after = grade(grey, Grade(warmth=found.warmth, tint=found.tint))
    assert np.ptp(after) < 0.002


def test_a_cast_too_strong_for_the_controls_is_clamped_and_says_so():
    found = neutralising_balance(np.array((0.2, 0.5, 0.9)))
    assert (found.warmth, found.reaches) == (1, False)
    assert -1 <= found.tint <= 1


def box(x, width, colour, when=""):
    enabled = f":enable='{when}'" if when else ""
    return f"drawbox=x={x}:y=0:w={width}:h=180:color={colour}:t=fill{enabled}"


@pytest.fixture(scope="module")
def cast(shared_template):
    def build(made):
        red, green, blue = BLUE_GREY
        picture = ",".join(
            [
                f"color=c=0x{red:02x}{green:02x}{blue:02x}:s=320x180:r=30:d=2",
                "format=gbrp",
                box(160, 80, "white"),
                box(240, 80, "black"),
                box(0, 160, "0x86786e", f"gte(t,{WARM_FROM})"),
                "scale=out_color_matrix=bt709:out_range=tv",
                "format=yuv420p",
            ]
        )
        tags = ["-color_primaries", "bt709", "-color_trc", "bt709"]
        tags += ["-colorspace", "bt709"]
        ffmpeg("-f", "lavfi", "-i", picture, *tags, "-crf", 8, made / "cast.mp4")
        folder = open_folder(made)
        scan(folder)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)
            patch.setattr("pocketmagpie.song.find_beats", lambda _: ([1], [1]))
            song_and_lengths(folder)
            plan = [{"clip": "c001", "in": 0, "until": 1}]
            patch.chdir(made)
            pmag("build", json.dumps({"clips": plan}))

    return shared_template("scopes_cast", build)


@pytest.fixture
def project(tmp_path, cast, monkeypatch):
    shutil.copytree(cast, tmp_path / "cast")
    monkeypatch.chdir(tmp_path / "cast")
    return open_folder(tmp_path / "cast")


def only_clip(*args):
    [clip] = pmag("scopes", *args)["clips"]
    return clip


def test_scopes_measure_each_clip_before_and_after_its_grade(project):
    found = only_clip()
    assert (found["clip"], found["footage"]) == (1, "c001")
    assert "point" not in found
    shot = found["shot"]
    assert shot == found["graded"]
    assert shot["blown"] == pytest.approx(0.25, abs=0.02)
    assert shot["crushed"] == pytest.approx(0.25, abs=0.02)
    assert shot["black"] < 0.02 and shot["white"] > 0.98
    assert 0 < shot["saturation"] < 0.2
    assert set(found["balance"]) == {"greys", "average"}


def test_every_clip_arrives_over_the_pages(project, monkeypatch):
    shots = [{"clip": "c001", "in": n / 8, "until": n / 8 + 0.25} for n in range(12)]
    pmag("build", json.dumps({"clips": shots}))
    monkeypatch.setattr(cli, "PAGE_LIMIT", 3000)

    first = pmag("scopes")
    rest = [pmag("scopes", "--page", n) for n in range(2, first["pages"] + 1)]

    pages = [first, *rest]
    assert first["pages"] > 1
    assert [page["page"] for page in pages] == list(range(1, first["pages"] + 1))
    assert all("left_out" not in page for page in pages)
    assert [each["clip"] for page in pages for each in page["clips"]] == list(
        range(1, 13)
    )


def test_scopes_measure_clips_at_the_same_time(project, monkeypatch):
    shots = [{"clip": "c001", "in": n / 2, "until": n / 2 + 0.5} for n in range(2)]
    pmag("build", json.dumps({"clips": shots}))
    both_have_begun = Barrier(2, timeout=10)
    measure = scopes.clip_scopes

    def measured_beside_another(*args):
        both_have_begun.wait()
        return measure(*args)

    monkeypatch.setattr(scopes, "clip_scopes", measured_beside_another)
    monkeypatch.setattr(scopes, "processors_of_this_machine", lambda: 2)
    assert [each["clip"] for each in pmag("scopes")["clips"]] == [1, 2]


def test_the_balance_of_a_point_neutralises_it_when_it_is_graded(project):
    before = only_clip("--clip", 1, "--at", GREY_POINT, "--time", 0.1)["point"]
    assert before["rgb"] == pytest.approx([c / 255 for c in BLUE_GREY], abs=0.012)
    assert before["reaches"] and before["warmth"] > 0
    pmag(
        *("edit", "grade", "--clip", 1),
        *("--warmth", before["warmth"], "--tint", before["tint"]),
    )
    graded = only_clip("--clip", 1, "--at", GREY_POINT, "--time", 0.1)
    assert graded["point"] == before
    assert graded["graded"]["red"] == pytest.approx(0, abs=0.005)
    assert graded["graded"]["blue"] == pytest.approx(0, abs=0.005)


def test_a_point_is_read_at_the_given_second_of_the_clip(project):
    early = only_clip("--clip", 1, "--at", GREY_POINT, "--time", 0.1)["point"]
    late = only_clip("--clip", 1, "--at", GREY_POINT, "--time", 1.5)["point"]
    assert early["warmth"] > 0 > late["warmth"]


def test_the_project_gives_the_tones_of_every_clip_even_outside_the_reel(project):
    assert pmag("scopes")["project"] is None
    picture = "color=c=gray:s=320x180:r=30:d=1"
    ffmpeg("-f", "lavfi", "-i", picture, project.root / "other.mp4")
    scan(project)
    path = project.analysis / "shots.json"
    shots = json.loads(path.read_text())
    dim, bright = ({"light": x, "black": 0.1, "white": 0.9} for x in (0.2, 0.6))
    reel_clip, other = (
        next(file.id for file in clips(project) if file.clip == name)
        for name in ("c001", "c002")
    )
    shots["tones"] = {reel_clip: [bright, bright, dim], other: [dim]}
    path.write_text(json.dumps(shots))
    found = pmag("scopes")
    assert [each["footage"] for each in found["clips"]] == ["c001"]
    lights = {name: tone["light"] for name, tone in found["project"]["clips"].items()}
    assert lights == {"c001": 0.6, "c002": 0.2}
    assert found["project"]["typical"]["light"] == pytest.approx(0.4)
    said = CliRunner().invoke(app, ["scopes"]).stdout
    assert "Typical of the project: light 0.4" in said


def test_a_zone_shows_in_the_graded_numbers_only(project):
    plain = only_clip()
    half = [(0, 0), (0.5, 0), (0.5, 1), (0, 1)]
    zone = {
        "grade": {"saturation": -1},
        "shape": {"points": half, "at": 0, "soft": 0, "follow": "none"},
    }
    pmag("edit", "zones", 1, json.dumps([zone]))
    zoned = only_clip()
    assert zoned["shot"] == plain["shot"]
    assert zoned["graded"]["saturation"] < plain["shot"]["saturation"] / 3


@pytest.mark.parametrize(
    ("given", "said"),
    [
        (["--at", GREY_POINT], "add --clip"),
        (["--clip", 1, "--time", 0.1], "add --at"),
        (["--clip", 2], "Choose from: 1 to 1"),
        (["--clip", 1, "--at", "2,0.5"], "not a point"),
        (["--clip", 1, "--at", GREY_POINT, "--time", 9], "from 0 to"),
        (["--clip", 1, "--at", WHITE_POINT], "clipped"),
        (["--clip", 1, "--at", BLACK_POINT], "nearly black"),
    ],
)
def test_scopes_refuse_with_a_fix(project, given, said):
    result = CliRunner().invoke(app, ["scopes", *map(str, given), "--json"])
    error = " ".join(result.stderr.split())
    assert result.exit_code == 1 and said in error and "Fix:" in error


def test_the_greys_estimate_is_the_cast_most_greys_share_not_that_of_their_middle_light():
    dark_warm, bright_warm = (0.24, 0.2, 0.17), (0.62, 0.6, 0.57)
    greenish_between = (0.3, 0.36, 0.36)
    pixels = [dark_warm] * 45 + [bright_warm] * 30 + [greenish_between] * 25
    assert _balances([np.array([pixels])]).greys.warmth < -0.2
