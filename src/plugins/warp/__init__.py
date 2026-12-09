"""Warp: a starfield flight with hyperspace bursts, or a flight through a textured tunnel.

Options:
  --opt mode=stars|tunnel   (default stars)

- stars: 140 3D stars fly toward the viewer from the centre, brighter when near, with
  1-3 px streaks along their motion when close. Every 30 s a "hyperspace" burst ramps the
  speed up to 6x for 5 s: streaks stretch to about 10 px and turn blue-white, then calm.
  Motion is a pure function of t: depth = ZN + (z0 - S(t)) mod DEPTH, where S(t) is the
  closed-form speed integral. S grows by exactly WRAPS * DEPTH per 30 s period, so the scene
  is periodic and is baked in setup() into 360 per-frame (x, y, r, g, b) lists (demo precalc,
  as in santa3d). Each star also gets a new direction whenever it wraps (WRAPS variants per
  star), so the same rays don't repeat every few seconds.
  render() = Clear() + at most MAX_PIXELS (350) SetPixel calls: the bake merges pixels that
  overlap and, in the burst, drops the dimmest tail pixels to keep that budget.
- tunnel: per-pixel angle and inverse-distance tables are computed in setup(). A 64x64
  texture (checker of 8 sectors x 4 rings per period, one hue per ring, a bright ring edge)
  is sampled through them, shifted along the depth axis by two texture periods and rotated
  by one angular period (a quarter turn; the texture has 4-fold symmetry, so it lines up)
  over a 64-frame loop, and multiplied by a depth mask that darkens the centre.
  The 64 RGB frames (about 1 MB) are baked in setup(); render() = one SetImage.
"""

from __future__ import annotations

import logging
import math
import random
from typing import Any, Dict, List, Tuple

from ledpanel.plugin import Plugin, PluginContext

log = logging.getLogger(__name__)

MODES = ("stars", "tunnel")
FPS = 12.0

# --- stars -------------------------------------------------------------------
N_STARS = 140
DEPTH = 1.0  # depth range the stars cycle through
ZN = 0.06  # nearest depth (a star wraps back to ZN + DEPTH here)
FOCAL = 18.0  # px per unit at depth 1
PERIOD = 30.0  # seconds between hyperspace bursts (also the bake loop)
BURST_AT = 20.0  # burst start within each period
BURST_LEN = 5.0  # burst duration
BURST_GAIN = 5.0  # peak speed is (1 + BURST_GAIN) x calm speed
WRAPS = 10  # depth cycles per star per period (whole number: the loop is seamless)
CALM_SPEED = WRAPS * DEPTH / (PERIOD + BURST_GAIN * BURST_LEN / 2.0)
TRAIL = 1.0 / FPS  # a streak shows where the star was this long ago
CALM_STREAK = 3  # max streak px when calm
BURST_STREAK = 10  # max streak px at the peak of the burst
BURST_TINT = (180, 220, 255)
MAX_PIXELS = 350  # SetPixel budget per frame on the Pi
TINTS = [(255, 255, 255), (200, 220, 255), (255, 235, 200), (255, 255, 255)]

Pixel = Tuple[int, int, int, int, int]

# --- tunnel ------------------------------------------------------------------
LOOP = 64  # baked frames
TEX = 64  # texture size along depth (U) and around (A, one quarter turn)
A_FULL = 4 * TEX  # angle steps per full turn
U_SCALE = 2048.0  # U = U_SCALE / distance
U_STEP = 2  # depth steps per frame: 128 = two texture periods per loop
A_STEP = 1  # rotation steps per frame: 64 = one angular period per loop
RING_HUES = [(255, 40, 190), (130, 70, 255), (0, 200, 255), (40, 110, 255)]


def burst(t: float) -> float:
    """Burst strength 0..1 at time t (a sin^2 bump)."""
    w = (t % PERIOD) - BURST_AT
    if w <= 0.0 or w >= BURST_LEN:
        return 0.0
    return math.sin(math.pi * w / BURST_LEN) ** 2


