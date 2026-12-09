"""256-colour palettes for index ("P") images: build, rotate, blend, bake.

Palette cycling keeps the per-pixel work in C: a frame is stored once as 8-bit
colour indices, and each frame only swaps the palette, then converts to RGB:

    img.putpalette(rotate(pal, k))      # 768 bytes, C speed
    canvas.SetImage(img.convert("RGB")) # 4096 pixels, C speed

If that is too slow on the Pi, bake_rgb_frames() converts every needed palette
up front, and render() is a bare SetImage.

A palette is a flat `bytes` of 768 values (r, g, b for indices 0..255).
"""

from __future__ import annotations

from typing import Any, List, Sequence, Tuple

Color = Tuple[int, int, int]

SIZE = 256


def gradient(stops: Sequence[Color], cyclic: bool = True) -> bytes:
    """Evenly spaced colour stops, linearly interpolated to 256 entries.

    cyclic=True wraps from the last stop back to the first, so a rotated
    palette has no seam.
    """
    if not stops:
        raise ValueError("need at least one colour stop")
    pts = list(stops) + [stops[0]] if cyclic else list(stops)
    if len(pts) == 1:
        return bytes(pts[0]) * SIZE
    segments = len(pts) - 1
    span = SIZE if cyclic else SIZE - 1
    out = bytearray()
    for i in range(SIZE):
        pos = i * segments / span
        seg = min(int(pos), segments - 1)
        f = pos - seg
        a, b = pts[seg], pts[seg + 1]
        out.extend(int(round(a[c] + (b[c] - a[c]) * f)) for c in range(3))
    return bytes(out)


def rotate(pal: bytes, k: int) -> bytes:
    """Index i gets the colour that index i+k had (k is taken mod 256)."""
    k = (k % SIZE) * 3
    return pal[k:] + pal[:k]


def blend(a: bytes, b: bytes, f: float) -> bytes:
    """Linear mix: f=0 gives a, f=1 gives b."""
    return bytes(int(round(x + (y - x) * f)) for x, y in zip(a, b))


def crossfade(a: bytes, b: bytes, steps: int) -> List[bytes]:
    """`steps` palettes strictly between a and b (endpoints excluded)."""
    return [blend(a, b, (i + 1) / (steps + 1)) for i in range(steps)]


def index_image(values: Sequence[int], width: int, height: int) -> Any:
    """A Pillow "P" image from row-major colour indices (0..255)."""
    from PIL import Image

    if len(values) != width * height:
        raise ValueError(f"expected {width * height} values, got {len(values)}")
    return Image.frombytes("P", (width, height), bytes(values))


def to_rgb(index_img: Any, pal: bytes) -> Any:
    """index_img with `pal` applied, as a new "RGB" image. Leaves index_img's palette changed."""
    index_img.putpalette(pal)
    return index_img.convert("RGB")


def bake_rgb_frames(index_img: Any, palettes: Sequence[bytes]) -> List[Any]:
    """One RGB image per palette (the fallback when per-frame conversion is too slow)."""
    img = index_img.copy()
    return [to_rgb(img, pal) for pal in palettes]
