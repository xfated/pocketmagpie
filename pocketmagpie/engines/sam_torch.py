# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "torch==2.15.0",
#     "torchvision==0.29.2",
#     "transformers==5.27.1",
#     "numpy",
#     "pillow",
# ]
#
# [tool.uv]
# exclude-newer = "2026-12-15T00:00:00Z"
# no-build = true
#
# # The default Linux wheels bring several GB of CUDA libraries.
# [tool.uv.sources]
# torch = [{ index = "pytorch-cpu", marker = "sys_platform == 'linux'" }]
# torchvision = [{ index = "pytorch-cpu", marker = "sys_platform == 'linux'" }]
#
# [[tool.uv.index]]
# name = "pytorch-cpu"
# url = "https://download.pytorch.org/whl/cpu"
# explicit = true
# ///
import gc
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

DOWNLOAD_PATTERNS = ["*.safetensors", "*.json"]
FIRST_EDGE = 1024
SUREST_DETECTION = 0.5


def device_and_dtype() -> tuple[str, Any]:
    import torch

    if torch.backends.mps.is_available():
        return "mps", torch.float16
    return "cpu", torch.float32


def free(device: str) -> None:
    gc.collect()
    if device == "mps":
        import torch

        torch.mps.empty_cache()


def guesses(
    folder: Path,
    picture: Any,
    points: list[list[float]],
    labels: list[int],
    device: str,
    dtype: Any,
) -> tuple[Any, Any]:
    import torch
    from transformers import Sam2Model, Sam2Processor

    model = Sam2Model.from_pretrained(folder, dtype=dtype, local_files_only=True)
    model = model.to(device).eval()
    processor = Sam2Processor.from_pretrained(folder, local_files_only=True)
    height, width = picture.shape[:2]
    with torch.inference_mode():
        inputs = processor(
            images=picture,
            input_points=[[[[x * width, y * height] for x, y in points]]],
            input_labels=[[labels]],
            return_tensors="pt",
        ).to(device)
        inputs["pixel_values"] = inputs["pixel_values"].to(dtype)
        inputs["input_points"] = inputs["input_points"].to(dtype)
        found = model(**inputs, multimask_output=True)
        masks = processor.post_process_masks(
            found.pred_masks.float(), inputs["original_sizes"]
        )[0][0]
        return masks.cpu().numpy().astype(
            bool
        ), found.iou_scores.flatten().float().cpu().numpy()


def choose(masks: Any, scores: Any, guess: str) -> Any:
    if guess == "largest":
        return masks[int(masks.reshape(len(masks), -1).sum(axis=1).argmax())]
    return masks[int(scores.argmax())]


