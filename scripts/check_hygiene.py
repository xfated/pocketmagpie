#!/usr/bin/env python3
"""Reject files that must never reach the public repo (README section 15).

The root .gitignore lists them. Git skips them by default, and this also stops
`git add -f` and exceptions in other .gitignore files. It reads the git index, so it
sees exactly what would be committed. Standard library only.
"""

import subprocess
import sys
from pathlib import Path

GITIGNORE = Path(__file__).parents[1] / ".gitignore"
MAX_BYTES = 5 * 1024 * 1024


def indexed(*options: str) -> list[str]:
    """One entry per file in the index, in the whole repo."""
    command = ["git", "-c", "core.ignorecase=true", "ls-files", "-z", "--full-name"]
    command += [*options, "--", ":/"]
    result = subprocess.run(command, check=True, capture_output=True, text=True)
    return result.stdout.split("\0")[:-1]


def main() -> int:
    ignored = indexed("--cached", "--ignored", f"--exclude-from={GITIGNORE}")
    bad = [(path, "is a kind of file that .gitignore keeps out") for path in ignored]
    for entry in indexed("--format=%(objectsize) %(path)"):
        size, path = entry.split(" ", 1)
        if int(size) > MAX_BYTES:
            bad.append((path, "is over the 5 MB limit"))
    for path, why in bad:
        print(f"{path!a} {why}", file=sys.stderr)
    if bad:
        print("Unstage with: git rm --cached <path>", file=sys.stderr)
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
