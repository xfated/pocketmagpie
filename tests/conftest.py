"""Setup for every test, and a stop before a mistake can fill the memory of the Mac."""

import ctypes
import os
import sys
import threading
from pathlib import Path

import pytest

from pocketmagpie import presets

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
    """Seconds the suite may take: a base plus a share for each top-level command, command group and effect."""
    from typer.main import get_command

    from pocketmagpie.cli import app
    from pocketmagpie.effects import EFFECTS

    return 30 + 3 * (len(get_command(app).commands) + len(EFFECTS))


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config) -> None:
    """Keep the suite fast as it grows. `--session-timeout` on the command line wins."""
    if not config.getoption("session_timeout"):
        config.option.session_timeout = time_budget()


def pytest_sessionstart() -> None:
    # macOS refuses `ulimit` for memory. CI runs on Linux, on a computer of its own.
    if sys.platform == "darwin":
        finished.clear()
        threading.Thread(target=watch, daemon=True).start()


def pytest_sessionfinish() -> None:
    finished.set()


def pytest_collection_modifyitems(items) -> None:
    """`just mutate` runs only new and changed tests. `-k` would match parts of names."""
    if only := os.environ.get("PMAG_ONLY_TESTS", "").split():
        items[:] = [item for item in items if item.nodeid.split("[")[0] in only]


@pytest.fixture(autouse=True)
def software_video(request, monkeypatch):
    """Starting the video chip takes longer than encoding a small clip without it."""
    if not request.node.get_closest_marker("hardware"):
        monkeypatch.setattr(presets, "HARDWARE", False)


@pytest.fixture(autouse=True)
def own_home(tmp_path, monkeypatch):
    """The active folder is saved in the home folder, and every command logs to it."""
    monkeypatch.setenv("TORCH_HOME", str(Path.home() / ".cache/torch"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture
def cube(tmp_path):
    """Writes a LUT of size 2 that keeps red and blue and sets green to `green`."""

    def write(name="lut.cube", green=0.0):
        rows = (f"{i & 1} {green} {i >> 2}" for i in range(8))
        path = tmp_path / name
        path.write_text("LUT_3D_SIZE 2\n" + "\n".join(rows) + "\n")
        return path

    return write
