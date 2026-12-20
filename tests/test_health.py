import json
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pocketmagpie import health
from pocketmagpie.cli import app
from pocketmagpie.health import Health, Heavy, ShortOfMemory
from pocketmagpie.state import HealthSettings, UserError, open_folder
from pocketmagpie.tools import run_program

MAC_SYSCTL = {
    "kern.memorystatus_vm_pressure_level": "2\n",
    "vm.swapusage": "total = 4096.00M  used = 2048.00M  free = 2048.00M  (encrypted)\n",
    "vm.loadavg": "{ 3.50 2.00 1.00 }\n",
    "hw.ncpu": "8\n",
}
MAC_VM_STAT = (
    "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
    "Pages free:                               50000.\n"
    "Pages active:                            100000.\n"
    "Pages inactive:                           50000.\n"
)
PS = (
    "  101 8000000  95.2 /Users/kai/.venv/bin/python -m pocketmagpie watch --all "
    "--folder /Users/kai/Trips/Japan\n"
    "  102  500000  10.0 /opt/homebrew/bin/ffmpeg -i /Users/kai/Trips/Japan/c001.mov o.mp4\n"
    "  103 4000000   1.0 /Applications/Safari.app/Contents/MacOS/Safari\n"
    "  104 3000000   2.0 /Users/kai/.venv/bin/python /Users/kai/engines/watch_mlx.py watch\n"
)
LINUX_FILES = {
    "/proc/meminfo": "MemTotal: 16000000 kB\nMemFree: 1000000 kB\n"
    "MemAvailable: 4000000 kB\nSwapTotal: 4000000 kB\nSwapFree: 1000000 kB\n",
    "/proc/loadavg": "1.50 1.00 0.50 1/100 999\n",
    "/proc/pressure/memory": "some avg10=12.00 avg60=1.00 avg300=0.00 total=1\n"
    "full avg10=0.00 avg60=0.00 avg300=0.00 total=0\n",
}


class Look:
    def __init__(self, sysctl=None, vm_stat=None, ps=PS, files=None):
        self.sysctl, self.vm_stat, self.ps, self.files = sysctl, vm_stat, ps, files

    def command(self, *args):
        match Path(args[0]).name:
            case "sysctl":
                return (self.sysctl or {}).get(args[-1])
            case "vm_stat":
                return self.vm_stat
            case "ps":
                return self.ps
        return None

    def file(self, path):
        return (self.files or {}).get(path)


def test_a_mac_is_read_from_sysctl_vm_stat_and_ps():
    found = health.read(Look(MAC_SYSCTL, MAC_VM_STAT), mac=True)
    assert (found.pressure, found.swap_used_gb, found.cores) == ("warn", 2.1, 8)
    assert (found.free_gb, found.load_average) == (1.6, 3.5)


def test_linux_is_read_from_proc_so_the_tests_run_in_ci():
    found = health.read(Look(files=LINUX_FILES), mac=False)
    assert (found.swap_used_gb, found.free_gb, found.load_average) == (3.1, 4.1, 1.5)
    assert found.pressure == "warn"


def test_output_nobody_understands_gives_unknown_and_no_error():
    found = health.read(Look({"hw.ncpu": "many"}, "rubbish", ps="x"), mac=True)
    assert found.pressure == "unknown"
    assert (found.swap_used_gb, found.free_gb, found.load_average, found.heavy) == (
        None,
        None,
        None,
        [],
    )
    assert health.read(Look(), mac=False).pressure == "unknown"


def test_heavy_lists_only_names_of_pmag_and_the_engines_heaviest_first():
    found = health.read(Look(MAC_SYSCTL, MAC_VM_STAT), mac=True)
    assert found.heavy == [
        Heavy(name="python", rss_gb=8.2, cpu=95.2),
        Heavy(name="python", rss_gb=3.1, cpu=2.0),
        Heavy(name="ffmpeg", rss_gb=0.5, cpu=10.0),
    ]


def test_nothing_that_could_name_a_clip_or_a_place_is_in_the_reading():
    text = health.read(Look(MAC_SYSCTL, MAC_VM_STAT), mac=True).model_dump_json()
    for secret in ("kai", "Japan", "c001", "/", "--folder", "Safari"):
        assert secret not in text


class Clock:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(health, "monotonic", lambda: fake.now)
    monkeypatch.setattr(health, "sleep", fake.sleep)
    return fake


def readings(monkeypatch, *found):
    left = list(found)
    monkeypatch.setattr(
        health, "read", lambda: left.pop(0) if len(left) > 1 else left[0]
    )


def reading(pressure="normal", swap=1.0):
    return Health(
        pressure=pressure,
        swap_used_gb=swap,
        free_gb=2,
        load=1,
        cores=8,
        heavy=[],
        advice="",
    )


SETTINGS = HealthSettings(check_seconds=5, give_up_seconds=60)


