import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from time import monotonic, sleep
from typing import Literal, NamedTuple, Protocol

from pydantic import Field

from pocketmagpie.state import Folder, HealthSettings, State, UserError, folder_settings
from pocketmagpie.tools import printed_by, stop

Pressure = Literal["normal", "warn", "critical", "unknown"]

SHORT_OF_MEMORY = "This Mac is short of memory. Fix: close apps or stop other work, then run it again."
LOOK_TIMEOUT_SECONDS = 5
HEAVY_LISTED = 5
# Activity Monitor counts a GB as 2**30 bytes, and so does vm.swapusage.
BYTES_PER_GIB = 2**30
BYTES_PER_KB = 1024
ROUNDING_DIGITS = 1
MAC_LEVELS: dict[str, Pressure] = {"1": "normal", "2": "warn", "4": "critical"}
RANK: dict[str, int] = {"normal": 0, "warn": 1, "critical": 2}
SWAPUSAGE_UNITS = {"K": 1024, "M": 1024**2, "G": 1024**3}
# Linux is only for development and CI, and these two numbers are not measured on anything.
LINUX_WARN_PERCENT = 10.0
LINUX_CRITICAL_PERCENT = 40.0
ADVICE: dict[Pressure, str] = {
    "normal": "Memory is fine.",
    "warn": "Memory is short. Start nothing heavy.",
    "critical": "Memory is very short. Close apps or stop other work.",
    "unknown": "Memory could not be read. Start one heavy step at a time.",
}
WARN_BUT_ROOM = "Memory is getting short, but work can go on."
OURS = re.compile(
    r"-m pocketmagpie\b|(?:^|/)pmag(?: |$)|(?:watch_mlx|sam_torch|say_onnx)\.py|(?:^|/)ffmpeg(?: |$)"
)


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
    room: bool = True

    @property
    def line(self) -> str:
        swap = (
            f", swap {self.swap_used_gb:.1f} GB"
            if self.swap_used_gb is not None
            else ""
        )
        return f"Mac: memory {self.pressure}{swap}"

    @property
    def short(self) -> bool:
        return self.pressure in ("warn", "critical")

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


def _gib(size: float) -> float:
    return round(size / BYTES_PER_GIB, ROUNDING_DIGITS)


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
    return _gib(float(found[1]) * SWAPUSAGE_UNITS[found[2]]) if found else None


def _mac_free(look: Look) -> float | None:
    printed = look.command("/usr/bin/vm_stat") or ""
    page = _number(re.search(r"page size of (\d+) bytes", printed))
    pages = [
        _number(re.search(rf"Pages {name}:\s+(\d+)", printed))
        for name in ("free", "inactive")
    ]
    if page is None or None in pages:
        return None
    return _gib(page * sum(each or 0 for each in pages))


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
    return None if total is None or free is None else _gib(total - free)


def _linux_free(meminfo: str) -> float | None:
    available = _kilobytes(meminfo, "MemAvailable")
    return None if available is None else _gib(available)


def _linux_load(look: Look) -> float | None:
    return _number(re.match(r"([\d.]+)", look.file("/proc/loadavg") or ""))


def _owned_pids(look: Look) -> set[str]:
    printed = look.command("/bin/ps", "-axo", "pid=,command=") or ""
    owned = set()
    for line in printed.splitlines():
        fields = line.split(None, 1)
        if len(fields) == 2 and OURS.search(fields[1]):
            owned.add(fields[0])
    return owned


def _heavy(look: Look) -> list[Heavy]:
    owned = _owned_pids(look)
    printed = look.command("/bin/ps", "-axo", "pid=,rss=,pcpu=,comm=") or ""
    found = []
    for line in printed.splitlines():
        fields = line.split(None, 3)
        if len(fields) < 4 or fields[0] not in owned:
            continue
        try:
            rss, cpu = float(fields[1]), float(fields[2])
        except ValueError:
            continue
        name = Path(fields[3].strip()).name
        found.append((rss, Heavy(name=name, rss_gb=_gib(rss * BYTES_PER_KB), cpu=cpu)))
    return [each for _, each in sorted(found, key=lambda pair: -pair[0])[:HEAVY_LISTED]]


