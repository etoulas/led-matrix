# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "pillow"]
# ///
"""Bake the fractal plugin's sprite sheets (Mac only, not deployed).

    uv run scripts/bake_fractal.py

Writes two "P" PNGs into src/plugins/fractal/, frames stacked vertically, 64 px wide:

- julia.png:  Julia set, c = 0.7885 * e^(i*a) with a going through one full turn.
              Frame k uses a = 2*pi*k/N, so the frame after the last one is frame 0.
- mandel.png: zoom into a Mandelbrot spiral (in-part only; the player plays it
              forward, then backward).

Pixel values are palette indices: 0 = inside the set (black), 1..255 = smooth
(fractional) escape count, wrapped cyclically. The plugin supplies the colours.
Each pixel is supersampled SS x SS; samples are combined by circular mean of the
index (the palette is cyclic, so 250 and 5 average to ~0, not 127).
Output is deterministic: same code, same bytes.
"""

from __future__ import annotations

import math
import os

import numpy as np
from PIL import Image

SIZE = 64
SS = 3  # supersampling per axis
OUT_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "src", "plugins", "fractal"
)

JULIA_FRAMES = 160
JULIA_R = 0.7885
JULIA_SPAN = 3.0  # width of the view in the complex plane
JULIA_ITER = 160
JULIA_DENSITY = 7.0  # palette indices per escape iteration

MANDEL_FRAMES = 120
MANDEL_CENTER = (-0.743643887037151, 0.131825904205330)  # seahorse valley spiral
MANDEL_SPAN_START = 3.2
MANDEL_SPAN_END = 3.2e-5
MANDEL_DENSITY = 40.0  # palette indices per unit of log2(smooth count)


def grid(cx: float, cy: float, span: float) -> np.ndarray:
    n = SIZE * SS
    step = span / n
    coords = (np.arange(n) - (n - 1) / 2.0) * step
    xs = cx + coords
    ys = cy - coords  # y up
    return xs[None, :] + 1j * ys[:, None]


def iterate(z: np.ndarray, c: np.ndarray | complex, max_iter: int) -> np.ndarray:
    """Smooth escape count per sample, NaN where the orbit never escaped."""
    z = z.copy()
    c = np.broadcast_to(c, z.shape).copy()
    nu = np.full(z.shape, np.nan)
    alive = np.ones(z.shape, dtype=bool)
    bailout = 256.0  # large bailout makes the smooth count accurate
    for n in range(max_iter):
        za = z[alive]
        za = za * za + c[alive]
        z[alive] = za
        esc = np.abs(za) > bailout
        if esc.any():
            idx = np.flatnonzero(alive)[esc]
            zz = np.abs(z.flat[idx])
            nu.flat[idx] = n + 1 - np.log2(np.log2(zz))
            alive.flat[idx] = False
        if not alive.any():
            break
    return nu


def to_indices(phase: np.ndarray) -> np.ndarray:
    """phase: palette position per sample (float, any range), NaN = inside.

    Returns SIZE x SIZE uint8 indices via circular mean over each SS x SS block.
    """
    inside = np.isnan(phase)
    ang = np.where(inside, 0.0, phase) * (2 * math.pi / 255.0)
    cs = np.where(inside, 0.0, np.cos(ang))
    sn = np.where(inside, 0.0, np.sin(ang))

    def block(a: np.ndarray) -> np.ndarray:
        return a.reshape(SIZE, SS, SIZE, SS).sum(axis=(1, 3))

    out_count = block((~inside).astype(float))
    mean = np.arctan2(block(sn), block(cs)) % (2 * math.pi)
    idx = 1 + np.floor(mean / (2 * math.pi) * 255.0).astype(int) % 255
    # A pixel is black when most of its samples are inside the set.
    idx[out_count < (SS * SS) / 2.0] = 0
    return idx.astype(np.uint8)


def anchor(v: np.ndarray) -> np.ndarray:
    """Shift so the fastest-escaping samples (the far background) sit at 0, the dark
    start of every palette. Uses a low percentile so a few outliers don't matter."""
    out = v[~np.isnan(v)]
    if out.size == 0:
        return v
    return np.maximum(v - np.percentile(out, 1.0), 0.0)


def julia_frame(k: int) -> np.ndarray:
    a = 2 * math.pi * k / JULIA_FRAMES
    c = complex(JULIA_R * math.cos(a), JULIA_R * math.sin(a))
    nu = iterate(grid(0.0, 0.0, JULIA_SPAN), c, JULIA_ITER)
    return to_indices(anchor(nu) * JULIA_DENSITY)


def mandel_frame(k: int) -> np.ndarray:
    f = k / (MANDEL_FRAMES - 1)
    span = MANDEL_SPAN_START * (MANDEL_SPAN_END / MANDEL_SPAN_START) ** f
    zoom = MANDEL_SPAN_START / span
    max_iter = int(200 + 120 * math.log10(zoom))
    c = grid(MANDEL_CENTER[0], MANDEL_CENTER[1], span)
    nu = iterate(np.zeros_like(c), c, max_iter)
    # log2 of the count keeps bands similar in width as counts grow with zoom.
    return to_indices(anchor(np.log2(1.0 + anchor(nu))) * MANDEL_DENSITY)


def save_sheet(name: str, frames: list[np.ndarray]) -> None:
    sheet = np.concatenate(frames, axis=0)
    img = Image.frombytes("P", (sheet.shape[1], sheet.shape[0]), sheet.tobytes())
    # Grey ramp so the sheet is viewable; the plugin replaces it.
    img.putpalette(bytes(v for i in range(256) for v in (i, i, i)))
    path = os.path.join(OUT_DIR, name)
    img.save(path, optimize=True)
    print(f"{path}: {len(frames)} frames, {os.path.getsize(path)} bytes")


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    save_sheet("julia.png", [julia_frame(k) for k in range(JULIA_FRAMES)])
    save_sheet("mandel.png", [mandel_frame(k) for k in range(MANDEL_FRAMES)])


if __name__ == "__main__":
    main()
