import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts" / "check_hygiene.py"
MB = 1024 * 1024

spec = importlib.util.spec_from_file_location("check_hygiene", SCRIPT)
hygiene = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hygiene)


@pytest.mark.parametrize(
    ("path", "size", "allowed"),
    [
        ("main.py", 5 * MB, True),
        ("luts/looks/big.cube", 5 * MB + 1, False),
        ("DCIM/DJI_0001.MOV", 1, False),
        ("song.mp3", 1, False),
        ("tests/synthetic/a/click.wav", 1, True),
        ("tests/synthetic/big.mp4", 5 * MB + 1, False),
        ("tests/synthetic_not/clip.mp4", 1, False),
        ("luts/dji/dlog.cube", 4096, True),
        ("luts/looks_old/x.cube", 4097, False),
        ("luts/looks/fuji_cc.cube", MB, True),
        ("DCIM/.mov", 1, False),
        ("clip.mp4. ", 1, False),
        ("mp4", 1, True),
    ],
)
def test_rules(path, size, allowed):
    assert (hygiene.problem(path, size) is None) == allowed


def test_covers_every_media_extension_in_gitignore():
    text = re.sub(r"\[(.)[A-Z]\]", r"\1", (ROOT / ".gitignore").read_text())
    for heading, known in (("# Video", hygiene.VIDEO), ("# Audio", hygiene.AUDIO)):
        listed = text.split(heading + "\n")[1].split("\n\n")[0].split()
        assert {line.removeprefix("*") for line in listed} <= known


def test_checks_the_whole_git_index(tmp_path):
    """Staged content counts, from any folder, whatever the name or entry type."""

    def git(*args, **kwargs):
        return subprocess.run(
            ["git", *args], cwd=tmp_path, check=True, capture_output=True, **kwargs
        ).stdout

    def check():
        return subprocess.run(
            [sys.executable, SCRIPT],
            cwd=tmp_path / "sub",
            capture_output=True,
            text=True,
            check=False,
        )

    git("init", "-q")
    (tmp_path / "sub").mkdir()
    assert check().returncode == 0

    big = tmp_path / "big.bin"
    big.write_bytes(b"0" * (5 * MB + 1))
    git("add", "big.bin")
    big.write_bytes(b"small now")
    sha = git("hash-object", "-w", "--stdin", input=b"x").strip()
    entries = (
        b"160000 %s\tvendor.mp4\n"
        b"100644 %s\tmy caf\xe9.mp4\n"
        b"100644 %s\ttests/synthetic/pattern.mp4\n"
    ) % (sha, sha, sha)
    git("update-index", "--index-info", input=entries)

    result = check()
    assert result.returncode == 1
    assert "big.bin" in result.stderr
    assert "caf" in result.stderr
    assert "vendor" not in result.stderr
    assert "pattern" not in result.stderr
