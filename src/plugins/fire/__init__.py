"""Fire: classic heat-propagation flames with rising sparks, baked as a seamless loop.

A low-resolution heat grid (32x32 plus two hidden seed rows) is simulated once in
setup(): the seed rows get fresh random heat every step, and every other cell becomes
the average of the cells below it minus a decay. The decay comes from a smooth,
vertically streaked cooling map that scrolls up with the flames (stronger near the
top), which carves the heat into tongues, plus a little noise. The sampling leans a
little to one side, and the lean changes slowly, so the flames sway. After a warm-up
the next FRAMES + SEAM steps are kept. The last SEAM frames are crossfaded into the
first SEAM frames, so frame FRAMES follows frame FRAMES - 1 without a jump.

Each heat frame is upscaled to 64x64 (bilinear, in C) and used directly as palette
indices. Sparks are single 64x64 pixels that rise from the flame tips, wobble and
cool off. They are periodic in the frame number, so they loop with the flames.

Options:
  --opt palette=ember|blue|green   flame colours (default ember)

Drawing path: the index frames are converted to RGB with the chosen palette in
setup() (palette.bake_rgb_frames), so render() is one full-frame SetImage
(about 23 ms on the Pi at 12 fps). 96 RGB frames are about 1.5 MB.
"""

from __future__ import annotations

import logging
import math
import random
from typing import Any, Dict, List, Sequence, Tuple

from ledpanel import palette
from ledpanel.plugin import Plugin, PluginContext

log = logging.getLogger(__name__)

FRAMES = 96  # loop length (8 s at 12 fps)
SEAM = 16  # frames crossfaded across the loop seam
WARMUP = 40  # simulation steps before the first kept frame
SIM_W = 32
SIM_H = 32
SEED_ROWS = 2  # hidden rows below the visible grid that get random heat
COOL_MAX = 60  # strongest cooling per row (in heat units, 0..255)
COOL_GAMMA = 2.0  # >1: mostly mild cooling with a few cold patches
SPARKS = 7  # concurrent sparks (each lives SPARK_LIFE frames)
SPARK_LIFE = 24
SEED = 1337

Color = Tuple[int, int, int]

PALETTES: Dict[str, List[Color]] = {
    # black -> deep red -> red -> orange -> yellow, white only at the very top
    "ember": [
        (0, 0, 0),
        (40, 0, 0),
        (110, 6, 0),
        (190, 25, 0),
        (240, 70, 0),
        (255, 130, 0),
        (255, 190, 20),
        (255, 230, 80),
        (255, 250, 200),
    ],
    "blue": [
        (0, 0, 0),
        (0, 0, 40),
        (0, 10, 110),
        (0, 40, 190),
        (10, 90, 240),
        (30, 150, 255),
        (80, 200, 255),
        (150, 235, 255),
        (230, 250, 255),
    ],
    "green": [
        (0, 0, 0),
        (0, 30, 0),
        (0, 80, 5),
        (10, 140, 10),
        (40, 200, 20),
        (100, 235, 30),
        (170, 250, 60),
        (220, 255, 120),
        (245, 255, 210),
    ],
}


def cooling_map(rng: random.Random, w: int, h: int) -> List[int]:
    """Smooth random cooling values (row-major w x h, 0..COOL_MAX), wrapping at the edges.

    Scrolled upward with the flames, its cold patches carve the heat into tongues.
    """
    cells = [rng.random() for _ in range(w * h)]
    # box blurs, wrapping around: 3 wide and 7 tall, so the cold patches are
    # streaks that split the flames into upright tongues
    cells = [
        sum(cells[y * w + (x + dx) % w] for dx in (-1, 0, 1)) / 3.0
        for y in range(h)
        for x in range(w)
    ]
    for _ in range(2):
        cells = [
            sum(cells[((y + dy) % h) * w + x] for dy in (-3, -2, -1, 0, 1, 2, 3)) / 7.0
            for y in range(h)
            for x in range(w)
        ]
    lo, hi = min(cells), max(cells)
    span = (hi - lo) or 1.0
    return [int(COOL_MAX * ((c - lo) / span) ** COOL_GAMMA) for c in cells]


