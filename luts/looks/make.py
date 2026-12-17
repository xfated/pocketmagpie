from pathlib import Path

import numpy as np

POINTS_PER_COLOUR = 17
BT709 = np.array([0.2126, 0.7152, 0.0722])


def contrast(x: np.ndarray, amount: float) -> np.ndarray:
    return x + amount * (3 * x**2 - 2 * x**3 - x)


def saturation(rgb: np.ndarray, amount: float) -> np.ndarray:
    grey = (rgb @ BT709)[..., None]
    return grey + amount * (rgb - grey)


def muted_film(rgb: np.ndarray) -> np.ndarray:
    red, green, blue = np.moveaxis(rgb, -1, 0)
    blueness = np.clip(blue - np.maximum(red, green), 0, 1)
    rgb = np.stack([red, green + 0.2 * blueness, blue - 0.15 * blueness], axis=-1)
    return contrast(saturation(rgb, 0.7), 0.35)


def warm_film(rgb: np.ndarray) -> np.ndarray:
    grey = (rgb @ BT709)[..., None]
    highlights = np.array([0.03, 0.0, -0.06]) * grey**2
    shadows = np.array([-0.02, 0.0, 0.025]) * (1 - grey) ** 2
    rgb = contrast(saturation(rgb, 0.9), 0.2) + highlights + shadows
    return 0.04 + 0.94 * rgb


def main() -> None:
    steps = np.linspace(0, 1, POINTS_PER_COLOUR)
    # A cube file lists red fastest and blue slowest.
    blue, green, red = np.meshgrid(steps, steps, steps, indexing="ij")
    colours = np.stack([red, green, blue], axis=-1).reshape(-1, 3)
    for look in (muted_film, warm_film):
        rows = np.clip(look(colours), 0, 1)
        path = Path(__file__).with_name(f"{look.__name__}.cube")
        np.savetxt(
            path, rows, "%.5f", header=f"LUT_3D_SIZE {POINTS_PER_COLOUR}", comments=""
        )


if __name__ == "__main__":
    main()
