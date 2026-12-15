#!/usr/bin/env python3
"""Reject files that must never reach the public repo (README section 15).

Reads the git index, so it sees exactly what would be committed, including
files added with `git add -f`. Standard library only.
"""

import subprocess
import sys
from pathlib import PurePosixPath

MAX_BYTES = 5 * 1024 * 1024
MAX_FOREIGN_CUBE_BYTES = 4 * 1024
VIDEO = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".lrf", ".insv", ".webm", ".mts"}
AUDIO = {".mp3", ".m4a", ".wav", ".aac", ".flac", ".aif", ".aiff", ".ogg", ".opus"}
FIXTURES = PurePosixPath("tests/synthetic")
LOOKS = PurePosixPath("luts/looks")


def problem(path: str, size: int) -> str | None:
    """Return why `path` is not allowed, or None if it is fine."""
    p = PurePosixPath(path)
    ext = p.suffix.lower()
    if size > MAX_BYTES:
        return f"is {size / 1024 / 1024:.1f} MB; the limit is 5 MB"
    if ext in VIDEO | AUDIO and not p.is_relative_to(FIXTURES):
        kind = "video" if ext in VIDEO else "audio"
        return f"is {kind}; only generated fixtures in {FIXTURES}/ are allowed"
    if ext == ".cube" and size > MAX_FOREIGN_CUBE_BYTES and not p.is_relative_to(LOOKS):
        return f"is a LUT outside {LOOKS}/; third-party LUTs are never committed"
    return None


def indexed_files() -> list[tuple[str, int]]:
    """Every file in the index as (path, blob size)."""
    out = subprocess.run(
        ["git", "ls-files", "--stage", "-z"], check=True, capture_output=True
    ).stdout.decode("utf-8", "surrogateescape")
    entries = []
    for line in filter(None, out.split("\0")):
        meta, path = line.split("\t", 1)
        mode, sha, _stage = meta.split()
        if mode != "160000":  # a submodule has no blob
            entries.append((path, sha))
    if not entries:
        return []
    sizes = subprocess.run(
        ["git", "cat-file", "--batch-check=%(objectsize)"],
        input="\n".join(sha for _, sha in entries) + "\n",
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    return [(path, int(size)) for (path, _), size in zip(entries, sizes, strict=True)]


def main() -> int:
    files = indexed_files()
    bad = [(path, why) for path, size in files if (why := problem(path, size))]
    for path, why in bad:
        print(f"{path!a}: {why}", file=sys.stderr)
    if bad:
        print("Unstage with: git rm --cached <path>", file=sys.stderr)
        return 1
    print(f"hygiene: {len(files)} files ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
