import http.client
import json
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from pocketmagpie.sound.library import (
    MOST_SOUND_BYTES,
    SoundRecord,
    read_sound,
    store_sound,
    to_wav,
)
from pocketmagpie.state import UserError, config, tilde

OPENVERSE = "https://api.openverse.org/v1/audio/"
FREESOUND = "https://freesound.org/apiv2/"
FREESOUND_FIELDS = "id,name,username,license,duration,previews,url"
USER_AGENT = "PocketMagpie"
TIMEOUT_SECONDS = 30
MOST_JSON_BYTES = 4 * 1024 * 1024
CHUNK_BYTES = 1 << 16
DEFAULT_COUNT = 10
MOST_COUNT = 50
# Openverse refuses a larger page_size without a key.
OPENVERSE_MOST_COUNT = 20
OPENVERSE_ID = re.compile(
    r"openverse:([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
)
FREESOUND_ID = re.compile(r"freesound:([0-9]{1,12})")
FREESOUND_PREVIEW = "preview-hq-mp3"
ALL_LICENCES = ("cc0", "pdm", "by")
NO_CREDIT_LICENCES = ("cc0", "pdm")
FREESOUND_NAMES = {"Creative Commons 0": "cc0", "Attribution": "by"}
FREESOUND_ADDRESS = re.compile(
    r"creativecommons\.org/(publicdomain/zero|licenses/by)/([0-9.]+)/?$"
)
FREESOUND_ZERO = "publicdomain/zero"
FREESOUND_FILTERS = {"cc0": '"Creative Commons 0"', "by": '"Attribution"'}
NETWORK_FAILURES = (OSError, ValueError, http.client.HTTPException)