def speed(t: float) -> float:
    return CALM_SPEED * (1.0 + BURST_GAIN * burst(t))


def travel(t: float) -> float:
    """S(t): the integral of speed() from 0 to t (closed form)."""
    n = math.floor(t / PERIOD)
    u = t - n * PERIOD
    w = u - BURST_AT
    if w <= 0.0:
        bump = 0.0
    elif w >= BURST_LEN:
        bump = BURST_LEN / 2.0
    else:
        bump = w / 2.0 - BURST_LEN / (4.0 * math.pi) * math.sin(2.0 * math.pi * w / BURST_LEN)
    return n * WRAPS * DEPTH + CALM_SPEED * (u + BURST_GAIN * bump)


class Star:
    __slots__ = ("z0", "dirs", "tint")

    def __init__(self, rng: random.Random) -> None:
        self.z0 = rng.random() * DEPTH
        self.tint = TINTS[rng.randrange(len(TINTS))]
        # one (x, y) per wrap within a period; rho >= 0.08 so no star sticks to the centre
        self.dirs: List[Tuple[float, float]] = []
        while len(self.dirs) < WRAPS:
            x, y = rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0)
            if x * x + y * y >= 0.0064:
                self.dirs.append((x, y))


def make_stars(seed: int = 7) -> List[Star]:
    rng = random.Random(seed)
    return [Star(rng) for _ in range(N_STARS)]


def star_pixels(stars: List[Star], t: float, w: int = 64, h: int = 64) -> List[Pixel]:
    """The starfield at time t as (x, y, r, g, b), merged and capped at MAX_PIXELS."""
    s = travel(t)
    b = burst(t)
    v = speed(t)
    cx, cy = w / 2.0, h / 2.0
    max_len = CALM_STREAK + (BURST_STREAK - CALM_STREAK) * b
    out: Dict[Tuple[int, int], Tuple[int, int, int]] = {}

    def put(px: float, py: float, c: Tuple[int, int, int]) -> None:
        if px < 0.0 or py < 0.0:
            return
        x, y = int(px), int(py)
        if x >= w or y >= h:
            return
        old = out.get((x, y))
        if old is None or sum(c) > sum(old):
            out[(x, y)] = c

    for st in stars:
        q = (st.z0 - s) / DEPTH
        k = math.floor(q)
        z = ZN + (q - k) * DEPTH
        x3, y3 = st.dirs[(-k) % WRAPS]  # -k grows by one each time the star wraps
        rho = math.sqrt(x3 * x3 + y3 * y3)
        d = FOCAL * rho / z  # distance of the head from the centre, px
        d_tail = FOCAL * rho / (z + v * TRAIL)
        if d_tail > cx * 1.5:
            continue
        ux, uy = x3 / rho, y3 / rho
        near = 1.0 - (z - ZN) / DEPTH
        level = 0.2 + 0.8 * min(1.0, near / 0.7) ** 1.5
        tint = st.tint
        if b > 0.0:
            tint = (
                tint[0] + (BURST_TINT[0] - tint[0]) * b,
                tint[1] + (BURST_TINT[1] - tint[1]) * b,
                tint[2] + (BURST_TINT[2] - tint[2]) * b,
            )
        head = (int(tint[0] * level), int(tint[1] * level), int(tint[2] * level))
        put(cx + ux * d, cy + uy * d, head)
        n = int(min(d - d_tail, max_len))
        for i in range(1, n + 1):
            f = level * (1.0 - i / (n + 1.0))
            dd = d - i
            put(cx + ux * dd, cy + uy * dd, (int(tint[0] * f), int(tint[1] * f), int(tint[2] * f)))

    items = [(x, y, c[0], c[1], c[2]) for (x, y), c in out.items() if c != (0, 0, 0)]
    if len(items) > MAX_PIXELS:
        items.sort(key=lambda p: p[2] + p[3] + p[4], reverse=True)
        items = items[:MAX_PIXELS]
    return items


# --- tunnel ------------------------------------------------------------------


