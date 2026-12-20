import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from time import monotonic, sleep
from typing import Literal, Protocol

from pydantic import Field

from pocketmagpie.state import HealthSettings, State, UserError
from pocketmagpie.tools import printed_by

Pressure = Literal["normal", "warn", "critical", "unknown"]

SHORT_OF_MEMORY = (
    "This Mac is short of memory. Fix: close apps or stop other work, then run it again"
)
LOOK_TIMEOUT_SECONDS = 5
HEAVY_LISTED = 5
BYTES_PER_GB = 1e9
BYTES_PER_KB = 1024
ROUNDING_DIGITS = 1
MAC_LEVELS: dict[str, Pressure] = {"1": "normal", "2": "warn", "4": "critical"}
LEVELS: list[Pressure] = ["normal", "warn", "critical"]
SWAPUSAGE_UNITS = {"K": 1024, "M": 1024**2, "G": 1024**3}
# Linux is only for development and CI, and these two numbers are not measured on anything.
LINUX_WARN_PERCENT = 10.0
LINUX_CRITICAL_PERCENT = 40.0
ADVICE: dict[Pressure, str] = {
    "normal": "Memory is fine.",
    "warn": "Memory is short. Start nothing heavy: heavy steps wait until it eases.",
    "critical": "Memory is very short. Start nothing heavy and close apps: the video "
    "model is stopped.",
    "unknown": "Memory could not be read. Start one heavy step at a time.",
}
OURS = re.compile(r"pocketmagpie|watch_mlx\.py|(?:^|/)ffmpeg(?: |$)")


class ShortOfMemory(UserError): ...


class Heavy(State):
    name: str
    rss_gb: float
    cpu: float


class Health(State):
    pressure: Pressure
    swap_used_gb: float | None
    free_gb: float | None
    load_average: float | None = Field(alias="load")
    cores: int | None
    heavy: list[Heavy]
    advice: str

    @classmethod
    def unknown(cls) -> "Health":
        return cls(
            pressure="unknown",
            swap_used_gb=None,
            free_gb=None,
            load=None,
            cores=None,
            heavy=[],
            advice=ADVICE["unknown"],
        )


class Look(Protocol):
    def command(self, *args: str) -> str | None: ...

    def file(self, path: str) -> str | None: ...


class System:
    def command(self, *args: str) -> str | None:
        return printed_by(args[0], *args[1:], timeout=LOOK_TIMEOUT_SECONDS)

    def file(self, path: str) -> str | None:
        try:
            return Path(path).read_text()
        except OSError:
            return None


def _gb(size: float) -> float:
    return round(size / BYTES_PER_GB, ROUNDING_DIGITS)


def _number(found: re.Match[str] | None) -> float | None:
    return float(found[1]) if found else None


def _mac_pressure(look: Look) -> Pressure:
    printed = look.command(
        "/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"
    )
    return MAC_LEVELS.get((printed or "").strip(), "unknown")


def _mac_swap(look: Look) -> float | None:
    printed = look.command("/usr/sbin/sysctl", "-n", "vm.swapusage") or ""
    found = re.search(r"used = ([\d.]+)([KMG])", printed)
    return _gb(float(found[1]) * SWAPUSAGE_UNITS[found[2]]) if found else None


def _mac_free(look: Look) -> float | None:
    printed = look.command("/usr/bin/vm_stat") or ""
    page = _number(re.search(r"page size of (\d+) bytes", printed))
    pages = [
        _number(re.search(rf"Pages {name}:\s+(\d+)", printed))
        for name in ("free", "inactive")
    ]
    if page is None or None in pages:
        return None
    return _gb(page * sum(each or 0 for each in pages))


def _mac_load(look: Look) -> float | None:
    printed = look.command("/usr/sbin/sysctl", "-n", "vm.loadavg") or ""
    return _number(re.search(r"([\d.]+)", printed))


def _mac_cores(look: Look) -> int | None:
    printed = (look.command("/usr/sbin/sysctl", "-n", "hw.ncpu") or "").strip()
    return int(printed) if printed.isdigit() else None


def _kilobytes(meminfo: str, name: str) -> float | None:
    found = _number(re.search(rf"^{name}:\s+(\d+) kB", meminfo, re.MULTILINE))
    return None if found is None else found * BYTES_PER_KB


