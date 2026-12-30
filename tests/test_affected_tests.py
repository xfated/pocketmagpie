import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from conftest import pytest_collection_modifyitems

from scripts.affected_tests import Recorded, Saved, join, skip

REPO = Path(__file__).resolve().parent.parent
RECORDER = REPO / "scripts/record_uses.py"

RENDER = """
LIMIT = 1


def _render():
    return LIMIT


def draw():
    return _render()


def table():
    return 3


KINDS = {"t": table}


def other():
    return 6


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


class Small(Box):
    def tiny(self):
        return 1


def use_late():
    from pocketmagpie.sub import FAR as far

    return far


def use_dotted():
    return pocketmagpie.render.LIMIT


def load_one():
    return thing().load()


NAMED = {"a": "_render"}


def use_named():
    return NAMED
"""
FILES_CLI = (
    "from pocketmagpie.render import LIMIT as most\n\n\ndef show():\n    return most\n"
)
FILES = {
    "pocketmagpie/render.py": RENDER,
    "pocketmagpie/cli.py": FILES_CLI,
    "pocketmagpie/again.py": "from pocketmagpie.render import other, table\n",
    "pocketmagpie/sub/__init__.py": "FAR = 1\n",
    "pocketmagpie/user.py": "from pocketmagpie.again import other\n\n\nT = [other]\n\n\ndef use_user():\n    return T\n",
    "pocketmagpie/far.py": "from pocketmagpie.again import table as far\n\n\n"
    "def use_far():\n    return far\n",
    "pocketmagpie/attribute.py": "from pocketmagpie import render as r\n\n\n"
    "def use_attribute():\n    return r.LIMIT\n",
    "pocketmagpie/boot.py": "print(1)\n\n\ndef boot():\n    pass\n",
    "pocketmagpie/engines/run.mjs": "1",
    "pocketmagpie/engines/lib/helper.js": "1",
    "editor/skill.md": "a",
    "data/list/one.json": "1",
    "tools/run.sh": "1",
    "data/at_import.txt": "1",
    "pocketmagpie/at_import/one.txt": "1",
    "pocketmagpie/kit.py": "WHO = 1\n\n\ndef fill(name):\n    return name\n",
    "pocketmagpie/pack.py": "from pocketmagpie import kit\n\nkit.fill(__name__)\n"
    "print(kit.WHO)\n\n\ndef use_pack():\n    pass\n",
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
    "lists": {"folder data/list"},
    "program": {"beside pocketmagpie/engines/run.mjs"},
    "python": {"another python"},
    "late": {"pocketmagpie/render.py::use_late"},
    "dotted": {"pocketmagpie/render.py::use_dotted"},
    "by_attribute": {"pocketmagpie/render.py::load_one"},
    "named": {"pocketmagpie/render.py::use_named"},
    "small": {"pocketmagpie/render.py::Small"},
    "user": {"pocketmagpie/user.py::use_user"},
    "lists_data": {"folder data"},
    "tool": {"beside tools/run.sh"},
    "pack": {"pocketmagpie/pack.py::use_pack"},
}
ALWAYS = [
    "tests/test_docs.py::test_the_reference_names_every_effect_and_no_engine",
    "tests/test_effect_speed.py::test_the_moved_settings_are_valid",
    "tests/contracts/test_effects.py::test_an_effect_is_listed_and_described",
    (
        "tests/contracts/test_moves.py::"
        "test_the_examples_of_a_move_are_valid_and_the_same_after_saving"
    ),
    "tests/test_factory.py::test_each_kind_finds_its_modules_by_itself",
    (
        "tests/test_samples.py::"
        "test_no_name_is_both_an_effect_and_a_transition_and_the_names_are_listed"
    ),
    "tests/test_help.py::test_every_setting_is_explained_by_its_tool_or_once_by_the_list",
    "tests/test_cli.py::test_both_commands_print_the_package_version",
    "tests/test_hygiene.py::test_rejects_forbidden_files_even_when_forced",
    "tests/test_security.py::test_scan_skips_a_file_link_and_says_why",
    "tests/test_editor_permissions.py::test_attempt_is_refused_and_changes_nothing",
    "tests/test_claude_skill.py::test_every_command_the_skill_names_exists",
    "tests/test_reel_frames.py::test_a_frame_drawn_alone_with_any_effect_is_the_drafts",
]
EVERY = {*RAN, "skipped", "patch", "fixture", "template", "builds"}


def edited(old, new):
    return {"pocketmagpie/render.py": RENDER.replace(old, new)}