def test_the_gate_waits_while_pressure_is_high_and_goes_on_when_it_drops(
    clock, monkeypatch
):
    readings(monkeypatch, reading("warn"), reading("critical"), reading("normal"))
    lines = []
    health.wait_for_room("video model", SETTINGS, lines.append)
    assert clock.slept == [5, 5]
    assert lines and "Waiting for memory" in lines[0]


def test_the_gate_does_not_wait_when_memory_is_fine_or_unknown(clock, monkeypatch):
    readings(monkeypatch, reading("normal"))
    health.wait_for_room("render", SETTINGS)
    readings(monkeypatch, reading("unknown"))
    health.wait_for_room("render", SETTINGS)
    assert clock.slept == []


def test_the_gate_gives_up_with_the_fix_after_the_time_it_was_given(clock, monkeypatch):
    readings(monkeypatch, reading("warn"))
    with pytest.raises(ShortOfMemory) as caught:
        health.wait_for_room("render", SETTINGS)
    assert str(caught.value) == (
        "This Mac is short of memory. Fix: close apps or stop other work, then run "
        "it again"
    )
    assert isinstance(caught.value, UserError)
    assert clock.now == 60


def test_swap_over_the_limit_waits_and_no_limit_means_swap_is_ignored(
    clock, monkeypatch
):
    limited = SETTINGS.model_copy(update={"swap_limit_gb": 8})
    readings(monkeypatch, reading(swap=9.1), reading(swap=2))
    lines = []
    health.wait_for_room("render", limited, lines.append)
    assert "swap 9.1 GB used" in lines[0]
    readings(monkeypatch, reading(swap=99))
    health.wait_for_room("render", SETTINGS)
    assert clock.slept == [5]


def test_waiting_at_critical_lets_warn_through(clock, monkeypatch):
    readings(monkeypatch, reading("warn"))
    health.wait_for_room("render", SETTINGS.model_copy(update={"wait_at": "critical"}))
    assert clock.slept == []


def test_the_defaults_wait_at_warn_with_no_swap_limit():
    assert HealthSettings().wait_at == "warn"
    assert HealthSettings().swap_limit_gb is None
    assert (
        "not measured"
        in HealthSettings.model_fields["check_seconds"].description.lower()
    )


def test_the_watcher_ends_a_run_at_critical_but_only_when_it_is_time_to_look(
    clock, monkeypatch
):
    readings(monkeypatch, reading("warn"), reading("normal"), reading("critical"))
    guard = health.critical_guard(SETTINGS)
    assert guard() is None
    clock.now = 3
    assert guard() is None
    clock.now = 6
    assert guard() is None
    clock.now = 12
    assert isinstance(guard(), ShortOfMemory)


def test_a_program_is_stopped_when_the_guard_says_so(tmp_path, monkeypatch):
    from pocketmagpie import tools

    monkeypatch.setattr(tools, "LOOK_EVERY_SECONDS", 0.01)
    monkeypatch.setattr(tools, "_below", lambda root: {})
    monkeypatch.setattr(tools, "_remote", lambda root, exempt: [])
    program = tmp_path / "p"
    program.write_text("#!/bin/sh\nsleep 30\n")
    program.chmod(0o755)
    started = time.monotonic()
    with pytest.raises(ShortOfMemory):
        run_program(
            [program],
            env={},
            cwd=tmp_path,
            timeout=30,
            what="video model",
            failure="could not watch",
            guard=lambda: ShortOfMemory("short"),
        )
    assert time.monotonic() - started < 10


def test_the_line_names_memory_and_swap():
    assert health.line(reading("warn", 1.24)) == "Mac: memory warn, swap 1.2 GB"
    assert health.line(Health.unknown()) == "Mac: memory unknown"


def test_the_reading_has_the_documented_shape():
    assert json.loads(reading().model_dump_json()).keys() == {
        "pressure",
        "swap_used_gb",
        "free_gb",
        "load",
        "cores",
        "heavy",
        "advice",
    }


def test_pmag_health_json_gives_the_reading(monkeypatch):
    monkeypatch.setattr(health, "read", lambda: reading("warn", 2.0))
    ended = CliRunner().invoke(app, ["health", "--json"])
    assert ended.exit_code == 0
    assert json.loads(ended.output) == json.loads(
        reading("warn", 2.0).model_dump_json()
    )


def test_pmag_health_says_the_line_and_the_advice(monkeypatch):
    found = reading("warn", 2.0).model_copy(update={"advice": "Wait."})
    monkeypatch.setattr(health, "read", lambda: found)
    ended = CliRunner().invoke(app, ["health"])
    assert "Mac: memory warn, swap 2.0 GB" in ended.output
    assert "Wait." in ended.output


def test_pmag_status_carries_the_memory_line(tmp_path, monkeypatch):
    (tmp_path / "Trip").mkdir()
    open_folder(tmp_path / "Trip")
    monkeypatch.setattr(health, "read", lambda: reading("critical", 3.0))
    ended = CliRunner().invoke(app, ["status", "--json"])
    assert json.loads(ended.output)["health"] == "Mac: memory critical, swap 3.0 GB"