def _linux_pressure(look: Look) -> Pressure:
    printed = look.file("/proc/pressure/memory") or ""
    percent = _number(re.search(r"some avg10=([\d.]+)", printed))
    if percent is None:
        return "unknown"
    if percent >= LINUX_CRITICAL_PERCENT:
        return "critical"
    return "warn" if percent >= LINUX_WARN_PERCENT else "normal"


def _linux_swap(meminfo: str) -> float | None:
    total, free = _kilobytes(meminfo, "SwapTotal"), _kilobytes(meminfo, "SwapFree")
    return None if total is None or free is None else _gb(total - free)


def _linux_free(meminfo: str) -> float | None:
    available = _kilobytes(meminfo, "MemAvailable")
    return None if available is None else _gb(available)


def _linux_load(look: Look) -> float | None:
    return _number(re.match(r"([\d.]+)", look.file("/proc/loadavg") or ""))


def _heavy(look: Look) -> list[Heavy]:
    printed = look.command("/bin/ps", "-axo", "pid=,rss=,pcpu=,command=") or ""
    found = []
    for line in printed.splitlines():
        fields = line.split(None, 3)
        if len(fields) < 4 or not OURS.search(fields[3]):
            continue
        try:
            rss, cpu = float(fields[1]), float(fields[2])
        except ValueError:
            continue
        name = Path(fields[3].split(None, 1)[0]).name
        found.append((rss, Heavy(name=name, rss_gb=_gb(rss * BYTES_PER_KB), cpu=cpu)))
    return [each for _, each in sorted(found, key=lambda pair: -pair[0])[:HEAVY_LISTED]]


def read(look: Look | None = None, mac: bool | None = None) -> Health:
    look = look or System()
    mac = sys.platform == "darwin" if mac is None else mac
    try:
        if mac:
            pressure = _mac_pressure(look)
            swap, free = _mac_swap(look), _mac_free(look)
            load, cores = _mac_load(look), _mac_cores(look)
        else:
            meminfo = look.file("/proc/meminfo") or ""
            pressure, load = _linux_pressure(look), _linux_load(look)
            swap, free = _linux_swap(meminfo), _linux_free(meminfo)
            cores = os.cpu_count()
        return Health(
            pressure=pressure,
            swap_used_gb=swap,
            free_gb=free,
            load=load,
            cores=cores,
            heavy=_heavy(look),
            advice=ADVICE[pressure],
        )
    except (ValueError, KeyError, OSError):
        return Health.unknown()


recent: dict[str, tuple[float, Health]] = {}


def looked(settings: HealthSettings) -> Health:
    now = monotonic()
    if (seen := recent.get("last")) and now - seen[0] < settings.check_seconds:
        return seen[1]
    found = read()
    recent["last"] = (now, found)
    return found


def line(found: Health) -> str:
    swap = (
        f", swap {found.swap_used_gb:.1f} GB" if found.swap_used_gb is not None else ""
    )
    return f"Mac: memory {found.pressure}{swap}"


def is_short(found: Health) -> bool:
    return found.pressure in ("warn", "critical")


def _reason(found: Health, settings: HealthSettings) -> str | None:
    reasons = []
    if found.pressure in LEVELS and LEVELS.index(found.pressure) >= LEVELS.index(
        settings.wait_at
    ):
        reasons.append(f"memory {found.pressure}")
    limit = settings.swap_limit_gb
    if limit is not None and (found.swap_used_gb or 0) > limit:
        reasons.append(f"swap {found.swap_used_gb:.1f} GB used")
    return ", ".join(reasons) or None


def to_stderr(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def wait_for_room(
    kind: str,
    settings: HealthSettings,
    on_wait: Callable[[str], None] = to_stderr,
) -> None:
    started, said = monotonic(), None
    while reason := _reason(read(), settings):
        shown = f"Waiting for memory before {kind}: {reason}"
        if shown != said:
            on_wait(shown)
            said = shown
        if monotonic() - started >= settings.give_up_seconds:
            raise ShortOfMemory(SHORT_OF_MEMORY)
        sleep(settings.check_seconds)


def critical_guard(settings: HealthSettings) -> Callable[[], UserError | None]:
    last: list[float] = []

    def look() -> UserError | None:
        now = monotonic()
        if last and now - last[0] < settings.check_seconds:
            return None
        last[:] = [now]
        if read().pressure == "critical":
            return ShortOfMemory(SHORT_OF_MEMORY)
        return None

    return look
