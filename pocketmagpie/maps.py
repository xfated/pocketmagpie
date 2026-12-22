import json
import math
import tempfile
import unicodedata
import urllib.request
import zipfile
from collections import Counter
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from functools import cache, cached_property
from http.client import HTTPException
from itertools import pairwise
from pathlib import Path
from typing import IO, Any, Literal, NamedTuple

import cv2
import numpy as np

from pocketmagpie.state import UserError, file_sha256, refuse_devices, refuse_links

# Natural Earth v5.1.2 is public domain: no permission or credit is needed.
RELEASE = "v5.1.2"
URL = (
    f"https://raw.githubusercontent.com/nvkelso/natural-earth-vector/{RELEASE}/geojson"
)
SOURCES = {
    "countries": (
        "ne_10m_admin_0_countries",
        "239eec57ac17f100a11e2536cffc56752c318b50ae765b0918ff7aab4ce8f255",
    ),
    "regions": (
        "ne_10m_admin_1_states_provinces",
        "22d0e3ad85eb3e27f17cabf8ba2d50e554fbc27a87796ff891d958185da62fb5",
    ),
    "cities": (
        "ne_10m_populated_places",
        "9b8e3de09048ef00dfc70357dbb9fa324493f214b5e0ae4daf1aa79a8d10116b",
    ),
    "lakes": (
        "ne_10m_lakes",
        "2d036f53dedec578001c5c30c2959ee7d4eebc1306900fa4367c49929ec8f2d9",
    ),
}
FILE_FORMAT = 1
VERSION = f"natural-earth-{RELEASE}-{FILE_FORMAT}"
MADE_UP_VERSION = "made-up-1"
FETCH_COMMAND = "pmag maps fetch"
DOWNLOAD_TIMEOUT_SECONDS = 60
MAX_LATITUDE = 85.0
TOLERANCES = (0.0, 4e-5, 1.6e-4, 6.4e-4, 2.56e-3)
VERTICES_A_DEGREE = 1_000_000
ON_THE_SEAM = 1e-6

COUNTRY, REGION, LAKE, REGION_LINE = range(4)
Kind = Literal["country", "region", "city"]


class Place(NamedTuple):
    full: str
    kind: Kind
    name: str
    other_names: list[str]
    inside: list[str]
    latitude: float
    longitude: float
    size: float
    shape: int | None


def mercator(longitude: float, latitude: float) -> tuple[float, float]:
    clipped = math.radians(max(-MAX_LATITUDE, min(MAX_LATITUDE, latitude)))
    return (longitude + 180) / 360, 0.5 - math.asinh(math.tan(clipped)) / (2 * math.pi)


def latitude_of(y: float) -> float:
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y))))


def _projected(ring: Sequence[Sequence[float]]) -> np.ndarray:
    degrees = np.asarray(ring, float)[:, :2]
    latitude = np.radians(np.clip(degrees[:, 1], -MAX_LATITUDE, MAX_LATITUDE))
    x = (degrees[:, 0] + 180) / 360
    y = 0.5 - np.arcsinh(np.tan(latitude)) / (2 * np.pi)
    return np.column_stack([x, y])


class Level(NamedTuple):
    points: np.ndarray
    starts: np.ndarray

    def ring(self, number: int) -> np.ndarray:
        return self.points[self.starts[number] : self.starts[number + 1]]


class Land:
    def __init__(
        self,
        version: str,
        places: list[Place],
        arrays: Any,
    ) -> None:
        self.version = version
        self.places = places
        self._arrays = arrays
        self.kinds: np.ndarray = arrays["kinds"]
        self.shapes: np.ndarray = arrays["shapes"]
        self.polygons: np.ndarray = arrays["polygons"]
        self.boxes: np.ndarray = arrays["boxes"]
        self._levels: dict[int, Level] = {}

    def level(self, number: int) -> Level:
        if number not in self._levels:
            self._levels[number] = Level(
                self._arrays[f"points_{number}"], self._arrays[f"starts_{number}"]
            )
        return self._levels[number]

    def rings_of(self, shape: int) -> list[int]:
        return [int(n) for n in np.flatnonzero(self.shapes == shape)]

    @cached_property
    def by_full_name(self) -> dict[str, Place]:
        return {place.full: place for place in self.places}