def simulate(rng: random.Random, steps: int) -> List[List[int]]:
    """`steps` visible heat frames (row-major, SIM_W x SIM_H, values 0..255) after warm-up."""
    w, h = SIM_W, SIM_H + SEED_ROWS
    vis = SIM_H * w
    cool_h = 2 * SIM_H
    cool = cooling_map(rng, w, cool_h)
    heat = [0] * (w * h)
    frames: List[List[int]] = []
    rand = rng.random
    randint = rng.randint
    bits = rng.getrandbits
    lean = 0
    for step in range(WARMUP + steps):
        # seed rows: runs of hot cells with cooler gaps between them
        x = 0
        while x < w:
            run = randint(2, 5)
            hot = rand() < 0.7
            for xx in range(x, min(x + run, w)):
                v = randint(215, 250) if hot else randint(60, 150)
                for r in range(h - SEED_ROWS, h):
                    heat[r * w + xx] = v
            x += run
        # slowly changing lean (-1, 0 or +1 cells per row): the flames sway
        if step % 12 == 0:
            lean = rng.choice((-1, 0, 0, 1))
        new = heat[:]
        for y in range(SIM_H):
            # cooling grows with height: a solid base, ragged tips
            f = 0.3 + 0.7 * (SIM_H - 1 - y) / (SIM_H - 1)
            below = (y + 1) * w
            below2 = (y + 2) * w
            crow = ((y + step) % cool_h) * w
            for x in range(w):
                xl = x - 1 if x > 0 else 0
                xr = x + 1 if x < w - 1 else w - 1
                xs = min(max(x - lean, 0), w - 1)
                v = (heat[below + xl] + heat[below + x] + heat[below + xr] + heat[below2 + xs]) >> 2
                v -= int(cool[crow + x] * f) + bits(2)
                new[y * w + x] = v if v > 0 else 0
        heat = new
        if step >= WARMUP:
            frames.append(heat[:vis])
    return frames


def loop_frames(frames: Sequence[Sequence[int]], period: int, seam: int) -> List[List[int]]:
    """`period` frames from `period + seam` simulated ones, seamless at the wrap.

    Frame i < seam blends the overflow frame period + i (weight 1 - i/seam) into
    frame i, so frame 0 equals the natural successor of frame period - 1.
    """
    if len(frames) < period + seam:
        raise ValueError("need period + seam frames")
    out = [list(f) for f in frames[:period]]
    for i in range(seam):
        f = i / seam
        a, b = frames[period + i], frames[i]
        out[i] = [int(x + (y - x) * f + 0.5) for x, y in zip(a, b)]
    return out


def sparks(rng: random.Random, width: int, height: int) -> List[List[Tuple[int, int, int]]]:
    """Per loop frame, a list of (x, y, palette index) spark pixels at full resolution."""
    per_frame: List[List[Tuple[int, int, int]]] = [[] for _ in range(FRAMES)]
    count = SPARKS * FRAMES // SPARK_LIFE
    for _ in range(count):
        birth = rng.randrange(FRAMES)
        x0 = rng.uniform(6, width - 7)
        y0 = rng.uniform(height * 0.45, height * 0.65)
        speed = rng.uniform(0.9, 1.6)  # pixels per frame upwards
        wobble = rng.uniform(0.6, 1.8)
        phase = rng.uniform(0, 2 * math.pi)
        life = rng.randint(SPARK_LIFE - 8, SPARK_LIFE + 4)
        hot = rng.randint(200, 235)
        for age in range(life):
            x = int(round(x0 + wobble * math.sin(phase + age * 0.35)))
            y = int(round(y0 - speed * age))
            if not (0 <= x < width and 0 <= y < height):
                break
            idx = int(hot - (hot - 90) * age / life)
            per_frame[(birth + age) % FRAMES].append((x, y, idx))
    return per_frame


def index_frames(width: int, height: int, seed: int = SEED) -> List[Any]:
    """FRAMES "P" images (64x64) with heat as palette index, sparks included."""
    from PIL import Image

    bilinear = getattr(Image, "BILINEAR", 2)  # missing from the type stubs

    rng = random.Random(seed)
    heat = loop_frames(simulate(rng, FRAMES + SEAM), FRAMES, SEAM)
    spark_list = sparks(rng, width, height)
    out = []
    for i, h in enumerate(heat):
        small = Image.frombytes("L", (SIM_W, SIM_H), bytes(h))
        data = bytearray(small.resize((width, height), bilinear).tobytes())
        for x, y, idx in spark_list[i]:
            k = y * width + x
            if data[k] < idx:
                data[k] = idx
        out.append(Image.frombytes("P", (width, height), bytes(data)))
    return out


class FirePlugin(Plugin):
    name = "fire"
    fps = 12.0

    def setup(self, ctx: PluginContext) -> None:
        super().setup(ctx)
        name = ctx.opt("palette", "ember")
        if name not in PALETTES:
            raise ValueError("palette must be one of {}, got {!r}".format("|".join(PALETTES), name))
        self.palette_name = name
        pal = palette.gradient(PALETTES[name], cyclic=False)
        self.frames = [
            palette.bake_rgb_frames(img, [pal])[0] for img in index_frames(ctx.width, ctx.height)
        ]
        log.info("fire: baked %d frames (%s)", len(self.frames), name)

    def frame_index(self, t: float) -> int:
        return int(t * self.fps) % FRAMES

    def render(self, canvas: Any, t: float) -> None:
        canvas.SetImage(self.frames[self.frame_index(t)])


PLUGIN = FirePlugin
