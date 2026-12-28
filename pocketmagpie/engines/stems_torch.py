import gc
import json
import os
import sys
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch.nn import functional

RATE = 44100
# pocketmagpie/song_stems.py counts cells of half these windows: change both together.
WINDOW_SAMPLES = {"kim": 352_800, "spleeter": 524_288}
FADE_SHARE_OF_WINDOW = 0.1

# Mel-Band RoFormer "Kim": the sizes its weights were trained with. The network is written
# after melband-roformer-infer (OpenMIRLab, MIT licence).
KIM_FFT, KIM_HOP, KIM_BANDS, KIM_DEPTH, KIM_HEADS, KIM_HEAD_SIZE = (
    2048,
    441,
    60,
    6,
    8,
    64,
)

# Spleeter 4 stems, in the order of the networks in Deezer's checkpoint.
SPLEETER_STEMS = ("voice", "drums", "bass", "other")
SPLEETER_FFT, SPLEETER_HOP, SPLEETER_FRAMES, SPLEETER_BINS = 4096, 1024, 512, 1536
DOWN_CHANNELS = (16, 32, 64, 128, 256, 512)
UP_CHANNELS = (256, 128, 64, 32, 16, 1)
GROWN_CHANNELS = (512, 512, 256, 128, 64, 32)

Weights = dict[str, Any]
Network = Callable[[Any], dict[str, Any]]


def mel_edges() -> Any:
    # The Slaney mel scale: linear up to 1000 Hz, then logarithmic.
    linear_step, knee_hz = 200 / 3, 1000.0
    knee = knee_hz / linear_step
    log_step = np.log(6.4) / 27
    top = knee + np.log(RATE / 2 / knee_hz) / log_step
    mels = np.linspace(0, top, KIM_BANDS + 2)
    return np.where(
        mels < knee, mels * linear_step, knee_hz * np.exp(log_step * (mels - knee))
    )


