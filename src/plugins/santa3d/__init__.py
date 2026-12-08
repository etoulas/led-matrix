"""Santa's sleigh and reindeer as a 3D dot-vector object, demo scene style.

The team flies an elliptical orbit in front of the camera: it swoops past close and large,
then banks away and shrinks into the distance, so it is seen from the side, front and back.
Around it: 3D snowfall, stars, a shaded moon, a perspective dot floor and a rainbow sine
scroller.

Options (all optional):
  --opt speed=20            average flight speed in world units/s (1 unit ~ 1 px at mid distance)
  --opt reindeer=3          1..7; Rudolph leads alone, the others run in pairs
  --opt scene=full          full (stars, moon, snow, floor) | sky (no floor) | none
  --opt text="HO HO HO"     scroller text (Ä Ö Ü work); text= (empty) turns the scroller off

How it fits a Pi 1: precalc, like a real demo.
Rendering the 3D scene live took 431 ms per frame on the Pi (2.3 of 12 fps, 2026-12-09), even
with culling and z-buffering per mask group; on the Mac the same code took 0.3 ms.
So every time-dependent part (orbit, gallop, bobbing, snowfall, twinkle, nose
blink) is tuned to repeat exactly after one orbit, and setup() renders that loop once into
per-frame pixel lists (96 frames = 8 s at the defaults; setup runs before the matrix exists, so
the refresh thread doesn't compete yet). render() then only does Clear() + one SetPixel per
lit pixel (~420 on average) plus the live scroller.
Measured on the Pi with the first, 16 s orbit (192 frames, ~340 px): baking took 11.2 s
(0.1 s on the Mac), then 11.9 of 12 fps, render 25.7 ms, 1 late frame in 10 s (2026-12-09).
Current 8 s orbit (96 frames, ~420 px incl. scroller): baking 5.9 s, then 12.0 of 12 fps,
render 32.4 ms, 2 late frames in 60 s (2026-12-09).

The 3D engine itself, used while baking:
- Models are voxel point lists built from boxes. Each point carries the set of box faces it
  lies on (its "mask"); a box shows at most one face per axis, so for each of the 8 view
  cases the visible points are pre-merged into <= 8 groups (back-face culling for free).
- Per frame and element, one 3x4 matrix (element orientation x camera) is built, and the
  lighting is worked out per group, not per point.
- A flat z-buffer keeps the nearest colour per pixel, so each lit pixel is stored once.
- Everything is a pure function of t: snow and stars come from a hash, not random state.
"""

from __future__ import annotations

import colorsys
import logging
import math
import time
from typing import Any, Dict, List, Optional, Tuple

from ledpanel import font
from ledpanel.plugin import Plugin, PluginContext

Color = Tuple[int, int, int]
Vec = Tuple[float, float, float]
Point = Tuple[int, int, int, int]  # x (forward), y (up), z (side), colour index

# --- colours ---------------------------------------------------------------------------

COLORS: List[Color] = [
    (180, 0, 25),  # sleigh body
    (240, 175, 0),  # gold: trim, runners, reins
    (220, 0, 0),  # Santa's suit
    (235, 235, 235),  # white: fur, beard, tail
    (255, 165, 115),  # skin
    (150, 95, 35),  # sack
    (165, 85, 25),  # reindeer
    (85, 40, 10),  # legs, hooves
    (210, 165, 90),  # antlers
    (25, 10, 0),  # nose
    (0, 190, 50),  # gift
    (60, 110, 255),  # gift
]
SLEIGH, GOLD, SUIT, WHITE, SKIN, SACK, BROWN, DARK, ANTLER, NOSE, GREEN, BLUE = range(12)

LEVELS = 16  # brightness steps


def _dim(color: Color, f: float) -> Color:
    return int(color[0] * f), int(color[1] * f), int(color[2] * f)


LUT: List[List[Color]] = [
    [_dim(col, 0.06 + 0.94 * lv / (LEVELS - 1)) for col in COLORS] for lv in range(LEVELS)
]