def tunnel_tables(w: int, h: int) -> Tuple[List[int], List[int]]:
    """Per-pixel (U, A) indices: U = inverse distance (mod TEX), A = angle (full turn = A_FULL)."""
    us: List[int] = []
    angles: List[int] = []
    for y in range(h):
        dy = y - (h - 1) / 2.0
        for x in range(w):
            dx = x - (w - 1) / 2.0
            dist = math.sqrt(dx * dx + dy * dy)
            us.append(int(U_SCALE / dist) % TEX)
            angles.append(int((math.atan2(dy, dx) / (2.0 * math.pi) + 1.0) * A_FULL) % A_FULL)
    return us, angles


def tunnel_texture() -> bytes:
    """Palette indices for a TEX x TEX texture, tiled 2x2 so a shifted lookup never wraps."""
    rows = []
    for u in range(TEX):
        band = u // 16
        row = bytearray()
        for a in range(TEX):
            if u % 16 == 0:
                row.append(8 + band)  # bright ring edge
            else:
                row.append(band * 2 + ((band + a // 32) & 1))
        rows.append(bytes(row) * 2)
    return b"".join(rows) * 2


def tunnel_palette() -> bytes:
    pal = bytearray()
    for r, g, b in RING_HUES:
        pal.extend((r, g, b))
        pal.extend((r * 3 // 10, g * 3 // 10, b * 3 // 10))
    for r, g, b in RING_HUES:
        pal.extend((min(255, r + 60), min(255, g + 60), min(255, b + 60)))
    return bytes(pal) + bytes(768 - len(pal))


def tunnel_mask(w: int, h: int) -> Any:
    """Grey depth darkening: black at the centre, full brightness near the edge."""
    from PIL import Image

    vals = bytearray()
    for y in range(h):
        dy = y - (h - 1) / 2.0
        for x in range(w):
            dx = x - (w - 1) / 2.0
            f = min(1.0, max(0.0, (math.sqrt(dx * dx + dy * dy) - 3.0) / 25.0))
            vals.append(int(255 * f**1.3))
    return Image.frombytes("L", (w, h), bytes(vals)).convert("RGB")


class WarpPlugin(Plugin):
    name = "warp"
    fps = FPS

    def setup(self, ctx: PluginContext) -> None:
        super().setup(ctx)
        self.mode = ctx.opt("mode", "stars")
        if self.mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}, got {self.mode!r}")
        self.w, self.h = ctx.width, ctx.height
        if self.mode == "stars":
            self.stars = make_stars()
            n = int(round(PERIOD * FPS))
            self.frames = [star_pixels(self.stars, i / FPS, self.w, self.h) for i in range(n)]
            log.info("warp: baked %d star frames", n)
        else:
            us, angles = tunnel_tables(self.w, self.h)
            self.base = [u * 2 * TEX + (a % TEX) for u, a in zip(us, angles)]
            self.texture = tunnel_texture()
            self.palette = tunnel_palette()
            self.mask = tunnel_mask(self.w, self.h)
            self.images = [self.tunnel_frame(f) for f in range(LOOP)]
            log.info("warp: baked %d tunnel frames", LOOP)

    def tunnel_frame(self, f: int) -> Any:
        """Tunnel frame f as an RGB image (f may exceed LOOP: used to test the seam)."""
        from PIL import Image, ImageChops

        off = ((f * U_STEP) % TEX) * 2 * TEX + (f * A_STEP) % TEX
        tex = self.texture
        img = Image.frombytes("P", (self.w, self.h), bytes([tex[p + off] for p in self.base]))
        img.putpalette(self.palette)
        return ImageChops.multiply(img.convert("RGB"), self.mask)

    def render(self, canvas: Any, t: float) -> None:
        if self.mode == "tunnel":
            canvas.SetImage(self.images[int(t * FPS) % LOOP])
            return
        canvas.Clear()
        set_pixel = canvas.SetPixel
        for x, y, r, g, b in self.frames[int(t * FPS) % len(self.frames)]:
            set_pixel(x, y, r, g, b)


PLUGIN = WarpPlugin