def frequency_bands() -> list[Any]:
    edges, frequencies = mel_edges(), np.linspace(0, RATE / 2, KIM_FFT // 2 + 1)
    bands = [
        (frequencies > edges[band]) & (frequencies < edges[band + 2])
        for band in range(KIM_BANDS)
    ]
    bands[0][0] = bands[-1][-1] = True
    return [np.flatnonzero(band) for band in bands]


def root_mean_square_norm(x: Any, gain: Any) -> Any:
    return functional.normalize(x, dim=-1).mul_(x.shape[-1] ** 0.5 * gain)


def rotate_by_position(x: Any, frequencies: Any) -> Any:
    angles = torch.arange(x.shape[-2])[:, None] * frequencies
    pairs = torch.view_as_complex(x.float().unflatten(-1, (-1, 2)).contiguous())
    turned = pairs * torch.complex(angles.cos(), angles.sin())
    return torch.view_as_real(turned).flatten(-2)


def linear(weights: Weights, name: str, x: Any) -> Any:
    return functional.linear(x, weights[f"{name}.weight"], weights.get(f"{name}.bias"))


def transformer(weights: Weights, name: str, x: Any) -> Any:
    attention, feed = f"{name}0.", f"{name}1.net."
    h = root_mean_square_norm(x, weights[f"{attention}norm.gamma"])
    queries, keys, values = (
        linear(weights, f"{attention}to_qkv", h)
        .unflatten(-1, (3, KIM_HEADS, KIM_HEAD_SIZE))
        .permute(2, 0, 3, 1, 4)
    )
    turns = weights[f"{attention}rotary_embed.freqs"]
    attended = functional.scaled_dot_product_attention(
        rotate_by_position(queries, turns).to(values.dtype),
        rotate_by_position(keys, turns).to(values.dtype),
        values,
    ).transpose(1, 2)
    gates = linear(weights, f"{attention}to_gates", h).sigmoid()[..., None]
    x = x + linear(weights, f"{attention}to_out.0", (attended * gates).flatten(-2))
    h = root_mean_square_norm(x, weights[f"{feed}0.gamma"])
    widened = functional.gelu(linear(weights, f"{feed}1", h))
    return x + linear(weights, f"{feed}4", widened)


def kim_voice(weights: Weights, sound: Any) -> Any:
    window = torch.hann_window(KIM_FFT)
    spectrum = torch.stft(sound, KIM_FFT, KIM_HOP, window=window, return_complex=True)
    bands = [torch.from_numpy(band) for band in frequency_bands()]
    features = []
    for number, band in enumerate(bands):
        values = torch.view_as_real(spectrum[:, band]).permute(2, 1, 0, 3).flatten(1)
        name = f"band_split.to_features.{number}"
        normed = root_mean_square_norm(values, weights[f"{name}.0.gamma"])
        features.append(linear(weights, f"{name}.1", normed))
    x = torch.stack(features)
    for depth in range(KIM_DEPTH):
        for along_time_then_bands in (0, 1):
            name = f"layers.{depth}.{along_time_then_bands}."
            x = transformer(weights, f"{name}layers.0.", x)
            x = root_mean_square_norm(x, weights[f"{name}norm.gamma"]).transpose(0, 1)
    total = torch.zeros_like(spectrum)
    covering = torch.zeros(KIM_FFT // 2 + 1)
    for number, band in enumerate(bands):
        y = x[number]
        for layer in (0, 2, 4):
            y = linear(weights, f"mask_estimators.0.to_freqs.{number}.0.{layer}", y)
            y = y.tanh() if layer < 4 else y
        glued: Any = functional.glu(y.float(), -1)
        halves = glued.unflatten(-1, (len(band), 2, 2))
        mask = torch.view_as_complex(halves.contiguous()).permute(2, 1, 0)
        total[:, band] += mask
        covering[band] += 1
    return torch.istft(
        spectrum * total / covering[:, None], KIM_FFT, KIM_HOP, window=window
    )


def numbered(kind: str, number: int) -> str:
    return kind if number == 0 else f"{kind}_{number}"


def spleeter_shapes() -> dict[str, tuple[int, ...]]:
    shapes: dict[str, tuple[int, ...]] = {}

    def convolution(name: str, kernel: tuple[int, ...], outputs: int) -> None:
        shapes[f"{name}/bias"], shapes[f"{name}/kernel"] = (outputs,), kernel

    def normalisation(number: int, size: int) -> None:
        for part in ("beta", "gamma", "moving_mean", "moving_variance"):
            shapes[f"{numbered('batch_normalization', number)}/{part}"] = (size,)

    for stem in range(len(SPLEETER_STEMS)):
        for i, (inputs, outputs) in enumerate(
            zip((2, *DOWN_CHANNELS), DOWN_CHANNELS, strict=False)
        ):
            name = numbered("conv2d", 7 * stem + i)
            convolution(name, (5, 5, inputs, outputs), outputs)
            normalisation(12 * stem + i, outputs)
        convolution(numbered("conv2d", 7 * stem + 6), (4, 4, 1, 2), 2)
        for i, (inputs, outputs) in enumerate(
            zip(GROWN_CHANNELS, UP_CHANNELS, strict=True)
        ):
            name = numbered("conv2d_transpose", 6 * stem + i)
            convolution(name, (5, 5, outputs, inputs), outputs)
            normalisation(12 * stem + 6 + i, outputs)
    return shapes


def spleeter_weights(path: Path) -> Weights:
    # Deezer's checkpoint data is every variable as little-endian float32, in the order of
    # their names, and then 8 bytes that are not weights.
    row = np.fromfile(path, "<f4")
    shapes, weights, at = spleeter_shapes(), {}, 0
    if row.size != sum(int(np.prod(shape)) for shape in shapes.values()) + 2:
        raise ValueError("The Spleeter weights have another size than the network")
    for name, shape in sorted(shapes.items()):
        size = int(np.prod(shape))
        weights[name] = torch.from_numpy(row[at : at + size].reshape(shape).copy())
        at += size
    return weights


def unet(weights: Weights, stem: int, x: Any) -> Any:
    def normalise(number: int, y: Any) -> Any:
        name = numbered("batch_normalization", 12 * stem + number)
        return functional.batch_norm(
            y,
            weights[f"{name}/moving_mean"],
            weights[f"{name}/moving_variance"],
            weights[f"{name}/gamma"],
            weights[f"{name}/beta"],
            eps=1e-3,
        )

    def parts(kind: str, number: int) -> tuple[Any, Any]:
        name = numbered(kind, number)
        kernel = weights[f"{name}/kernel"].permute(3, 2, 0, 1).contiguous()
        return kernel, weights[f"{name}/bias"]

    skips, y = [], x
    for i in range(6):
        padded = functional.pad(y, (1, 2, 1, 2))
        y = functional.conv2d(padded, *parts("conv2d", 7 * stem + i), stride=2)
        skips.append(y)
        y = functional.elu(normalise(i, y))
    y = skips[-1]
    for i in range(6):
        if i:
            y = torch.cat([skips[5 - i], y], 1)
        kernel, bias = parts("conv2d_transpose", 6 * stem + i)
        y = functional.conv_transpose2d(y, kernel, bias, stride=2)[:, :, 1:-2, 1:-2]
        y = normalise(6 + i, functional.elu(y))
    padded = functional.pad(y, (3, 3, 3, 3))
    y = functional.conv2d(padded, *parts("conv2d", 7 * stem + 6), dilation=2)
    return torch.sigmoid(y) * x


def spleeter_stems(weights: Weights, sound: Any) -> Any:
    window = torch.hann_window(SPLEETER_FFT)
    spectrum = torch.stft(
        sound,
        SPLEETER_FFT,
        SPLEETER_HOP,
        window=window,
        return_complex=True,
        pad_mode="constant",
    )[:, :, :SPLEETER_FRAMES]
    loudness = spectrum.abs()[:, :SPLEETER_BINS].permute(0, 2, 1)[None]
    powers = [
        unet(weights, stem, loudness)[0] ** 2 for stem in range(len(SPLEETER_STEMS))
    ]
    total = sum(powers) + 1e-10
    highest_bins = SPLEETER_FFT // 2 + 1 - SPLEETER_BINS
    stems = []
    for power in powers:
        mask = (power + 1e-10 / len(SPLEETER_STEMS)) / total
        above = mask.mean(-1, keepdim=True).expand(-1, -1, highest_bins)
        mask = torch.cat([mask, above], -1).permute(0, 2, 1)
        silent = torch.zeros(2, SPLEETER_FFT // 2 + 1, 1, dtype=spectrum.dtype)
        stems.append(
            torch.istft(
                torch.cat([spectrum * mask, silent], -1),
                SPLEETER_FFT,
                SPLEETER_HOP,
                window=window,
                length=WINDOW_SAMPLES["spleeter"],
            )
        )
    return torch.stack(stems)


def load_network(model: str, weights_path: Path) -> Network:
    if model == "kim":
        kim = torch.load(weights_path, map_location="cpu", mmap=True, weights_only=True)
        return lambda sound: {"voice": kim_voice(kim, sound)}
    spleeter = spleeter_weights(weights_path)
    return lambda sound: dict(
        zip(SPLEETER_STEMS, spleeter_stems(spleeter, sound), strict=True)
    )


def window_of(sound: Any, first: int, length: int) -> Any:
    piece = np.zeros((length, 2), np.float32)
    low, high = max(first, 0), min(first + length, len(sound))
    if high > low:
        piece[low - first : high - first] = sound[low:high]
    return torch.from_numpy(piece.T.copy())


def fades(window: int) -> Any:
    ramp = round(window * FADE_SHARE_OF_WINDOW)
    envelope = np.ones(window, np.float32)
    envelope[:ramp] = np.linspace(0, 1, ramp, dtype=np.float32)
    envelope[-ramp:] = envelope[:ramp][::-1]
    return envelope


def write_cell(path: Path, samples: Any) -> None:
    partial_file = path.with_name(f".partial-{path.name}")
    partial_file.unlink(missing_ok=True)
    pairs = np.clip(np.round(samples.T * 32768), -32768, 32767).astype("<i2")
    with partial_file.open("xb") as file, wave.open(file, "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(pairs.tobytes())
    os.replace(partial_file, path)


def make_cells(sound: Any, window: int, network: Network, cells: list[Any]) -> None:
    half = window // 2
    envelope = fades(window)
    heard: dict[int, dict[str, Any]] = {}

    def output(start_cell: int) -> dict[str, Any]:
        if start_cell not in heard:
            piece = window_of(sound, start_cell * half, window)
            heard[start_cell] = {
                stem: made.numpy() for stem, made in network(piece).items()
            }
        return heard[start_cell]

    for cell in sorted(cells, key=lambda each: each["number"]):
        number = cell["number"]
        for old in [start for start in heard if start < number - 1]:
            del heard[old]
        before, after = output(number - 1), output(number)
        for stem, path in cell["files"].items():
            total = before[stem][:, half:] * envelope[half:]
            total = total + after[stem][:, :half] * envelope[:half]
            write_cell(Path(path), total / (envelope[half:] + envelope[:half]))


def split(request: Path, load: Callable[[str, Path], Network] = load_network) -> None:
    asked = json.loads(request.read_text())
    for model, window in WINDOW_SAMPLES.items():
        runs = [run for run in asked["runs"] if run["model"] == model]
        if not runs:
            continue
        network = load(model, Path(asked[model]))
        for run in runs:
            sound = np.memmap(run["sound"], np.float32, "r").reshape(-1, 2)
            make_cells(sound, window, network, run["cells"])
        del network
        gc.collect()


if __name__ == "__main__":
    with torch.inference_mode():
        split(Path(sys.argv[1]))