class _OnlyHttps(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        if not newurl.lower().startswith("https://"):
            raise UserError("A download was sent to an address that is not https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str) -> Any:
    if not url.lower().startswith("https://"):
        raise UserError("Only https addresses are used. Fix: choose another sound")
    opener = urllib.request.build_opener(_OnlyHttps)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return opener.open(request, timeout=TIMEOUT_SECONDS)


def fetch_json(url: str) -> Any:
    with _open(url) as response:
        body = response.read(MOST_JSON_BYTES + 1)
    if len(body) > MOST_JSON_BYTES:
        raise ValueError("answer too large")
    return json.loads(body)


def download(url: str, target: Path) -> None:
    with _open(url) as response, target.open("wb") as out:
        size = 0
        while chunk := response.read(CHUNK_BYTES):
            size += len(chunk)
            if size > MOST_SOUND_BYTES:
                raise UserError(
                    f"The file is over {MOST_SOUND_BYTES // 2**20} MB. Fix: choose "
                    "another sound"
                )
            out.write(chunk)


def _no_answer(source: str, error: Exception) -> UserError:
    code = (
        f" (HTTP error {error.code})"
        if isinstance(error, urllib.error.HTTPError)
        else ""
    )
    return UserError(f"{source} gave no answer{code}")


def _ask(source: str, url: str) -> Any:
    try:
        return fetch_json(url)
    except (*NETWORK_FAILURES, UserError) as error:
        raise _no_answer(source, error) from None


def _credit(title: str, creator: Any, version: Any, page: str | None) -> str:
    parts = [
        f"{title} by {creator or 'unknown'}",
        " ".join(filter(None, ("CC BY", version and str(version)))),
        page,
    ]
    return ", ".join(part for part in parts if part)


def _length(seconds: Any) -> float | None:
    return round(seconds, 2) if isinstance(seconds, int | float) else None


def _row(
    source: str,
    found: dict[str, Any],
    *,
    licence: str,
    title: str,
    creator: Any,
    version: Any,
    page: str | None,
    seconds: Any,
    preview: str,
) -> dict[str, Any]:
    return {
        "id": f"{source}:{found['id']}",
        "title": title,
        "licence": licence,
        "credit": _credit(title, creator, version, page) if licence == "by" else None,
        "length": _length(seconds),
        "preview": preview,
        "page": page,
        "source": source,
    }


def _openverse_row(found: dict[str, Any]) -> dict[str, Any] | None:
    licence = found.get("license")
    if licence not in ALL_LICENCES or not found.get("id") or not found.get("url"):
        return None
    duration = found.get("duration")
    return _row(
        "openverse",
        found,
        licence=licence,
        title=found.get("title") or "untitled",
        creator=found.get("creator"),
        version=found.get("license_version"),
        page=found.get("foreign_landing_url"),
        seconds=duration / 1000 if isinstance(duration, int | float) else None,
        preview=found["url"],
    )


def _freesound_licence(found: dict[str, Any]) -> tuple[str, str | None] | None:
    text = str(found.get("license"))
    if text in FREESOUND_NAMES:
        return FREESOUND_NAMES[text], None
    address = FREESOUND_ADDRESS.search(text)
    if not address:
        return None
    zero = address[1] == FREESOUND_ZERO
    return ("cc0" if zero else "by"), address[2]


def _freesound_row(found: dict[str, Any]) -> dict[str, Any] | None:
    kept = _freesound_licence(found)
    preview = (found.get("previews") or {}).get(FREESOUND_PREVIEW)
    if kept is None or not found.get("id") or not preview:
        return None
    licence, version = kept
    return _row(
        "freesound",
        found,
        licence=licence,
        title=found.get("name") or "untitled",
        creator=found.get("username"),
        version=version,
        page=found.get("url"),
        seconds=found.get("duration"),
        preview=preview,
    )


def _licences(licence: str) -> tuple[str, ...]:
    return NO_CREDIT_LICENCES if licence == "cc0" else ALL_LICENCES


def _results(found: Any, source: str) -> list[dict[str, Any]]:
    results = found.get("results") if isinstance(found, dict) else None
    if not isinstance(results, list):
        raise UserError(f"{source} gave no answer")
    return [each for each in results if isinstance(each, dict)]


def _search_openverse(words: str, licence: str, count: int) -> list[dict[str, Any]]:
    query = urllib.parse.urlencode(
        {
            "q": words,
            "license": ",".join(_licences(licence)),
            "page_size": min(count, OPENVERSE_MOST_COUNT),
        }
    )
    found = _results(_ask("Openverse", f"{OPENVERSE}?{query}"), "Openverse")
    return [row for each in found if (row := _openverse_row(each))]


def _search_freesound(
    key: str, words: str, licence: str, count: int
) -> list[dict[str, Any]]:
    keep = " OR ".join(
        filter_
        for name, filter_ in FREESOUND_FILTERS.items()
        if name in _licences(licence)
    )
    query = urllib.parse.urlencode(
        {
            "query": words,
            "filter": f"license:({keep})",
            "fields": FREESOUND_FIELDS,
            "page_size": count,
            "token": key,
        }
    )
    found = _results(_ask("Freesound", f"{FREESOUND}search/?{query}"), "Freesound")
    return [row for each in found if (row := _freesound_row(each))]


def find(words: str, licence: str, count: int) -> dict[str, Any]:
    if licence not in ("any", "cc0"):
        raise UserError("--licence is any or cc0")
    if not words.strip():
        raise UserError(
            "There are no words to search for. Fix: pmag sounds find <words>"
        )
    count = max(1, min(count, MOST_COUNT))
    rows: list[dict[str, Any]] = []
    notes: list[str] = []
    try:
        rows += _search_openverse(words, licence, count)
    except UserError as error:
        notes.append(f"{error}. Openverse was skipped.")
    key = config().freesound_key
    if key is None:
        notes.append(
            "Freesound was skipped: there is no key. Fix: ask the user to add "
            "freesound_key to ~/.pocketmagpie/config.json (a free key from "
            "freesound.org/apiv2/apply)"
        )
    else:
        try:
            rows += _search_freesound(key, words, licence, count)
        except UserError as error:
            notes.append(f"{error}. Freesound was skipped.")
    allowed = _licences(licence)
    return {
        "sounds": [row for row in rows if row["licence"] in allowed],
        "notes": notes,
    }


def check_id(identifier: str) -> None:
    if not (OPENVERSE_ID.fullmatch(identifier) or FREESOUND_ID.fullmatch(identifier)):
        raise UserError(
            f"{identifier!r} is not a sound id. Fix: use an id from pmag sounds find, "
            "such as openverse:<uuid> or freesound:<number>"
        )


def details(identifier: str) -> dict[str, Any]:
    if found := OPENVERSE_ID.fullmatch(identifier):
        row = _openverse_row(_ask("Openverse", f"{OPENVERSE}{found[1]}/") or {})
    else:
        found = FREESOUND_ID.fullmatch(identifier)
        assert found
        key = config().freesound_key
        if key is None:
            raise UserError(
                "Freesound needs a key. Fix: ask the user to add freesound_key to "
                "~/.pocketmagpie/config.json (a free key from freesound.org/apiv2/apply)"
            )
        query = urllib.parse.urlencode({"fields": FREESOUND_FIELDS, "token": key})
        row = _freesound_row(
            _ask("Freesound", f"{FREESOUND}sounds/{found[1]}/?{query}") or {}
        )
    if row is None:
        raise UserError(
            f"{identifier} can't be used: its licence is not cc0, pdm or by, or it "
            "has no file. Fix: choose another sound"
        )
    return row


def get_sound(identifier: str, name: str, role: str | None) -> dict[str, Any]:
    row = details(identifier)
    with tempfile.TemporaryDirectory(prefix="pmag-download-") as scratch:
        received = Path(scratch, "download")
        try:
            download(row["preview"], received)
        except NETWORK_FAILURES as error:
            raise _no_answer(row["source"].capitalize(), error) from None
        record = SoundRecord(
            role=role,
            source="downloaded",
            licence=row["licence"],
            url=row["page"],
            credit=row["credit"],
        )
        made = store_sound(name, record, lambda target: to_wav(received, target))
    read_sound(made)
    quality = "preview" if row["source"] == "freesound" else "original"
    return {
        "name": made.stem,
        "file": tilde(made),
        "licence": row["licence"],
        "credit": row["credit"],
        "cleared": True,
        "quality": quality,
    }
