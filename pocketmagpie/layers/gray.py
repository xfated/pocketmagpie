from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from pocketmagpie.state import refuse_links, short_fingerprint
from pocketmagpie.tools import encode_gray_frames


def _drawn_once_while_the_pose_holds[P](
    poses: Sequence[P], draw: Callable[[P], np.ndarray]
) -> Iterator[bytes]:
    before: tuple[P, bytes] | None = None
    for pose in poses:
        if before is None or before[0] != pose:
            before = (pose, draw(pose).tobytes())
        yield before[1]


def cached_layer[P](
    tool: str,
    made_from: Any,
    poses: Sequence[P],
    draw: Callable[[P], np.ndarray],
    size: tuple[int, int],
    fps: float,
    cache: Path,
) -> Path:
    output = cache / f"{tool}-{short_fingerprint(made_from, 24)}.mkv"
    if output.exists():
        return output
    refuse_links(output)
    cache.mkdir(parents=True, exist_ok=True)
    encode_gray_frames(_drawn_once_while_the_pose_holds(poses, draw), size, fps, output)
    return output
