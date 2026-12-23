import json
import os
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np

# BiRefNet was trained on 1024 px pictures with ImageNet's mean and spread.
EDGE = 1024
MEAN = (0.485, 0.456, 0.406)
SPREAD = (0.229, 0.224, 0.225)


def chances(model: str, picture: Any) -> Any:
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = os.cpu_count() or 1
    # The arena kept freed memory, and the peak is already about 8 GB.
    options.enable_cpu_mem_arena = False
    session = onnxruntime.InferenceSession(
        model, options, providers=["CPUExecutionProvider"]
    )
    scaled = cv2.resize(picture, (EDGE, EDGE), interpolation=cv2.INTER_LINEAR)
    pixels = (scaled.astype(np.float32) / 255 - MEAN) / SPREAD
    batch = pixels.transpose(2, 0, 1)[None].astype(np.float32)
    logits = session.run(None, {session.get_inputs()[0].name: batch})[-1][0, 0]
    return 1 / (1 + np.exp(-logits))


def largest_part(chance: Any, size: tuple[int, int]) -> Any:
    matte = cv2.resize(chance, size, interpolation=cv2.INTER_LINEAR) > 0.5
    count, labels, stats, _ = cv2.connectedComponentsWithStats(matte.astype(np.uint8))
    if count == 1:
        return matte
    return labels == 1 + int(stats[1:, cv2.CC_STAT_AREA].argmax())


def seed(request: Path, reply: Path) -> None:
    asked = json.loads(request.read_text())
    picture = np.array(np.load(asked["frames"], mmap_mode="r")[0])
    height, width = picture.shape[:2]
    np.save(reply, largest_part(chances(asked["model"], picture), (width, height)))


if __name__ == "__main__":
    seed(Path(sys.argv[1]), Path(sys.argv[2]))
