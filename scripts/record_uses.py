import functools
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from types import CodeType, FrameType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parent.parent
IGNORED = (".venv", ".git", ".pytest_cache", "mutants")
# Debuggers, coverage and profilers have ids of their own, 0 to 2 and 5.
RECORDER = 4
FUNCTION_STARTS = sys.monitoring.events.PY_START
# It is made once for all tests, because making it takes most of the time of a small test.
STAYS_CACHED = "command_tree"

in_progress: list[set[str]] = []
of_fixtures: dict[str, set[str]] = {}
of_tests: dict[str, dict[str, Any]] = {}
while_importing: set[str] = set()


def note(use: str) -> None:
    if in_progress:
        in_progress[-1].add(use)


def in_repo(path: object) -> str | None:
    if not isinstance(path, str | bytes | os.PathLike):
        return None
    try:
        full = os.path.abspath(os.fsdecode(path))
    except FileNotFoundError:
        return None
    if not full.startswith(f"{REPO}{os.sep}"):
        return None
    inside = os.path.relpath(full, REPO)
    parts = inside.split(os.sep)
    return None if parts[0] in IGNORED or "__pycache__" in parts else inside


def note_function(code: CodeType, _offset: int) -> object:
    named = code.co_filename
    if not named.startswith("<") and (path := in_repo(named)):
        note(f"{path}::{code.co_qualname}")
    return sys.monitoring.DISABLE


# Python and pytest read the code they import. A change to it shows in the functions that ran.
def opened_by_importer() -> bool:
    frame: FrameType | None = sys._getframe(2)
    while frame and "pathlib" in frame.f_code.co_filename:
        frame = frame.f_back
    if not frame:
        return False
    named = frame.f_code.co_filename
    return named.startswith("<frozen importlib") or named.endswith("rewrite.py")


def note_file(event: str, args: tuple[Any, ...]) -> None:
    if not in_progress:
        return
    if event == "open" and (path := in_repo(args[0])):
        if not opened_by_importer():
            note(f"file {path}")
    elif event in ("os.listdir", "os.scandir"):
        path = in_repo("." if args[0] is None else args[0])
        if path and not opened_by_importer():
            note(f"folder {path}")
    elif event == "subprocess.Popen":
        note_program(args[1])
    elif event == "os.fork":
        note("another python")


def note_program(command: Any) -> None:
    words = [command] if isinstance(command, str | bytes) else [*command]
    program = Path(os.fsdecode(words[0])).name
    if program.startswith(("python", "pmag", "uv")):
        note("another python")
    for word in words:
        if (path := in_repo(word)) and os.path.isfile(REPO / path):
            note(f"beside {path}")


class Noting:
    def __enter__(self) -> set[str]:
        in_progress.append(set())
        sys.monitoring.restart_events()
        return in_progress[-1]

    def __exit__(self, *_: object) -> None:
        found = in_progress.pop()
        if in_progress:
            in_progress[-1] |= found
        sys.monitoring.restart_events()


def forget_cached_answers() -> None:
    for name, module in list(sys.modules.items()):
        if name.startswith(("pocketmagpie", "scripts")):
            for name_in_module, value in vars(module).items():
                if (
                    isinstance(value, functools._lru_cache_wrapper)
                    and name_in_module != STAYS_CACHED
                ):
                    value.cache_clear()


def key(fixture: pytest.FixtureDef[Any]) -> str:
    return f"{fixture.baseid}::{fixture.argname}"


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_fixture_setup(fixturedef: pytest.FixtureDef[Any]) -> Iterator[None]:
    if fixturedef.scope == "function":
        return (yield)
    with Noting() as found:
        try:
            return (yield)
        finally:
            of_fixtures.setdefault(key(fixturedef), set()).update(found)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_protocol(item: pytest.Function) -> Iterator[None]:
    forget_cached_answers()
    with Noting() as found:
        try:
            return (yield)
        finally:
            fixtures = item._fixtureinfo.name2fixturedefs.values()
            of_tests[item.nodeid] = {
                "uses": found,
                "shared": [
                    key(fixture)
                    for each in fixtures
                    for fixture in each
                    if fixture.scope != "function"
                ],
                "template": "shared_template" in item.fixturenames,
            }


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_load_initial_conftests() -> Iterator[None]:
    sys.monitoring.use_tool_id(RECORDER, "record_uses")
    sys.monitoring.register_callback(RECORDER, FUNCTION_STARTS, note_function)
    sys.monitoring.set_events(RECORDER, FUNCTION_STARTS)
    sys.addaudithook(note_file)
    in_progress.append(while_importing)
    return (yield)


def pytest_collection_finish() -> None:
    in_progress.clear()


# A code object that starts while Python shuts down would call into what is already gone.
def pytest_unconfigure() -> None:
    sys.monitoring.set_events(RECORDER, sys.monitoring.events.NO_EVENTS)
    sys.monitoring.free_tool_id(RECORDER)


def pytest_sessionfinish() -> None:
    if not of_tests:
        return
    # Imported here: before the recording starts, its functions would be missed.
    from scripts.affected_tests import Recorded, Saved

    saved = Saved(
        {test: Recorded(**found) for test, found in of_tests.items()},
        of_fixtures,
        while_importing,
    )
    folder = Path(os.environ["PMAG_TEST_USES"])
    folder.mkdir(parents=True, exist_ok=True)
    saved.write(folder / f"{os.getpid()}.json")
