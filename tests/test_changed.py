import subprocess

import pytest

from scripts.changed import pick

CODE = """
def kept():
    return 1


def changed():
    b = 2
    a = 1
    return a


def also_kept():
    return 1
"""
TESTS = """
import pytest

def test_old():
    pass

@pytest.mark.parametrize("n", [1])
def test_marked(n):
    pass

def test_old_too():
    pass

def test_unlike():
    pass
"""


def test_only_changed_functions_and_tests_are_picked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def git(*args):
        who = ["-c", "user.name=a", "-c", "user.email=a@example.com"]
        subprocess.run(["git", *who, *args], check=True, capture_output=True)

    for folder in ("pocketmagpie/a", "scripts", "tests"):
        (tmp_path / folder).mkdir(parents=True)
    code, tests = tmp_path / "pocketmagpie/a/__init__.py", tmp_path / "tests/test_a.py"
    code.write_text(CODE)
    tests.write_text(TESTS)
    git("init", "-b", "main")
    git("add", ".")
    git("commit", "-m", "a")
    assert pick("main") == ("", "")

    # Removing a line counts. The functions around it, and new neighbours, don't.
    code.write_text(CODE.replace("    b = 2\n", "") + "\n\ndef new():\n    return 1\n")
    marked = TESTS.replace("[1]", "[2]")
    tests.write_text(
        marked + "\ndef test_new():\n    pass\n\ndef test_ol():\n    pass\n"
    )
    functions = "pocketmagpie.a.x*changed__mutmut_* pocketmagpie.a.x*new__mutmut_*"
    names = "(test_marked or test_new or test_ol) and not (test_old or test_old_too)"
    assert pick("main") == (functions, names)
    assert pick("main", "new$")[0] == "pocketmagpie.a.x*new__mutmut_*"
    with pytest.raises(subprocess.CalledProcessError):
        pick("no-such-branch")
