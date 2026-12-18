# /// script
# requires-python = ">=3.12"
# dependencies = ["mlx-vlm==0.8.4"]
#
# [tool.uv]
# exclude-newer = "2026-12-10T00:00:00Z"
# no-build = true
# ///
import json
import sys
from pathlib import Path

DOWNLOAD_PATTERNS = ["*.safetensors", "*.json", "*.jinja", "*.txt"]


def watch(request: Path, reply: Path) -> None:
    from mlx_vlm import generate, load
    from mlx_vlm.prompt_utils import apply_chat_template
    from mlx_vlm.utils import load_config

    asked = json.loads(request.read_text())
    folder = Path(asked["model"])
    if not folder.is_dir():
        raise SystemExit(f"The model folder {folder.name} is missing.")
    model, processor = load(str(folder))
    config = load_config(folder)
    texts = []
    for job in asked["jobs"]:
        prompt = apply_chat_template(
            processor, config, job["prompt"], video=[job["video"]], fps=job["fps"]
        )
        found = generate(
            model,
            processor,
            prompt,
            video=[job["video"]],
            fps=job["fps"],
            max_tokens=job["max_tokens"],
            temperature=job["temperature"],
        )
        texts.append(found.text)
    reply.write_text(json.dumps({"texts": texts}))


def fetch(request: Path) -> None:
    from huggingface_hub import snapshot_download

    asked = json.loads(request.read_text())
    snapshot_download(
        repo_id=asked["repo"],
        revision=asked["revision"],
        local_dir=asked["folder"],
        allow_patterns=DOWNLOAD_PATTERNS,
    )


if __name__ == "__main__":
    mode, request, *rest = sys.argv[1:]
    if mode == "watch":
        watch(Path(request), Path(rest[0]))
    elif mode == "fetch":
        fetch(Path(request))
    else:
        raise SystemExit(f"Unknown mode {mode}.")