def _rings_of_geometry(geometry: dict[str, Any] | None) -> list[list[np.ndarray]]:
    if not geometry:
        return []
    found = geometry["coordinates"]
    polygons = found if geometry["type"] == "MultiPolygon" else [found]
    return [[_projected(ring) for ring in polygon] for polygon in polygons]


def _vertex_numbers(ring: np.ndarray) -> np.ndarray:
    whole = np.rint(ring * 360 * VERTICES_A_DEGREE).astype(np.int64)
    numbers: np.ndarray = whole[:, 0] * (1 << 32) + whole[:, 1]
    return numbers


class Topology:
    def __init__(self, rings: list[np.ndarray]) -> None:
        self.rings = [self._open(ring) for ring in rings]
        self.numbers = [_vertex_numbers(ring) for ring in self.rings]
        self.junctions = self._junctions()
        self._arcs: dict[int, list[np.ndarray]] = {}

    @staticmethod
    def _open(ring: np.ndarray) -> np.ndarray:
        numbers = _vertex_numbers(ring)
        kept = ring[np.concatenate([[True], numbers[1:] != numbers[:-1]])]
        first, last = _vertex_numbers(kept[[0, -1]])
        opened: np.ndarray = kept[:-1] if len(kept) > 1 and first == last else kept
        return opened

    def _junctions(self) -> np.ndarray:
        if not self.numbers:
            return np.array([], np.int64)
        edges = np.concatenate(
            [np.column_stack([ring, np.roll(ring, -1)]) for ring in self.numbers]
        )
        ends = np.unique(np.sort(edges, axis=1), axis=0)
        vertices, neighbours = np.unique(ends.ravel(), return_counts=True)
        junctions: np.ndarray = vertices[neighbours != 2]
        return junctions

    def arcs(self, number: int) -> list[np.ndarray]:
        if number not in self._arcs:
            self._arcs[number] = self._split(self.numbers[number])
        return self._arcs[number]

    def _split(self, numbers: np.ndarray) -> list[np.ndarray]:
        cuts = np.zeros(0, np.intp)
        if len(self.junctions):
            near = np.searchsorted(self.junctions, numbers)
            near = near.clip(0, len(self.junctions) - 1)
            cuts = np.flatnonzero(self.junctions[near] == numbers)
        if not len(cuts):
            cuts = np.array([int(numbers.argmin())])
        around = np.arange(cuts[0], cuts[0] + len(numbers) + 1) % len(numbers)
        inside = [*(cuts - cuts[0]), len(numbers)]
        return [around[a : b + 1] for a, b in pairwise(inside)]


def _kept_along(points: np.ndarray, tolerance: float) -> np.ndarray:
    if len(points) <= 2 or not tolerance:
        return points
    scaled = (points * 1e6).astype(np.float32)
    kept = cv2.approxPolyDP(scaled, tolerance * 1e6, False)[:, 0]
    found: np.ndarray = kept / 1e6
    return found


def _simplified_arc(
    points: np.ndarray, numbers: np.ndarray, tolerance: float
) -> np.ndarray:
    backwards = (numbers[0], numbers[1]) > (numbers[-1], numbers[-2])
    if backwards:
        points, numbers = points[::-1], numbers[::-1]
    if len(points) > 3 and numbers[0] == numbers[-1]:
        far = int(np.square(points - points[0]).sum(axis=1).argmax())
        kept = np.vstack(
            [
                _kept_along(points[: far + 1], tolerance),
                _kept_along(points[far:], tolerance)[1:],
            ]
        )
    else:
        kept = _kept_along(points, tolerance)
    return kept[::-1] if backwards else kept