def _mac_total(look: Look) -> int | None:
    printed = (look.command("/usr/sbin/sysctl", "-n", "hw.memsize") or "").strip()
    return int(printed) if printed.isdigit() else None


def _linux_total(look: Look) -> int | None:
    machine = _kilobytes(look.file("/proc/meminfo") or "", "MemTotal")
    # A container's limit, which /proc/meminfo does not show. It says `max` for none.
    limit = (look.file("/sys/fs/cgroup/memory.max") or "").strip()
    sizes = [machine, float(limit) if limit.isdigit() else None]
    return min((int(size) for size in sizes if size), default=None)


def total_memory(look: Look | None = None, mac: bool | None = None) -> int | None:
    look = look or System()
    mac = sys.platform == "darwin" if mac is None else mac
    return _mac_total(look) if mac else _linux_total(look)


class Light(NamedTuple):
    pressure: Pressure
    swap_used_gb: float | None


def measure(look: Look, mac: bool) -> Light:
    try:
        if mac:
            return Light(_mac_pressure(look), _mac_swap(look))
        meminfo = look.file("/proc/meminfo") or ""
        return Light(_linux_pressure(look), _linux_swap(meminfo))
    except (ValueError, KeyError, OSError):
        return Light("unknown", None)


def light() -> Light:
    return measure(System(), sys.platform == "darwin")


def read(look: Look | None = None, mac: bool | None = None) -> Health:
    look = look or System()
    mac = sys.platform == "darwin" if mac is None else mac
    try:
        pressure, swap = measure(look, mac)
        if mac:
            free, load, cores = _mac_free(look), _mac_load(look), _mac_cores(look)
        else:
            free = _linux_free(look.file("/proc/meminfo") or "")
            load, cores = _linux_load(look), os.cpu_count()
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


_last: tuple[float, Health] | None = None


def now(folder: Folder | None = None) -> Health:
    global _last
    settings = folder_settings(folder).health if folder else HealthSettings()
    moment = monotonic()
    if _last is None or moment - _last[0] >= settings.check_seconds:
        _last = (moment, read())
    found = _last[1]
    room = _reason(Light(found.pressure, found.swap_used_gb), settings) is None
    advice = WARN_BUT_ROOM if room and found.pressure == "warn" else found.advice
    return found.model_copy(update={"room": room, "advice": advice})


def _reason(found: Light, settings: HealthSettings) -> str | None:
    reasons = []
    if found.pressure in RANK and RANK[found.pressure] >= RANK[settings.wait_at]:
        reasons.append(f"memory {found.pressure}")
    limit = settings.swap_limit_gb
    if limit is not None and (found.swap_used_gb or 0) > limit:
        reasons.append(f"swap {found.swap_used_gb:.1f} GB used")
    return ", ".join(reasons) or None


def _say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def wait_for_room(
    kind: str,
    settings: HealthSettings,
    on_wait: Callable[[str], None] | None = None,
    refuse_if_ending: Callable[[], None] = lambda: None,
) -> None:
    started, said = monotonic(), None
    stopped = stop.get()
    while reason := _reason(light(), settings):
        if stopped and stopped.is_set():
            raise KeyboardInterrupt
        refuse_if_ending()
        shown = f"Waiting for memory before {kind}: {reason}"
        if shown != said:
            _say(shown)
            if on_wait:
                on_wait(shown)
            said = shown
        if monotonic() - started >= settings.give_up_seconds:
            raise ShortOfMemory(SHORT_OF_MEMORY)
        if stopped:
            stopped.wait(settings.check_seconds)
        else:
            sleep(settings.check_seconds)


def require_room(settings: HealthSettings) -> None:
    if _reason(light(), settings):
        raise ShortOfMemory(SHORT_OF_MEMORY)


def critical_guard(
    settings: HealthSettings,
) -> Callable[[], UserError | None] | None:
    if not settings.stop_at_critical:
        return None
    last: list[float] = []

    def look() -> UserError | None:
        moment = monotonic()
        if last and moment - last[0] < settings.check_seconds:
            return None
        last[:] = [moment]
        if light().pressure == "critical":
            return ShortOfMemory(SHORT_OF_MEMORY)
        return None

    return look
