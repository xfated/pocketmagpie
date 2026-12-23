# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "kokoro-onnx==0.6.1",
#     "onnxruntime",
#     "numpy",
#     "huggingface-hub",
# ]
#
# [tool.uv]
# exclude-newer = "2026-12-15T00:00:00Z"
# no-build = true
# ///
import json
import sys
import wave
from pathlib import Path
from typing import Any

import numpy as np

STYLE_SHAPE = (-1, 1, 256)
FADE_SECONDS = 0.01
MODEL_LIST = Path(__file__).with_name("say_models.json")


def one_voice_file(folder: Path, voice: str, scratch: Path) -> Path:
    styles = np.fromfile(folder / f"voices/{voice}.bin", dtype=np.float32)
    path = scratch / "voice.npz"
    voices: dict[str, Any] = {voice: styles.reshape(STYLE_SHAPE)}
    np.savez(path, **voices)
    return path


def say(request: Path, target: Path, reply: Path) -> None:
    from kokoro_onnx import Kokoro

    asked = json.loads(request.read_text())
    folder, voice = Path(asked["model"]), asked["voice"]
    model = Kokoro(
        str(folder / "onnx/model.onnx"),
        str(one_voice_file(folder, voice, reply.parent)),
    )
    parts, lines, count, rate = [], [], 0, 0
    for sentence in asked["sentences"]:
        samples, rate = model.create(
            sentence["text"], voice=voice, speed=asked["speed"], lang=asked["lang"]
        )
        pause = np.zeros(round(sentence["pause"] * rate), np.float32)
        start = count + len(pause)
        count = start + len(samples)
        parts += [pause, samples]
        lines.append(
            {
                "start": round(start / rate, 3),
                "end": round(count / rate, 3),
                "text": sentence["text"],
            }
        )
    speech = faded_ends(np.concatenate(parts), rate)
    write_wav(target, speech, rate, asked["peak_decibels"])
    reply.write_text(json.dumps({"lines": lines}))


def faded_ends(samples: np.ndarray, rate: int) -> np.ndarray:
    count = min(round(FADE_SECONDS * rate), len(samples))
    ramp = np.linspace(0, 1, count)
    faded = samples.copy()
    faded[:count] *= ramp
    faded[len(faded) - count :] *= ramp[::-1]
    return faded


def write_wav(target: Path, samples: np.ndarray, rate: int, peak: float) -> None:
    loudest = max(float(np.abs(samples).max()), 1e-9)
    scaled = samples * (10 ** (peak / 20) / loudest)
    with wave.open(str(target), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes((scaled * 32767).astype("<i2").tobytes())


def fetch(request: Path) -> None:
    from huggingface_hub import snapshot_download

    asked = json.loads(request.read_text())
    snapshot_download(
        repo_id=asked["repo"],
        revision=asked["revision"],
        local_dir=asked["folder"],
        allow_patterns=list(json.loads(MODEL_LIST.read_text())["files"]),
    )


if __name__ == "__main__":
    mode, request, *rest = sys.argv[1:]
    if mode == "say":
        say(Path(request), Path(rest[0]), Path(rest[1]))
    elif mode == "fetch":
        fetch(Path(request))
    else:
        raise SystemExit(f"Unknown mode {mode}.")