def _simplified_ring(topology: Topology, number: int, tolerance: float) -> np.ndarray:
    ring, numbers = topology.rings[number], topology.numbers[number]
    if len(ring) < 3:
        return ring[:0]
    if not tolerance:
        return ring
    pieces = [
        _simplified_arc(ring[arc], numbers[arc], tolerance)[:-1]
        for arc in topology.arcs(number)
    ]
    kept = np.vstack(pieces)
    return kept if len(kept) >= 3 else ring[:0]


def _borders_between(
    topology: Topology, owners: list[str]
) -> list[tuple[np.ndarray, np.ndarray]]:
    seen: dict[tuple[int, ...], str] = {}
    found = []
    for number, owner in enumerate(owners):
        ring, numbers = topology.rings[number], topology.numbers[number]
        if len(ring) < 3:
            continue
        for arc in topology.arcs(number):
            along = tuple(numbers[arc].tolist())
            key = min(along, along[::-1])
            if seen.get(key) == owner:
                found.append((ring[arc], numbers[arc]))
            seen[key] = owner
    return found


class Shape(NamedTuple):
    kind: int
    owner: str
    polygons: list[list[np.ndarray]]


class Ring(NamedTuple):
    kind: int
    shape: int
    polygon: int
    levels: list[np.ndarray]


def _rings_of_layer(
    shapes: list[tuple[int, Shape]], first_polygon: int
) -> tuple[list[Ring], Topology, list[str]]:
    rings, owners, placed = [], [], []
    polygon = first_polygon
    for number, shape in shapes:
        for each in shape.polygons:
            for ring in each:
                rings.append(ring)
                owners.append(shape.owner)
                placed.append((shape.kind, number, polygon))
            polygon += 1
    topology = Topology(rings)
    made = [
        Ring(
            *each,
            [_simplified_ring(topology, n, tolerance) for tolerance in TOLERANCES],
        )
        for n, each in enumerate(placed)
    ]
    return made, topology, owners


def _arrays(shapes: list[Shape]) -> dict[str, np.ndarray]:
    rings: list[Ring] = []
    for kind in (COUNTRY, REGION, LAKE):
        layer = [(n, each) for n, each in enumerate(shapes) if each.kind == kind]
        first = 1 + max((ring.polygon for ring in rings), default=-1)
        made, topology, owners = _rings_of_layer(layer, first)
        rings += made
        if kind == REGION:
            rings += [
                Ring(
                    REGION_LINE,
                    -1,
                    -1,
                    [_simplified_arc(*arc, tolerance) for tolerance in TOLERANCES],
                )
                for arc in _borders_between(topology, owners)
            ]
    rings = [ring for ring in rings if len(ring.levels[0]) >= 2]
    arrays: dict[str, np.ndarray] = {
        "kinds": np.array([ring.kind for ring in rings], np.uint8),
        "shapes": np.array([ring.shape for ring in rings], np.int32),
        "polygons": np.array([ring.polygon for ring in rings], np.int32),
        "boxes": np.array(
            [
                [*ring.levels[0].min(axis=0), *ring.levels[0].max(axis=0)]
                for ring in rings
            ],
            np.float64,
        ).reshape(-1, 4),
    }
    for level in range(len(TOLERANCES)):
        kept = [ring.levels[level] for ring in rings]
        lengths = [len(points) for points in kept]
        arrays[f"points_{level}"] = np.concatenate(
            [np.zeros((0, 2)), *kept], dtype=np.float32
        )
        arrays[f"starts_{level}"] = np.cumsum([0, *lengths], dtype=np.int64)
    return arrays


def _split_names(*given: object) -> list[str]:
    found = (
        name.strip()
        for each in given
        if isinstance(each, str)
        for name in each.split("|")
    )
    return list(dict.fromkeys(name for name in found if name))