# --- world -------------------------------------------------------------------------------

FOCAL = 52.0  # projection: screen px per unit at distance 1
NEAR = 6.0
CAM: Vec = (0.0, 9.0, 0.0)
CAM_PITCH = 0.13  # rad, looking slightly down
ORBIT_D = 62.0  # orbit centre distance from the camera
ORBIT_RX = 32.0
ORBIT_RZ = 22.0  # near side 40 units away (scale 1.3), far side 84 (scale 0.62)
ORBIT_WARP = 0.45  # 0..1: slower on the near pass, faster on the far side
ORBIT_Y = 4.0
ORBIT_HY = 6.0  # vertical swoop
ORBIT_R = (ORBIT_RX + ORBIT_RZ) / 2
ORBIT_LENGTH = math.pi * (  # Ramanujan's ellipse perimeter
    3 * (ORBIT_RX + ORBIT_RZ) - math.sqrt((3 * ORBIT_RX + ORBIT_RZ) * (ORBIT_RX + 3 * ORBIT_RZ))
)
BANK = 0.55  # roll per turn rate (heading change per unit, times ORBIT_R), see _frame()
LIGHT: Vec = (-0.45, 0.75, -0.48)  # towards the moon (upper left, in front)
AMBIENT, DIFFUSE = 0.38, 0.62
DEPTH_NEAR, DEPTH_FAR = 45.0, 120.0  # depth cue: full brightness near, ~40 % far
FLOOR_Y = -16.0
GALLOP_FRAMES = 8
GALLOP_HZ = 2.2  # rounded so that a whole number of strides fits into the loop
BOB_HZ = 0.64
BLINK_HZ = 1.25
TWINKLE_HZ = 3.0
SCROLL_SPEED = 18.0  # px/s
SCROLL_AMP = 2  # px of sine wave
DEFAULT_TEXT = "+++ FRÖHLICHE WEIHNACHTEN +++   HO HO HO!   "

# Face bits of a point's mask, in the order +x -x +y -y +z -z (1, 2, 4, 8, 16, 32).
# Mask 0 = thin feature (runner, leg, antler): always drawn, lit from all sides.


def _hash(*values: int) -> float:
    """Deterministic 0..1 from integers (no random state: render(t) stays pure)."""
    n = 0x2545F491
    for v in values:
        n = ((n ^ (v & 0xFFFFFFFF)) * 0x01000193) & 0xFFFFFFFF
        n ^= n >> 13
    return (n & 0xFFFF) / 65535.0


def _dot(a: Vec, b: Vec) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norm(a: Vec) -> Vec:
    n = math.sqrt(_dot(a, a)) or 1.0
    return a[0] / n, a[1] / n, a[2] / n


def _cross(a: Vec, b: Vec) -> Vec:
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def _apply(m: Tuple[float, ...], p: Vec) -> Vec:
    """Model -> camera space with a 3x4 matrix given row by row."""
    x, y, z = p
    return (
        m[0] * x + m[1] * y + m[2] * z + m[3],
        m[4] * x + m[5] * y + m[6] * z + m[7],
        m[8] * x + m[9] * y + m[10] * z + m[11],
    )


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


# --- models ------------------------------------------------------------------------------


