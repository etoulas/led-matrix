"""A pelican riding a bicycle down a country road at sunset, in 3D.

The frames are raymarched on the Mac by scripts/bake_pelican.py (numpy, signed-distance
shapes, 3x3 supersampling per LED) and stored as an RGB sprite sheet next to this file
(frames stacked vertically). Live 3D is far out of reach on a Pi 1 (santa3d's much simpler
scene took 431 ms per frame), so this plugin only plays the loop back.

The loop is 192 frames (16 s at 12 fps): 8 pedal and wheel turns, the road scrolling,
the scarf flapping, and the camera swinging from a side view to a three-quarter front
view and back. Every motion runs a whole number of cycles per loop, so it repeats
without a seam.

Drawing path: one full-frame SetImage per render of a pre-cut RGB frame (about 23 ms
on the Pi, like fractal with cycle=0). Frames advance one per rendered frame, not by t,
so the motion stays even.
"""

from __future__ import annotations

import logging
import os
from typing import Any, List

from ledpanel.plugin import Plugin, PluginContext

log = logging.getLogger(__name__)

HERE = os.path.dirname(os.path.abspath(__file__))
SHEET = os.path.join(HERE, "frames.png")


class PelicanPlugin(Plugin):
    name = "pelican"
    fps = 12.0  # the loop was baked for 12 fps

    def setup(self, ctx: PluginContext) -> None:
        super().setup(ctx)
        from PIL import Image

        sheet = Image.open(SHEET)
        sheet.load()
        if sheet.mode != "RGB":
            sheet = sheet.convert("RGB")
        w, h = ctx.width, ctx.height
        if sheet.size[0] != w or sheet.size[1] % h:
            raise ValueError(
                f"frames.png is {sheet.size[0]}x{sheet.size[1]}, "
                f"needs to be {w} wide and a multiple of {h} high"
            )
        self.frames: List[Any] = [
            sheet.crop((0, i * h, w, (i + 1) * h)).copy() for i in range(sheet.size[1] // h)
        ]
        self.frame = 0
        log.info("pelican: %d frames", len(self.frames))

    def render(self, canvas: Any, t: float) -> None:
        canvas.SetImage(self.frames[self.frame % len(self.frames)])
        self.frame += 1


PLUGIN = PelicanPlugin
