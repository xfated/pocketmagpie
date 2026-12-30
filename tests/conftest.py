import ctypes
import fcntl
import os
import shutil
import sys
import threading
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pocketmagpie import presets, reference

LIMIT = int(os.environ.get("PMAG_TEST_MEMORY_MB", "2048")) << 20
finished = threading.Event()


def used() -> int:
    """Bytes in use, also compressed ones, which the resident size leaves out."""
    info = (ctypes.c_uint64 * 12)()  # rusage_info_v0
    ctypes.CDLL(None).proc_pid_rusage(os.getpid(), 0, info)
    return info[9]  # ri_phys_footprint


def watch() -> None:
    while not finished.wait(0.05):
        if used() > LIMIT:
            os.write(2, b"\nStopped: the tests use too much memory.\n")
            os._exit(1)


def time_budget() -> int:
    from pocketmagpie.cli import command_tree
    from pocketmagpie.effects import EFFECTS
    from pocketmagpie.mattes import MATTES
    from pocketmagpie.moves import MOVES
    from pocketmagpie.sound.make import KINDS
    from pocketmagpie.transitions import TRANSITIONS

    registries = (EFFECTS, TRANSITIONS, MATTES, MOVES, KINDS)
    # GitHub's computers took 724 to 1196 s for all tests on 24 December 2026, and one was
    # stopped at 1254 s. Each of the six in ci.yml runs a sixth of them.
    return 30 + 6 * (len(command_tree().commands) + sum(map(len, registries)))


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config) -> None:
    if not config.getoption("session_timeout"):
        config.option.session_timeout = time_budget()
    reuse_the_command_tree()


def reuse_the_command_tree() -> None:
    # typer.testing builds the click tree of every pmag command on each invoke, through
    # its private _get_command. Measured on tests/test_edit.py: 18 s with it, 4 s without.
    import typer.testing

    from pocketmagpie import cli

    build_tree = typer.testing._get_command

    def cached_tree(app):
        return cli.command_tree() if app is cli.app else build_tree(app)

    typer.testing._get_command = cached_tree


def pytest_sessionstart() -> None:
    # macOS refuses `ulimit` for memory. CI runs on Linux, on a computer of its own.
    if sys.platform == "darwin":
        finished.clear()
        threading.Thread(target=watch, daemon=True).start()


def pytest_sessionfinish() -> None:
    finished.set()


def pytest_collection_modifyitems(items) -> None:
    """`-k` would match parts of names."""
    if only := os.environ.get("PMAG_ONLY_TESTS", "").split():
        items[:] = [item for item in items if item.nodeid.split("[")[0] in only]
    items[:] = without_skipped(items, os.environ.get("PMAG_SKIP_TESTS"))
    items[:] = in_part(items, os.environ.get("PMAG_TEST_PART", "1/1"))


def without_skipped(items: list, ids_file: str | None) -> list:
    skipped = set(Path(ids_file).read_text().splitlines()) if ids_file else set()
    return [item for item in items if item.nodeid not in skipped]


def in_part(items: list, part: str) -> list:
    number, parts = map(int, part.split("/"))
    return items[number - 1 :: parts]


@pytest.fixture(autouse=True)
def software_video(request, monkeypatch):
    """Starting the video chip takes longer than encoding a small clip without it."""
    if not request.node.get_closest_marker("hardware"):
        monkeypatch.setattr(presets, "HARDWARE", False)


@pytest.fixture(autouse=True)
def no_rapidocr(monkeypatch):
    """Off a Mac, a reading with RapidOCR made a test 40 times slower."""
    monkeypatch.setattr(reference, "find_spec", lambda name: None)


def real_config() -> Path:
    return Path.home() / ".pocketmagpie/config.json"


def read_or_none(path: Path) -> bytes | None:
    return path.read_bytes() if path.exists() else None


@pytest.fixture(scope="session", autouse=True)
def session_home(tmp_path_factory):
    """Fixtures of any scope run before the per-test home exists."""
    real = real_config()
    before = read_or_none(real)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("TORCH_HOME", str(Path.home() / ".cache/torch"))
        patch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
        yield real
    assert read_or_none(real) == before, "The tests changed the real config.json."