class _Voxels:
    """Builds a model from boxes and single points. Later additions win."""

    def __init__(self) -> None:
        self.cells: Dict[Tuple[int, int, int], Tuple[int, int]] = {}  # xyz -> (mask, colour)

    def box(
        self, x0: int, x1: int, y0: int, y1: int, z0: int, z1: int, ci: int, skip: int = 0
    ) -> None:
        """Surface points of a box; `skip` is a mask of faces to leave open."""
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                for z in range(z0, z1 + 1):
                    mask = (
                        (x == x1) * 1
                        | (x == x0) * 2
                        | (y == y1) * 4
                        | (y == y0) * 8
                        | (z == z1) * 16
                        | (z == z0) * 32
                    ) & ~skip
                    if mask:
                        self.cells[(x, y, z)] = (mask, ci)

    def dot(self, x: int, y: int, z: int, ci: int) -> None:
        self.cells[(x, y, z)] = (0, ci)

    def paint(self, ci: int, **where: int) -> None:
        """Recolour existing points, e.g. paint(GOLD, y=1)."""
        axes = {"x": 0, "y": 1, "z": 2}
        for key, (mask, _) in list(self.cells.items()):
            if all(key[axes[a]] == v for a, v in where.items()):
                self.cells[key] = (mask, ci)

    def groups(self) -> List[Tuple[int, List[Point]]]:
        by_mask: Dict[int, List[Point]] = {}
        for (x, y, z), (mask, ci) in sorted(self.cells.items()):
            by_mask.setdefault(mask, []).append((x, y, z, ci))
        return sorted(by_mask.items())


def _sleigh() -> _Voxels:
    m = _Voxels()
    m.box(-6, 5, -2, 1, -2, 2, SLEIGH, skip=4)  # hull, open top
    m.paint(GOLD, y=1)  # gold rim
    m.box(-7, -7, -2, 4, -2, 2, SLEIGH)  # high backrest
    m.paint(GOLD, x=-7, y=4)
    for z in (-2, 2):
        for x, y in ((6, 1), (7, 2), (7, 3), (6, 3)):  # front curl
            m.dot(x, y, z, SLEIGH if (x, y) != (6, 3) else GOLD)
        for x in range(-7, 8):
            m.dot(x, -4, z, GOLD)  # runner
        for x, y in ((8, -3), (9, -2), (9, -1), (-8, -3), (-4, -3), (3, -3)):
            m.dot(x, y, z, GOLD)  # runner curls and struts
    # Santa
    m.box(-3, -1, 1, 4, -1, 1, SUIT, skip=8)  # bottoms inside the hull are never seen
    m.paint(WHITE, x=-1, y=2)  # coat trim
    for z in (-1, 1):
        m.dot(0, 3, z, SUIT)  # arms
        m.dot(1, 3, z, WHITE)  # gloves holding the reins
    m.box(-3, -1, 5, 6, -1, 1, SKIN, skip=8)  # head
    m.paint(WHITE, x=-1, y=5)
    for z in (-1, 0, 1):
        m.dot(0, 5, z, WHITE)  # beard
    m.dot(0, 4, 0, WHITE)
    m.box(-3, -1, 7, 7, -1, 1, WHITE)  # hat fur band
    m.box(-3, -2, 8, 8, -1, 1, SUIT)  # hat
    m.dot(-3, 9, 0, SUIT)
    m.dot(-4, 9, 0, WHITE)  # pompom
    # sack and gifts behind Santa
    m.box(-6, -4, 1, 5, -2, 0, SACK, skip=8)
    m.box(-6, -5, 2, 3, 1, 1, GREEN)
    m.dot(-5, 6, -1, BLUE)
    m.dot(-4, 6, -1, BLUE)
    return m


def _reindeer() -> _Voxels:
    m = _Voxels()
    m.box(-3, 2, 0, 2, -1, 1, BROWN)  # body
    m.dot(-4, 2, 0, WHITE)  # tail
    m.dot(3, 3, 0, BROWN)  # neck
    m.dot(3, 2, 0, BROWN)
    m.box(3, 5, 4, 5, 0, 0, BROWN)  # head
    m.dot(4, 4, -1, BROWN)
    m.dot(4, 4, 1, BROWN)
    m.dot(6, 4, 0, NOSE)
    for z in (-1, 1):
        for x, y in ((3, 6), (3, 7), (2, 8), (4, 8), (3, 8)):
            m.dot(x, y, z, ANTLER)
    return m


