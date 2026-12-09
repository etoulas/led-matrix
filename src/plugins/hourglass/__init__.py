"""Hourglass: a falling-sand timer that really runs for the set time.

A glass with two bulbs and a narrow neck stands in a wooden frame. A few hundred
sand grains start in the top bulb and trickle through the neck so that the top bulb
is empty exactly when the time is up. The remaining time is shown as mm:ss beside
the neck. When the sand has settled, the whole picture rotates 180 degrees (the
glass is flipped; halfway through, the sand is swapped for its settled state in the
new top bulb) and the timer starts again.

Options:
  --opt minutes=25     timer length (float, e.g. 0.5 for testing)
  --opt loop=1         0: stay finished (00:00) instead of flipping and restarting
  --opt timer=1        0: hide the mm:ss text
  --opt catchup=10     max simulation steps per frame after skipped frames
                       (raise it, e.g. -x catchup=100000, for snapshots at late times)
  --opt seed=1         RNG seed for grain colours and left/right choices

Simulation: cellular falling sand on a 64x64 bytearray grid (0 empty, 255 glass or
outside, 1..8 a grain with its colour shade). A grain falls straight down, else
diagonally (random but seeded side first). Only grains that may move are kept in an
active set; a grain that moves wakes the three cells above its old place, which are
handled in the same step (a heap, bottom row first), so a column falls as one. The neck
is a gate: a grain may leave the top bulb's last row only while it has release credit,
and the credit is total grains x elapsed / duration, from real time. The simulation runs
STEPS_PER_S steps per second derived from t, at most `catchup` per frame.

Drawing path: one RGB PIL image is kept up to date incrementally (PixelAccess writes
only for grains that moved, and a 3x5 digit image pasted only when a timer digit
changes), and render() does one full-frame SetImage (~23 ms on the Pi). The flip
uses Image.rotate (C) on that image, twelve frames once per cycle.
Per-frame Python work is proportional to the moving grains. Measured on the Mac
(render() without the canvas call, 323 grains): minutes=25 mean 2.8 us (p99 21 us),
minutes=5 mean 5.3 us, minutes=0.5 mean 35 us (about 11 grains/s in flight).
"""

from __future__ import annotations

import heapq
import logging
import math
import random
from typing import Any, Dict, List, Optional, Set, Tuple

from PIL import Image

from ledpanel import font
from ledpanel.plugin import Plugin, PluginContext

log = logging.getLogger(__name__)

Color = Tuple[int, int, int]

W = H = 64
SIZE = W * H
EMPTY = 0
WALL = 255

NECK_Y = 31  # last row of the top bulb; the gate is between this row and the next
GLASS_TOP = 4  # glass outline rows 4 and 59; interior rows 5..58
DEPTH = 26  # interior rows per bulb (distance 0..26 from the neck)
MAX_HW = 20  # widest interior half-width
FILL = 0.62  # share of the top bulb filled with sand at the start

STEPS_PER_S = 20.0
FLIP_PAUSE = 1.5  # s to wait after the last grain settled
FLIP_TIME = 1.2  # s of rotation

SAND: List[Color] = [
    (236, 178, 84),
    (226, 164, 70),
    (244, 192, 102),
    (214, 150, 62),
    (250, 204, 118),
    (230, 170, 92),
    (204, 138, 56),
    (240, 186, 96),
]
GLASS = (46, 70, 96)
WOOD = (120, 66, 26)
WOOD_HI = (168, 100, 44)
WOOD_LO = (70, 36, 12)
TEXT = (150, 110, 60)

TEXT_X = 40
TEXT_Y = 29
TEXT_W = font.text_width("00:00")

NOT_GRAIN = bytes([EMPTY, WALL])  # bytes.translate(None, NOT_GRAIN) keeps only grains


def half_widths() -> List[int]:
    """Interior half-width per distance from the neck (0..DEPTH).

    A short neck tube, a funnel and a round dome. It never widens by more than one
    pixel per row away from the neck: at least as steep as the 45 degree angle of
    repose of the cellular sand, so no grain gets stuck on a ledge.
    """
    hw = [1]
    for d in range(1, DEPTH + 1):
        u = d / (DEPTH + 1.0)
        bulb = math.sin(math.pi * u) ** 0.6 * (1.0 - math.exp(-((u / 0.32) ** 2)))
        hw.append(max(1, min(hw[-1] + 1, int(round(1 + MAX_HW * bulb)))))
    return hw


