import os
import sys

from pocketmagpie.state import config, config_path, tilde

# The stand-out model takes about 8 GB at its peak (on 12 real clips' first frames), beside
# the rest of pmag.
STRONG_MEMORY_GB = 14


def memory_gb() -> float:
    return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2**30


def strong_models() -> bool:
    if sys.platform == "darwin":
        return False
    chosen = config().models
    if chosen == "auto":
        return memory_gb() >= STRONG_MEMORY_GB
    return chosen == "strong"


def choice_line() -> str:
    chosen = config().models
    if chosen == "auto":
        why = (
            f"this computer has {memory_gb():.0f} GB of memory, and auto takes the "
            f"strong ones from {STRONG_MEMORY_GB} GB"
        )
    else:
        why = f'"models" is "{chosen}"'
    kind = "Strong" if strong_models() else "Light"
    return (
        f'{kind} models: {why}. To change it, set "models" to "light", "strong" or '
        f'"auto" in {tilde(config_path())}.'
    )
