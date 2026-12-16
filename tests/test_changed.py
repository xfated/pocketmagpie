import subprocess

import pytest

from scripts.changed import pick

CODE = """
def kept():
    return 1


def load():
    a = 1
    print(a)


def reload():
    return 1


class Box:
    def load(self):
        return 1

    async def close(self):
        return 1
"""
TESTS = """
@pytest.mark.parametrize("n", [1])
def test_marked(n):
    pass


def test_old():
    pass
"""


def test_only_new_and_changed_functions_are_picked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def git(*args):
        who = ["-c", "user.name=a", "-c", "user.email=a@example.com"]
        subprocess.run(["git", *who, *args], check=True, capture_output=True)

    files = {
        "pocketmagpie/__init__.py": CODE,
        "pocketmagpie/gone.py": "def moved():\n    return 1\n",
        "scripts/b.py": "",
        "tests/test_a.py": TESTS,
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text)
    git("init", "-b", "main")
    git("add", ".")
    git("commit", "-m", "a")
    assert pick("main") == ([], [])

    # The last line of `load` is removed. Functions next to it, or with its name, stay.
    code = CODE.replace("    print(a)\n", "").replace("async ", "async  ")
    (tmp_path / "pocketmagpie/__init__.py").write_text(code)
    (tmp_path / "pocketmagpie/gone.py").rename(tmp_path / "scripts/new.py")
    tests = TESTS.replace("[1]", "[2]") + "\n\ndef test_ol():\n    pass\n"
    (tmp_path / "tests/test_a.py").write_text(tests)
    assert pick("main") == (
        ["pocketmagpie.x_load__mutmut_*", "pocketmagpie.xǁBoxǁclose__mutmut_*"],
        ["tests/test_a.py::test_marked", "tests/test_a.py::test_ol"],
    )
    with pytest.raises(subprocess.CalledProcessError):
        pick("no-such-branch")
