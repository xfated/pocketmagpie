from pathlib import Path

from pocketmagpie.state import Seconds
from pocketmagpie.tools import run_tool

PEAK_LIMIT_DECIBELS = -1.5
LOUDNESS_METER = "ebur128=metadata=1,ametadata=print:key=lavfi.r128.I:file=-"


def limiter(decibels: float = PEAK_LIMIT_DECIBELS) -> str:
    # Without `latency` the limiter delays the sound by its attack, 5 ms.
    return f"alimiter=limit={decibels}dB:level=disabled:latency=1"


def measured_loudness(
    *args: str | Path, timeout: Seconds = 60, while_working: bool = False
) -> float:
    printed = run_tool(
        "ffmpeg",
        *args,
        *("-f", "null"),
        timeout=timeout,
        while_working=while_working,
    )
    return float(printed.decode().rsplit("=", 1)[-1])
