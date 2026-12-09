"""Sky clock: a calm everyday clock under the real sky.

The sky colour follows the sun's real altitude at the configured place: deep
night blue, purple and orange twilight with a glow on the sun's side, day blue.
Sun and moon move across the panel by their real azimuth (x, east on the left
when facing south) and altitude (y, horizon at the hill line); below the
horizon they are not shown. The moon has its real phase, lit on the right
while waxing (northern hemisphere). Two layers of hills form the ground, and
the local time (time.localtime) sits on them in the built-in 3x5 font at
scale 2. At night a few stars twinkle.

Options:
  --opt lat=47.37 --opt lon=8.54   place (default Zurich), degrees, east positive
  --opt clock=24|12                24-hour (default) or 12-hour clock
  --opt at=<unix ts>               fixed time instead of the system clock (snapshots);
                                   the frame time t is added to it, times `warp`
  --opt warp=1.0                   with `at`: real seconds per frame second

Drawing path: the whole scene is composed into a cached 64x64 RGB image only
when the minute changes, with Pillow pastes through masks precomputed in
setup() (sky column stretched to full width, glow, sun, moon, hills, glyphs).
render() is one SetImage of the cached image plus at most STARS SetPixel calls
for twinkling stars. At 2 fps that is about one SetImage per frame on the Pi.
"""

from __future__ import annotations

import math
import random
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image

from ledpanel.plugin import Plugin, PluginContext
from plugins.skyclock import astro

Color = Tuple[int, int, int]
NEAREST = 0  # Image.NEAREST (Pillow 5.4 has no Image.Resampling)

W = H = 64
HORIZON = 48  # y of altitude 0
TOP = 4  # y of altitude ALT_TOP
ALT_TOP = 80.0
AZ_MIN, AZ_MAX = 40.0, 320.0  # azimuth range spread over x (facing the equator)
STARS = 24
STAR_LEVELS = 32  # frames per twinkle loop
STAR_MAX_Y = 40
TEXT_Y = 53
SUN_R = 3
MOON_R = 4
MOON_STEPS = 64  # phase quantisation of the cached moon sprite

# (sun altitude, sky colour at the top, sky colour at the horizon)
SKY_KEYS: List[Tuple[float, Color, Color]] = [
    (-18.0, (0, 0, 6), (1, 2, 14)),
    (-12.0, (1, 1, 14), (8, 6, 34)),
    (-6.0, (8, 6, 40), (60, 24, 70)),
    (-2.0, (20, 24, 80), (180, 70, 50)),
    (1.0, (30, 56, 130), (220, 110, 50)),
    (6.0, (22, 72, 170), (130, 150, 190)),
    (20.0, (10, 64, 190), (80, 150, 220)),
]
# (sun altitude, far hills, near hills, clock text)
LAND_KEYS: List[Tuple[float, Color, Color, Color]] = [
    (-12.0, (6, 6, 22), (2, 4, 6), (150, 110, 70)),
    (-3.0, (24, 14, 40), (6, 8, 10), (200, 150, 90)),
    (6.0, (40, 70, 80), (12, 40, 18), (250, 220, 160)),
    (20.0, (50, 100, 90), (16, 56, 22), (255, 235, 180)),
]
GLOW = (255, 110, 60)
SUN_HIGH = (255, 230, 150)
SUN_LOW = (255, 120, 30)
MOON_LIT = (230, 225, 190)
MOON_DARK = (18, 18, 30)


def _lerp(a: Sequence[int], b: Sequence[int], f: float) -> Color:
    return (
        int(a[0] + (b[0] - a[0]) * f + 0.5),
        int(a[1] + (b[1] - a[1]) * f + 0.5),
        int(a[2] + (b[2] - a[2]) * f + 0.5),
    )


