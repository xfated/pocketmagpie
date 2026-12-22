import ast
import io
import json
import math
import zipfile
from itertools import pairwise
from pathlib import Path

import map_data
import numpy as np
import pytest
from helpers import build_two_shots, make_trip
from typer.testing import CliRunner

from pocketmagpie import effects, map_positions, maps, places
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.effects.map import bgr
from pocketmagpie.layers import map as drawn
from pocketmagpie.layers.map_view import (
    View,
    between,
    extents,
    fitted,
    on_screen,
)
from pocketmagpie.places import Spot
from pocketmagpie.render import render_inputs
from pocketmagpie.state import UserError, open_folder

VANCOUVER = "Vancouver, British Columbia, Canada"
BANFF = "Banff, Alberta, Canada"
TOKYO = "Tokyo, Tokyo, Japan"
JASPER = "Jasper, Alberta, Canada"


@pytest.fixture
def world(monkeypatch):
    map_data.install(monkeypatch)
    return maps.land()


def run(*args):
    result = CliRunner().invoke(app, ["maps", *map(str, args), "--json"])
    return result.exit_code, result.stdout, " ".join(result.stderr.split())


def kept_files():
    return sorted(path.name for path in maps.data_path().parent.rglob("*"))


def test_fetch_keeps_one_compact_file_and_asks_once(monkeypatch):
    asked = map_data.serve(monkeypatch)
    code, out, _ = run("fetch")
    assert code == 0 and json.loads(out)["fetched"] is True
    assert kept_files() == [maps.data_path().name]
    assert len(asked) == len(maps.SOURCES)
    assert json.loads(run("fetch")[1])["fetched"] is False
    assert len(asked) == len(maps.SOURCES)


def test_fetch_keeps_nothing_of_a_file_that_is_not_the_pinned_one(monkeypatch):
    map_data.serve(monkeypatch)
    name, _, size = maps.SOURCES["lakes"]
    monkeypatch.setitem(maps.SOURCES, "lakes", (name, "0" * 64, size))
    with pytest.raises(UserError, match="not the pinned file"):
        maps.fetch()
    assert kept_files() == []


def test_fetch_and_reading_refuse_a_link(monkeypatch, tmp_path):
    asked = map_data.serve(monkeypatch)
    target = tmp_path / "elsewhere"
    target.write_bytes(b"mine")
    maps.data_path().parent.mkdir(parents=True)
    maps.data_path().symlink_to(target)
    for refused in (maps.fetch, maps.land):
        with pytest.raises(UserError, match="is a link"):
            refused()
    assert target.read_bytes() == b"mine" and not asked


def test_a_failed_download_says_how_to_go_on(monkeypatch):
    def offline(url, timeout):
        raise OSError("no network")

    monkeypatch.setattr("urllib.request.urlopen", offline)
    with pytest.raises(UserError, match="could not be downloaded.*pmag maps fetch"):
        maps.fetch()
    assert kept_files() == []


def test_a_download_stops_when_it_is_longer_than_the_pinned_file(monkeypatch):
    map_data.serve(monkeypatch)
    name, sha256, size = maps.SOURCES["countries"]
    monkeypatch.setitem(maps.SOURCES, "countries", (name, sha256, size - 1))
    with pytest.raises(UserError, match="longer than the pinned file"):
        maps.fetch()
    assert kept_files() == []


def without_a_member(data):
    with zipfile.ZipFile(io.BytesIO(data)) as whole:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as part:
            for name in whole.namelist():
                if name != "points_2.npy":
                    part.writestr(name, whole.read(name))
    return out.getvalue()


def with_a_flipped_stretch(data):
    with zipfile.ZipFile(io.BytesIO(data)) as packed:
        later = packed.getinfo("points_3.npy")
    start = later.header_offset + 30 + len(later.filename) + 64
    return data[:start] + bytes(8) + data[start + 8 :]


