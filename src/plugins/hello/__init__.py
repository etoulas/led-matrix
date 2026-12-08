"""Hello world: rainbow text plus a light running around the border.

Proof of concept for the plugin contract. Options:
  --opt line1=HELLO --opt line2=WORLD --opt speed=1.0
  --opt mode=pixels|image   (default pixels)

Everything that does not change per frame is precomputed in setup():
- pixels mode: flat per-letter pixel lists; each frame is Clear() + ~370 SetPixel calls.
- image mode: one Pillow "L" mask per letter; each frame is ~20 Pillow calls plus
  one SetImage copy of all 4096 pixels. If SetImage fails, it falls back to pixels.
Measured on the Pi 1 (8 bits, 100 Hz): pixels 14.4 fps / 37 ms render, image
12.9 fps / 72 ms. This content is sparse (~9 % of pixels lit), so precomputed
SetPixel wins; full-frame content would favour SetImage. Both are kept as a reference.
"""

from __future__ import annotations

import colorsys
import logging
from typing import Any, List, Tuple

from ledpanel.plugin import Plugin, PluginContext

log = logging.getLogger(__name__)

TAIL = 8
SCALE = 2
LINE_GAP = 6

Point = Tuple[int, int]


def _hue(h: float, v: float = 1.0) -> Tuple[int, int, int]:
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, 1.0, v)
    return int(r * 255), int(g * 255), int(b * 255)


def _perimeter(w: int, h: int) -> List[Point]:
    top = [(x, 0) for x in range(w)]
    right = [(w - 1, y) for y in range(1, h)]
    bottom = [(x, h - 1) for x in range(w - 2, -1, -1)]
    left = [(0, y) for y in range(h - 2, 0, -1)]
    return top + right + bottom + left


class HelloPlugin(Plugin):
    name = "hello"
    fps = 15.0

    def setup(self, ctx: PluginContext) -> None:
        super().setup(ctx)
        font = ctx.font
        lines = [ctx.opt("line1", "HELLO"), ctx.opt("line2", "WORLD")]
        self.speed = ctx.opt("speed", 1.0, float)
        self.border = _perimeter(ctx.width, ctx.height)

        # One entry per letter: (hue offset, top-left, absolute pixel list).
        line_h = font.GLYPH_H * SCALE
        top = (ctx.height - (2 * line_h + LINE_GAP)) // 2
        step = (font.GLYPH_W + 1) * SCALE
        self.letters: List[Tuple[float, Point, List[Point]]] = []
        for row, text in enumerate(lines):
            x0 = (ctx.width - font.text_width(text, SCALE)) // 2
            y0 = top + row * (line_h + LINE_GAP)
            for i, ch in enumerate(text.upper()):
                glyph = font.GLYPHS.get(ch, font.GLYPHS["?"])
                x, y = x0 + i * step, y0
                pixels = [
                    (x + gx * SCALE + dx, y + gy * SCALE + dy)
                    for gx, gy in glyph
                    for dy in range(SCALE)
                    for dx in range(SCALE)
                    if 0 <= x + gx * SCALE + dx < ctx.width
                    and 0 <= y + gy * SCALE + dy < ctx.height
                ]
                self.letters.append(((i + row * 2) * 0.07, (x, y), pixels))

        self.mode = ctx.opt("mode", "pixels")
        if self.mode == "image":
            self._setup_image(ctx)

    def _setup_image(self, ctx: PluginContext) -> None:
        try:
            from PIL import Image
        except ImportError:
            log.warning("Pillow not available, using pixels mode")
            self.mode = "pixels"
            return
        self.frame = Image.new("RGB", (ctx.width, ctx.height))
        self.full_box = (0, 0, ctx.width, ctx.height)
        self.masks = []
        w, h = self.ctx.font.GLYPH_W * SCALE, self.ctx.font.GLYPH_H * SCALE
        for _, (x, y), pixels in self.letters:
            mask = Image.new("L", (w, h), 0)
            for px, py in pixels:
                mask.putpixel((px - x, py - y), 255)
            self.masks.append(((x, y, x + w, y + h), mask))

    def _colors(self, t: float) -> List[Tuple[int, int, int]]:
        base = t * 0.15 * self.speed
        return [_hue(base + offset) for offset, _, _ in self.letters]

    def _tail(self, t: float) -> List[Tuple[Point, Tuple[int, int, int]]]:
        n = len(self.border)
        head = int(t * 40 * self.speed) % n
        hue = t * 0.15 * self.speed + 0.5
        return [(self.border[(head - k) % n], _hue(hue, 1.0 - k / TAIL)) for k in range(TAIL)]

    def render(self, canvas: Any, t: float) -> None:
        if self.mode == "image":
            try:
                self._render_image(canvas, t)
                return
            except Exception:
                log.exception("SetImage path failed, switching to pixels mode")
                self.mode = "pixels"
        self._render_pixels(canvas, t)

    def _render_image(self, canvas: Any, t: float) -> None:
        img = self.frame
        img.paste((0, 0, 0), self.full_box)
        for color, (box, mask) in zip(self._colors(t), self.masks):
            img.paste(color, box, mask)
        put = img.putpixel
        for point, color in self._tail(t):
            put(point, color)
        canvas.SetImage(img)  # overwrites the whole canvas: no Clear() needed

    def _render_pixels(self, canvas: Any, t: float) -> None:
        canvas.Clear()
        set_pixel = canvas.SetPixel
        for (r, g, b), (_, _, pixels) in zip(self._colors(t), self.letters):
            for x, y in pixels:
                set_pixel(x, y, r, g, b)
        for (x, y), (r, g, b) in self._tail(t):
            set_pixel(x, y, r, g, b)


PLUGIN = HelloPlugin
