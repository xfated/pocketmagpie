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
from collections.abc import Iterator
from pathlib import Path
from typing import Any

DOWNLOAD_PATTERNS = ["*.safetensors", "*.json", "*.jinja", "*.txt"]


def batches(jobs: list[dict[str, Any]], at_once: int) -> Iterator[list[int]]:
    alike: dict[tuple[Any, ...], list[int]] = {}
    for number, job in enumerate(jobs):
        shared = (job["fps"], job["max_tokens"], job["temperature"])
        alike.setdefault(shared, []).append(number)
    for numbers in alike.values():
        for first in range(0, len(numbers), at_once):
            yield numbers[first : first + at_once]


def watch(request: Path, reply: Path) -> None:
    from mlx_vlm import load
    from mlx_vlm.generate import batch_generate
    from mlx_vlm.sample_utils import make_sampler
    from mlx_vlm.structured import build_json_schema_logits_processor

    asked = json.loads(request.read_text())
    folder = Path(asked["model"])
    if not folder.is_dir():
        raise SystemExit(f"The model folder {folder.name} is missing.")
    model, processor = load(str(folder))

    def held_to(schema: dict[str, Any] | None) -> list[Any]:
        if not schema:
            return []
        return [build_json_schema_logits_processor(processor.tokenizer, schema)]

    jobs = asked["jobs"]
    texts = [""] * len(jobs)
    for numbers in batches(jobs, asked.get("at_once", 1)):
        batch = [jobs[number] for number in numbers]
        temperature = batch[0]["temperature"]
        if temperature:
            sampling = {"sampler": make_sampler(temperature)}
        else:
            sampling = {"greedy_sampling": True}
        found = batch_generate(
            model,
            processor,
            prompts=[job["prompt"] for job in batch],
            videos=[job["video"] for job in batch],
            fps=batch[0]["fps"],
            max_tokens=batch[0]["max_tokens"],
            logits_processors=[held_to(job.get("schema")) for job in batch],
            **sampling,
        )
        for number, text in zip(numbers, found.texts, strict=True):
            texts[number] = text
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
