import json
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Literal

from pocketmagpie.sound.library import (
    MOST_SOUND_BYTES,
    SoundRecord,
    check_new_name,
    read_sound,
    store_sound,
)
from pocketmagpie.state import UserError, config, tilde
from pocketmagpie.tools import run_tool

OPENVERSE = "https://api.openverse.org/v1/audio/"
FREESOUND = "https://freesound.org/apiv2/"
FREESOUND_FIELDS = "id,name,username,license,duration,previews,url"
USER_AGENT = "PocketMagpie"
TIMEOUT_SECONDS = 30
MOST_JSON_BYTES = 4 * 1024 * 1024
CHUNK_BYTES = 1 << 16
DEFAULT_COUNT = 10
MOST_COUNT = 50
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

Licence = Literal["any", "cc0"]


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


def _why(error: Exception) -> str:
    if isinstance(error, urllib.error.HTTPError):
        return f"HTTP error {error.code}"
    if isinstance(error, ValueError):
        return "an answer that could not be read"
    if isinstance(error, UserError):
        return str(error)
    return "no connection"


def _ask(source: str, url: str) -> Any:
    try:
        return fetch_json(url)
    except (OSError, ValueError, UserError) as error:
        raise UserError(f"{source} gave no answer ({_why(error)})") from None


def _openverse_licence(found: dict[str, Any]) -> str | None:
    licence = found.get("license")
    return licence if licence in ALL_LICENCES else None


def _openverse_row(found: dict[str, Any]) -> dict[str, Any] | None:
    licence = _openverse_licence(found)
    if licence is None or not found.get("id") or not found.get("url"):
        return None
    title = found.get("title") or "untitled"
    page = found.get("foreign_landing_url")
    version = found.get("license_version")
    credit = None
    if licence == "by":
        credit = (
            f"{title} by {found.get('creator') or 'unknown'}, CC BY {version}, {page}"
        )
    duration = found.get("duration")
    return {
        "id": f"openverse:{found['id']}",
        "title": title,
        "licence": licence,
        "credit": credit,
        "length": round(duration / 1000, 2)
        if isinstance(duration, int | float)
        else None,
        "preview": found["url"],
        "page": page,
        "source": "openverse",
        "file": found["url"],
    }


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
    title = found.get("name") or "untitled"
    page = found.get("url")
    credit = None
    if licence == "by":
        number = f" {version}" if version else ""
        credit = (
            f"{title} by {found.get('username') or 'unknown'}, CC BY{number}, {page}"
        )
    duration = found.get("duration")
    return {
        "id": f"freesound:{found['id']}",
        "title": title,
        "licence": licence,
        "credit": credit,
        "length": round(duration, 2) if isinstance(duration, int | float) else None,
        "preview": preview,
        "page": page,
        "source": "freesound",
        "file": preview,
    }


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if key != "file"}


def _allowed(rows: list[dict[str, Any]], licence: Licence) -> list[dict[str, Any]]:
    allowed = NO_CREDIT_LICENCES if licence == "cc0" else ALL_LICENCES
    return [row for row in rows if row and row["licence"] in allowed]


def _search_openverse(words: str, licence: Licence, count: int) -> list[dict[str, Any]]:
    allowed = NO_CREDIT_LICENCES if licence == "cc0" else ALL_LICENCES
    query = urllib.parse.urlencode(
        {"q": words, "license": ",".join(allowed), "page_size": count}
    )
    found = _ask("Openverse", f"{OPENVERSE}?{query}")
    return [_openverse_row(each) or {} for each in _results(found)]


def _results(found: Any) -> list[dict[str, Any]]:
    results = found.get("results") if isinstance(found, dict) else None
    if not isinstance(results, list):
        raise UserError("Openverse gave no answer (an answer that could not be read)")
    return [each for each in results if isinstance(each, dict)]


def _search_freesound(
    key: str, words: str, licence: Licence, count: int
) -> list[dict[str, Any]]:
    names = ("cc0",) if licence == "cc0" else ("cc0", "by")
    keep = " OR ".join(FREESOUND_FILTERS[name] for name in names)
    query = urllib.parse.urlencode(
        {
            "query": words,
            "filter": f"license:({keep})",
            "fields": FREESOUND_FIELDS,
            "page_size": count,
            "token": key,
        }
    )
    found = _ask("Freesound", f"{FREESOUND}search/?{query}")
    results = found.get("results") if isinstance(found, dict) else None
    if not isinstance(results, list):
        raise UserError("Freesound gave no answer (an answer that could not be read)")
    return [_freesound_row(each) or {} for each in results if isinstance(each, dict)]


def find(words: str, licence: Licence, count: int) -> dict[str, Any]:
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
    return {"sounds": [_public(row) for row in _allowed(rows, licence)], "notes": notes}


def check_id(identifier: str) -> None:
    if not (OPENVERSE_ID.fullmatch(identifier) or FREESOUND_ID.fullmatch(identifier)):
        raise UserError(
            f"{identifier!r} is not a sound id. Fix: use an id from pmag sounds find, "
            "such as openverse:<uuid> or freesound:<number>"
        )


def _details(identifier: str) -> dict[str, Any]:
    check_id(identifier)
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
    check_id(identifier)
    check_new_name(name)
    row = _details(identifier)
    with tempfile.TemporaryDirectory(prefix="pmag-download-") as scratch:
        received = Path(scratch, "download")
        download(row["file"], received)

        def keep(target: Path) -> None:
            run_tool(
                "ffmpeg",
                "-i",
                received,
                *("-map", "0:a:0", "-vn", "-c:a", "pcm_s16le"),
                output=target,
                folder=target.parent,
            )

        record = SoundRecord(
            role=role,
            source="downloaded",
            licence=row["licence"],
            url=row["page"],
            credit=row["credit"],
            cleared=True,
        )
        made = store_sound(name, record, keep)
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