def _keyed(keys: Sequence[Any], alt: float) -> Tuple[Color, ...]:
    """Interpolate the colour tuples of `keys` (sorted by altitude) at `alt`."""
    if alt <= keys[0][0]:
        return tuple(keys[0][1:])
    for lo, hi in zip(keys, keys[1:]):
        if alt <= hi[0]:
            f = (alt - lo[0]) / (hi[0] - lo[0])
            return tuple(_lerp(a, b, f) for a, b in zip(lo[1:], hi[1:]))
    return tuple(keys[-1][1:])


def sky_colors(sun_alt: float) -> Tuple[Color, Color]:
    """(top, horizon) sky colour for a sun altitude."""
    top, horizon = _keyed(SKY_KEYS, sun_alt)
    return top, horizon


def star_strength(sun_alt: float) -> float:
    """0 in daylight and bright twilight, 1 from nautical dusk on."""
    return max(0.0, min(1.0, (-5.0 - sun_alt) / 6.0))


def glow_strength(sun_alt: float) -> float:
    """Twilight glow on the sun's side: strongest just below the horizon."""
    if sun_alt <= -12.0 or sun_alt >= 10.0:
        return 0.0
    if sun_alt < -1.0:
        return (sun_alt + 12.0) / 11.0
    return 1.0 - (sun_alt + 1.0) / 11.0


def alt_to_y(alt: float) -> int:
    frac = max(0.0, min(1.0, alt / ALT_TOP)) ** 0.8
    return int(round(HORIZON - frac * (HORIZON - TOP)))


def az_to_x(az: float, lat: float) -> int:
    if lat < 0:  # southern hemisphere: face north, east is on the right
        az = (az + 180.0) % 360.0
        return int(round((AZ_MAX - az) / (AZ_MAX - AZ_MIN) * (W - 1)))
    return int(round((az - AZ_MIN) / (AZ_MAX - AZ_MIN) * (W - 1)))


def far_hill(x: int) -> int:
    return int(round(44.5 + 2.5 * math.sin(x / 9.0 + 1.0) + 1.5 * math.sin(x / 4.3 + 0.4)))


def near_hill(x: int) -> int:
    return int(round(49.0 + 1.8 * math.sin(x / 7.0 + 2.2) + 1.0 * math.sin(x / 3.1)))


def format_time(tm: time.struct_time, clock: int) -> str:
    if clock == 12:
        return f"{(tm.tm_hour + 11) % 12 + 1}:{tm.tm_min:02d}"
    return f"{tm.tm_hour:02d}:{tm.tm_min:02d}"


class _MaskCanvas:
    """Lets font.draw_text draw into an "L" mask (used once in setup)."""

    def __init__(self, img: Any) -> None:
        self.img = img
        self.width, self.height = img.size

    def SetPixel(self, x: int, y: int, r: int, g: int, b: int) -> None:  # noqa: N802
        self.img.putpixel((x, y), 255)


def _disc_mask(radius: int, halo: int) -> Any:
    """Disc of `radius` (255) with a soft 1 px ring of `halo` around it."""
    size = 2 * radius + 3
    img = Image.new("L", (size, size), 0)
    c = size // 2
    for y in range(size):
        for x in range(size):
            d = math.hypot(x - c, y - c)
            if d <= radius + 0.3:
                img.putpixel((x, y), 255)
            elif d <= radius + 1.3:
                img.putpixel((x, y), halo)
    return img


