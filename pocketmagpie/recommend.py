import re
from typing import Any, NamedTuple

from pocketmagpie.songs import LyricLine, Lyrics, songs
from pocketmagpie.sound import library

STOP_WORDS = frozenset(
    ["the", "and", "for", "with", "from", "that", "this", "an", "of", "to", "in", "on"]
)
MIN_WORD = 3
MIN_WHOLE_PART = 2
MIN_PREFIX = 4
WEIGHTS = {"tags": 3, "role": 3, "description": 2, "lyrics": 2, "heard": 2, "name": 1}
DEFAULT_COUNT = 10
MOST_LINES = 3


class Item(NamedTuple):
    row: dict[str, Any]
    heard: list[str] | None
    lyrics: Lyrics | None = None


def tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.casefold())


def words(text: str) -> list[str]:
    return [
        word
        for word in tokens(text)
        if len(word) >= MIN_WORD and word not in STOP_WORDS
    ]


def same_word(a: str, b: str) -> bool:
    if a == b:
        return True
    return min(len(a), len(b)) >= MIN_PREFIX and (a.startswith(b) or b.startswith(a))


def score(wanted: list[str], said: str, item: Item) -> tuple[int, dict[str, list[str]]]:
    row = item.row
    texts = {
        "tags": " ".join(row["tags"]),
        "role": row.get("role") or "",
        "description": row["description"] or "",
        "lyrics": " ".join(line.text for line in _lines(item)),
        "heard": " ".join(item.heard or []),
        "name": row["name"],
    }
    whole = {"tags": row["tags"], "role": [row["role"]] if row.get("role") else []}
    total, matched = 0, {}
    for field, weight in WEIGHTS.items():
        have = words(texts[field])
        hits = [w for w in wanted if any(same_word(w, other) for other in have)]
        hits += [
            value
            for value in whole.get(field, [])
            if not words(value) and _nameable(value) and _names(said, value)
        ]
        if hits:
            matched[field] = hits
            total += weight * len(hits)
    return total, matched


def _lines(item: Item) -> list[LyricLine]:
    return item.lyrics.lines if item.lyrics else []


def matched_lines(wanted: list[str], item: Item) -> list[dict[str, Any]]:
    found = [
        line.model_dump(exclude={"words"})
        for line in _lines(item)
        if any(same_word(w, word) for w in wanted for word in words(line.text))
    ]
    return found[:MOST_LINES]


def _nameable(value: str) -> bool:
    return any(
        len(part) >= MIN_WHOLE_PART and part not in STOP_WORDS for part in tokens(value)
    )


def _names(said: str, value: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(value)}(?![a-z0-9])", said) is not None


def posting(cleared: bool | None) -> str:
    if cleared is None:
        return "unknown"
    return "cleared" if cleared else "reference only"


def candidates(*, with_songs: bool, with_sounds: bool) -> list[Item]:
    found: list[Item] = []
    if with_songs:
        for name, _, kept in songs.entries():
            row = {"kind": "song", "name": name, "tempo": kept.tempo}
            found.append(
                Item(row | _shared(kept, kept.length), kept.heard, kept.lyrics)
            )
    if with_sounds:
        for name, path, length in library.sounds.entries():
            record = library.read_record(path)
            row = {"kind": "sound", "name": name, "role": record.role}
            found.append(Item(row | _shared(record, round(length, 3)), record.heard))
    return found


def _shared(record: Any, length: float) -> dict[str, Any]:
    return {
        "licence": record.licence,
        "cleared": record.cleared,
        "posting": posting(record.cleared),
        "tags": record.tags,
        "description": record.description,
        "length": length,
    }


def rank(
    text: str,
    *,
    with_songs: bool = True,
    with_sounds: bool = True,
    cleared_only: bool = False,
    count: int = DEFAULT_COUNT,
) -> dict[str, Any]:
    wanted = list(dict.fromkeys(words(text)))
    said = " ".join(text.lower().split())
    items = candidates(with_songs=with_songs, with_sounds=with_sounds)
    if cleared_only:
        items = [item for item in items if item.row["cleared"] is True]
    rows = []
    for item in items:
        total, matched = score(wanted, said, item)
        if total:
            row = item.row | {"score": total, "matched": matched}
            if "lyrics" in matched:
                row["lines"] = matched_lines(wanted, item)
            rows.append(row)
    rows.sort(key=lambda row: (-row["score"], row["cleared"] is not True, row["name"]))
    return {
        "recommended": rows[:count],
        "not_heard": [_ref(item) for item in items if item.heard is None],
        "no_lyrics": [
            _ref(item)
            for item in items
            if item.row["kind"] == "song" and item.lyrics is None
        ],
        "not_described": [
            _ref(item)
            for item in items
            if not item.row["tags"] and not item.row["description"]
        ],
    }


def _ref(item: Item) -> dict[str, Any]:
    return {"kind": item.row["kind"], "name": item.row["name"]}