def interior_rows() -> Dict[int, Tuple[int, int]]:
    """y -> (x0, x1) inclusive interior span. Symmetric under (x, y) -> (63-x, 63-y)."""
    hw = half_widths()
    rows = {}
    for d in range(DEPTH + 1):
        x0, x1 = 32 - hw[d], 31 + hw[d]
        rows[NECK_Y - d] = (x0, x1)
        rows[NECK_Y + 1 + d] = (x0, x1)
    return rows


def _shade(c: Color, f: float) -> Color:
    return (min(255, int(c[0] * f)), min(255, int(c[1] * f)), min(255, int(c[2] * f)))


def build_background(inside: bytearray) -> Image.Image:
    """Frame and glass outline, interior black."""
    img = Image.new("RGB", (W, H))
    pa: Any = img.load()
    # glass outline: non-interior cells touching the interior (8-neighbourhood)
    for y in range(GLASS_TOP, H - GLASS_TOP):
        for x in range(W):
            if inside[y * W + x]:
                continue
            near = any(
                0 <= x + dx < W and 0 <= y + dy < H and inside[(y + dy) * W + x + dx]
                for dx in (-1, 0, 1)
                for dy in (-1, 0, 1)
            )
            if near:
                pa[x, y] = GLASS
    # frame: bars top and bottom, thin posts at the sides
    for y0 in (0, H - 4):
        for y in range(y0, y0 + 4):
            for x in range(1, W - 1):
                edge = y in (y0, y0 + 3) or x in (1, W - 2)
                pa[x, y] = WOOD_LO if edge else (WOOD_HI if y == y0 + 1 else WOOD)
    for x in (3, W - 4):
        for y in range(4, H - 4):
            pa[x, y] = WOOD
    return img


def _glyph_image(ch: str) -> Image.Image:
    img = Image.new("RGB", (font.GLYPH_W, font.GLYPH_H))
    for gx, gy in font.GLYPHS[ch]:
        img.putpixel((gx, gy), TEXT)
    return img


