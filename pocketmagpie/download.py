import urllib.request
from pathlib import Path

from pocketmagpie.state import UserError

TIMEOUT_SECONDS = 60
CHUNK_BYTES = 1 << 20


def download(url: str, target: Path, longest: int | None = None) -> None:
    with (
        urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as reply,
        target.open("wb") as out,
    ):
        written = 0
        while chunk := reply.read(CHUNK_BYTES):
            written += len(chunk)
            if longest is not None and written > longest:
                raise UserError(
                    f"{url} is longer than the pinned file, so the download was "
                    "stopped and nothing was kept. Fix: ask the builder to check "
                    "the pin"
                )
            out.write(chunk)