@pytest.mark.parametrize(
    "damaged",
    [
        lambda data: b"",
        lambda data: b"hello",
        lambda data: data[: len(data) // 2],
        with_a_flipped_stretch,
        without_a_member,
    ],
    ids=["empty", "garbage", "cut short", "a later member", "a member missing"],
)
def test_a_damaged_data_file_says_how_to_get_it_again(monkeypatch, damaged):
    map_data.install(monkeypatch)
    path = maps.data_path()
    path.write_bytes(damaged(path.read_bytes()))
    with pytest.raises(UserError, match="can't be read.*pmag maps fetch"):
        maps.land()


def test_without_the_data_a_name_is_refused_with_the_command_to_run():
    with pytest.raises(UserError, match="Fix: pmag maps fetch"):
        effects.check("map", {"show": ["Canada"]})


def found(*args):
    return [place["name"] for place in json.loads(run("find", *args)[1])["places"]]


def test_find_gives_full_names_the_bigger_first(world):
    assert found("Vancouver") == [
        VANCOUVER,
        "Vancouver, Washington, United States of America",
    ]
    assert found("tokyo") == ["Tokyo, Japan", TOKYO]


def test_find_ranks_the_exact_name_before_accents_and_other_names(world):
    assert found("Quebec")[:2] == ["Québec, Canada", "Québec, Québec, Canada"]
    assert found("Zurich") == ["Zürich, United States of America"]
    assert found("Turicum") == found("Zuerich") == found("Zurich")
    assert found("USA") == ["United States of America"]


def test_find_narrows_by_a_region_and_country_given_together(world):
    assert found("Banff", "--in", "Alberta, Canada") == [BANFF]
    assert found("Banff", "--in", "Alberta, Japan") == []


def test_find_knows_the_names_the_data_has_in_other_languages(world):
    assert found("Tokio") == [TOKYO]
    assert found("Japonya") == ["Japan"]


def test_find_offers_close_spellings_when_nothing_matches(world):
    assert found("Vancover")[0] == VANCOUVER


def test_find_narrows_by_region_or_country(world):
    assert found("Vancouver", "--in", "Canada") == [VANCOUVER]
    assert found("Vancouver", "--in", "Washington") == found("Vancouver, USA")
    assert found("Vancouver", "--in", "Japan") == []


def test_find_says_how_to_give_a_place_the_data_lacks(world):
    answer = json.loads(run("find", "Hakone")[1])
    assert answer["places"] == [] and '"latitude"' in answer["hint"]


def test_a_shorter_name_is_saved_in_full_and_an_ambiguous_one_refused(world):
    saved = effects.check("map", {"show": ["Banff", "vancouver, canada"]})
    assert saved["show"] == [BANFF, VANCOUVER]
    with pytest.raises(ValueError, match="could be several places.*Washington"):
        effects.check("map", {"show": ["Vancouver"]})
    with pytest.raises(ValueError, match="there is no place 'Hakone'"):
        effects.check("map", {"show": ["Hakone"]})


def test_a_place_given_by_hand_is_kept_as_given(world):
    hakone = {"name": "Hakone", "latitude": 35.2, "longitude": 139.0}
    assert effects.check("map", {"show": [hakone]})["show"] == [hakone]
    with pytest.raises(ValueError, match="latitude"):
        effects.check("map", {"show": [hakone | {"latitude": 135}]})


def test_a_pin_or_route_takes_the_city_not_the_region_around_it(world):
    region = "Tokyo, Japan"
    assert effects.check("map", {"show": [region]})["show"] == [region]
    for settings in (
        {"pins": [{"place": region}]},
        {"routes": [{"through": [BANFF, region]}]},
    ):
        with pytest.raises(ValueError, match=f"use the city, '{TOKYO}'"):
            effects.check("map", {"show": ["Japan"], **settings})


def test_a_places_own_name_wins_over_one_in_another_language(world):
    assert found("Jasper") == [JASPER, "Zürich, United States of America"]
    assert effects.check("map", {"show": ["Jasper"]})["show"] == [JASPER]


def test_an_unknown_area_still_offers_the_places_with_that_name(world):
    with pytest.raises(ValueError, match="Close: Banff, Alberta, Canada"):
        effects.check("map", {"show": ["Banff, AB"]})


def test_only_a_country_or_region_can_be_highlighted(world):
    with pytest.raises(ValueError, match="only a country or region"):
        effects.check("map", {"show": ["Canada"], "highlight": [{"region": "Banff"}]})


def test_a_map_is_still_or_moving(world):
    views = [{"at": 0, "show": ["Canada"]}]
    for settings in ({}, {"show": ["Canada"], "views": views}):
        with pytest.raises(ValueError, match="show for a still view or views"):
            effects.check("map", settings)
    with pytest.raises(ValueError, match="out of order"):
        effects.check("map", {"views": [{"at": 1, "show": ["Canada"]}, *views]})


def test_nested_keys_must_be_inside_the_effects_time(world):
    route = {"through": [BANFF, TOKYO], "draw_to": [{"at": 5, "value": 1}]}
    with pytest.raises(ValueError, match="routes 1: draw_to.*outside"):
        effects.check("map", {"show": ["Canada"], "routes": [route]}, within=(0, 1, 30))


def test_known_positions_of_the_projection():
    assert maps.mercator(0, 0) == pytest.approx((0.5, 0.5))
    assert maps.mercator(-180, maps.MAX_LATITUDE) == pytest.approx((0, 0), abs=2e-3)
    assert maps.mercator(90, 89) == maps.mercator(90, maps.MAX_LATITUDE)
    assert maps.latitude_of(maps.mercator(10, 51.5)[1]) == pytest.approx(51.5)


def spot(longitude, latitude):
    return Spot("", latitude, longitude, None)


@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080)])
def test_what_is_shown_fits_with_its_margin(size):
    width, height = size
    spots = [spot(-10, 40), spot(20, 55)]
    view = fitted(spots, 0.15, 1, width / height)
    at = np.array([on_screen(view, each.point, size) for each in spots]) / size
    assert at.min() >= 0.15 - 1e-9 and at.max() <= 0.85 + 1e-9
    spread = np.ptp(at, axis=0)
    assert spread.max() == pytest.approx(0.7)


