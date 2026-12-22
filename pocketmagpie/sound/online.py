import http.client
import json
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from pocketmagpie.sound import kit, recordings
from pocketmagpie.sound.library import (
    MOST_SOUND_BYTES,
    SoundRecord,
    read_sound,
    store_sound,
    to_wav,
)
from pocketmagpie.state import UserError, config, tilde
from pocketmagpie.tools import scratch_folder

OPENVERSE = "https://api.openverse.org/v1/audio/"
FREESOUND = "https://freesound.org/apiv2/"
FREESOUND_FIELDS = "id,name,username,license,duration,previews,url"
USER_AGENT = "PocketMagpie"
FREESOUND_KEY_FIX = (
    "Fix: ask the user to add freesound_key to ~/.pocketmagpie/config.json "
    "(a free key from freesound.org/apiv2/apply)"
)
TIMEOUT_SECONDS = 30
MOST_JSON_BYTES = 4 * 1024 * 1024
CHUNK_BYTES = 1 << 16
DEFAULT_COUNT = 10
MOST_TITLE_CHARS = 80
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


def _length(duration: Any, per_second: int) -> float | None:
    if isinstance(duration, int | float):
        return round(duration / per_second, 2)
    return None


def _clean(title: Any) -> str:
    return " ".join(str(title or "untitled").split())[:MOST_TITLE_CHARS]


def _row(
    identifier: str,
    licence: str,
    title: Any,
    credit_to: tuple[Any, Any],
    page: str | None,
    length: float | None,
    preview: str | None,
) -> dict[str, Any]:
    title = _clean(title)
    return {
        "id": identifier,
        "title": title,
        "licence": licence,
        "credit": _credit(title, *credit_to, page) if licence == "by" else None,
        "length": length,
        "preview": preview,
        "page": page,
        "source": identifier.partition(":")[0],
    }


def _recorded_row(recording: recordings.Recording) -> dict[str, Any]:
    return _row(
        recording.identifier,
        recording.licence,
        recording.title,
        (None, None),
        recording.page,
        recording.length,
        None,
    )


def _kit_row(sound: kit.KitSound) -> dict[str, Any]:
    return _row(
        sound.identifier,
        kit.LICENCE,
        sound.title,
        (None, None),
        kit.PAGE,
        sound.length,
        None,
    ) | {"about": sound.about, "needs": sound.needs, "avoid": sound.avoid}


