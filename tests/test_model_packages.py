import fcntl
import shutil
from contextlib import contextmanager
from pathlib import Path

import pytest

from pocketmagpie import localmodel
from pocketmagpie.state import Busy, UserError

FETCH = "pmag models fetch watch"


@pytest.fixture(autouse=True)
def uv(monkeypatch):
    monkeypatch.setattr(localmodel.shutil, "which", lambda name: "/bin/uv")


@pytest.fixture
def engine(tmp_path):
    made = tmp_path / "engine.py"
    made.with_name("engine.py.lock").write_text("first")
    return made


class FakeUv:
    def __init__(self, fails=None):
        self.fails = fails
        self.calls = []

    def __call__(self, command, **options):
        self.calls.append((command, options))
        if command[1] == self.fails:
            raise UserError(f"{command[1]} failed")
        if command[1] == "venv":
            folder = Path(options["env"]["VIRTUAL_ENV"])
            shutil.rmtree(folder, ignore_errors=True)
            python = folder / "bin/python"
            python.parent.mkdir(parents=True)
            python.touch()


def ensure(engine, run):
    localmodel.ensure_packages(engine, "video model", FETCH, run)


def change_lock(engine):
    engine.with_name("engine.py.lock").write_text("second")


def remove_marker(engine):
    localmodel.installed_lock(engine).unlink()


def break_python(engine):
    python = localmodel.packages_python(engine)
    python.unlink()
    python.symlink_to(engine.with_name("gone"))


@pytest.mark.parametrize("damage", [change_lock, remove_marker, break_python])
def test_a_stale_or_damaged_install_is_rebuilt_offline(engine, installed, damage):
    installed(engine)
    damage(engine)
    run = FakeUv()
    ensure(engine, run)
    assert [command[1] for command, _ in run.calls] == ["venv", "sync"]
    for command, options in run.calls:
        assert "--offline" in command
        assert options["online"] is False
        assert options["env"]["HF_HUB_OFFLINE"] == "1"
    assert localmodel.packages_ready(engine)


@pytest.mark.parametrize("step", ["venv", "sync"])
def test_a_failed_rebuild_names_the_fetch_command_and_is_not_marked(engine, step):
    with pytest.raises(UserError, match=f"missing or out of date.*run: {FETCH}"):
        ensure(engine, FakeUv(fails=step))
    assert not localmodel.installed_lock(engine).exists()


def fetch_install(engine, run):
    localmodel.install_packages(engine, "video model", run, engine.parent, online=True)


@pytest.mark.parametrize("install", [ensure, fetch_install])
def test_an_install_waits_its_turn_behind_a_running_model(engine, monkeypatch, install):
    monkeypatch.setattr(localmodel, "WAIT_SECONDS", 0.1)
    lock = localmodel.model_lock()
    lock.parent.mkdir(parents=True)
    run = FakeUv()
    with lock.open("w") as other_run:
        fcntl.flock(other_run, fcntl.LOCK_EX)
        with pytest.raises(Busy, match="Another local model is running"):
            install(engine, run)
    assert run.calls == []


def test_an_install_made_while_waiting_is_not_made_again(
    engine, installed, monkeypatch
):
    @contextmanager
    def other_process_installs_first(*args):
        installed(engine)
        yield

    monkeypatch.setattr(localmodel, "locked", other_process_installs_first)
    run = FakeUv()
    ensure(engine, run)
    assert run.calls == []