def _legs(frame: int, phase: float) -> List[Point]:
    """Gallop: front and back legs swing in opposite directions."""
    a = 2 * math.pi * frame / GALLOP_FRAMES + phase
    points = []
    for hip_x, swing in ((2, 0.8 * math.sin(a)), (-3, -0.8 * math.sin(a))):
        for z in (-1, 1):
            lean = swing if z < 0 else swing * 0.7  # slightly out of step: looks less robotic
            for k in (1, 2, 3):
                x = hip_x + int(round(k * math.sin(lean)))
                y = -int(round(k * math.cos(lean)))
                points.append((x, y, z, DARK))
    return points


class _Element:
    """One body of the team, placed on the path `ahead` units in front of the sleigh."""

    def __init__(
        self,
        model: _Voxels,
        ahead: float,
        side: float,
        legs: Optional[List[List[Point]]] = None,
        nose: Optional[Point] = None,
    ) -> None:
        # A box shows at most one face per axis, so there are only 8 cases of what the camera
        # can see. For each case, keep the visible points merged by the visible faces they lie
        # on (<= 8 groups): render() then does no per-group culling work at all.
        self.by_view: Dict[int, List[Tuple[int, List[Point]]]] = {}
        for view in range(8):
            vis = sum(1 << (2 * axis + (view >> axis & 1)) for axis in range(3))
            merged: Dict[int, List[Point]] = {}
            for mask, pts in model.groups():
                if mask and not mask & vis:
                    continue  # back face
                merged.setdefault(mask & vis, []).extend(pts)
            self.by_view[view] = sorted(merged.items())
        self.ahead = ahead
        self.side = side
        self.legs = legs
        self.nose = nose  # Rudolph: drawn unshaded and blinking
        self.rear: Vec = (-3.0, 2.0, 0.0)  # rein anchors
        self.front: Vec = (3.0, 2.0, 0.0)
        self.bob = 0.0


# --- the plugin -------------------------------------------------------------------------