def _openverse_row(found: dict[str, Any]) -> dict[str, Any] | None:
    licence = found.get("license")
    if licence not in ALL_LICENCES or not found.get("id") or not found.get("url"):
        return None
    return _row(
        f"openverse:{found['id']}",
        licence,
        found.get("title"),
        (found.get("creator"), found.get("license_version")),
        found.get("foreign_landing_url"),
        _length(found.get("duration"), 1000),
        found["url"],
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
        f"freesound:{found['id']}",
        licence,
        found.get("name"),
        (found.get("username"), version),
        found.get("url"),
        _length(found.get("duration"), 1),
        preview,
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
    count = min(count, MOST_COUNT)
    rows = [_recorded_row(each) for each in recordings.search(words)[:count]]
    rows += [_kit_row(each) for each in kit.named(words)[:count]]
    notes: list[str] = []
    try:
        rows += _search_openverse(words, licence, count)
    except UserError as error:
        notes.append(f"{error}. Openverse was skipped.")
    key = config().freesound_key
    if key is None:
        notes.append(f"Freesound was skipped: there is no key. {FREESOUND_KEY_FIX}")
    else:
        try:
            rows += _search_freesound(key, words, licence, count)
        except UserError as error:
            notes.append(f"{error}. Freesound was skipped.")
    allowed = _licences(licence)
    # Services can return other licences: NC and SA must never be offered.
    return {
        "sounds": [row for row in rows if row["licence"] in allowed],
        "notes": notes,
    }


def _parse_id(identifier: str) -> tuple[str, str]:
    if identifier.startswith(recordings.ID_PREFIX):
        return "recorded", identifier
    if identifier.startswith(kit.ID_PREFIX):
        return "kit", identifier
    if found := OPENVERSE_ID.fullmatch(identifier):
        return "openverse", found[1]
    if found := FREESOUND_ID.fullmatch(identifier):
        return "freesound", found[1]
    raise UserError(
        f"{identifier!r} is not a sound id. Fix: use an id from pmag sounds find, "
        "such as recorded:<name>, kit:<name>, openverse:<uuid> or freesound:<number>"
    )


def details(identifier: str) -> dict[str, Any]:
    source, key = _parse_id(identifier)
    if source == "recorded":
        return _recorded_row(recordings.by_identifier(key))
    if source == "kit":
        return _kit_row(kit.by_identifier(key))
    if source == "openverse":
        row = _openverse_row(_ask("Openverse", f"{OPENVERSE}{key}/") or {})
    else:
        secret = config().freesound_key
        if secret is None:
            raise UserError(f"Freesound needs a key. {FREESOUND_KEY_FIX}")
        query = urllib.parse.urlencode({"fields": FREESOUND_FIELDS, "token": secret})
        row = _freesound_row(
            _ask("Freesound", f"{FREESOUND}sounds/{key}/?{query}") or {}
        )
    if row is None:
        raise UserError(
            f"{identifier} can't be used: its licence is not cc0, pdm or by, or it "
            "has no file. Fix: choose another sound"
        )
    return row


def _receive(address: str, place: str, target: Path) -> None:
    try:
        download(address, target)
    except NETWORK_FAILURES as error:
        raise _no_answer(place, error) from None


def _decode_recording(identifier: str, scratch: Path, decoded: Path) -> None:
    recording = recordings.by_identifier(identifier)
    received, sound = scratch / "received", scratch / "sound"
    _receive(recording.download.address, recording.download.place, received)
    recordings.take_out(received, recording, sound)
    to_wav(
        sound,
        decoded,
        start=recording.start,
        length=recording.length,
        filters=recording.filters,
    )


def _decode_kit_sound(
    sound: kit.KitSound, scratch: Path, decoded: Path, *, may_download: bool
) -> None:
    if not kit.is_downloaded():
        if not may_download:
            raise UserError("The kept kit is gone or damaged. Fix: run this again")
        received = scratch / "received"
        _receive(kit.ARCHIVE.address, kit.ARCHIVE.place, received)
        kit.keep_archive(received)
    taken = scratch / "sound"
    kit.take_out(sound, taken)
    to_wav(taken, decoded)


def _kit_facts(sound: kit.KitSound) -> dict[str, Any]:
    return {
        "tags": sound.tags,
        "description": sound.description,
        "peak": sound.peak,
    }


def download_note(identifier: str) -> str:
    if not identifier.startswith(kit.ID_PREFIX):
        return ""
    return "; downloads the whole kit, 24 MB, and later kit sounds need no yes"


def needs_download(identifier: str) -> bool:
    return not (identifier.startswith(kit.ID_PREFIX) and kit.is_downloaded())


def get_sound(
    row: dict[str, Any], name: str, role: str | None, *, may_download: bool = True
) -> dict[str, Any]:
    known: dict[str, Any] = {}
    with scratch_folder("pmag-download-") as scratch:
        decoded = scratch / "decoded.wav"
        if row["source"] == "recorded":
            _decode_recording(row["id"], scratch, decoded)
        elif row["source"] == "kit":
            sound = kit.by_identifier(row["id"])
            _decode_kit_sound(sound, scratch, decoded, may_download=may_download)
            known = _kit_facts(sound)
        else:
            received = scratch / "download"
            _receive(row["preview"], row["source"].capitalize(), received)
            to_wav(received, decoded)
        read_sound(decoded)
        record = SoundRecord(
            role=role,
            source="downloaded",
            licence=row["licence"],
            url=row["page"],
            credit=row["credit"],
            **known,
        )
        made = store_sound(name, record, lambda target: shutil.move(decoded, target))
    quality = "preview" if row["source"] == "freesound" else "original"
    return {
        "name": made.stem,
        "file": tilde(made),
        "licence": row["licence"],
        "credit": row["credit"],
        "cleared": True,
        "quality": quality,
    }
