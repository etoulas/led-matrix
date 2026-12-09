"""Plasma: classic demoscene plasma, travelling sine waves plus palette cycling.

Each plasma shape is the sum of three sine waves, sin(phase_k(x, y) + speed_k * t).
setup() bakes each wave's spatial phase once, as an 8-bit "L" image (0..255 is
0..2pi, wrapping is fine). Each frame:
- `point()` maps every wave's phase image through a 256-entry sine table that is
  rotated by that wave's time phase, so the waves travel through the image;
- ImageChops.add_modulo() sums the three waves into one palette index image;
- the 256-colour palette rotates a fixed amount per frame, then convert("RGB").
All per-pixel work is in C. Every 23 s the palette crossfades to the next one
(rainbow, fire, ocean, synthwave), and every second change switches the shape.

Motion history on the panel (2026-12-09): stepping the palette by `t` at a rate
that didn't divide the fps stuttered (1-1-0 rhythm); moving 64x64 windows over a
larger layer snapped along a visible pixel grid; bilinear sub-pixel windows were
smooth but cost ~25 us each on the Mac (too much for the Pi). Travelling waves
change each pixel's value by a tiny amount per frame: smooth and cheap.

Options:
  --opt mode=palette|baked   (default palette)
  --opt motion=1|0           travelling waves in palette mode (default 1)
  --opt speed=1.5            palette rotation speed multiplier
  --opt drift=1.5            wave travel speed multiplier

- palette mode: per frame 3 point() + 2 add_modulo + putpalette + convert("RGB")
  + SetImage. Measured without motion: 34.7 ms at 12 fps, 0 late frames.
- baked mode: static shape, every (shape, palette, rotation) RGB frame is
  converted in setup() (3 x 4 x 64 = 768 images, about 12 MB), so render() is a
  bare SetImage (measured 23.3 ms). No crossfades and no motion: it is the
  SetImage baseline and the fallback.
"""

from __future__ import annotations

import logging
import math
from typing import Any, Callable, List, Tuple

from ledpanel import palette
from ledpanel.plugin import Plugin, PluginContext

log = logging.getLogger(__name__)

HOLD = 20.0  # seconds a palette is shown unchanged
FADE = 3.0  # seconds of crossfade to the next palette
SEGMENT = HOLD + FADE
FADE_STEPS = 12
ROT_PER_FRAME = 2  # palette indices per frame at speed 1 (speed 1.5: 3, 7.1 s per cycle at 12 fps)
BAKED_STEPS = 64  # baked mode: rotation positions, 4 indices apart, one per frame
BAKED_SHIFT = palette.SIZE // BAKED_STEPS
AMPLITUDE = 64  # each wave spans 0..2*AMPLITUDE palette indices
# Time phase per frame of each of a shape's three waves, in 1/256 of a turn.
# Fractional speeds give 1- and 2-index steps; one index moves a wave by well under a pixel.
WAVE_SPEEDS = (1.3, -0.9, 0.7)

PALETTES = [
    # rainbow
    [(255, 0, 0), (255, 200, 0), (0, 255, 0), (0, 200, 255), (0, 0, 255), (220, 0, 255)],
    # fire
    [(40, 0, 0), (200, 20, 0), (255, 120, 0), (255, 220, 60), (255, 120, 0), (200, 20, 0)],
    # ocean
    [(0, 10, 60), (0, 60, 160), (0, 170, 220), (120, 240, 255), (0, 170, 160), (0, 60, 120)],
    # synthwave
    [(40, 0, 90), (200, 0, 160), (255, 90, 120), (255, 170, 0), (255, 60, 160), (60, 20, 200)],
]

Phase = Callable[[float, float], float]  # radians, coordinates relative to the panel centre


def _dist(x: float, y: float) -> float:
    return math.sqrt(x * x + y * y)


SHAPES: List[Tuple[Phase, Phase, Phase]] = [
    # waves: two plane waves and rings from an off-centre point
    (
        lambda x, y: x / 7.0,
        lambda x, y: (0.5 * x + 0.87 * y) / 6.0,
        lambda x, y: _dist(x + 20.0, y + 14.0) / 5.0,
    ),
    # rings: concentric rings, a three-armed spiral, a slow vertical wave
    (
        lambda x, y: _dist(x, y) / 4.0,
        lambda x, y: 3.0 * math.atan2(y, x) + _dist(x, y) / 12.0,
        lambda x, y: y / 8.0,
    ),
    # warp: bent waves
    (
        lambda x, y: x / 5.0 + 2.0 * math.sin(y / 9.0),
        lambda x, y: y / 7.0 + 2.0 * math.cos(x / 11.0),
        lambda x, y: (x - y) / 10.0,
    ),
]


