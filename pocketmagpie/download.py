import urllib.request
from pathlib import Path

from pocketmagpie.state import UserError, file_sha256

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


def download_pinned(
    url: str, target: Path, sha256: str, size: int, command: str
) -> None:
    download(url, target, longest=size)
    if file_sha256(target) != sha256:
        raise UserError(
            f"{url} is not the pinned file, so it was not kept. Fix: run {command} "
            "again, and if it keeps happening, ask the builder to check the pin"
        )