def test_a_view_over_the_date_line_goes_the_short_way():
    spots = [spot(170, 35), spot(-170, 35)]
    view = fitted(spots, 0.15, 1, 1)
    left, right = (on_screen(view, each.point, (100, 100))[0] for each in spots)
    assert (left, right) == pytest.approx((15, 85))


def test_one_town_does_not_fill_the_frame():
    view = fitted([spot(0, 0)], 0.15, 300, 9 / 16)
    assert view.height * 40075 == pytest.approx(300)


def test_a_region_is_shown_with_the_islands_a_chain_leads_to(world):
    hawaii = places.spot("Hawaii, United States of America")
    shown = extents(hawaii)
    west = maps.mercator(-157.7, 21)[0]
    assert min(each.left for each in shown) == pytest.approx(west)


def test_a_regions_own_point_is_always_shown(world):
    far = places.spot("Alberta, Canada")._replace(longitude=-90, latitude=40)
    view = fitted([far], 0.15, 1, 1)
    x, y = on_screen(view, far.point, (100, 100))
    assert 0 < x < 100 and 0 < y < 100


def test_zoom_is_even_on_a_log_scale_and_the_middle_follows():
    start, end = View(0.2, 0.3, 0.4), View(0.3, 0.35, 0.004)
    views = [between(start, end, n / 4) for n in range(5)]
    heights = [view.height for view in views]
    ratios = [b / a for a, b in pairwise(heights)]
    assert ratios == pytest.approx([0.01**0.25] * 4)
    assert (views[0], views[-1]) == (pytest.approx(start), pytest.approx(end))
    target = [on_screen(view, (end.x, end.y), (100, 100)) for view in views]
    towards = [
        math.dist(at, (50, 50)) / 100 * view.height
        for at, view in zip(target, views, strict=True)
    ]
    assert towards == sorted(towards, reverse=True)
    moved = [(views[n].x - start.x) / (end.x - start.x) for n in range(5)]
    shrunk = [(h - 0.4) / (0.004 - 0.4) for h in heights]
    assert moved == pytest.approx(shrunk)


def picture(land, settings, size=(270, 480)):
    valid = effects.find("map").settings.model_validate(settings)
    height = size[1]
    ground = drawn.Ground(
        bgr(valid.water),
        bgr(valid.land),
        bgr(valid.border),
        valid.border_line,
        valid.region_borders,
        (),
    )
    view = fitted(
        [places.spot(each) for each in valid.show],
        valid.margin,
        valid.closest,
        size[0] / height,
    )
    return view, drawn.ground_picture(land, ground, view, (), size)


def alpha_at(view, image, longitude, latitude):
    size = image.shape[1], image.shape[0]
    x, y = on_screen(view, maps.mercator(longitude, latitude), size)
    return int(image[int(y), int(x), 3])


def test_clear_water_shows_the_shot_and_lakes_are_water(world):
    settings = {"show": ["Alberta"], "water": "none", "border": "none"}
    view, image = picture(world, settings)
    assert alpha_at(view, image, -111, 52) == 255
    assert alpha_at(view, image, -115.5, 56.5) == 0


def test_neighbours_have_no_gap_at_any_detail(world):
    for height in (0.02, 0.002):
        frame = drawn.Frame(world, View(*maps.mercator(-120, 54), height), (64, 64))
        for level in range(len(maps.TOLERANCES)):
            frame.level = world.level(level)
            mask = frame.blank()
            frame.fill(mask, frame.visible(world.kinds == maps.REGION), 255)
            assert mask.min() == 255, (height, level)


def test_no_border_is_drawn_where_the_data_cuts_a_country(world):
    settings = {"show": ["Fiji"], "border": "#000000", "land": "#ffffff", "margin": 0.3}
    view, image = picture(world, settings, (400, 400))
    x, y = on_screen(view, maps.mercator(180, -17.5), (400, 400))
    assert image[int(y), int(x) - 1 : int(x) + 2, :3].min() == 255


def test_a_border_two_countries_share_is_drawn_once():
    with maps.made_up_land():
        world = maps.land()
    lines = np.flatnonzero(world.kinds == maps.COUNTRY_LINE)
    steps = [
        tuple(sorted(map(tuple, pair)))
        for ring in lines
        for pair in pairwise(world.level(0).ring(ring).tolist())
    ]
    shared = sorted(
        (float(np.float32(x)), float(np.float32(y)))
        for x, y in (maps.mercator(1, 53), maps.mercator(1, 50))
    )
    assert np.isclose(steps, shared, atol=1e-6).all(axis=(1, 2)).sum() == 1
    assert len(steps) == len(set(steps))