def phase_indices(phase: Phase, width: int, height: int) -> bytes:
    """Row-major phase of one wave, 0..255 for 0..2pi (wrapping)."""
    cx, cy = (width - 1) / 2.0, (height - 1) / 2.0
    k = palette.SIZE / (2.0 * math.pi)
    return bytes(
        int(phase(x - cx, y - cy) * k) % palette.SIZE for y in range(height) for x in range(width)
    )


def sine_table() -> List[int]:
    """lut[v] = sin(2pi v / 256) scaled to 0..2*AMPLITUDE."""
    return [
        int(round(AMPLITUDE * (1.0 + math.sin(2.0 * math.pi * v / palette.SIZE))))
        for v in range(palette.SIZE)
    ]


class PlasmaPlugin(Plugin):
    name = "plasma"
    fps = 12.0

    def setup(self, ctx: PluginContext) -> None:
        super().setup(ctx)
        from PIL import Image, ImageChops

        self.add_modulo = ImageChops.add_modulo
        self.mode = ctx.opt("mode", "palette")
        if self.mode not in ("palette", "baked"):
            raise ValueError(f"mode must be palette or baked, got {self.mode!r}")
        self.motion = self.mode == "palette" and ctx.opt("motion", 1, int) == 1
        self.speed = ctx.opt("speed", 1.5, float)
        self.drift = ctx.opt("drift", 1.5, float)
        self.frame = 0

        self.palettes = [palette.gradient(stops) for stops in PALETTES]
        n = len(self.palettes)
        self.fades = [
            palette.crossfade(self.palettes[i], self.palettes[(i + 1) % n], FADE_STEPS)
            for i in range(n)
        ]
        size = (ctx.width, ctx.height)
        self.waves = [
            [Image.frombytes("L", size, phase_indices(p, *size)) for p in shape] for shape in SHAPES
        ]
        lut = sine_table()
        # luts[s][v] = lut[(v + s) % 256]: the wave advanced by time phase s
        self.luts = [lut[s:] + lut[:s] for s in range(palette.SIZE)]
        self.stills = [self.index_image(i, 0) for i in range(len(SHAPES))]

        self.baked: List[List[List[Any]]] = []
        if self.mode == "baked":
            shifts = [r * BAKED_SHIFT for r in range(BAKED_STEPS)]
            for still in self.stills:
                still = still.copy()
                still.putpalette(self.palettes[0])  # "L" -> "P"
                self.baked.append(
                    [
                        palette.bake_rgb_frames(still, [palette.rotate(pal, k) for k in shifts])
                        for pal in self.palettes
                    ]
                )
            log.info("plasma: baked %d RGB frames", len(SHAPES) * n * BAKED_STEPS)

    def time_phases(self, frame: int) -> List[int]:
        return [int(frame * v * self.drift) % palette.SIZE for v in WAVE_SPEEDS]

    def index_image(self, shape: int, frame: int) -> Any:
        """Palette indices ("L") of `shape` at `frame`: the sum of its travelling waves."""
        luts = self.luts
        a, b, c = (
            wave.point(luts[s]) for wave, s in zip(self.waves[shape], self.time_phases(frame))
        )
        return self.add_modulo(self.add_modulo(a, b), c)

    def state(self, t: float):
        """(shape index, palette index, fade step or -1) at time t."""
        seg = int(t // SEGMENT)
        into = t - seg * SEGMENT
        pal = seg % len(self.palettes)
        shape = (seg // 2) % len(SHAPES)
        fade = -1
        if into >= HOLD:
            fade = min(int((into - HOLD) / FADE * FADE_STEPS), FADE_STEPS - 1)
        return shape, pal, fade

    def render(self, canvas: Any, t: float) -> None:
        frame = self.frame
        self.frame += 1
        shape, pal, fade = self.state(t)
        if self.mode == "baked":
            canvas.SetImage(self.baked[shape][pal][frame % BAKED_STEPS])
            return
        img = self.index_image(shape, frame) if self.motion else self.stills[shape].copy()
        colors = self.fades[pal][fade] if fade >= 0 else self.palettes[pal]
        shift = int(frame * ROT_PER_FRAME * self.speed)
        canvas.SetImage(palette.to_rgb(img, palette.rotate(colors, shift)))


PLUGIN = PlasmaPlugin