@pytest.fixture(scope="session")
def shared_template(tmp_path_factory, worker_id):
    """Each template is built once for all the workers of a run, and copied by the tests."""
    base = tmp_path_factory.getbasetemp()
    shared = base if worker_id == "master" else base.parent

    def template(name: str, build) -> Path:
        folder, done = shared / f"template-{name}", shared / f"template-{name}.done"
        builder = f"{build.__code__.co_filename}:{build.__code__.co_firstlineno}"
        with (shared / f"template-{name}.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not done.exists():
                shutil.rmtree(folder, ignore_errors=True)
                folder.mkdir()
                build(folder)
                done.write_text(builder)
            elif done.read_text() != builder:
                raise ValueError(
                    f"Two builders share the template name {name!r}: {builder} and "
                    f"{done.read_text()}. Give one another name."
                )
        return folder

    return template


@pytest.fixture(autouse=True)
def no_strong_models_are_fetched(monkeypatch):
    from pocketmagpie import machine

    monkeypatch.setattr(machine, "memory_gb", lambda: 8.0)


@pytest.fixture(autouse=True)
def memory_is_normal(monkeypatch):
    from pocketmagpie import health

    health._last = None
    monkeypatch.setattr(health, "light", lambda: health.Light("normal", 0.0))
    real_read = health.read
    normal = health.Health(
        pressure="normal",
        swap_used_gb=0.0,
        free_gb=8.0,
        load=1.0,
        cores=8,
        heavy=[],
        advice=health.ADVICE["normal"],
    )

    def read(look=None, mac=None):
        return real_read(look, mac) if look else normal

    monkeypatch.setattr(health, "read", read)


@pytest.fixture
def mac(monkeypatch):
    from pocketmagpie import localmodel

    monkeypatch.setattr(localmodel, "on_apple_silicon", lambda: True)


@pytest.fixture
def uv(monkeypatch):
    from pocketmagpie import localmodel

    which = localmodel.shutil.which

    def found(name, **options):
        return "/bin/uv" if name == "uv" else which(name, **options)

    monkeypatch.setattr(localmodel.shutil, "which", found)


@pytest.fixture
def never_run():
    return lambda command, **options: pytest.fail(f"started {command}")


@pytest.fixture
def installed():
    from pocketmagpie import localmodel

    def install(engine):
        python = localmodel.packages_python(engine)
        python.parent.mkdir(parents=True, exist_ok=True)
        python.touch()
        marker = localmodel.packages_folder(engine) / localmodel.INSTALLED_LOCK
        marker.write_text(localmodel.lock_sha256(engine))

    return install


@pytest.fixture(autouse=True)
def own_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture(autouse=True)
def no_homebrew_node(tmp_path, monkeypatch):
    from pocketmagpie import text_engine

    monkeypatch.setattr(text_engine, "NODE_BIN", str(tmp_path / "no-node"))


@pytest.fixture(autouse=True)
def stray_search_inside_tmp(tmp_path, monkeypatch):
    from pocketmagpie import chat

    monkeypatch.setattr(chat, "STRAY_SEARCH_STOP", tmp_path)


@pytest.fixture
def pmag():
    from pocketmagpie.cli import app

    return lambda *args: CliRunner().invoke(app, [*map(str, args)])


@pytest.fixture
def cube(tmp_path):
    def write(name="lut.cube", green=0.0):
        rows = (f"{i & 1} {green} {i >> 2}" for i in range(8))
        path = tmp_path / name
        path.write_text("LUT_3D_SIZE 2\n" + "\n".join(rows) + "\n")
        return path

    return write


@pytest.fixture
def scratch_tools():
    from pocketmagpie.effects import EFFECTS
    from pocketmagpie.mattes import MATTES
    from pocketmagpie.moves import MOVES
    from pocketmagpie.transitions import TRANSITIONS

    registries = (EFFECTS, TRANSITIONS, MATTES, MOVES)
    saved = [dict(registry) for registry in registries]
    yield
    for registry, tools in zip(registries, saved, strict=True):
        registry.clear()
        registry.update(tools)


@pytest.fixture
def drawn(monkeypatch):
    from helpers import stand_in_layer
    from stand_in_fonts import stand_in

    from pocketmagpie import text_engine
    from pocketmagpie.layers import text

    found: list[tuple[int, int, int]] = []
    monkeypatch.setattr(text.font_set, "file_of", lambda name: None)
    monkeypatch.setattr(text, "installed_font", lambda name: (name, name))
    monkeypatch.setattr(text, "_render", stand_in_layer(found))
    monkeypatch.setattr(text_engine, "tools", lambda: ("node", "launcher", "browser"))
    stand_in(monkeypatch, or_skip=False)
    return found


@pytest.fixture
def library(tmp_path, monkeypatch, drawn):
    from contracts.checks import make_picture

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    make_picture(tmp_path / "home/.pocketmagpie/pictures/logo.png")
    return tmp_path / "cache"
