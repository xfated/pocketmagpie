import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from conftest import in_part, without_skipped

from scripts.affected_tests import EveryTest, Recorded, Saved, join, skip, unaffected

RECORDER = Path(__file__).resolve().parent.parent / "scripts/record_uses.py"

RENDER = """
LIMIT = 1


def _render():
    return LIMIT


def draw():
    return _render()


def table():
    return 3


KINDS = {"t": table}


def use_kinds():
    return KINDS


def helper():
    return 4


def made():
    return helper()


MADE = made()


def use_made():
    return MADE


class Box:
    size = 1

    @staticmethod
    def load():
        return 1


def use_box():
    return Box()


HOOK = Box.load


def use_hook():
    return HOOK
"""
FILES_CLI = (
    "from pocketmagpie.render import LIMIT as most\n\n\ndef show():\n    return most\n"
)
FILES = {
    "pocketmagpie/render.py": RENDER,
    "pocketmagpie/cli.py": FILES_CLI,
    "pocketmagpie/again.py": "from pocketmagpie.render import table\n",
    "pocketmagpie/far.py": "from pocketmagpie.again import table as far\n\n\n"
    "def use_far():\n    return far\n",
    "pocketmagpie/attribute.py": "from pocketmagpie import render as r\n\n\n"
    "def use_attribute():\n    return r.LIMIT\n",
    "pocketmagpie/boot.py": "print(1)\n\n\ndef boot():\n    pass\n",
    "pocketmagpie/engines/run.mjs": "1",
    "pocketmagpie/engines/lib/helper.js": "1",
    "editor/skill.md": "a",
    "data/list/one.json": "1",
    "data/at_import.txt": "1",
    "README.md": "a",
    "pyproject.toml": "",
    "tests/conftest.py": "",
    "tests/test_a.py": "def test_skipped():\n    pass\n\n\n"
    "def test_patch(monkeypatch, render):\n"
    '    monkeypatch.setattr(render, "_render", None)\n'
    '    monkeypatch.setattr(render, "LIMIT", 0)\n',
}
RAN = {
    "draw": {"pocketmagpie/render.py::draw", "pocketmagpie/render.py::_render"},
    "kinds": {"pocketmagpie/render.py::use_kinds.<locals>.inner"},
    "made": {"pocketmagpie/render.py::use_made"},
    "load": {"pocketmagpie/render.py::Box.load"},
    "hook": {"pocketmagpie/render.py::use_hook"},
    "attribute": {"pocketmagpie/attribute.py::use_attribute"},
    "box": {"pocketmagpie/render.py::use_box"},
    "cli": {"pocketmagpie/cli.py::show"},
    "far": {"pocketmagpie/far.py::use_far"},
    "boot": {"pocketmagpie/boot.py::boot"},
    "reads": {"file editor/skill.md"},
    "lists": {"folder data/list", "folder data"},
    "program": {"beside pocketmagpie/engines/run.mjs"},
    "python": {"another python"},
}
ALWAYS = "tests/test_docs.py::test_docs"
EVERY = {*RAN, "skipped", "patch", "fixture", "template", "builds"}


def edited(old, new):
    return {"pocketmagpie/render.py": RENDER.replace(old, new)}


CASES = [
    ({"README.md": "b"}, set()),
    (edited("return _render()", "return _render() + 1"), {"draw", "python"}),
    (edited("LIMIT = 1", "LIMIT = 2"), {"draw", "cli", "attribute", "python"}),
    (edited("LIMIT = 1\n", ""), {"draw", "cli", "attribute", "patch", "python"}),
    ({"pocketmagpie/cli.py": FILES_CLI + "\nprint(2)\n"}, {"cli", "python"}),
    (edited("return 3", "return 5"), {"kinds", "far", "python"}),
    (edited("return 4", "return 5"), {"made", "python"}),
    (edited("return helper()", "return helper() + 1"), {"made", "python"}),
    (edited("size = 1", "size = 2"), {"load", "box", "hook", "python"}),
    (
        edited(
            "def use_box",
            "    def more(self):\n        pass\n\n\ndef use_box",
        ),
        {"load", "box", "hook", "python"},
    ),
    (
        edited("@staticmethod", "@classmethod"),
        {"load", "box", "hook", "python"},
    ),
    (edited("_render", "_paint"), {"draw", "patch", "python"}),
    (
        {"pocketmagpie/boot.py": "print(2)\n\n\ndef boot():\n    pass\n"},
        {"boot", "python"},
    ),
    ({"editor/skill.md": "b"}, {"reads"}),
    ({"data/list/two.json": "1"}, {"lists"}),
    ({"data/list/one.json": None}, {"lists"}),
    ({"data/new/deep/two.json": "1"}, {"lists"}),
    ({"pocketmagpie/engines/lib/helper.js": "2"}, {"program", "python"}),
    ({"pocketmagpie/new.py": "def fresh():\n    pass\n"}, {"python"}),
    (
        {
            "tests/test_a.py": FILES["tests/test_a.py"].replace(
                "def test_skipped():\n    pass", "def test_skipped():\n    assert 1"
            )
        },
        {"skipped", "python"},
    ),
    (
        {"tests/helpers.py": "", "tests/test_a.py": "def shared():\n    pass\n"},
        {"skipped", "patch", "python"},
    ),
    ({"tests/conftest.py": "a = 1\n"}, EVERY),
    ({"pyproject.toml": "[a]\n"}, EVERY),
    ({"data/at_import.txt": "2"}, EVERY),
    ({"pocketmagpie/boot.py": "def (:\n"}, EVERY),
]


