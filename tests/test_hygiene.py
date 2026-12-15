import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "check_hygiene.py"
MB = 1024 * 1024


def run_with(tmp_path: Path, files: dict[str, int]) -> subprocess.CompletedProcess:
    """Force-add files of the given sizes to a new repo and run the check."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    for name, size in files.items():
        f = tmp_path / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"0" * size)
        subprocess.run(["git", "add", "-f", "--", name], cwd=tmp_path, check=True)
    return subprocess.run(
        [sys.executable, SCRIPT],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("name", "size"),
    [
        ("clip.mp4", 10),
        ("DCIM/DJI_0001.MOV", 10),
        ("song.mp3", 10),
        ("audio/Song.WAV", 10),
        ("tests/synthetic_not/clip.mp4", 10),
        ("luts/dji/dlog.cube", 5000),
        ("luts/looks_old/x.cube", 5000),
        ("big.bin", 5 * MB + 1),
        ("tests/synthetic/big.mp4", 5 * MB + 1),
        ("luts/looks/big.cube", 5 * MB + 1),
        ("名前 clip.mp4", 10),
    ],
)
def test_rejects(tmp_path, name, size):
    result = run_with(tmp_path, {"ok.py": 1, name: size})
    assert result.returncode == 1
    assert ascii(name) in result.stderr
    assert "ok.py" not in result.stderr


@pytest.mark.parametrize(
    ("name", "size"),
    [
        ("main.py", 10),
        ("tests/synthetic/pattern.mp4", MB),
        ("tests/synthetic/a/click.wav", MB),
        ("luts/looks/fuji_cc.cube", MB),
        ("tests/tiny.cube", 100),
        ("exact.bin", 5 * MB),
    ],
)
def test_allows(tmp_path, name, size):
    result = run_with(tmp_path, {name: size})
    assert result.returncode == 0, result.stderr


def test_checks_staged_content_not_the_working_copy(tmp_path):
    run_with(tmp_path, {"big.bin": 5 * MB + 1})
    (tmp_path / "big.bin").write_bytes(b"small now")
    result = subprocess.run([sys.executable, SCRIPT], cwd=tmp_path, check=False)
    assert result.returncode == 1


def test_empty_repo_passes(tmp_path):
    assert run_with(tmp_path, {}).returncode == 0
