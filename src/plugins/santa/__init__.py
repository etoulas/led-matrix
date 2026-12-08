"""Santa Claus and his reindeer-drawn sleigh flying across a winter night sky.

Options (all optional):
  --opt speed=20            flight speed in px/s
  --opt pause=4             seconds of empty sky between passes
  --opt reindeer=3          1..4; the leader is Rudolph (blinking red nose)
  --opt direction=alternate alternate | right | left
  --opt scene=full          full (stars, moon, hills, house) | sky (stars, moon) | none

Everything is sparse (~400 SetPixel calls per frame at most), so the default is the hello
"pixels" path: Clear() + SetPixel over coordinate lists precomputed in setup(). Sprites are
string art below, converted once (and mirrored once for right-to-left flight). Per-frame
maths is table lookups: star twinkle, trail fade and rein shapes are precomputed (per pass
for the trail). Randomness comes from a hash of the pass number, so render(t) is a pure
function of t.

Measured on the Pi 1 (8 bits, 100 Hz, 15 fps target, first 10 s incl. a pause):
- first version (sin/hash per frame): 11.4 fps, render 59 ms
- lookup tables (current):            11.7 fps, render 54 ms  -> the cost is SetPixel calls
- static scene via one SetImage():    11.8 fps, render 71 ms  -> a full 64x64 SetImage costs
  about as much as 350-400 SetPixel calls on this Pi, so it was removed again.
At 15 fps every third frame was late, so fps is 12: 11.5 fps, render 33 ms, ~2.5 % late
frames over 60 s (2026-12-09).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from ledpanel.plugin import Plugin, PluginContext

Color = Tuple[int, int, int]
Pixel = Tuple[int, int, int, int, int]  # dx, dy, r, g, b
Sprite = List[Pixel]

PALETTE: Dict[str, Color] = {
    "b": (160, 80, 20),  # reindeer brown
    "d": (100, 50, 15),  # dark brown (legs)
    "t": (190, 150, 80),  # antlers
    "n": (40, 20, 5),  # normal nose
    "N": (255, 0, 0),  # Rudolph's nose (blinks, see render)
    "w": (230, 230, 230),  # white: fur trim, beard, pompom, tail
    "r": (200, 0, 0),  # Santa's suit
    "s": (255, 170, 120),  # skin
    "k": (150, 100, 40),  # sack
    "R": (170, 0, 20),  # sleigh body
    "g": (230, 170, 0),  # gold trim and runners
}

# Facing right. '.' is transparent. Two frames: legs stretched / legs tucked.
REINDEER = (
    [
        "......t.t.",
        ".......t..",
        "......bbbn",
        "w....bb...",
        ".bbbbbb...",
        ".bbbbbb...",
        ".d....d...",
        "d......d..",
    ],
    [
        "......t.t.",
        ".......t..",
        "......bbbn",
        "w....bb...",
        ".bbbbbb...",
        ".bbbbbb...",
        "..d..d....",
        "..d..d....",
    ],
)

SLEIGH = [
    "..w.............",
    "...rr...........",
    "...rrr..........",
    "..wwww..........",
    "kk.sss..........",
    "kkkwww........g.",
    "kkkrrrr.......gg",
    "gggggggggggggRR.",
    ".RRRRRRRRRRRRR..",
    "..RRRRRRRRRRR...",
    "..g.......g....g",
    ".gggggggggggggg.",
]

GAP = 2  # px between sleigh and reindeer, and between reindeer
REIN_Y_SLEIGH = 6  # rein anchor row in the sleigh sprite (Santa's hands)
REIN_Y_DEER = 4  # rein anchor row in a reindeer sprite (chest)
TRAIL = 14  # sparkles visible behind the sleigh
TRAIL_EVERY = 0.09  # s between sparkle drops
TRAIL_LEVELS = 6  # fade steps per sparkle colour
TRAIL_FADE = TRAIL_LEVELS / (TRAIL * TRAIL_EVERY)  # fade levels per second of age
TWINKLE = [0, 1, 0, 0, 1, 0, 1, 1, 0, 0, 0, 1, 0, 1, 0, 0, 1]  # +1 = one level dimmer this frame
STAR_STEPS = 16  # twinkle table size (one sine period)
GALLOP_HZ = 6.0
GROUND_TOP = 54


def _hash(*values: int) -> float:
    """Deterministic 0..1 from integers (no random state: render(t) stays pure)."""
    n = 0x2545F491
    for v in values:
        n = ((n ^ (v & 0xFFFFFFFF)) * 0x01000193) & 0xFFFFFFFF
        n ^= n >> 13
    return (n & 0xFFFF) / 65535.0


def _sprite(rows: List[str]) -> Sprite:
    return [
        (x, y) + PALETTE[ch] for y, row in enumerate(rows) for x, ch in enumerate(row) if ch != "."
    ]


def _mirror(sprite: Sprite, width: int) -> Sprite:
    return [(width - 1 - x, y, r, g, b) for x, y, r, g, b in sprite]


def _recolor(sprite: Sprite, at: Tuple[int, int], color: Color) -> Sprite:
    return [(x, y) + color if (x, y) == at else (x, y, r, g, b) for x, y, r, g, b in sprite]


def _scale(color: Color, f: float) -> Color:
    return int(color[0] * f), int(color[1] * f), int(color[2] * f)


def _line(x0: int, y0: int, x1: int, y1: int) -> List[Tuple[int, int]]:
    """Bresenham, endpoints included."""
    points = []
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
    err = dx + dy
    while True:
        points.append((x0, y0))
        if x0 == x1 and y0 == y1:
            return points
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


class _Element:
    """One sprite in the flying group, with its offset inside the group."""

    def __init__(self, frames: List[Sprite], width: int, offset: int, phase: float) -> None:
        self.frames = frames
        self.width = width
        self.offset = offset
        self.phase = phase  # bob / gallop phase so the reindeer don't move in lockstep
        self.mirrored = [_mirror(f, width) for f in frames]  # for right-to-left flight
        self.offset_left = 0  # offset when the group is mirrored; set once the width is known


class SantaPlugin(Plugin):
    name = "santa"
    fps = 12.0

    def setup(self, ctx: PluginContext) -> None:
        super().setup(ctx)
        self.w, self.h = ctx.width, ctx.height
        self.speed = max(1.0, ctx.opt("speed", 20.0, float))
        self.pause = max(0.0, ctx.opt("pause", 4.0, float))
        self.direction = ctx.opt("direction", "alternate")
        n_deer = min(4, max(1, ctx.opt("reindeer", 3, int)))
        scene = ctx.opt("scene", "full")

        # Group layout, facing right: sleigh at the back (left), Rudolph in front.
        sleigh_w = len(SLEIGH[0])
        deer_w = len(REINDEER[0][0])
        self.elements: List[_Element] = [_Element([_sprite(SLEIGH)], sleigh_w, 0, 0.0)]
        x = sleigh_w + GAP
        for i in range(n_deer):
            frames = [_sprite(f) for f in REINDEER]
            if i == n_deer - 1:  # leader: Rudolph
                frames = [_recolor(f, (deer_w - 1, 2), PALETTE["N"]) for f in frames]
            self.elements.append(_Element(frames, deer_w, x, 0.9 * (i + 1)))
            x += deer_w + GAP
        self.group_w = x - GAP
        self.group_h = max(len(SLEIGH), len(REINDEER[0]))
        self.nose = (self.elements[-1].offset + deer_w - 1, 2)  # Rudolph's nose, group coords

        for el in self.elements:
            el.offset_left = self.group_w - el.offset - el.width

        self.travel = self.w + self.group_w
        self.pass_time = self.travel / self.speed
        self.period = self.pass_time + self.pause

        self._lines: Dict[Tuple[int, int], List[Tuple[int, int]]] = {}  # rein shapes by (dx, dy)
        self._n = -1
        self._begin_pass(0)
        self._setup_scene(scene)

    # --- static scene ---------------------------------------------------------------

    def _setup_scene(self, scene: str) -> None:
        w, h = self.w, self.h
        self.static: List[Pixel] = []
        # x, y, twinkle colours (one cycle), steps per second, start offset
        self.stars: List[Tuple[int, int, List[Color], float, float]] = []
        self.chimney: Optional[Tuple[int, int]] = None
        if scene == "none":
            return

        # Crescent moon, top right: a disc minus a shifted disc.
        mx, my, rad = w - 11, 9, 5.5
        for y in range(my - 6, my + 7):
            for x in range(mx - 6, mx + 7):
                inside = (x - mx) ** 2 + (y - my) ** 2 <= rad * rad
                shadow = (x - mx + 3) ** 2 + (y - my + 1) ** 2 <= rad * rad
                if inside and not shadow:
                    self.static.append((x, y, 230, 220, 150))
        taken = {(p[0], p[1]) for p in self.static}

        # Twinkling stars: brightness follows a sine, precomputed as a colour table.
        twinkle = []
        for i in range(STAR_STEPS):
            c = int(200 * (0.35 + 0.65 * (0.5 + 0.5 * math.sin(i * 2 * math.pi / STAR_STEPS))))
            twinkle.append((c, c, int(c * 0.9) + 20))
        sky_bottom = GROUND_TOP - 4 if scene == "full" else h
        i = 0
        while len(self.stars) < 24 and i < 500:
            x, y = int(_hash(i, 1) * w), int(_hash(i, 2) * sky_bottom)
            i += 1
            near = any((x + dx, y + dy) in taken for dx in (-1, 0, 1) for dy in (-1, 0, 1))
            if not near:
                taken.add((x, y))
                rate = (0.8 + 2.0 * _hash(i, 4)) * STAR_STEPS / (2 * math.pi)
                self.stars.append((x, y, twinkle, rate, _hash(i, 3) * STAR_STEPS))

        if scene != "full":
            return
        # Snowy hills: a bright ridge line with a dimmer row below it.
        for x in range(w):
            top = GROUND_TOP + int(round(2.2 * math.sin(x / 9.0) + 1.3 * math.sin(x / 4.0 + 1)))
            self.static.append((x, top, 200, 210, 230))
            self.static.append((x, top + 1, 70, 75, 90))
        # A little house on the hill: roof outline, walls, lit window, chimney.
        hx, hy = 10, GROUND_TOP - 6  # wall top-left
        for k in range(6):
            self.static.append((hx - 1 + k, hy - k, 200, 210, 230))  # snowy roof left
            self.static.append((hx + 10 - k, hy - k, 200, 210, 230))  # snowy roof right
        for y in range(hy + 1, hy + 7):
            self.static.append((hx, y, 120, 50, 30))
            self.static.append((hx + 9, y, 120, 50, 30))
        for x, y in ((hx + 3, hy + 2), (hx + 4, hy + 2), (hx + 3, hy + 3), (hx + 4, hy + 3)):
            self.static.append((x, y, 255, 190, 40))
        for y in range(hy - 5, hy - 1):
            self.static.append((hx + 7, y, 120, 50, 30))
        self.chimney = (hx + 7, hy - 6)

    # --- flight path ----------------------------------------------------------------

    def _begin_pass(self, n: int) -> None:
        """Per-pass values, computed once when a new pass starts (keyed on n: still pure)."""
        self._n = n
        if self.direction == "left":
            self._left = True
        elif self.direction == "right":
            self._left = False
        else:
            self._left = n % 2 == 1
        top_min, top_max = 6, GROUND_TOP - self.group_h - 8
        self._alt = top_min + _hash(n, 7) * (top_max - top_min)
        # Sparkles are dropped behind the sleigh every TRAIL_EVERY s and stay put while they
        # fade and sink. Position, jitter and colour are fixed per drop.
        self._drops: List[Tuple[int, int, List[Color]]] = []
        for j in range(int(self.pass_time / TRAIL_EVERY) + 1):
            x, y = self._position(j * TRAIL_EVERY)
            rear = x + self.group_w - 1 if self._left else x
            px = rear + int(_hash(n, j, 11) * 5) - 2
            py = int(y) + 10 + int(_hash(n, j, 12) * 5) - 2
            base = (255, 230, 140) if _hash(n, j, 13) < 0.7 else (200, 220, 255)
            levels = [_scale(base, 1.0 - k / float(TRAIL_LEVELS)) for k in range(TRAIL_LEVELS)]
            self._drops.append((px, py, levels))

    def _position(self, tp: float) -> Tuple[int, float]:
        """Group top-left at pass time tp: x (int), base y (float, before bobbing)."""
        dist = tp * self.speed
        x = self.w - dist if self._left else dist - self.group_w
        return int(round(x)), self._alt + 2.0 * math.sin(tp * 1.3)

    # --- render ---------------------------------------------------------------------

    def render(self, canvas: Any, t: float) -> None:
        canvas.Clear()
        set_pixel = canvas.SetPixel
        for x, y, r, g, b in self.static:
            set_pixel(x, y, r, g, b)
        for x, y, colors, rate, offset in self.stars:
            set_pixel(x, y, *colors[int(t * rate + offset) % STAR_STEPS])
        self._render_smoke(set_pixel, t)

        n = int(t // self.period)
        tp = t - n * self.period
        if tp > self.pass_time:
            return  # quiet sky between passes
        if n != self._n:
            self._begin_pass(n)
        self._render_trail(set_pixel, tp)
        self._render_group(set_pixel, tp, t)

    def _render_smoke(self, set_pixel: Any, t: float) -> None:
        if self.chimney is None:
            return
        cx, cy = self.chimney
        for k in range(3):
            age = (t * 0.8 + k / 3.0) % 1.0
            x = cx + int(round(math.sin(age * 5 + k) * 1.2))
            v = int(90 * (1.0 - age))
            set_pixel(x, cy - int(age * 6), v, v, v)

    def _render_group(self, set_pixel: Any, tp: float, t: float) -> None:
        gx, gy = self._position(tp)
        left = self._left
        anchors = []
        for el in self.elements:
            x0 = gx + (el.offset_left if left else el.offset)
            y0 = int(round(gy + 0.8 * math.sin(tp * 6.0 + el.phase)))
            anchors.append((x0, y0, el))
            if x0 >= self.w or x0 + el.width <= 0:
                continue  # fully off-screen
            frames = el.mirrored if left else el.frames
            for dx, dy, r, g, b in frames[int(tp * GALLOP_HZ + el.phase) % len(frames)]:
                set_pixel(x0 + dx, y0 + dy, r, g, b)

        # Rudolph's nose blinks: overdraw it dim half of the time.
        if int(t * 2.5) % 2:
            x0, y0, el = anchors[-1]
            nx = self.nose[0] - el.offset
            nx = el.width - 1 - nx if left else nx
            set_pixel(x0 + nx, y0 + self.nose[1], 90, 0, 0)

        # Gold reins from Santa's hands along the team, one segment per gap.
        r, g, b = PALETTE["g"]
        for i in range(len(anchors) - 1):
            ax, ay, a = anchors[i]
            bx, by, el = anchors[i + 1]
            ay += REIN_Y_SLEIGH if i == 0 else REIN_Y_DEER
            by += REIN_Y_DEER
            if left:
                x_from, x_to = ax - 1, bx + el.width
            else:
                x_from, x_to = ax + a.width, bx - 1
            key = (x_to - x_from, by - ay)
            line = self._lines.get(key)
            if line is None:
                line = self._lines[key] = _line(0, 0, key[0], key[1])
            for dx, dy in line:
                set_pixel(x_from + dx, ay + dy, r, g, b)

    def _render_trail(self, set_pixel: Any, tp: float) -> None:
        newest = int(tp / TRAIL_EVERY)
        frame = int(tp * 15)
        drops = self._drops
        for j in range(newest, max(-1, newest - TRAIL), -1):
            px, py, levels = drops[j]
            age = tp - j * TRAIL_EVERY
            level = int(age * TRAIL_FADE) + TWINKLE[(j * 7 + frame) % len(TWINKLE)]
            if level < TRAIL_LEVELS:
                set_pixel(px, py + int(age * age * 6), *levels[level])  # sinks as it fades


PLUGIN = SantaPlugin