CASES = [
    (edited("return _render()", "return _render() + 1"), {"draw", "python"}),
    (
        edited("LIMIT = 1", "LIMIT = 2"),
        {"draw", "cli", "attribute", "dotted", "python"},
    ),
    (
        edited("LIMIT = 1\n", ""),
        {"draw", "cli", "attribute", "patch", "dotted", "python"},
    ),
    ({"pocketmagpie/cli.py": FILES_CLI + "\nprint(2)\n"}, {"cli", "python"}),
    (edited("return 3", "return 5"), {"kinds", "far", "python"}),
    (edited("return 6", "return 7"), {"user", "python"}),
    (edited("return 4", "return 5"), {"made", "python"}),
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
    (
        {
            "pocketmagpie/render.py": RENDER.replace("_render", "_paint").replace(
                '"_paint"', '"_render"'
            )
        },
        {"draw", "patch", "named", "python"},
    ),
    (
        {"pocketmagpie/boot.py": "print(2)\n\n\ndef boot():\n    pass\n"},
        {"boot", "python"},
    ),
    ({"editor/skill.md": "b"}, {"reads"}),
    ({"data/list/two.json": "1"}, {"lists"}),
    ({"data/list/one.json": None}, {"lists", "lists_data"}),
    ({"data/new/deep/two.json": "1"}, {"lists_data"}),
    ({"pocketmagpie/engines/lib/helper.js": "2"}, {"program", "python"}),
    ({"pocketmagpie/sub/__init__.py": "FAR = 2\n"}, {"late", "python"}),
    (
        {
            "pocketmagpie/again.py": "from pocketmagpie.cli import table\nfrom pocketmagpie.render import other\n"
        },
        {"far", "python"},
    ),
    (edited("class Small(Box)", "class Small(dict)"), {"small", "python"}),
    ({"tools/run.sh": "2"}, {"tool"}),
    ({"tools/other.sh": "2"}, set()),
    (
        edited("def load():", "def fetch():"),
        {"load", "box", "hook", "by_attribute", "python"},
    ),
    (
        {
            "tests/test_a.py": FILES["tests/test_a.py"].replace(
                "def test_skipped():\n    pass", "def test_skipped():\n    assert 1"
            )
        },
        {"skipped", "python"},
    ),
    (
        {
            "pocketmagpie/at_import/new.py": "",
            "tests/test_a.py": "def shared():\n    pass\n",
        },
        {"skipped", "patch", "python"},
    ),
    ({"tests/conftest.py": "a = 1\n"}, EVERY),
    ({"pyproject.toml": "[a]\n"}, EVERY),
    ({"data/at_import.txt": "2"}, EVERY),
    ({"pocketmagpie/at_import/two.txt": "1"}, EVERY),
    ({"pocketmagpie/at_import/one.txt": None}, EVERY),
    ({"pocketmagpie/at_import/one.txt": "2"}, {"python"}),
    ({"editor/new.md": "1"}, set()),
    ({"pocketmagpie/boot.py": '"""a"""\n' + FILES["pocketmagpie/boot.py"]}, {"python"}),
    (
        {"pocketmagpie/kit.py": FILES["pocketmagpie/kit.py"].replace("= 1", "= 2")},
        {"pack", "python"},
    ),
    (
        {"pocketmagpie/kit.py": FILES["pocketmagpie/kit.py"].replace("n name", "n 1")},
        EVERY,
    ),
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
    tests["tests/test_a.py::test_skipped[1]"] = Recorded(set(), [], False)
    tests["tests/test_a.py::test_patch"] = Recorded(set(), [], False)
    tests["tests/test_c.py::test_fixture"] = Recorded(set(), ["box"], False)
    tests["tests/test_d.py::test_builds"] = Recorded(RAN["draw"], [], True)
    tests["tests/test_d.py::test_template"] = Recorded(set(), [], True)
    tests |= {test: Recorded(set(), [], False) for test in ALWAYS}
    return Saved(
        tests,
        {"box": {"file editor/skill.md"}},
        {
            "pocketmagpie/render.py::made",
            "pocketmagpie/render.py::helper",
            "pocketmagpie/kit.py::fill",
            "file data/at_import.txt",
            "folder pocketmagpie/at_import",
            "folder editor",
            "file pocketmagpie/boot.py",
        },
    )


def test_a_change_picks_the_tests_that_used_what_it_changed(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    git("init", "-b", "main")
    saved = recorded()
    saved.commit = commit(FILES)
    saved.write(Path("../uses.json"))
    with_others = {"reads": {"reads", "fixture"}, "draw": {"draw", "builds"}}
    for files, expected in CASES:
        commit(files)
        skip(Path("../uses.json"))
        skipped = capsys.readouterr().out.splitlines()
        assert not {*ALWAYS} & {*skipped}, files
        picked = {
            test.partition("::test_")[2].split("[")[0]
            for test in saved.tests
            if test not in skipped and test not in ALWAYS
        }
        for name, also in with_others.items():
            if name in expected:
                expected = expected | also
        if "draw" in expected:
            expected = expected | {"template"}
        assert picked == expected, files
        git("reset", "--hard", saved.commit)

    for test in ALWAYS:
        file, _, function = test.partition("::")
        assert f"def {function}(" in (REPO / file).read_text(), test
    assert_join_keeps_only_what_still_holds(saved, capsys)


def assert_join_keeps_only_what_still_holds(saved, capsys):
    uses, new = Path("../uses.json"), Path("../new")
    new.mkdir()
    Saved({"new": Recorded(set(), [], False)}).write(new / "1.json")
    commit(edited("return 3", "return 5"))
    saved.write(uses)
    skip(uses)
    skipped = capsys.readouterr().out.split()
    join(uses, new)
    assert sorted(Saved.read(uses).tests) == sorted([*skipped, "new"])
    assert "tests/test_b.py::test_kinds" not in skipped
    assert Saved.read(uses).commit == git("rev-parse", "HEAD").strip()

    lost = '{"names": [], "tests": {}, "fixtures": {}, "at_import": [1]}'
    unreadable = ["", "{", "{}", "[]", lost]
    for commit_name in ("no-such-commit", ""):
        saved.commit = commit_name
        saved.write(uses)
        unreadable.append(uses.read_text())
    for text in unreadable:
        uses.write_text(text)
        skip(uses)
        assert capsys.readouterr().out == "", text
        join(uses, new)
        assert [*Saved.read(uses).tests] == ["new"], text
    skip(Path("no-such-file.json"))
    assert capsys.readouterr().out == ""


PROJECT = {
    "pocketmagpie/__init__.py": "",
    "pocketmagpie/thing.py": "import functools\n\n\ndef at_start():\n    return 1\n\n\n"
    "def made():\n    return 2\n\n\n@functools.cache\ndef called():\n    return 3\n\n\n"
    "VALUE = at_start()\n",
    "pocketmagpie/as_text.py": "A = 1\n",
    "pocketmagpie/late.py": "B = 1\n",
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
    from pocketmagpie import late

    assert late.B and Path("pocketmagpie/as_text.py").read_text()
    assert Path("data/read.txt").read_text() and os.listdir("data")


@pytest.fixture
def shared_template():
    pass


@pytest.mark.parametrize("n", range(3))
def test_two(shared, n):
    thing.called()
    list(os.scandir("tests"))
    subprocess.run(["true", "data/program.txt"], check=True)


def test_deleted_folder(tmp_path, monkeypatch):
    gone = tmp_path / "gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()
    thing.called()
    subprocess.run(["true"], check=True)


def test_python(shared_template):
    subprocess.run([sys.executable, "-c", ""], check=True)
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
    # mutmut would else run the inner pytest under itself, for ever.
    env = {**os.environ, "PMAG_TEST_USES": str(recordings), "MUTANT_UNDER_TEST": ""}
    env.pop("PYTEST_ADDOPTS", None)
    subprocess.run([*command, "-n", "2", "tests"], check=True, env=env)
    assert len(list(recordings.iterdir())) == 2

    uses = tmp_path / "uses.json"
    old = Recorded({"file old"}, [], False)
    Saved({"gone": old, "tests/test_t.py::test_one": old}, commit=head).write(uses)
    join(uses, recordings)
    saved = Saved.read(uses)

    assert saved.commit == head
    assert saved.tests["gone"] == old
    everything = dict(saved.everything_used())
    one = everything["tests/test_t.py::test_one"]
    assert {"file data/read.txt", "folder data", "pocketmagpie/thing.py::made"} <= one
    assert "file old" not in one and "another python" not in one
    assert "file pocketmagpie/as_text.py" in one
    assert "file pocketmagpie/late.py" not in one | saved.at_import
    assert "folder pocketmagpie" not in saved.at_import
    for n in range(3):
        two = everything[f"tests/test_t.py::test_two[{n}]"]
        assert {
            "pocketmagpie/thing.py::made",
            "pocketmagpie/thing.py::called",
            "beside data/program.txt",
            "folder tests",
        } <= two, n
        assert "another python" not in two
    assert "another python" in everything["tests/test_t.py::test_python"]
    assert saved.tests["tests/test_t.py::test_python"].template
    assert "pocketmagpie/thing.py::called" not in saved.at_import
    assert "pocketmagpie/thing.py::called" not in one
    assert "pocketmagpie/thing.py::at_start" in saved.at_import
    assert "pocketmagpie/thing.py::at_start" not in one | two
    assert [name.partition("::")[2] for name in saved.fixtures].count("shared") == 1
    assert not any(name.endswith("::own") for name in saved.fixtures)

    shutil.rmtree(recordings)
    join(uses, recordings)
    assert Saved.read(uses).at_import == saved.at_import
    recordings.mkdir()
    for part in ("a", "b"):
        Saved({}, {"shared": {part}}, {part}).write(recordings / f"{part}.json")
    join(uses, recordings)
    assert Saved.read(uses).fixtures["shared"] == {"a", "b"}
    assert Saved.read(uses).at_import == {"a", "b"}


def test_skipped_tests_leave_before_the_parts_are_cut(tmp_path, monkeypatch):
    items = [SimpleNamespace(nodeid=f"t::{n}") for n in range(6)]
    (tmp_path / "skip").write_text("t::0\nt::2\n")
    monkeypatch.delenv("PMAG_ONLY_TESTS", raising=False)
    monkeypatch.setenv("PMAG_SKIP_TESTS", str(tmp_path / "skip"))
    monkeypatch.setenv("PMAG_TEST_PART", "2/2")
    pytest_collection_modifyitems(items)
    assert [item.nodeid for item in items] == ["t::3", "t::5"]
