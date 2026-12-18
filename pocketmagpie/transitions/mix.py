from pocketmagpie.transitions.base import Window, transition


@transition(examples=[{}])
def mix(on: Window) -> str:
    """Blends one shot into the next, over spare footage of both. Place it with align."""
    # blend truncates to 8 bits, so +0.5 rounds instead.
    # blend counts its frames from 1, so the time is used.
    progress = f"T*{on.fps:.6f}/{on.frames - 1}"
    return f"[a][b]blend=all_expr='A*(1-{progress})+B*{progress}+0.5':shortest=1"
