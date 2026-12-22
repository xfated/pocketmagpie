import hashlib
import io
import json

from pocketmagpie import maps

WIGGLE = [[-120 + (0.3 if n % 2 else -0.3), 49 + n * 0.5] for n in range(1, 22)]
BRITISH_COLUMBIA = [[-130, 49], [-120, 49], *WIGGLE, [-120, 60], [-130, 60]]
ALBERTA = [[-120, 49], [-110, 49], [-110, 60], [-120, 60], *WIGGLE[::-1]]
ELSEWHERE = [[-110, 49], [-60, 49], [-60, 60], [-110, 60]]


def box(west, south, east, north):
    return [[west, south], [east, south], [east, north], [west, north]]


def polygons(*rings):
    return {
        "type": "MultiPolygon",
        "coordinates": [[[*ring, ring[0]]] for ring in rings],
    }


def country(name, code, people, rings, label, **more):
    facts = {"NAME": name, "ADM0_A3": code, "POP_EST": people}
    facts |= {"LABEL_X": label[0], "LABEL_Y": label[1]} | more
    return {"properties": facts, "geometry": polygons(*rings)}


def region(name, code, rings, label, **more):
    facts = {"name": name, "adm0_a3": code, "longitude": label[0]}
    return {
        "properties": facts | {"latitude": label[1]} | more,
        "geometry": polygons(*rings),
    }


def city(name, region_name, code, people, longitude, latitude, **more):
    facts = {"NAME": name, "ADM1NAME": region_name, "ADM0_A3": code, "POP_MAX": people}
    return {"properties": facts | {"LONGITUDE": longitude, "LATITUDE": latitude} | more}


COUNTRIES = [
    country(
        "Canada",
        "CAN",
        37_000_000,
        [[*BRITISH_COLUMBIA[:2], *ELSEWHERE[:3], [-130, 60]], box(-90, 70, -80, 75)],
        (-100, 55),
    ),
    country(
        "United States of America",
        "USA",
        330_000_000,
        [box(-125, 30, -70, 49), box(-160, 19, -155, 22)],
        (-100, 40),
        ABBREV="U.S.A.",
    ),
    country(
        "Japan",
        "JPN",
        126_000_000,
        [box(130, 31, 142, 45)],
        (138, 36),
        NAME_TR="Japonya",
    ),
    country(
        "Fiji",
        "FJI",
        900_000,
        [box(177, -19, 180, -16), box(-180, -19, -178, -16)],
        (178, -17),
    ),
]
HAWAII = [
    box(-156, 19, -155, 20),
    box(-156.85, 20.15, -156.15, 20.85),
    box(-157.7, 21, -157, 21.7),
    box(-162, 23, -161.5, 23.5),
]
REGIONS = [
    region("Hawaii", "USA", HAWAII, (-157.35, 21.35)),
    region("Alberta", "CAN", [ALBERTA], (-115, 55)),
    region("British Columbia", "CAN", [BRITISH_COLUMBIA], (-125, 55)),
    region("Québec", "CAN", [box(-80, 49, -60, 60)], (-70, 53), name_alt="Quebec"),
    region("Washington", "USA", [box(-125, 45, -117, 49)], (-120, 47)),
    region("Tokyo", "JPN", [box(139, 35, 140, 36)], (139.4, 35.6), name_alt="Edo"),
]
CITIES = [
    city("Vancouver", "British Columbia", "CAN", 2_300_000, -123.12, 49.28),
    city("Vancouver", "Washington", "USA", 525_000, -122.64, 45.63),
    city("Banff", "Alberta", "CAN", 7_500, -115.57, 51.18),
    city("Jasper", "Alberta", "CAN", 3_900, -118.08, 52.88),
    city("Québec", "Québec", "CAN", 700_000, -71.2, 46.8, NAMEALT="Quebec City"),
    city("Tokyo", "Tokyo", "JPN", 35_000_000, 139.75, 35.69, NAME_DE="Tokio"),
    city("Zürich", "", "USA", 100, -90, 40, NAMEALT="Turicum|Zuerich|Jasper"),
]
LAKES = [{"geometry": polygons(box(-118, 55, -113, 58))}]
FILES = {
    "countries": COUNTRIES,
    "regions": REGIONS,
    "cities": CITIES,
    "lakes": LAKES,
}


def serve(monkeypatch):
    """Answer the four downloads with these, pinned; return the addresses asked."""
    bodies, pins = {}, {}
    for layer, (name, *_) in maps.SOURCES.items():
        body = json.dumps({"features": FILES[layer]}).encode()
        bodies[f"{maps.URL}/{name}.geojson"] = body
        pins[layer] = name, hashlib.sha256(body).hexdigest(), len(body)
    asked = []

    def urlopen(url, timeout):
        asked.append(url)
        return io.BytesIO(bodies[url])

    monkeypatch.setattr(maps, "SOURCES", pins)
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return asked


def install(monkeypatch):
    serve(monkeypatch)
    maps.fetch()
