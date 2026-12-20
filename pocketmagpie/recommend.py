import re
from typing import Any

from pocketmagpie.describe import Described
from pocketmagpie.songs import songs
from pocketmagpie.sound import library

STOP_WORDS = frozenset(
    [
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "are",
        "was",
        "were",
        "has",
        "have",
        "not",
        "but",
        "you",
        "your",
        "its",
        "into",
        "out",
        "all",
        "any",
        "can",
        "our",
        "their",
        "his",
        "her",
        "him",
        "she",
        "they",
        "them",
        "then",
        "than",
    ]
)
MIN_WORD = 3
MIN_PREFIX = 4
WEIGHTS = {"tags": 3, "role": 3, "description": 2, "heard": 2, "name": 1}
DEFAULT_COUNT = 10


def words(text: str) -> list[str]:
    found = re.findall(r"[a-z0-9]+", text.lower())
    return [word for word in found if len(word) >= MIN_WORD and word not in STOP_WORDS]


def same_word(a: str, b: str) -> bool:
    if a == b:
        return True
    return min(len(a), len(b)) >= MIN_PREFIX and (a.startswith(b) or b.startswith(a))


def field_texts(name: str, record: Described, role: str | None) -> dict[str, str]:
    return {
        "tags": " ".join(record.tags),
        "role": role or "",
        "description": record.description or "",
        "heard": " ".join(record.heard or []),
        "name": name,
    }


def score(wanted: list[str], texts: dict[str, str]) -> tuple[int, dict[str, list[str]]]:
    total, matched = 0, {}
    for field, weight in WEIGHTS.items():
        have = words(texts[field])
        hits = [w for w in wanted if any(same_word(w, other) for other in have)]
        if hits:
            matched[field] = hits
            total += weight * len(hits)
    return total, matched


def posting(cleared: bool | None) -> str:
    if cleared is None:
        return "unknown"
    return "cleared" if cleared else "reference only"


def candidates(*, with_songs: bool, with_sounds: bool) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if with_songs:
        for name, _, kept in songs.entries():
            found.append(
                {
                    "kind": "song",
                    "name": name,
                    "licence": kept.licence,
                    "cleared": kept.cleared,
                    "tags": kept.tags,
                    "description": kept.description,
                    "tempo": kept.tempo,
                    "length": kept.length,
                    "texts": field_texts(name, kept, None),
                    "heard": kept.heard is not None,
                }
            )
    if with_sounds:
        for name, path, length in library.sounds.entries():
            record = library.read_record(path)
            found.append(
                {
                    "kind": "sound",
                    "name": name,
                    "licence": record.licence,
                    "cleared": record.cleared,
                    "tags": record.tags,
                    "description": record.description,
                    "role": record.role,
                    "length": round(length, 3),
                    "texts": field_texts(name, record, record.role),
                    "heard": record.heard is not None,
                }
            )
    return found


def recommend(
    text: str,
    *,
    with_songs: bool = True,
    with_sounds: bool = True,
    cleared_only: bool = False,
    count: int = DEFAULT_COUNT,
) -> dict[str, Any]:
    wanted = list(dict.fromkeys(words(text)))
    items = candidates(with_songs=with_songs, with_sounds=with_sounds)
    if cleared_only:
        items = [item for item in items if item["cleared"] is True]
    rows = []
    for item in items:
        total, matched = score(wanted, item["texts"])
        if total:
            rows.append(item | {"score": total, "matched": matched})
    rows.sort(key=lambda row: (-row["score"], row["cleared"] is not True, row["name"]))
    shown = [
        {
            "kind": row["kind"],
            "name": row["name"],
            "score": row["score"],
            "matched": row["matched"],
            "licence": row["licence"],
            "cleared": row["cleared"],
            "posting": posting(row["cleared"]),
            "tags": row["tags"],
            "description": row["description"],
            "length": row["length"],
        }
        | ({"tempo": row["tempo"]} if row["kind"] == "song" else {"role": row["role"]})
        for row in rows[:count]
    ]
    return {
        "recommended": shown,
        "not_heard": [
            {"kind": item["kind"], "name": item["name"]}
            for item in items
            if not item["heard"]
        ],
        "not_described": [
            {"kind": item["kind"], "name": item["name"]}
            for item in items
            if not item["tags"] and not item["description"]
        ],
    }
