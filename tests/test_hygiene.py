import subprocess
import sys

import pytest

from scripts import check_hygiene as hygiene

MB = 1024 * 1024


def test_rejects_forbidden_files_even_when_forced(tmp_path, monkeypatch, capsys):
    """Staged content counts, from any folder, whatever the name."""

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    (tmp_path / "sub").mkdir()
    monkeypatch.chdir(tmp_path / "sub")
    with pytest.raises(subprocess.CalledProcessError):
        hygiene.main()  # Not a repo, so there is nothing to check.

    git("init", "-q")
    git("config", "core.ignorecase", "false")  # As on Linux.
    allowed = ["main.py", "tests/synthetic/a.mp4", "luts/looks/a.cube", "limit.bin"]
    forbidden = [
        "DCIM/DJI.0001.MOV",
        "my café.mp3",
        "photo.jpg",
        "luts/dji/a.cube",
        "tests/synthetic_not/a.mp4",
        "model.safetensors",
        "server.PEM",
        "clip.mp4.",
        "song.mp3 ",
        "trip/.env",
        "big.bin",
    ]
    for name in allowed + forbidden:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "trip/.gitignore").write_text("!*")
    (tmp_path / "limit.bin").write_bytes(bytes(5 * MB))
    (tmp_path / "big.bin").write_bytes(bytes(5 * MB + 1))

    git("add", *allowed)
    assert hygiene.main() == 0
    git("add", "-f", *forbidden)
    (tmp_path / "big.bin").write_bytes(b"small now")
    assert hygiene.main() == 1
    errors = capsys.readouterr().err
    assert [name for name in forbidden if ascii(name) not in errors] == []
    script = subprocess.run([sys.executable, hygiene.__file__], check=False)
    assert script.returncode == 1