class Santa3DPlugin(Plugin):
    name = "santa3d"
    fps = 12.0

    def setup(self, ctx: PluginContext) -> None:
        super().setup(ctx)
        self.w, self.h = ctx.width, ctx.height
        self.speed = max(1.0, ctx.opt("speed", 20.0, float))
        n_deer = min(7, max(1, ctx.opt("reindeer", 3, int)))
        scene = ctx.opt("scene", "full")
        if scene not in ("full", "sky", "none"):
            raise ValueError("scene must be full, sky or none")
        text = ctx.opt("text", DEFAULT_TEXT)

        sleigh = _Element(_sleigh(), 0.0, 0.0)
        sleigh.front = (1.0, 3.0, 0.0)  # Santa's hands
        self.team: List[_Element] = [sleigh]
        deer = _reindeer()
        rudolph = _Voxels()
        rudolph.cells = {k: v for k, v in deer.cells.items() if k != (6, 4, 0)}
        # Rudolph alone at the front; the others in pairs behind him (odd one out: single).
        rows: List[int] = [2] * ((n_deer - 1) // 2) + [1] * ((n_deer - 1) % 2) + [1]
        ahead = 15.0
        for row, size in enumerate(rows):
            last = row == len(rows) - 1
            for i in range(size):
                side = 0.0 if size == 1 else (-2.6 if i == 0 else 2.6)
                phase = 1.7 * row + 0.9 * i
                legs = [_legs(f, phase) for f in range(GALLOP_FRAMES)]
                el = _Element(
                    rudolph if last else deer, ahead, side, legs, (6, 4, 0, NOSE) if last else None
                )
                el.bob = phase
                self.team.append(el)
            ahead += 10.0
        # reins: each element is pulled by the nearest element of the row ahead
        self.reins: List[Tuple[int, int]] = []
        for i, el in enumerate(self.team):
            ahead_els = [j for j, o in enumerate(self.team) if o.ahead > el.ahead]
            if ahead_els:
                nxt = min(self.team[j].ahead for j in ahead_els)
                row = [j for j in ahead_els if self.team[j].ahead == nxt]
                for j in row:
                    if len(row) == 1 or i == 0 or self.team[j].side == el.side:
                        self.reins.append((i, j))

        # Everything but the scroller repeats after one orbit, so the whole 3D scene is baked
        # into per-frame pixel lists here (before the matrix exists: no refresh thread yet).
        orbit = ORBIT_LENGTH / self.speed
        n_frames = max(16, 16 * int(round(orbit * self.fps / 16)))
        self.loop = n_frames / self.fps  # seconds
        self._setup_scene(scene)
        self._setup_scroller(text)
        start = time.time()
        self.frames: List[List[Tuple[int, int, int, int, int]]] = [
            self._bake(i / self.fps) for i in range(n_frames)
        ]
        logging.getLogger(__name__).info(
            "baked %d frames (%.1f s loop, avg %d px) in %.1f s",
            n_frames,
            self.loop,
            sum(len(f) for f in self.frames) // n_frames,
            time.time() - start,
        )

    def _cycles(self, hz: float) -> float:
        """A rate rounded to a whole number of cycles per loop (>= 1), in cycles/s."""
        return max(1, int(round(hz * self.loop))) / self.loop

    # --- static parts ---

    def _setup_scene(self, scene: str) -> None:
        self.stars: List[Tuple[Vec, int]] = []
        self.moon: List[Tuple[int, int, Color]] = []
        self.moon_dir: Vec = (0.0, 0.0, 1.0)
        self.snow: List[Tuple[float, float, float, float, float]] = []
        self.floor: List[Vec] = []
        if scene == "none":
            return
        for i in range(26):  # stars at infinity: only the camera rotation moves them
            yaw = (_hash(i, 1) - 0.5) * 1.6
            pitch = 0.02 + _hash(i, 2) * 0.62
            d = (math.sin(yaw) * math.cos(pitch), math.sin(pitch), math.cos(yaw) * math.cos(pitch))
            self.stars.append((d, 40 + int(_hash(i, 3) * 110)))
        self.moon_dir = _norm((-0.36, 0.26, 1.0))
        sun = _norm((0.75, 0.35, -0.45))  # lit from the right and a bit behind: a fat crescent
        for dy in range(-3, 4):
            for dx in range(-3, 4):
                nx, ny = dx / 3.4, -dy / 3.4
                if nx * nx + ny * ny <= 1.0:
                    n = (nx, ny, -math.sqrt(1.0 - nx * nx - ny * ny))  # faces the camera
                    v = int(25 + 215 * max(0.0, _dot(n, sun)))
                    self.moon.append((dx, dy, (v, v, int(v * 0.85))))
        for i in range(34):  # snow: x, base y, z, fall speed, drift phase
            self.snow.append(
                (
                    (_hash(i, 4) - 0.5) * 110,
                    _hash(i, 5) * 60,
                    25 + _hash(i, 6) * 115,
                    60.0 * (1 + int(_hash(i, 7) * 2)) / self.loop,  # falls 60 units 1-2x per loop
                    _hash(i, 8) * 6.3,
                )
            )
        if scene == "full":
            for gz in range(40, 131, 15):  # the far rows bunch up at the horizon: stop at 130
                for gx in range(-60, 61, 20):
                    self.floor.append((float(gx), FLOOR_Y, float(gz)))

    def _setup_scroller(self, text: str) -> None:
        self.columns: List[List[int]] = []  # lit rows per text column
        for ch in text.upper():
            glyph = font.GLYPHS.get(ch, font.GLYPHS["?"])
            for gx in range(font.GLYPH_W):
                self.columns.append([gy for x, gy in glyph if x == gx])
            self.columns.append([])
        self.wave = [int(round(SCROLL_AMP * math.sin(2 * math.pi * i / 32))) for i in range(32)]
        self.rainbow: List[Color] = []
        for i in range(48):
            r, g, b = colorsys.hsv_to_rgb(i / 48.0, 0.85, 1.0)
            self.rainbow.append((int(r * 255), int(g * 255), int(b * 255)))
        self.scroll_y = self.h - font.GLYPH_H - SCROLL_AMP - 1

    # --- per frame ---

    def _path(self, a: float) -> Vec:
        return (
            ORBIT_RX * math.sin(a),
            ORBIT_Y + ORBIT_HY * math.sin(2 * a + 0.6),
            ORBIT_D - ORBIT_RZ * math.cos(a),
        )

    def _frame(self, a: float) -> Tuple[Vec, Vec, Vec, Vec]:
        """Position and axes (forward, up, side) on the path at angle a, banked into turns."""
        eps = 0.02
        p0, p1, p2 = self._path(a - eps), self._path(a), self._path(a + eps)
        f = _norm((p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]))
        # heading change per unit of path length -> bank
        h0 = math.atan2(p1[0] - p0[0], p1[2] - p0[2])
        h1 = math.atan2(p2[0] - p1[0], p2[2] - p1[2])
        turn = (h1 - h0 + math.pi) % (2 * math.pi) - math.pi
        step = math.sqrt(sum((p2[i] - p1[i]) ** 2 for i in range(3))) or 1.0
        bank = max(-0.7, min(0.7, BANK * turn / step * ORBIT_R))
        r = _norm(_cross(f, (0.0, 1.0, 0.0)))
        u = _cross(r, f)
        cb, sb = math.cos(bank), math.sin(bank)
        u, r = (
            (u[0] * cb - r[0] * sb, u[1] * cb - r[1] * sb, u[2] * cb - r[2] * sb),
            (r[0] * cb + u[0] * sb, r[1] * cb + u[1] * sb, r[2] * cb + u[2] * sb),
        )
        return p1, f, u, r

    def render(self, canvas: Any, t: float) -> None:
        canvas.Clear()
        set_pixel = canvas.SetPixel
        for x, y, r, g, b in self.frames[int(t * self.fps) % len(self.frames)]:
            set_pixel(x, y, r, g, b)
        if self.columns:
            self._render_scroller(set_pixel, t)

    def _bake(self, t: float) -> List[Tuple[int, int, int, int, int]]:
        """The 3D scene at time t as a list of (x, y, r, g, b), one entry per lit pixel."""
        w, h = self.w, self.h
        cp, sp = math.cos(CAM_PITCH), math.sin(CAM_PITCH)
        self.cam_rows = ((1.0, 0.0, 0.0), (0.0, cp, sp), (0.0, -sp, cp))  # pitched down
        zb = [1e9] * (w * h)
        cb: Dict[int, Color] = {}
        self._render_sky(cb, t)
        self._render_world(zb, cb, t)
        self._render_team(zb, cb, t)
        return [(k % w, k // w) + col for k, col in cb.items()]

    def _render_sky(self, cb: Dict[int, Color], t: float) -> None:
        """Stars and moon sit at infinity, behind everything: no depth, anything overwrites them."""
        c0, c1, c2 = self.cam_rows
        w, h = self.w, self.h
        cx, cy = w / 2, h / 2
        rate = self._cycles(TWINKLE_HZ)
        tick = int(t * rate + 1e-6) % int(round(rate * self.loop))  # wraps with the loop
        for i, (d, v) in enumerate(self.stars):
            z = _dot(c2, d)
            x, y = int(cx + _dot(c0, d) / z * FOCAL), int(cy - _dot(c1, d) / z * FOCAL)
            if 0 <= x < self.w and 0 <= y < self.h:
                if (tick + i * 7) % 11 == 0:
                    v //= 3  # twinkle
                cb[y * w + x] = (v, v, v)
        if self.moon:
            d = self.moon_dir
            z = _dot(c2, d)
            mx, my = int(cx + _dot(c0, d) / z * FOCAL), int(cy - _dot(c1, d) / z * FOCAL)
            for dx, dy, col in self.moon:
                x, y = mx + dx, my + dy
                if 0 <= x < w and 0 <= y < h:
                    cb[y * w + x] = col

    def _render_world(self, zb: List[float], cb: Dict[int, Color], t: float) -> None:
        w, h = self.w, self.h
        (a0, a1, a2), (b0, b1, b2), (c0, c1, c2) = self.cam_rows
        cx, cy = w / 2, h / 2
        ex, ey, ez = CAM
        points = [(gx, gy, gz, True) for gx, gy, gz in self.floor]
        for x0, y0, z0, fall, drift in self.snow:
            y = 40.0 - (40.0 - y0 + fall * t) % 60.0
            sway = 2.0 * math.sin(2 * math.pi * 2 * t / self.loop + drift)
            points.append((x0 + sway, y, z0, False))
        for x, y, z, is_floor in points:
            x, y, z = x - ex, y - ey, z - ez
            pz = c0 * x + c1 * y + c2 * z
            if pz < NEAR:
                continue
            fx = cx + (a0 * x + a1 * y + a2 * z) * FOCAL / pz
            fy = cy - (b0 * x + b1 * y + b2 * z) * FOCAL / pz
            if 0 <= fx < w and 0 <= fy < h:
                k = int(fy) * w + int(fx)
                if pz < zb[k]:
                    zb[k] = pz
                    if is_floor:
                        v = int(40 + 120 * max(0.0, min(1.0, (DEPTH_FAR + 40 - pz) / 120)))
                        cb[k] = (v // 2, v // 2 + 10, v)
                    else:
                        v = int(90 + 165 * max(0.0, min(1.0, (DEPTH_FAR + 20 - pz) / 110)))
                        cb[k] = (v * 4 // 5, v * 9 // 10, v)

    def _render_team(self, zb: List[float], cb: Dict[int, Color], t: float) -> None:
        s = 2 * math.pi * t / self.loop
        a = s - ORBIT_WARP * math.sin(s)  # a = 0 is the near pass
        p0, p1 = self._path(a - 0.01), self._path(a + 0.01)
        per_rad = math.sqrt(sum((p1[i] - p0[i]) ** 2 for i in range(3))) / 0.02  # units/rad
        c0, c1, c2 = self.cam_rows
        w, h = self.w, self.h
        cx, cy = w / 2, h / 2
        gallop = int(t * self._cycles(GALLOP_HZ) * GALLOP_FRAMES)
        bob = 2 * math.pi * self._cycles(BOB_HZ) * t
        blink = int(t * self._cycles(BLINK_HZ) * 2) % 2
        anchors: List[Tuple[Vec, Vec]] = []
        for el in self.team:
            pos, f, u, r = self._frame(a + el.ahead / per_rad)
            lift = 0.8 * math.sin(bob + el.bob) if el.legs else 0.0
            pos = (
                pos[0] + r[0] * el.side + u[0] * lift,
                pos[1] + r[1] * el.side + u[1] * lift,
                pos[2] + r[2] * el.side + u[2] * lift,
            )
            d = (pos[0] - CAM[0], pos[1] - CAM[1], pos[2] - CAM[2])
            # model -> camera matrix and translation
            m00, m01, m02 = _dot(c0, f), _dot(c0, u), _dot(c0, r)
            m10, m11, m12 = _dot(c1, f), _dot(c1, u), _dot(c1, r)
            m20, m21, m22 = _dot(c2, f), _dot(c2, u), _dot(c2, r)
            tx, ty, tz = _dot(c0, d), _dot(c1, d), _dot(c2, d)

            matrix = (m00, m01, m02, tx, m10, m11, m12, ty, m20, m21, m22, tz)
            anchors.append((_apply(matrix, el.rear), _apply(matrix, el.front)))
            if tz < NEAR + 10:
                continue
            # camera and light in model space -> visible faces (bits) and their shades
            view = (-_dot(f, d), -_dot(u, d), -_dot(r, d))
            light = (_dot(f, LIGHT), _dot(u, LIGHT), _dot(r, LIGHT))
            depth = max(0.4, min(1.0, 1.0 - 0.6 * (tz - DEPTH_NEAR) / (DEPTH_FAR - DEPTH_NEAR)))
            view_case = (view[0] <= 0) | (view[1] <= 0) << 1 | (view[2] <= 0) << 2
            shades = []
            for axis in range(3):
                shades.append(AMBIENT + DIFFUSE * max(0.0, light[axis]))
                shades.append(AMBIENT + DIFFUSE * max(0.0, -light[axis]))
            scale = depth * (LEVELS - 1)
            jobs = []
            for mask, pts in el.by_view[view_case]:
                if mask:
                    s = max(shades[i] for i in range(6) if mask >> i & 1)
                else:
                    s = AMBIENT + DIFFUSE * 0.5  # thin features
                jobs.append((pts, LUT[min(LEVELS - 1, int(s * scale + 0.5))]))
            if el.legs:
                legs = el.legs[(gallop + int(el.bob * 3)) % GALLOP_FRAMES]
                jobs.append((legs, LUT[min(LEVELS - 1, int(0.7 * scale + 0.5))]))
            a0, a1, a2, ax = FOCAL * m00, FOCAL * m01, FOCAL * m02, FOCAL * tx
            b0, b1, b2, bx = FOCAL * m10, FOCAL * m11, FOCAL * m12, FOCAL * ty
            for pts, lut in jobs:
                for x, y, z, ci in pts:
                    pz = m20 * x + m21 * y + m22 * z + tz
                    fx = cx + (a0 * x + a1 * y + a2 * z + ax) / pz
                    fy = cy - (b0 * x + b1 * y + b2 * z + bx) / pz
                    if 0 <= fx < w and 0 <= fy < h:
                        k = int(fy) * w + int(fx)
                        if pz < zb[k]:
                            zb[k] = pz
                            cb[k] = lut[ci]
            if el.nose:
                x, y, z, _ = el.nose
                px, py, pz = _apply(matrix, (x, y, z))
                fx, fy = cx + px * FOCAL / pz, cy - py * FOCAL / pz
                if 0 <= fx < w and 0 <= fy < h:
                    k = int(fy) * w + int(fx)
                    if pz < zb[k] + 1.5:  # glows through the antlers
                        zb[k] = pz
                        cb[k] = (255, 0, 0) if blink == 0 else (110, 0, 0)

        gold = COLORS[GOLD]
        for i, j in self.reins:
            p, q = anchors[i][1], anchors[j][0]
            if p[2] < NEAR or q[2] < NEAR:
                continue
            x0, y0 = int(cx + p[0] * FOCAL / p[2]), int(cy - p[1] * FOCAL / p[2])
            x1, y1 = int(cx + q[0] * FOCAL / q[2]), int(cy - q[1] * FOCAL / q[2])
            depth = max(0.4, min(1.0, 1.0 - 0.6 * (p[2] - DEPTH_NEAR) / (DEPTH_FAR - DEPTH_NEAR)))
            col = (int(gold[0] * depth * 0.8), int(gold[1] * depth * 0.8), int(gold[2] * depth))
            pts = _line(x0, y0, x1, y1)
            for n, (x, y) in enumerate(pts):
                if 0 <= x < w and 0 <= y < h:
                    z = p[2] + (q[2] - p[2]) * n / len(pts)
                    k = y * w + x
                    if z < zb[k]:
                        zb[k] = z
                        cb[k] = col

    def _render_scroller(self, set_pixel: Any, t: float) -> None:
        cols, wave, rainbow = self.columns, self.wave, self.rainbow
        n = len(cols)
        start = int(t * SCROLL_SPEED)
        phase = int(t * 24)
        hue = int(t * 30)
        base = self.scroll_y
        for x in range(self.w):
            i = (start + x) % n
            col = cols[i]
            if col:  # the wave moves whole letters: a torn 3x5 glyph is unreadable
                y0 = base + wave[(((start + x) // 4) * 4 - start + phase) & 31]
                r, g, b = rainbow[(x + hue) % 48]
                for gy in col:
                    set_pixel(x, y0 + gy, r, g, b)


PLUGIN = Santa3DPlugin
