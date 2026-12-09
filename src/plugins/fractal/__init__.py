"""Fractal: Julia set morph and Mandelbrot zoom, baked on the Mac, played here.

The frames are computed by scripts/bake_fractal.py (numpy, Mac only) and stored
as 8-bit index sprite sheets next to this file (frames stacked vertically):
index 0 = inside the set (black), 1..255 = smooth escape count, cyclic.
This plugin only applies a colour palette and plays the frames.

- julia:  c = 0.7885 * e^(i*a) through one full turn, so it loops seamlessly.
- mandel: zoom into a seahorse-valley spiral and back out (the sheet holds only
          the way in; playback runs it forward, then backward, ping-pong).

Options:
  --opt mode=julia|mandel          (default julia)
  --opt palette=fire|ocean|rainbow|neon  (default fire)
  --opt cycle=1|0                  (default 1) 1 = rotate the palette over time

Drawing path (one full-frame SetImage per frame, all pixel work in C):
- cycle=0: every frame is converted to RGB in setup() (julia 160, mandel 120
  frames, about 16 KB each, 2.6 MB at most), so render() is a bare SetImage
  (measured about 23 ms on the Pi at 12 fps).
- cycle=1: render() does putpalette(precomputed rotated palette) + convert("RGB")
  + SetImage on the current index frame and nothing else (measured 31.2 ms on
  the Pi with mandel at 12 fps, 0 late frames). Only entries 1..255 rotate; index 0 stays black.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Sequence

from ledpanel import palette
from ledpanel.plugin import Plugin, PluginContext

log = logging.getLogger(__name__)

HERE = os.path.dirname(os.path.abspath(__file__))
SHEETS = {"julia": "julia.png", "mandel": "mandel.png"}

# Rendered frames each animation frame is held for. Whole numbers only: at 12 fps,
# a time-based 8 fps (julia) or 10 fps (mandel) held frames for 1 or 2 renders in
# turn, an uneven rhythm. julia: 6 animation fps (26.7 s loop); mandel: 12 fps
# (20 s per zoom in and out).
HOLD = {"julia": 2, "mandel": 1}
CYCLE_STEP = 2  # palette entries per rendered frame in cycle mode (24/s, ~10.6 s per turn)

# Every palette starts near black: the bake maps the far background to index ~1,
# so most of the panel stays dark and only the fractal's edges glow.
PALETTES: Dict[str, Sequence[palette.Color]] = {
    "fire": [
        (0, 0, 0),
        (90, 0, 0),
        (220, 40, 0),
        (255, 150, 0),
        (255, 230, 110),
        (200, 60, 0),
        (70, 0, 10),
    ],
    "ocean": [
        (0, 0, 0),
        (0, 20, 90),
        (0, 90, 200),
        (0, 200, 230),
        (170, 245, 255),
        (0, 130, 160),
        (0, 20, 60),
    ],
    "rainbow": [
        (0, 0, 0),
        (120, 0, 160),
        (0, 60, 255),
        (0, 220, 200),
        (60, 255, 0),
        (255, 200, 0),
        (255, 30, 0),
        (60, 0, 30),
    ],
    "neon": [
        (0, 0, 0),
        (60, 0, 130),
        (220, 0, 180),
        (255, 80, 110),
        (255, 200, 0),
        (0, 220, 200),
        (20, 30, 120),
    ],
}


def make_palette(stops: Sequence[palette.Color]) -> bytes:
    """Black at index 0, a cyclic gradient over indices 1..255."""
    return b"\x00\x00\x00" + palette.gradient(stops)[: 255 * 3]


def rotate_colors(pal: bytes, k: int) -> bytes:
    """Rotate entries 1..255 by k (mod 255); entry 0 (black) stays put."""
    body = pal[3:]
    k = (k % 255) * 3
    return pal[:3] + body[k:] + body[:k]


def split_sheet(sheet: Any, width: int, height: int) -> List[Any]:
    """Cut a vertical sprite sheet into independent frames."""
    count = sheet.size[1] // height
    return [sheet.crop((0, i * height, width, (i + 1) * height)).copy() for i in range(count)]


def frame_order(mode: str, count: int) -> List[int]:
    """Playback sequence of one period: julia loops, mandel ping-pongs."""
    if mode == "mandel":
        return list(range(count)) + list(range(count - 2, 0, -1))
    return list(range(count))


class FractalPlugin(Plugin):
    name = "fractal"
    fps = 12.0

    def setup(self, ctx: PluginContext) -> None:
        super().setup(ctx)
        from PIL import Image

        self.mode = ctx.opt("mode", "julia")
        if self.mode not in SHEETS:
            raise ValueError(f"mode must be julia or mandel, got {self.mode!r}")
        pal_name = ctx.opt("palette", "fire")
        if pal_name not in PALETTES:
            raise ValueError(
                "palette must be one of {}, got {!r}".format(", ".join(PALETTES), pal_name)
            )
        self.cycle = ctx.opt("cycle", True, lambda v: v.lower() in ("1", "true", "yes", "on"))
        self.palette = make_palette(PALETTES[pal_name])

        sheet = Image.open(os.path.join(HERE, SHEETS[self.mode]))
        sheet.load()
        if sheet.mode != "P":
            raise ValueError(f"{SHEETS[self.mode]} must be a P image, got {sheet.mode}")
        self.frames = split_sheet(sheet, ctx.width, ctx.height)
        self.order = frame_order(self.mode, len(self.frames))
        self.hold = HOLD[self.mode]
        self.frame = 0

        if self.cycle:
            self.rotations = [rotate_colors(self.palette, k) for k in range(255)]
            self.rgb: List[Any] = []
        else:
            self.rotations = []
            self.rgb = [palette.bake_rgb_frames(f, [self.palette])[0] for f in self.frames]
        log.info(
            "fractal: mode=%s palette=%s cycle=%s, %d frames",
            self.mode,
            pal_name,
            self.cycle,
            len(self.frames),
        )

    def frame_at(self, n: int) -> int:
        """Index into self.frames shown on rendered frame n."""
        return self.order[(n // self.hold) % len(self.order)]

    @property
    def period(self) -> int:
        """Rendered frames until the animation repeats."""
        return len(self.order) * self.hold

    def render(self, canvas: Any, t: float) -> None:
        # Counted in rendered frames, not t: every animation frame is held equally long.
        self.show(canvas, self.frame)
        self.frame += 1

    def show(self, canvas: Any, n: int) -> None:
        """Draw rendered frame n."""
        i = self.frame_at(n)
        if self.cycle:
            img = self.frames[i]
            img.putpalette(self.rotations[(n * CYCLE_STEP) % 255])
            canvas.SetImage(img.convert("RGB"))
        else:
            canvas.SetImage(self.rgb[i])


PLUGIN = FractalPlugin