def git(*args):
    who = ["-c", "user.name=a", "-c", "user.email=a@example.com"]
    command = ["git", *who, *args]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def write(files):
    for name, text in files.items():
        path = Path(name)
        if text is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)


def commit(files):
    write(files)
    git("add", "-A")
    git("commit", "--allow-empty", "-m", "a")
    return git("rev-parse", "HEAD").strip()


def recorded():
    tests = {
        f"tests/test_b.py::test_{name}": Recorded(uses, [], False)
        for name, uses in RAN.items()
    }
    tests["tests/test_a.py::test_skipped"] = Recorded(set(), [], False)
    tests["tests/test_a.py::test_patch"] = Recorded(set(), [], False)
    tests["tests/test_c.py::test_fixture[1]"] = Recorded(set(), ["box"], False)
    tests["tests/test_d.py::test_builds"] = Recorded(RAN["draw"], [], True)
    tests["tests/test_d.py::test_template"] = Recorded(set(), [], True)
    tests[ALWAYS] = Recorded(set(), [], False)
    return Saved(
        tests,
        {"box": {"file editor/skill.md"}},
        {
            "pocketmagpie/render.py::made",
            "pocketmagpie/render.py::helper",
            "file data/at_import.txt",
            "file README.md",
        },
    )


def test_a_change_picks_the_tests_that_used_what_it_changed(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    git("init", "-b", "main")
    saved = recorded()
    saved.commit = commit(FILES)
    saved.write(Path("../uses.json").resolve())
    with_others = {"reads": {"reads", "fixture"}, "draw": {"draw", "builds"}}
    for files, expected in CASES:
        commit(files)
        try:
            skipped = unaffected(Saved.read(Path("../uses.json")))
        except (EveryTest, SyntaxError):
            skipped = []
        picked = {
            test.partition("::test_")[2].split("[")[0]
            for test in saved.tests
            if test not in skipped
        }
        for name, also in with_others.items():
            if name in expected:
                expected = expected | also
        if "draw" in expected:
            expected = expected | {"template"}
        assert picked == expected | {"docs"}, files
        git("reset", "--hard", saved.commit)

    skip(Path("../uses.json"))
    assert len(capsys.readouterr().out.split()) == len(EVERY)
    for unusable in ("no-such-commit", ""):
        saved.commit = unusable
        saved.write(Path("../uses.json"))
        skip(Path("../uses.json"))
    Path("../uses.json").write_text("{")
    skip(Path("../uses.json"))
    skip(Path("no-such-file.json"))
    assert capsys.readouterr().out == ""


PROJECT = {
    "pocketmagpie/__init__.py": "",
    "pocketmagpie/thing.py": "def at_start():\n    return 1\n\n\n"
    "def made():\n    return 2\n\n\ndef called():\n    return 3\n\n\n"
    "VALUE = at_start()\n",
    "data/read.txt": "1",
    "data/program.txt": "1",
    "pyproject.toml": "",
    "tests/test_t.py": """
import os
import subprocess
import sys
from pathlib import Path

import pytest

from pocketmagpie import thing


@pytest.fixture(scope="module")
def shared():
    return thing.made()


@pytest.fixture
def own():
    return 1


def test_one(shared, own):
    assert Path("data/read.txt").read_text() and os.listdir("data")


def test_two(shared):
    thing.called()
    words = ["data/program.txt", "a" * 300]
    subprocess.run([sys.executable, "-c", "", *words], check=True)
""",
}


def test_what_each_test_used_is_recorded_and_joined(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    git("init", "-b", "main")
    shutil.copytree(RECORDER.parent, "scripts", ignore=lambda *_: ["__pycache__"])
    head = commit(PROJECT)
    recordings = tmp_path / "recordings"
    command = [sys.executable, "-m", "pytest", "-q", "-p", "scripts.record_uses"]
    for workers in (["-n", "2"], []):
        shutil.rmtree(recordings, ignore_errors=True)
        env = {**os.environ, "PMAG_TEST_USES": str(recordings)}
        env.pop("PYTEST_ADDOPTS", None)
        subprocess.run([*command, *workers], check=True, env=env)

    uses = tmp_path / "uses.json"
    old = Recorded({"file old"}, [], False)
    Saved({"gone": old, "tests/test_t.py::test_one": old}).write(uses)
    join(uses, recordings)
    saved = Saved.read(uses)

    assert saved.commit == head
    assert saved.tests["gone"] == old
    everything = dict(saved.everything_used())
    one = everything["tests/test_t.py::test_one"]
    two = everything["tests/test_t.py::test_two"]
    assert {"file data/read.txt", "folder data", "pocketmagpie/thing.py::made"} <= one
    assert "file old" not in one and "another python" not in one
    assert {
        "pocketmagpie/thing.py::made",
        "pocketmagpie/thing.py::called",
        "another python",
        "beside data/program.txt",
    } <= two
    assert "pocketmagpie/thing.py::called" not in one
    assert "pocketmagpie/thing.py::at_start" in saved.at_import
    assert "pocketmagpie/thing.py::at_start" not in one | two
    assert [name.partition("::")[2] for name in saved.fixtures].count("shared") == 1
    assert not any(name.endswith("::own") for name in saved.fixtures)


def test_skipped_tests_leave_before_the_parts_are_cut(tmp_path):
    items = [SimpleNamespace(nodeid=f"t::{n}") for n in range(6)]
    ids = tmp_path / "skip"
    ids.write_text("t::0\nt::2\n")
    left = without_skipped(items, str(ids))
    assert [item.nodeid for item in in_part(left, "2/2")] == ["t::3", "t::5"]
    assert without_skipped(items, None) == items