# The model was trained on 1024 px pictures. A smaller edge is cut through its config and
# processor: on an M1, 512 px made 5 s of 30 fps about 6 times faster than 1024 px.
def with_edge(config: Any, processor: Any, edge: int) -> None:
    part = edge // 16
    config.image_size = edge
    config.prompt_encoder_config.image_size = edge
    config.vision_config.backbone_config.image_size = [edge, edge]
    config.vision_config.backbone_feature_sizes = [
        [part * 4, part * 4],
        [part * 2, part * 2],
        [part, part],
    ]
    config.memory_attention_rope_feat_sizes = [part, part]
    for each in (
        processor.image_processor,
        getattr(processor, "video_processor", None),
    ):
        if each is not None:
            each.size = {"height": edge, "width": edge}
            each.mask_size = {"height": edge // 4, "width": edge // 4}


# The session keeps every frame's outputs, so memory grew with the range: keep only what the
# model still reads.
def forget(session: Any, number: int, lookback: int) -> None:
    session.processed_frames.pop(number)
    stored = session.output_dict_per_obj[0]
    for outputs in stored.values():
        if number in outputs:
            outputs[number].pop("high_res_masks", None)
    stored["non_cond_frame_outputs"].pop(number - lookback, None)


def follow(
    folder: Path, frames: Any, count: int, seed: Any, edge: int, device: str, dtype: Any
) -> list[Any]:
    import torch
    from transformers import Sam2VideoConfig, Sam2VideoModel, Sam2VideoProcessor

    config = Sam2VideoConfig.from_pretrained(folder, local_files_only=True)
    processor = Sam2VideoProcessor.from_pretrained(folder, local_files_only=True)
    if edge != FIRST_EDGE:
        with_edge(config, processor, edge)
    model = Sam2VideoModel.from_pretrained(
        folder, config=config, dtype=dtype, local_files_only=True
    )
    model = model.to(device).eval()
    session = processor.init_video_session(inference_device=device, dtype=dtype)
    lookback = max(config.num_maskmem, config.max_object_pointers_in_encoder) - 1
    height, width = frames.shape[1:3]
    masks = []
    with torch.inference_mode():
        for number in range(count):
            inputs = processor(
                images=np.asarray(frames[number]), device=device, return_tensors="pt"
            )
            if number == 0:
                processor.add_inputs_to_inference_session(
                    inference_session=session,
                    frame_idx=0,
                    obj_ids=1,
                    input_masks=[seed],
                )
            found = model(
                inference_session=session,
                frame=inputs.pixel_values[0].to(dtype),
                frame_idx=number,
            )
            shown = processor.post_process_masks(
                [found.pred_masks], original_sizes=[[height, width]], binarize=True
            )[0]
            masks.append(np.packbits(shown[0, 0].cpu().numpy().astype(bool)))
            forget(session, number, lookback)
    return masks


def cut(request: Path, reply: Path) -> None:
    asked = json.loads(request.read_text())
    folder = Path(asked["model"])
    frames = np.load(asked["frames"], mmap_mode="r")
    count = asked["count"]
    device, dtype = device_and_dtype()
    first = np.asarray(frames[0])
    masks, scores = guesses(
        folder, first, asked["points"], asked["labels"], device, dtype
    )
    seed = choose(masks, scores, asked["guess"])
    free(device)
    follow_and_save(folder, frames, count, seed, asked["edge"], device, dtype, reply)


def follow_and_save(
    folder: Path,
    frames: Any,
    count: int,
    seed: Any,
    edge: int,
    device: str,
    dtype: Any,
    reply: Path,
) -> None:
    found = [np.packbits(seed)]
    if count > 1:
        found = follow(folder, frames, count, seed, edge, device, dtype)
    np.savez(
        reply, bits=np.stack(found), present=np.array([each.any() for each in found])
    )


def follow_from(request: Path, reply: Path) -> None:
    asked = json.loads(request.read_text())
    frames = np.load(asked["frames"], mmap_mode="r")
    device, dtype = device_and_dtype()
    seed, edge = np.load(asked["seed"]), asked["edge"]
    model = Path(asked["model"])
    follow_and_save(model, frames, asked["count"], seed, edge, device, dtype, reply)


def detect(folder: Path, frames: Any, count: int, device: str) -> list[list[Any]]:
    import torch
    from transformers import AutoImageProcessor, AutoModelForObjectDetection

    processor = AutoImageProcessor.from_pretrained(folder, local_files_only=True)
    model = AutoModelForObjectDetection.from_pretrained(folder, local_files_only=True)
    model = model.to(device).eval()
    height, width = frames.shape[1:3]

    def look(number: int) -> list[Any]:
        with torch.inference_mode():
            inputs = processor(images=np.array(frames[number]), return_tensors="pt")
            [result] = processor.post_process_object_detection(
                model(**inputs.to(device)),
                threshold=SUREST_DETECTION,
                target_sizes=[(height, width)],
            )
        return [
            {
                "kind": kind_of(model.config.id2label[label]),
                "box": inside(box, width, height),
            }
            for label, box in zip(result["labels"].tolist(), result["boxes"].tolist())
        ]

    if device != "cpu":
        return [look(number) for number in range(count)]
    # On 4 cores, 4 frames at a time with one thread each took half the time of one frame
    # with 4 threads.
    cores = torch.get_num_threads()
    torch.set_num_threads(1)
    try:
        with ThreadPoolExecutor(
            cores, initializer=torch.set_num_threads, initargs=(1,)
        ) as pool:
            return list(pool.map(look, range(count)))
    finally:
        torch.set_num_threads(cores)


# The detector's name for anything but a person can be wrong, so it is not passed on.
def kind_of(label: str) -> str:
    return "person" if label == "person" else "object"


def inside(box: list[float], width: int, height: int) -> list[float]:
    limits = (width, height, width, height)
    return [min(max(0.0, edge), limit) for edge, limit in zip(box, limits)]


def cut_boxes(
    folder: Path,
    frames: Any,
    found: list[list[Any]],
    device: str,
    dtype: Any,
) -> list[Any]:
    import torch
    from transformers import Sam2Model, Sam2Processor

    # At 512 px, parts of a person lying on a sofa were missing on many frames.
    processor = Sam2Processor.from_pretrained(folder, local_files_only=True)
    model = Sam2Model.from_pretrained(folder, dtype=dtype, local_files_only=True)
    model = model.to(device).eval()
    mattes = []
    with torch.inference_mode():
        for number, each in enumerate(found):
            # The processor raises on an empty list of boxes.
            if not each:
                continue
            inputs = processor(
                images=np.array(frames[number]),
                input_boxes=[[one["box"] for one in each]],
                return_tensors="pt",
            ).to(device)
            inputs["pixel_values"] = inputs["pixel_values"].to(dtype)
            inputs["input_boxes"] = inputs["input_boxes"].to(dtype)
            made = model(**inputs, multimask_output=False)
            masks = processor.post_process_masks(
                made.pred_masks.float(), inputs["original_sizes"]
            )[0][:, 0]
            mattes += [np.packbits(mask) for mask in masks.cpu().numpy().astype(bool)]
    return mattes


def find(request: Path, reply: Path) -> None:
    asked = json.loads(request.read_text())
    frames = np.load(asked["frames"], mmap_mode="r")
    device, _ = device_and_dtype()
    found = detect(Path(asked["detector"]), frames, asked["count"], device)
    reply.write_text(json.dumps({"frames": found}))


def boxes(request: Path, reply: Path) -> None:
    asked = json.loads(request.read_text())
    frames = np.load(asked["frames"], mmap_mode="r")
    device, dtype = device_and_dtype()
    found = detect(Path(asked["detector"]), frames, asked["count"], device)
    free(device)
    mattes = cut_boxes(Path(asked["model"]), frames, found, device, dtype)
    height, width = frames.shape[1:3]
    empty = np.empty((0, -(-height * width // 8)), np.uint8)
    np.savez(
        reply,
        bits=np.stack(mattes) if mattes else empty,
        per_frame=np.array([len(each) for each in found]),
        people=np.array(
            [one["kind"] == "person" for each in found for one in each], dtype=bool
        ),
    )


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
    if mode == "cut":
        cut(Path(request), Path(rest[0]))
    elif mode == "follow":
        follow_from(Path(request), Path(rest[0]))
    elif mode == "find":
        find(Path(request), Path(rest[0]))
    elif mode == "boxes":
        boxes(Path(request), Path(rest[0]))
    elif mode == "fetch":
        fetch(Path(request))
    else:
        raise SystemExit(f"Unknown mode {mode}.")
