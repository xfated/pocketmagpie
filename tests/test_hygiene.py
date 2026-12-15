import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "check_hygiene.py"
GITIGNORE = SCRIPT.parents[1] / ".gitignore"
MB = 1024 * 1024

spec = importlib.util.spec_from_file_location("check_hygiene", SCRIPT)
hygiene = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hygiene)


def ignored_extensions(section: str) -> set[str]:
    """Extensions listed under a `# section` heading in .gitignore."""
    block = GITIGNORE.read_text().split(f"# {section}\n", 1)[1].split("\n\n", 1)[0]
    plain = re.sub(r"\[(.)[A-Z]\]", r"\1", block)
    return {line.removeprefix("*") for line in plain.splitlines()}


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
        ("luts/dji/dlog.cube", 4097),
        (".mp4", 10),
        ("DCIM/.mov", 10),
        ("clip.mp4.", 10),
        ("clip.mp4 ", 10),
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
        ("tests/tiny.cube", 4096),
        ("app/app.ts", 10),
        ("mp4", 10),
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


@pytest.mark.parametrize("ext", sorted(hygiene.VIDEO | hygiene.AUDIO))
def test_every_media_extension_is_rejected_outside_fixtures(ext):
    assert hygiene.problem(f"trip/clip{ext.upper()}", 1)
    assert hygiene.problem(f"tests/synthetic/clip{ext}", 1) is None


def test_covers_every_media_extension_in_gitignore():
    video, audio = ignored_extensions("Video"), ignored_extensions("Audio")
    assert ".mp4" in video
    assert ".mp3" in audio
    assert video <= hygiene.VIDEO
    assert audio <= hygiene.AUDIO


@pytest.mark.parametrize(
    ("name", "expected"), [("clip.mp4", 1), ("tests/synthetic/a.mp4", 0)]
)
def test_same_result_from_a_subdirectory(tmp_path, name, expected):
    run_with(tmp_path, {name: 10})
    sub = tmp_path / "tests"
    sub.mkdir(exist_ok=True)
    result = subprocess.run([sys.executable, SCRIPT], cwd=sub, check=False)
    assert result.returncode == expected


def test_handles_submodules_and_names_that_are_not_utf8(tmp_path):
    run_with(tmp_path, {"a.bin": 1})
    sha = subprocess.run(
        ["git", "rev-parse", ":a.bin"], cwd=tmp_path, check=True, capture_output=True
    ).stdout.strip()
    entries = b"160000 " + sha + b"\tvendor\n100644 " + sha + b"\tcaf\xe9.mp4\n"
    subprocess.run(
        ["git", "update-index", "--index-info"], cwd=tmp_path, input=entries, check=True
    )
    result = subprocess.run(
        [sys.executable, SCRIPT],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "mp4" in result.stderr
    assert "vendor" not in result.stderr
