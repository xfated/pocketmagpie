import tempfile
import urllib.request
from pathlib import Path

from pocketmagpie.state import UserError, file_sha256, refuse_own_link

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
    url: str,
    target: Path,
    sha256: str,
    size: int | None,
    command: str,
    mismatch: str | None = None,
) -> None:
    download(url, target, longest=size)
    if file_sha256(target) != sha256:
        raise UserError(
            f"{mismatch or f'{url} is not the pinned file'}, so it was not kept. "
            f"Fix: run {command} again, and if it keeps happening, ask the builder "
            "to check the pin"
        )


def keep_pinned(
    url: str,
    target: Path,
    sha256: str,
    command: str,
    size: int | None = None,
    mismatch: str | None = None,
) -> None:
    refuse_own_link(target)
    if target.is_file() and file_sha256(target) == sha256:
        return
    target.unlink(missing_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".fetch-") as made:
        part = Path(made) / target.name
        download_pinned(url, part, sha256, size, command, mismatch)
        part.replace(target)
