from pocketmagpie.transitions.base import Window, cut_frame, transition

JOIN = "concat=n=2:v=1:a=0"


def first_then_next(on: Window, before: str = "", after: str = "") -> str:
    here = cut_frame(on.frames)
    first = f"[a]trim=end_frame={here},setpts=PTS-STARTPTS{before}[x]"
    second = f"[b]trim=start_frame={here},setpts=PTS-STARTPTS{after}[y]"
    return f"{first};{second};[x][y]{JOIN}"


@transition(examples=[{}], needs_overlap=False)
def cut(on: Window) -> str:
    """The next shot starts on the next frame. The default, and the only one with no length."""
    return first_then_next(on)