def _made_places(
    countries: list[dict[str, Any]],
    regions: list[dict[str, Any]],
    cities: list[dict[str, Any]],
) -> tuple[list[Place], list[Shape]]:
    places: list[Place] = []
    shapes: list[Shape] = []
    nations: dict[str, Place] = {}
    for feature in countries:
        facts = feature["properties"]
        names = _split_names(
            *(facts.get(key) for key in ("NAME_EN", "NAME_LONG", "ADMIN", "BRK_NAME")),
            *(facts.get(key) for key in ("FORMAL_EN", "NAME_ALT", "ABBREV")),
        )
        name = facts["NAME"]
        place = Place(
            name,
            "country",
            name,
            [each for each in names if each != name],
            [],
            facts["LABEL_Y"],
            facts["LABEL_X"],
            max(0, facts.get("POP_EST") or 0),
            len(shapes),
        )
        nations[facts["ADM0_A3"]] = place
        places.append(place)
        shapes.append(Shape(COUNTRY, "", _rings_of_geometry(feature["geometry"])))

    def within(code: str, given: str) -> list[str]:
        nation = nations.get(code)
        return [nation.name, *nation.other_names] if nation else _split_names(given)

    people: Counter[tuple[str, str]] = Counter()
    for feature in cities:
        facts = feature["properties"]
        region = folded(facts.get("ADM1NAME") or "")
        people[facts["ADM0_A3"], region] += max(0, facts.get("POP_MAX") or 0)
    region_names: dict[tuple[str, str], list[str]] = {}
    for feature in regions:
        facts = feature["properties"]
        code, name = facts["adm0_a3"], facts.get("name")
        owner = within(code, facts.get("admin") or "")
        shape = Shape(REGION, code, _rings_of_geometry(feature["geometry"]))
        shapes.append(shape)
        if not name or not owner:
            continue
        names = _split_names(
            *(facts.get(key) for key in ("name_en", "name_alt", "woe_name", "gn_name")),
            facts.get("name_local"),
        )
        for each in (name, *names):
            region_names.setdefault((code, folded(each)), [name, *names])
        size = sum(people[code, folded(each)] for each in {name, *names})
        places.append(
            Place(
                f"{name}, {owner[0]}",
                "region",
                name,
                [each for each in names if each != name],
                owner,
                facts["latitude"],
                facts["longitude"],
                size,
                len(shapes) - 1,
            )
        )
    for feature in cities:
        facts = feature["properties"]
        code, name = facts["ADM0_A3"], facts["NAME"]
        region = facts.get("ADM1NAME")
        owner = within(code, facts.get("ADM0NAME") or "")
        around = region_names.get((code, folded(region or "")), _split_names(region))
        names = _split_names(
            *(facts.get(key) for key in ("NAMEASCII", "NAME_EN", "NAMEALT")),
        )
        places.append(
            Place(
                ", ".join(filter(None, (name, region, owner[0] if owner else None))),
                "city",
                name,
                [each for each in names if each != name],
                [*around, *owner],
                facts["LATITUDE"],
                facts["LONGITUDE"],
                max(0, facts.get("POP_MAX") or 0),
                None,
            )
        )
    return _numbered(places), shapes


def _numbered(places: list[Place]) -> list[Place]:
    order = {"country": 0, "region": 1, "city": 2}
    ranked = sorted(places, key=lambda place: (order[place.kind], -place.size))
    taken: Counter[str] = Counter()
    found = []
    for place in ranked:
        taken[folded(place.full)] += 1
        number = taken[folded(place.full)]
        if number > 1:
            place = place._replace(full=f"{place.full} ({number})")
        found.append(place)
    return found


ACCENTLESS = str.maketrans(
    {"ø": "o", "ł": "l", "đ": "d", "æ": "ae", "œ": "oe", ".": "", "-": " ", "’": "'"}
)