def lake_pictures(land, border, water, ground_colour):
    size = 270, 480
    lake = max(
        np.flatnonzero(land.kinds == maps.LAKE),
        key=lambda ring: np.ptp(land.boxes[ring][[0, 2]]),
    )
    west, north, east, south = land.boxes[lake]
    longest = max(east - west, south - north)
    middle = (west + east) / 2, (north + south) / 2
    ground = drawn.Ground(water, ground_colour, border, 0.002, False, ())
    for heights in np.geomspace(0.002, 0.012, 60):
        view = View(*middle, longest / heights)
        yield drawn.ground_picture(land, ground, view, (), size)


def test_a_lakes_water_comes_in_evenly_over_a_zoom(world):
    black, white = (0, 0, 0), (255, 255, 255)
    water = [
        1 - image[240, 135, 0] / 255
        for image in lake_pictures(world, None, black, white)
    ]
    steps = np.diff(water)
    assert water[0] == 0 and water[-1] == 1
    assert steps.min() >= 0 and steps.max() < 0.1


def test_a_lakes_shore_comes_in_evenly_over_a_zoom(world):
    world.kinds[world.kinds == maps.COUNTRY_LINE] = maps.REGION_LINE
    black, white = (0, 0, 0), (255, 255, 255)
    ink = [
        float((255 - image[200:280, 95:175, 0].astype(int)).sum())
        for image in lake_pictures(world, black, white, white)
    ]
    assert ink[0] == 0 < ink[-1]
    assert np.diff(ink).max() < 0.15 * ink[-1]


def test_region_borders_are_only_between_regions(world):
    lines = np.flatnonzero(world.kinds == maps.REGION_LINE)
    points = np.concatenate([world.level(0).ring(n) for n in lines])
    longitudes = points[:, 0] * 360 - 180
    assert len(points) and np.abs(longitudes + 120).max() < 0.31


def test_the_data_version_goes_into_what_a_render_reads(monkeypatch, tmp_path):
    make_trip(tmp_path, 192)
    folder = open_folder(tmp_path)
    map_data.install(monkeypatch)
    effect = {"effect": "map", "from": 0, "to": 1, "settings": {"show": ["Canada"]}}
    build_two_shots(folder, monkeypatch, effects=[effect])
    inputs = render_inputs(folder, load_revision(folder))
    assert inputs["effects/map/inputs"] == maps.VERSION
    maps.data_path().unlink()
    assert (
        render_inputs(folder, load_revision(folder))["effects/map/inputs"] == "missing"
    )


def test_a_pins_time_must_be_inside_the_effects_time(world):
    settings = {"show": ["Canada"], "pins": [{"place": BANFF, "from": 99}]}
    with pytest.raises(ValueError, match="pins 1: from 99 is outside"):
        effects.check("map", settings, within=(0, 1, 30))


class Watched:
    def __init__(self, cut):
        self.cut, self.read = cut, set()

    def __getattr__(self, name):
        self.read.add(name)
        return getattr(self.cut, name)


def test_positions_read_only_the_effects_of_the_edit(monkeypatch, tmp_path):
    make_trip(tmp_path, 192)
    folder = open_folder(tmp_path)
    map_data.install(monkeypatch)
    effect = {"effect": "map", "from": 0, "to": 1, "settings": {"show": ["Canada"]}}
    build_two_shots(folder, monkeypatch, effects=[effect])
    watched = Watched(load_revision(folder))
    monkeypatch.setattr(map_positions, "load_revision", lambda given: watched)
    map_positions.map_positions(folder, 1)
    assert watched.read == {"effects"}
    imported = imported_by(Path(map_positions.__file__))
    assert [each for each in imported if READS_CLIPS & set(each.split("."))] == [
        "pocketmagpie.assemble.load_revision"
    ]


def imported_by(path):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            yield from (name.name for name in node.names)
        elif isinstance(node, ast.ImportFrom):
            yield from (f"{node.module}.{name.name}" for name in node.names)


MAP_MODULES = [
    "maps.py",
    "places.py",
    "effects/map.py",
    "layers/map.py",
    "layers/map_view.py",
]
READS_CLIPS = {"scan", "exiftool", "tools", "assemble", "proxies", "sheets", "project"}


@pytest.mark.parametrize("name", MAP_MODULES)
def test_no_part_of_a_map_reads_what_is_known_about_a_clip(name):
    imported = imported_by(Path(maps.__file__).parent / name)
    assert not [each for each in imported if READS_CLIPS & set(each.split("."))]
