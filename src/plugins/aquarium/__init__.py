"""Aquarium: a calm pixel-art fish tank.

Deep blue water with soft light rays, a sand floor with rocks and shells, swaying seaweed,
fish swimming left and right at three depths, and bubbles rising from a spot on the floor.

Options (all optional):
  --opt fish=6        number of fish, 0..6
  --opt bubbles=5     number of bubbles, 0..8
  --opt speed=1.0     fish speed multiplier

Drawing path: one full-frame SetImage per frame.
setup() bakes the background (water gradient, rays, sand, rocks) into one RGB image, and both
tail frames of every fish in both directions as RGB sprites with an "L" mask (far fish are
pre-dimmed). Seaweed (16 sway poses per plant) and bubbles are baked together into one overlay
sprite per step of a 16 s loop (192 steps at 12/s: 3 sways, 2 bubble periods; ~2.5 MB).
render() is then background.copy() + one paste(sprite, (x, y), mask) per fish + one paste of
the overlay, all in C, then SetImage: 8 pastes, no per-pixel Python. Each Pillow paste costs
about 1 us of Python call overhead on the Mac (so ~1 ms on the Pi), which is why the three
plants and the bubbles are one overlay instead of 3 pastes and ~8 putpixels.
Mac render() without SetImage: ~12-14 us per frame. Measured on the Pi 1 at 12 fps:
41 ms render avg, 1-2 late frames per minute.

Everything is a pure function of t (positions use periodic paths), so the same t always gives
the same frame. Each fish swims a lap: in from the left, out on the right, turns off-screen,
back from the right; every lap it picks the next lane, so the tank does not look repetitive.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Tuple

from PIL import Image

from ledpanel.plugin import Plugin, PluginContext

Color = Tuple[int, int, int]
Sprite = Tuple[Any, Any]  # (RGB image, L mask)

FLOOR = 56  # first sand row (sand surface is wavy around this)
SWAY_POSES = 16
FLIP_LR: Any = getattr(Image, "FLIP_LEFT_RIGHT", 0)  # missing from the type stubs
TWO_PI = 2.0 * math.pi

# --- fish art -----------------------------------------------------------------------------
# Facing right (head on the right). "." is transparent. Two frames: tail wag.

FISH_ART: List[Dict[str, Any]] = [
    {  # orange with white bands
        "colors": {
            "o": (255, 110, 0),
            "w": (235, 235, 225),
            "e": (10, 10, 30),
            "t": (220, 70, 0),
            "f": (200, 60, 0),
        },
        "frames": [
            [
                "....ff....",
                "..oooooo..",
                "t.owooowo.",
                "ttowooowoe",
                "t.owooowoo",
                "..oooooo..",
                "....f.....",
            ],
            [
                "....ff....",
                "t.oooooo..",
                ".towooowo.",
                ".towooowoe",
                ".towooowoo",
                "t.oooooo..",
                "....f.....",
            ],
        ],
    },
    {  # small blue tetra with a red belly and a cyan stripe
        "colors": {
            "b": (40, 90, 220),
            "c": (60, 230, 255),
            "r": (230, 30, 40),
            "e": (240, 240, 240),
            "t": (40, 70, 170),
        },
        "frames": [
            [
                "..bbbb.",
                "tbcccce",
                ".brrrrb",
            ],
            [
                "t.bbbb.",
                ".bcccce",
                "tbrrrrb",
            ],
        ],
    },
    {  # tall yellow fish with dark bands
        "colors": {
            "y": (255, 210, 20),
            "k": (90, 60, 0),
            "e": (10, 10, 10),
            "t": (230, 170, 0),
        },
        "frames": [
            [
                "....y....",
                "...yyy...",
                "..ykyky..",
                "t.ykykyy.",
                "ttykykyey",
                "t.ykykyyy",
                "..ykyky..",
                "...yyy...",
                "....y....",
            ],
            [
                "....y....",
                "...yyy...",
                "t.ykyky..",
                "ttykykyy.",
                ".tykykyey",
                "ttykykyyy",
                "t.ykyky..",
                "...yyy...",
                "....y....",
            ],
        ],
    },
    {  # tiny green darter
        "colors": {"g": (60, 220, 80), "e": (240, 255, 240), "t": (30, 150, 50)},
        "frames": [
            [
                "t.gg.",
                ".ggge",
                "t.gg.",
            ],
            [
                ".tgg.",
                "tggge",
                ".tgg.",
            ],
        ],
    },
    {  # long pink fish with magenta spots
        "colors": {
            "p": (255, 110, 170),
            "m": (200, 0, 140),
            "e": (20, 0, 20),
            "t": (210, 60, 140),
            "f": (180, 40, 120),
        },
        "frames": [
            [
                "....ffff....",
                "t.pppppppp..",
                "ttpmpmpmppep",
                "t.pppppppp..",
                ".....ff.....",
            ],
            [
                "t...ffff....",
                ".tpppppppp..",
                ".tpmpmpmppep",
                ".tpppppppp..",
                "t....ff.....",
            ],
        ],
    },
    {  # silver-blue fish with a red tail
        "colors": {
            "s": (170, 200, 230),
            "d": (100, 130, 170),
            "e": (10, 10, 40),
            "t": (230, 50, 50),
        },
        "frames": [
            [
                "...ddd..",
                "t.sssss.",
                "ttsssses",
                "t.dsssss",
                "...ddd..",
            ],
            [
                "t..ddd..",
                ".tsssss.",
                ".tsssses",
                ".tdsssss",
                "t..ddd..",
            ],
        ],
    },
]

# Per fish: art index, depth (0 far, 1 mid, 2 near), speed px/s, lanes (top y), bob amplitude,
# lap phase offset (px). Far fish are dimmed and drawn behind the seaweed.
FISH_SWIM: List[Tuple[int, int, float, Tuple[int, ...], float, float]] = [
    (0, 2, 7.0, (30, 14, 38), 1.5, 0.0),
    (1, 1, 9.0, (22, 40, 10), 1.0, 60.0),
    (2, 1, 4.5, (8, 26, 18), 1.5, 25.0),
    (3, 0, 6.0, (44, 34, 16), 1.0, 110.0),
    (4, 2, 5.5, (12, 42, 24), 1.0, 90.0),
    (5, 0, 3.5, (18, 6, 36), 1.0, 40.0),
]
DEPTH_DIM = (0.45, 0.75, 1.0)

# --- seaweed: base x, height, amplitude, colours (dark, light), sway phase -----------------

PLANTS: List[Tuple[int, int, float, Color, Color, float]] = [
    (9, 30, 3.0, (0, 90, 30), (40, 170, 60), 0.0),
    (22, 18, 2.0, (60, 100, 0), (130, 170, 20), 5.0),
    (55, 25, 2.5, (0, 110, 70), (30, 190, 120), 10.0),
]
SWAY_RATE = 3.0  # poses per second: one full sway in 16 / 3 = 5.3 s

# --- bubbles ------------------------------------------------------------------------------

BUBBLE_X = 41
BUBBLE_Y = FLOOR - 1
BUBBLE_RISE = 7.0  # px/s
BUBBLE_PERIOD = 8.0  # s from the floor to the surface and gone
BUBBLE_COLOR = (150, 200, 255)
BUBBLE_RIM = (70, 120, 200)


STEP_RATE = 12.0  # overlay steps per second (matches fps)
LOOP_STEPS = 192  # 16 s: 3 sways of the seaweed and 2 bubble periods


def bubble_pixels(bubbles: List[Tuple[float, float]], t: float) -> List[Tuple[int, int, Color]]:
    """(x, y, colour) of every bubble pixel at time t."""
    out = []
    for off, ph in bubbles:
        age = (t + off) % BUBBLE_PERIOD
        y = BUBBLE_Y - int(age * BUBBLE_RISE)
        if y < 1:
            continue
        x = BUBBLE_X + int(round(math.sin(age * 3.0 + ph)))
        out.append((x, y, BUBBLE_COLOR))
        if age > 3.0:  # bubbles grow a rim as they rise
            out.append((x + 1, y, BUBBLE_RIM))
    return out


def _hash(x: int, y: int) -> float:
    """Deterministic 0..1 noise for dithering."""
    n = (x * 374761393 + y * 668265263) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    return (n & 0xFFFF) / 65535.0


def _scale(c: Color, f: float) -> Color:
    return (int(c[0] * f), int(c[1] * f), int(c[2] * f))


def _mix(a: Color, b: Color, f: float) -> Color:
    return (
        int(a[0] + (b[0] - a[0]) * f),
        int(a[1] + (b[1] - a[1]) * f),
        int(a[2] + (b[2] - a[2]) * f),
    )


def sand_top(x: int) -> int:
    return FLOOR + int(round(1.2 * math.sin(x / 7.0) + 0.8 * math.sin(x / 3.1 + 1.0)))


def make_background(width: int, height: int) -> Any:
    img = Image.new("RGB", (width, height))
    px: Any = img.load()
    top, bottom = (0, 50, 105), (0, 10, 38)
    for y in range(height):
        f = y / float(height - 1)
        base = _mix(top, bottom, f)
        for x in range(width):
            # soft slanted light rays, fading with depth
            ray = max(0.0, math.sin((x + y * 0.45) / 5.5) * math.sin((x - y * 0.2) / 13.0 + 1.3))
            k = ray * max(0.0, 1.0 - y / 48.0) * 0.6
            c = (int(base[0] + 40 * k), int(base[1] + 70 * k), int(base[2] + 80 * k))
            if y == 0:  # water surface shimmer
                c = (20, 90, 150) if _hash(x, 0) > 0.5 else (10, 70, 130)
            px[x, y] = c
    sand_a, sand_b = (120, 92, 48), (90, 66, 32)
    for x in range(width):
        st = sand_top(x)
        for y in range(st, height):
            depth = (y - st) / 8.0
            c = _mix(sand_a, sand_b, min(1.0, depth))
            n = _hash(x, y)
            if n > 0.85:
                c = _scale(c, 1.2)
            elif n < 0.15:
                c = _scale(c, 0.75)
            if y == st:
                c = _scale(c, 1.15)
            px[x, y] = (min(255, c[0]), min(255, c[1]), min(255, c[2]))
    # rocks: (cx, cy, rx, ry, colour)
    rocks = [
        (15, 58, 5, 3, (70, 72, 82)),
        (35, 59, 3, 2, (95, 85, 80)),
        (48, 58, 4, 3, (60, 66, 72)),
    ]
    for cx, cy, rx, ry, col in rocks:
        for y in range(cy - ry, cy + ry + 1):
            for x in range(cx - rx, cx + rx + 1):
                dx, dy = (x - cx) / float(rx + 0.5), (y - cy) / float(ry + 0.5)
                if dx * dx + dy * dy <= 1.0 and 0 <= x < width and 0 <= y < height:
                    shade = 1.25 - 0.45 * (dy + 1.0) / 2.0 - 0.15 * dx
                    px[x, y] = _scale(col, max(0.5, min(1.3, shade)))
    # shells and a starfish
    for x, y, col in [
        (28, 61, (230, 170, 170)),
        (29, 61, (200, 130, 140)),
        (28, 60, (240, 200, 200)),
        (60, 62, (230, 220, 200)),
        (61, 62, (190, 170, 150)),
        (4, 62, (240, 200, 200)),
    ]:
        px[x, y] = col
    for dx, dy in [(0, 0), (-1, 0), (1, 0), (0, -1), (-1, 1), (1, 1)]:
        px[44 + dx, 62 + dy] = (230, 90, 40)
    return img


def make_fish(art: Dict[str, Any], dim: float) -> List[Sprite]:
    """Both tail frames facing right, then both facing left."""
    right = []
    for rows in art["frames"]:
        w, h = len(rows[0]), len(rows)
        rgb = Image.new("RGB", (w, h))
        mask = Image.new("L", (w, h))
        for y, row in enumerate(rows):
            if len(row) != w:
                raise ValueError(f"ragged fish row {row!r}")
            for x, ch in enumerate(row):
                if ch != ".":
                    rgb.putpixel((x, y), _scale(art["colors"][ch], dim))
                    mask.putpixel((x, y), 255)
        right.append((rgb, mask))
    left = [(rgb.transpose(FLIP_LR), m.transpose(FLIP_LR)) for rgb, m in right]
    return right + left


def make_seaweed(height: int, amp: float, dark: Color, light: Color) -> Tuple[List[Sprite], int]:
    """SWAY_POSES poses of one plant; returns sprites and the x of the stem base in them."""
    pad = int(math.ceil(amp)) + 2
    w = 2 * pad + 2
    poses = []
    for p in range(SWAY_POSES):
        rgb = Image.new("RGB", (w, height))
        mask = Image.new("L", (w, height))
        phase = TWO_PI * p / SWAY_POSES
        for i in range(height):  # i = 0 at the base
            y = height - 1 - i
            u = i / float(height - 1)
            off = amp * (u**1.4) * math.sin(phase - i * 0.22)
            x = pad + int(round(off))
            col = _mix(dark, light, 0.3 + 0.6 * u)
            rgb.putpixel((x, y), col)
            mask.putpixel((x, y), 255)
            if i < height - 2:  # two pixels wide except at the tip
                rgb.putpixel((x + 1, y), _scale(col, 0.7))
                mask.putpixel((x + 1, y), 255)
            if i > 3 and i % 5 == 2:  # small leaves, alternating sides
                lx = x - 1 if (i // 5) % 2 == 0 else x + 2
                rgb.putpixel((lx, y), light)
                mask.putpixel((lx, y), 255)
                ly = y - 1
                lx2 = lx - 1 if lx < x else lx + 1
                if 0 <= lx2 < w:
                    rgb.putpixel((lx2, ly), _mix(light, dark, 0.3))
                    mask.putpixel((lx2, ly), 255)
        poses.append((rgb, mask))
    return poses, pad


class AquariumPlugin(Plugin):
    name = "aquarium"
    fps = 12.0

    def setup(self, ctx: PluginContext) -> None:
        super().setup(ctx)
        n_fish = ctx.opt("fish", len(FISH_SWIM), int)
        if not 0 <= n_fish <= len(FISH_SWIM):
            raise ValueError(f"fish must be 0..{len(FISH_SWIM)}, got {n_fish}")
        self.n_bubbles = ctx.opt("bubbles", 5, int)
        if not 0 <= self.n_bubbles <= 8:
            raise ValueError(f"bubbles must be 0..8, got {self.n_bubbles}")
        self.speed = ctx.opt("speed", 1.0, float)
        self.width, self.height = ctx.width, ctx.height
        self.background = make_background(ctx.width, ctx.height)

        # fish: (sprites, width, speed, lanes, bob, offset, lap length, bob rate, phase)
        self.back_fish: List[Tuple[Any, ...]] = []
        self.front_fish: List[Tuple[Any, ...]] = []
        for i, (art, depth, spd, lanes, bob, off) in enumerate(FISH_SWIM[:n_fish]):
            sprites = make_fish(FISH_ART[art], DEPTH_DIM[depth])
            w = sprites[0][0].size[0]
            lap = 2.0 * (ctx.width + w + 8)
            entry = (sprites, w, spd * self.speed, lanes, bob, off, lap, 0.7 + 0.13 * i, i * 1.7)
            (self.back_fish if depth == 0 else self.front_fish).append(entry)

        self.bubbles = [
            (BUBBLE_PERIOD * k / max(1, self.n_bubbles) + 0.37 * k, k * 2.1)
            for k in range(self.n_bubbles)
        ]
        self.overlays, self.overlay_pos = self._bake_overlays()

    def _bake_overlays(self) -> Tuple[List[Sprite], Tuple[int, int]]:
        """Seaweed and bubbles for every step of the 16 s loop, one sprite per step."""
        plants = []
        for bx, h, amp, dark, light, ph in PLANTS:
            poses, pad = make_seaweed(h, amp, dark, light)
            plants.append((poses, bx - pad, sand_top(bx) - h + 1, ph))
        x0 = min(min(p[1] for p in plants), BUBBLE_X - 1)
        x1 = max(max(p[1] + p[0][0][0].size[0] for p in plants), BUBBLE_X + 3)
        y0 = 1 if self.bubbles else min(p[2] for p in plants)
        y1 = max(p[2] + p[0][0][0].size[1] for p in plants)
        size = (x1 - x0, y1 - y0)
        overlays = []
        for step in range(LOOP_STEPS):
            t = step / STEP_RATE
            rgb = Image.new("RGB", size)
            mask = Image.new("L", size)
            for poses, x, y, ph in plants:
                prgb, pmask = poses[int(t * SWAY_RATE + ph) % SWAY_POSES]
                rgb.paste(prgb, (x - x0, y - y0), pmask)
                mask.paste(pmask, (x - x0, y - y0), pmask)
            for x, y, col in bubble_pixels(self.bubbles, t):
                rgb.putpixel((x - x0, y - y0), col)
                mask.putpixel((x - x0, y - y0), 255)
            overlays.append((rgb, mask))
        return overlays, (x0, y0)

    @staticmethod
    def fish_pos(fish: Tuple[Any, ...], t: float) -> Tuple[int, int, int]:
        """(x, y, sprite index) of one fish at time t."""
        _, w, spd, lanes, bob, off, lap, bob_rate, ph = fish
        d = t * spd + off
        lap_no = int(d // lap)
        p = d - lap_no * lap
        half = lap / 2.0
        if p < half:
            x = int(p) - w - 4
            idx = 0
        else:
            x = int(half - (p - half)) - w - 4
            idx = 2
        idx += int(t * (2.0 + spd * 0.3) + ph) & 1
        y = lanes[lap_no % len(lanes)] + int(round(bob * math.sin(t * bob_rate + ph)))
        return x, y, idx

    def compose(self, t: float) -> Any:
        frame = self.background.copy()
        paste = frame.paste
        fish_pos = self.fish_pos
        for fish in self.back_fish:
            x, y, idx = fish_pos(fish, t)
            rgb, mask = fish[0][idx]
            paste(rgb, (x, y), mask)
        rgb, mask = self.overlays[int(t * STEP_RATE) % LOOP_STEPS]
        paste(rgb, self.overlay_pos, mask)
        for fish in self.front_fish:
            x, y, idx = fish_pos(fish, t)
            rgb, mask = fish[0][idx]
            paste(rgb, (x, y), mask)
        return frame

    def render(self, canvas: Any, t: float) -> None:
        canvas.SetImage(self.compose(t))


PLUGIN = AquariumPlugin