def folded(name: str) -> str:
    split = unicodedata.normalize("NFKD", name.casefold())
    plain = "".join(each for each in split if not unicodedata.combining(each))
    return " ".join(plain.translate(ACCENTLESS).split())


def built(
    countries: list[dict[str, Any]],
    regions: list[dict[str, Any]],
    cities: list[dict[str, Any]],
    lakes: list[dict[str, Any]],
) -> tuple[list[Place], dict[str, np.ndarray]]:
    places, shapes = _made_places(countries, regions, cities)
    shapes += [Shape(LAKE, "", _rings_of_geometry(each["geometry"])) for each in lakes]
    return places, _arrays(shapes)


def _write(places: list[Place], arrays: dict[str, np.ndarray], out: IO[bytes]) -> None:
    text = json.dumps([list(place) for place in places], ensure_ascii=False)
    np.savez_compressed(
        out,
        places=np.frombuffer(text.encode(), np.uint8),
        **arrays,  # type: ignore[arg-type]
    )


def data_path() -> Path:
    return Path.home() / f".pocketmagpie/maps/{VERSION}.npz"


def _download(name: str, sha256: str, folder: Path) -> Path:
    target = folder / f"{name}.geojson"
    with (
        urllib.request.urlopen(
            f"{URL}/{name}.geojson", timeout=DOWNLOAD_TIMEOUT_SECONDS
        ) as reply,
        target.open("wb") as out,
    ):
        while chunk := reply.read(1 << 20):
            out.write(chunk)
    if file_sha256(target) != sha256:
        raise UserError(
            f"The downloaded {name} is not the pinned file, so nothing was kept. "
            f"Fix: run {FETCH_COMMAND} again, and if it keeps happening, ask the "
            "builder to check the pin"
        )
    return target


def _refuse_a_link(path: Path) -> None:
    refuse_links(path)
    if path.is_symlink():
        raise UserError(f"{path} is a link. Fix: remove the link.")


def fetch() -> bool:
    path = data_path()
    _refuse_a_link(path)
    if path.is_file():
        return False
    refuse_devices(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent, prefix=".fetch-") as made:
            read = {}
            for layer, (name, sha256) in SOURCES.items():
                source = _download(name, sha256, Path(made))
                read[layer] = json.loads(source.read_bytes())["features"]
                source.unlink()
            part = Path(made) / path.name
            with part.open("wb") as out:
                _write(*built(**read), out)
            part.replace(path)
    except (OSError, HTTPException) as error:
        raise UserError(
            f"The map data could not be downloaded ({error}). Fix: check the "
            f"internet connection and disk space, then run: {FETCH_COMMAND}"
        ) from None
    return True


@cache
def _loaded(path: Path, changed_at: int) -> Land:
    try:
        arrays = np.load(path)
        places = [Place(*each) for each in json.loads(arrays["places"].tobytes())]
        return Land(VERSION, places, arrays)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        raise UserError(
            f"The map data can't be read ({error}). Fix: delete {path.name} in "
            f"~/.pocketmagpie/maps, then run: {FETCH_COMMAND}"
        ) from None


_made_up: ContextVar[bool] = ContextVar("made_up_land", default=False)


@contextmanager
def made_up_land() -> Iterator[None]:
    before = _made_up.set(True)
    try:
        yield
    finally:
        _made_up.reset(before)


@cache
def _made_up_data() -> Land:
    # Imported here so that the made-up land is built only for samples and tests.
    from pocketmagpie.made_up_land import features

    places, arrays = built(**features())
    return Land(MADE_UP_VERSION, places, arrays)


def land() -> Land:
    if _made_up.get():
        return _made_up_data()
    path = data_path()
    _refuse_a_link(path)
    if not path.is_file():
        raise UserError(f"There is no map data yet. Fix: {FETCH_COMMAND}")
    return _loaded(path, path.stat().st_mtime_ns)


def version_in_use() -> str:
    if _made_up.get():
        return MADE_UP_VERSION
    return VERSION if data_path().is_file() else "missing"