class HourglassPlugin(Plugin):
    name = "hourglass"
    fps = 10.0

    def setup(self, ctx: PluginContext) -> None:
        super().setup(ctx)
        if (ctx.width, ctx.height) != (W, H):
            raise ValueError("hourglass needs a 64x64 panel")
        self.duration = ctx.opt("minutes", 25.0, float) * 60.0
        if self.duration <= 0:
            raise ValueError("minutes must be > 0")
        self.loop = ctx.opt("loop", 1, int) != 0
        self.show_timer = ctx.opt("timer", 1, int) != 0
        self.catchup = max(1, ctx.opt("catchup", 10, int))
        self.seed = ctx.opt("seed", 1, int)

        inside = bytearray(SIZE)
        for y, (x0, x1) in interior_rows().items():
            for x in range(x0, x1 + 1):
                inside[y * W + x] = 1
        self.walls = bytearray(EMPTY if v else WALL for v in inside)
        self.bg = build_background(inside)
        raw = self.bg.tobytes()
        self.bg_colors: List[Color] = [
            (raw[k], raw[k + 1], raw[k + 2]) for k in range(0, len(raw), 3)
        ]
        self.colors: List[Color] = [(0, 0, 0)] + SAND
        self.glyphs = {ch: _glyph_image(ch) for ch in "0123456789:"}
        top_cells = [i for i in range((NECK_Y + 1) * W) if self.walls[i] == EMPTY]
        self.fill_order: List[int] = sorted(top_cells, reverse=True)  # from the neck up
        self.reset()

    # --- state ----------------------------------------------------------------

    def reset(self) -> None:
        """Initial state: the lower part of the top bulb filled with sand."""
        self.rng = random.Random(self.seed)
        n = int(len(self.fill_order) * FILL)
        self.total = n
        self._pour(bytes(1 + self.rng.randrange(len(SAND)) for _ in range(n)))
        self.last_t = -1.0
        self.flip_from: Optional[Image.Image] = None
        self._start_cycle(0.0)

    def _pour(self, grains: bytes) -> None:
        """Fill the top bulb from the neck upwards with these grain shades, settled."""
        grid = bytearray(self.walls)
        img = self.bg.copy()
        pa: Any = img.load()
        colors = self.colors
        for i, c in zip(self.fill_order, grains):
            grid[i] = c
            pa[i % W, i // W] = colors[c]
        self.grid, self.img, self.pa = grid, img, pa
        self.text = ""

    def _start_cycle(self, t0: float) -> None:
        self.cycle_start = t0
        self.steps_done = 0
        self.released = 0
        self.top_count = self.top_grains()
        gate = NECK_Y * W
        self.active: Set[int] = {i for i in range(gate, gate + W) if 0 < self.grid[i] < WALL}
        self.done_at: Optional[float] = None

    def top_grains(self) -> int:
        return len(bytes(self.grid[: (NECK_Y + 1) * W]).translate(None, NOT_GRAIN))

    def grains(self) -> int:
        return len(bytes(self.grid).translate(None, NOT_GRAIN))

    # --- simulation -------------------------------------------------------------

    def step(self, credit: int) -> int:
        """One cellular step, bottom row first. A grain that moves wakes the cells
        above its old place, and those are handled in the same step, so a column
        falls as one. Returns how many grains passed the neck."""
        grid, pa, colors, bg = self.grid, self.pa, self.colors, self.bg_colors
        gate = NECK_Y * W
        gate_end = gate + W
        passed = 0
        nxt: Set[int] = set()
        bit = self.rng.getrandbits
        queued = self.active
        heap = [-i for i in queued]
        heapq.heapify(heap)
        while heap:
            i = -heapq.heappop(heap)
            c = grid[i]
            if c == EMPTY or c == WALL:
                continue
            if gate <= i < gate_end and passed >= credit:
                nxt.add(i)  # waiting at the neck
                continue
            j = i + W
            if grid[j] != EMPTY:
                a, b = (j - 1, j + 1) if bit(1) else (j + 1, j - 1)
                if grid[a] == EMPTY:
                    j = a
                elif grid[b] == EMPTY:
                    j = b
                else:
                    continue  # settled
            grid[j] = c
            grid[i] = EMPTY
            if gate <= i < gate_end:
                passed += 1
            pa[i % W, i // W] = bg[i]
            pa[j % W, j // W] = colors[c]
            nxt.add(j)
            for k in (i - W, i - W - 1, i - W + 1):
                if k not in queued and 0 < grid[k] < WALL:
                    queued.add(k)
                    heapq.heappush(heap, -k)
        self.active = nxt
        return passed

    def _advance(self, t: float) -> None:
        elapsed = t - self.cycle_start
        due = int(elapsed * STEPS_PER_S)
        n = min(due - self.steps_done, self.catchup)
        frac = min(1.0, elapsed / self.duration)
        target = int(self.top_count * frac)
        for _ in range(max(0, n)):
            if not self.active:
                break
            self.released += self.step(target - self.released)
        self.steps_done = max(self.steps_done, due)
        if (
            self.done_at is None
            and not self.active
            and frac >= 1.0
            and self.released >= self.top_count
        ):
            self.done_at = t

    def _draw_timer(self, remaining: float) -> None:
        secs = int(math.ceil(remaining - 1e-9))
        text = f"{min(99, secs // 60):02d}:{secs % 60:02d}"
        if text == self.text:
            return
        for k, ch in enumerate(text):
            if k >= len(self.text) or self.text[k] != ch:
                self.img.paste(self.glyphs[ch], (TEXT_X + k * (font.GLYPH_W + 1), TEXT_Y))
        self.text = text

    def _start_flip(self) -> None:
        """Turn the glass over. The turn shows the old picture rotating for the first
        half and the new one for the second half: the sand is poured straight into
        its settled place in the new top bulb, so no avalanche of hundreds of grains
        has to be simulated after the flip (that would stall a Pi 1 for seconds)."""
        old = self.img.copy()
        if self.show_timer:  # hide the text while turning
            old.paste((0, 0, 0), (TEXT_X, TEXT_Y, TEXT_X + TEXT_W, TEXT_Y + font.GLYPH_H))
        self.flip_from = old
        # grains top to bottom: the pile's tip (near the old neck) lands at the new neck
        self._pour(bytes(self.grid).translate(None, NOT_GRAIN))

    # --- frame ------------------------------------------------------------------

    def render(self, canvas: Any, t: float) -> None:
        if t < self.last_t:
            self.reset()
        self.last_t = t
        if self.done_at is not None and self.loop:
            since = t - self.done_at - FLIP_PAUSE
            if since >= FLIP_TIME:
                self.flip_from = None
                self._start_cycle(self.done_at + FLIP_PAUSE + FLIP_TIME)
            elif since >= 0:
                if self.flip_from is None:
                    self._start_flip()
                p = since / FLIP_TIME
                angle = 180.0 * p * p * (3 - 2 * p)
                if angle < 90.0 and self.flip_from is not None:
                    frame = self.flip_from.rotate(angle)  # default resample: nearest
                else:
                    frame = self.img.rotate(angle - 180.0)  # default resample: nearest
                canvas.SetImage(frame)
                return
        if self.done_at is None:
            self._advance(t)
        if self.show_timer:
            self._draw_timer(max(0.0, self.duration - (t - self.cycle_start)))
        canvas.SetImage(self.img)


PLUGIN = HourglassPlugin
