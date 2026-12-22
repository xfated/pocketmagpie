from typing import Any

type Outline = list[list[float]]


def _polygon(*rings: Outline) -> dict[str, Any]:
    return {"type": "Polygon", "coordinates": [[*ring, ring[0]] for ring in rings]}


def _country(name: str, code: str, at: list[float], ring: Outline) -> Any:
    facts = {"NAME": name, "ADM0_A3": code, "LABEL_X": at[0], "LABEL_Y": at[1]}
    return {"properties": facts | {"POP_EST": 1000}, "geometry": _polygon(ring)}


def _region(name: str, code: str, at: list[float], ring: Outline) -> Any:
    facts = {"name": name, "adm0_a3": code, "longitude": at[0], "latitude": at[1]}
    return {"properties": facts, "geometry": _polygon(ring)}


def _city(name: str, region: str, code: str, at: list[float]) -> Any:
    facts = {"NAME": name, "ADM1NAME": region, "ADM0_A3": code, "POP_MAX": 100}
    return {"properties": facts | {"LONGITUDE": at[0], "LATITUDE": at[1]}}


NORTH: Outline = [[-8, 50], [-6, 54], [-2, 55], [1, 53], [1, 50], [-3, 49.5]]
SOUTH: Outline = [[-8, 50], [-3, 49.5], [1, 50], [0, 46], [-4, 45], [-7, 47]]
EAST: Outline = [[1, 50], [1, 53], [6, 54], [9, 50], [7, 46], [3, 47], [0, 46]]
WEST: Outline = [*NORTH[:5], [0, 46], [-4, 45], [-7, 47]]


def features() -> dict[str, list[Any]]:
    return {
        "countries": [
            _country("Westmark", "WMK", [-4, 50], WEST),
            _country("Eastmark", "EMK", [4, 50], EAST),
        ],
        "regions": [
            _region("North Vale", "WMK", [-3, 52], NORTH),
            _region("South Vale", "WMK", [-4, 47.5], SOUTH),
        ],
        "cities": [
            _city("Alder", "North Vale", "WMK", [-4, 52]),
            _city("Birch", "South Vale", "WMK", [-2, 47]),
            _city("Cedar", "", "EMK", [5, 50]),
        ],
        "lakes": [
            {"geometry": _polygon([[-6, 51], [-5, 51.8], [-4.5, 50.8], [-5.5, 50.4]])}
        ],
    }
