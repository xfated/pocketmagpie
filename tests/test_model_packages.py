import fcntl
from pathlib import Path

import pytest

from pocketmagpie import localmodel
from pocketmagpie.state import Busy, UserError

FETCH = "pmag models fetch watch"


pytestmark = pytest.mark.usefixtures("uv")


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
            python = Path(options["env"]["VIRTUAL_ENV"], "bin/python")
            python.parent.mkdir(parents=True)
            python.touch()


def ensure(engine, run):
    localmodel.ensure_packages(engine, "video model", FETCH, run)


def change_lock(engine):
    engine.with_name("engine.py.lock").write_text("second")


def remove_marker(engine):
    (localmodel.packages_folder(engine) / localmodel.INSTALLED_LOCK).unlink()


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
def test_a_failed_rebuild_names_the_fetch_command(engine, step):
    with pytest.raises(UserError, match=f"missing or out of date.*run: {FETCH}"):
        ensure(engine, FakeUv(fails=step))
    assert not localmodel.packages_ready(engine)


def fetch(engine, run):
    localmodel.install_packages(engine, "video model", run, online=True)


@pytest.mark.parametrize("step", ["venv", "sync"])
def test_a_failed_fetch_keeps_the_install_that_works(engine, installed, step):
    installed(engine)
    with pytest.raises(UserError, match=f"{step} failed"):
        fetch(engine, FakeUv(fails=step))
    assert localmodel.packages_ready(engine)
    assert list(localmodel.packages_folder(engine).parent.iterdir()) == [
        localmodel.packages_folder(engine)
    ]


@pytest.mark.parametrize("install", [ensure, fetch])
def test_only_the_swap_waits_behind_a_running_model(engine, monkeypatch, install):
    monkeypatch.setattr(localmodel, "WAIT_SECONDS", 0.1)
    lock = localmodel.model_lock()
    lock.parent.mkdir(parents=True)
    run = FakeUv()
    with lock.open("w") as other_run:
        fcntl.flock(other_run, fcntl.LOCK_EX)
        with pytest.raises(Busy, match="Another local model is running"):
            install(engine, run)
    assert [command[1] for command, _ in run.calls] == ["venv", "sync"]
    assert not localmodel.packages_folder(engine).exists()


def test_only_a_download_gets_the_proxy_settings(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:8080")
    assert "HTTPS_PROXY" not in localmodel.environment(offline=True)
    online = localmodel.environment(offline=False)
    assert online["HTTPS_PROXY"] == "http://proxy.example:8080"