def moon_masks(fraction: float, waxing: bool, flip: bool = False) -> Tuple[Any, Any]:
    """(lit mask, dark mask) of a moon disc of MOON_R, 4x4 supersampled.

    The terminator is an ellipse: in each row the lit part starts at
    w * cos(phase angle) for half-width w (waxing, lit on the right).
    """
    size = 2 * MOON_R + 1
    lit = Image.new("L", (size, size), 0)
    dark = Image.new("L", (size, size), 0)
    k = 1.0 - 2.0 * fraction  # = cos(phase angle)
    right = waxing != flip
    n = 4
    r2 = (MOON_R + 0.5) ** 2
    for py in range(size):
        for px in range(size):
            in_disc = on = 0
            for sy in range(n):
                dy = py - MOON_R + (sy + 0.5) / n - 0.5
                if dy * dy > r2:
                    continue
                w = math.sqrt(r2 - dy * dy)
                for sx in range(n):
                    dx = px - MOON_R + (sx + 0.5) / n - 0.5
                    if abs(dx) > w:
                        continue
                    in_disc += 1
                    if (dx > w * k) if right else (dx < -w * k):
                        on += 1
            lit.putpixel((px, py), on * 255 // (n * n))
            dark.putpixel((px, py), (in_disc - on) * 255 // (n * n))
    return lit, dark


class SkyClockPlugin(Plugin):
    name = "skyclock"
    fps = 2.0

    #: Wall clock, replaceable in tests. Ignored when --opt at= is given.
    clock: Callable[[], float] = staticmethod(time.time)

    def setup(self, ctx: PluginContext) -> None:
        super().setup(ctx)
        self.lat = ctx.opt("lat", 47.37, float)
        self.lon = ctx.opt("lon", 8.54, float)
        self.hours = ctx.opt("clock", 24, int)
        if self.hours not in (12, 24):
            raise ValueError(f"clock must be 12 or 24, got {self.hours}")
        self.at: Optional[float] = ctx.opt("at", None, float)
        self.warp = ctx.opt("warp", 1.0, float)

        # sky gradient rows run from y=0 to the lowest hill top
        self.sky_h = HORIZON + 4
        # glow mask, twice as wide as the panel, centred at x=W, peak at the horizon
        glow = Image.new("L", (2 * W, self.sky_h), 0)
        glow.putdata(
            [
                int(255 * math.exp(-(((x - W) / 16.0) ** 2) - ((max(0, HORIZON - y)) / 14.0) ** 2))
                for y in range(self.sky_h)
                for x in range(2 * W)
            ]
        )
        self.glow_mask = glow
        self.sun_mask = _disc_mask(SUN_R, 90)
        far = Image.new("L", (W, H), 0)
        near = Image.new("L", (W, H), 0)
        far.putdata([255 if y >= far_hill(x) else 0 for y in range(H) for x in range(W)])
        near.putdata([255 if y >= near_hill(x) else 0 for y in range(H) for x in range(W)])
        self.far_mask, self.near_mask = far, near
        self.glyph_masks: Dict[str, Any] = {}
        for ch in "0123456789:":
            m = Image.new("L", (6, 10), 0)
            ctx.font.draw_text(_MaskCanvas(m), 0, 0, ch, (255, 255, 255), scale=2)
            self.glyph_masks[ch] = m

        rng = random.Random(1234)
        self.stars: List[Tuple[int, int, List[int]]] = []
        while len(self.stars) < STARS:
            x, y = rng.randrange(W), rng.randrange(1, STAR_MAX_Y)
            if any(abs(x - sx) + abs(y - sy) < 4 for sx, sy, _ in self.stars):
                continue
            base = rng.choice((90, 120, 160, 200))
            cycles = rng.randint(1, 3)
            phase = rng.random() * 2 * math.pi
            levels = [
                int(base * (0.6 + 0.4 * math.sin(2 * math.pi * cycles * k / STAR_LEVELS + phase)))
                for k in range(STAR_LEVELS)
            ]
            self.stars.append((x, y, levels))

        self._minute: Optional[int] = None
        self._moon_key: Optional[Tuple[int, bool]] = None
        self._moon: Tuple[Any, Any] = (None, None)
        self.image: Any = None
        self.visible_stars: List[Tuple[int, int, List[int], Color]] = []
        self.star_f = 0.0
        self.composes = 0

    # --- time ---------------------------------------------------------------

    def now(self, t: float) -> float:
        if self.at is not None:
            return self.at + t * self.warp
        return self.clock()

    # --- scene --------------------------------------------------------------

    def _moon_sprite(self, ts: float) -> Tuple[Any, Any]:
        fraction, waxing = astro.moon_phase(ts)
        key = (int(round(fraction * MOON_STEPS)), waxing)
        if key != self._moon_key:
            self._moon_key = key
            self._moon = moon_masks(key[0] / MOON_STEPS, waxing, flip=self.lat < 0)
        return self._moon

    def compose(self, ts: float) -> Any:
        """Build the scene for the minute containing `ts`."""
        self.composes += 1
        sun_alt, sun_az = astro.sun_position(ts, self.lat, self.lon)
        moon_alt, moon_az = astro.moon_position(ts, self.lat, self.lon)

        top, horizon = sky_colors(sun_alt)
        col = Image.new("RGB", (1, self.sky_h))
        col.putdata(
            [_lerp(top, horizon, (y / (HORIZON - 1)) ** 1.6) for y in range(HORIZON)]
            + [horizon] * (self.sky_h - HORIZON)
        )
        img = Image.new("RGB", (W, H), horizon)
        img.paste(col.resize((W, self.sky_h), NEAREST), (0, 0))

        sun_x = az_to_x(sun_az, self.lat)
        g = glow_strength(sun_alt)
        if g > 0:
            sx = max(-W // 2, min(W + W // 2, sun_x))
            mask = self.glow_mask.crop((W - sx, 0, 2 * W - sx, self.sky_h))
            mask = mask.point([int(v * g * 0.8) for v in range(256)])
            img.paste(GLOW, (0, 0), mask)

        moon_box = None
        if moon_alt > -1.0:
            lit, dark = self._moon_sprite(ts)
            mx, my = az_to_x(moon_az, self.lat) - MOON_R, alt_to_y(moon_alt) - MOON_R
            if sun_alt < -4.0:
                img.paste(MOON_DARK, (mx, my), dark)
            img.paste(MOON_LIT, (mx, my), lit)
            moon_box = (mx - 1, my - 1, mx + 2 * MOON_R + 1, my + 2 * MOON_R + 1)

        if sun_alt > -1.0:
            f = max(0.0, min(1.0, sun_alt / 12.0))
            off = SUN_R + 1
            img.paste(
                _lerp(SUN_LOW, SUN_HIGH, f), (sun_x - off, alt_to_y(sun_alt) - off), self.sun_mask
            )

        far, near, text = _keyed(LAND_KEYS, sun_alt)
        img.paste(far, (0, 0), self.far_mask)
        img.paste(near, (0, 0), self.near_mask)

        label = format_time(time.localtime(ts), self.hours)
        x = (W - self.ctx.font.text_width(label, 2)) // 2
        for ch in label:
            img.paste(text, (x, TEXT_Y), self.glyph_masks[ch])
            x += 8

        self.star_f = star_strength(sun_alt)
        self.visible_stars = []
        if self.star_f > 0:
            for sx, sy, levels in self.stars:
                if (
                    moon_box
                    and moon_box[0] <= sx <= moon_box[2]
                    and moon_box[1] <= sy <= moon_box[3]
                ):
                    continue
                if sy >= far_hill(sx):
                    continue
                sky: Any = img.getpixel((sx, sy))
                self.visible_stars.append((sx, sy, levels, sky))
        return img

    def render(self, canvas: Any, t: float) -> None:
        ts = self.now(t)
        minute = int(ts // 60)
        if minute != self._minute:
            self._minute = minute
            self.image = self.compose(minute * 60.0)
        canvas.SetImage(self.image)
        if self.visible_stars:
            frame = int(t * self.fps)
            f = self.star_f
            for x, y, levels, sky in self.visible_stars:
                v = int(levels[frame % STAR_LEVELS] * f)
                canvas.SetPixel(x, y, max(v, sky[0]), max(v, sky[1]), max(v + 10, sky[2]))


PLUGIN = SkyClockPlugin
