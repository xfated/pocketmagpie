"""The model weights that PocketMagpie downloads."""

import hashlib
from pathlib import Path

import torch

BEAT_MODEL_URL = (
    "https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt"
)
BEAT_MODEL_SHA256 = "8c328b45f59d8dd3dff219253ff6a8d6482be57d0133a29140e2febbf8eb8331"


def beat_model() -> Path:
    """The beat_this weights, downloaded if missing and always verified.

    Pass this path to beat_this. Given only a model name, it downloads the file itself
    and loads it in a way that can run code hidden in the file.
    """
    path = Path(torch.hub.get_dir(), "checkpoints/beat_this-final0.ckpt")
    if path.exists():
        if hashlib.sha256(path.read_bytes()).hexdigest() == BEAT_MODEL_SHA256:
            return path
        path.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    torch.hub.download_url_to_file(
        BEAT_MODEL_URL, str(path), hash_prefix=BEAT_MODEL_SHA256
    )
    return path
