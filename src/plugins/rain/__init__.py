"""Rain: "digital rain" of tiny glyphs falling down 16 columns.

The panel is a fixed grid of 16 x 13 glyph cells (3x4 px glyphs, 4 px column
pitch, 5 px row pitch). Each column carries one or two drops that run down a
virtual track longer than the panel. A cell lights up when a drop's head or
tail covers it: the head is a near-white tint, the tail fades through the
scheme colour to dark. The head glyph changes every frame and tail glyphs
flicker now and then. The 16 glyphs are original abstract symbols.

Options:
  --opt color=green|amber|blue   (default green)

Periodic by construction: the loop is LOOP = 120 frames (10 s at 12 fps).
Every drop moves `passes * track / LOOP` cells per frame with an integer
number of passes, computed in integer arithmetic, so frame f and f + LOOP are
identical. Flicker uses a hash of (column, row, frame mod LOOP).

Drawing path: all LOOP frames are baked in setup() as RGB images by pasting
prebuilt 3x4 colour tiles (one per glyph and tail level) onto a black image,
about 150 small C pastes per frame, no per-pixel Python. render() is one
full-frame SetImage (about 23 ms on the Pi). Baked size: 120 x 16 KB = 2 MB.
"""

from __future__ import annotations

import logging
import random
from typing import Any, Dict, List, Tuple

from ledpanel.plugin import Plugin, PluginContext

log = logging.getLogger(__name__)

LOOP = 120  # frames in the seamless loop
GW, GH = 3, 4  # glyph size
PITCH_X, PITCH_Y = 4, 5  # cell pitch
FLICKER_PCT = 10  # chance (%) a tail cell shows another glyph in a 2-frame bucket
FLICKER_HOLD = 2  # frames a flickered glyph stays; must divide LOOP
SEED = 1337

Color = Tuple[int, int, int]

# Original abstract 3x4 symbols ("#" = lit).
GLYPHS = [
    "###|#.#|#.#|###",
    "#..|###|..#|.##",
    ".#.|###|.#.|#.#",
    "#.#|.#.|#.#|.#.",
    "###|..#|.#.|#..",
    "##.|#.#|.##|..#",
    "#.#|###|#..|#..",
    ".##|#..|###|..#",
    "###|.#.|.#.|##.",
    "#..|#.#|###|.#.",
    "..#|.##|#.#|###",
    "##.|.#.|###|#.#",
    "#.#|#.#|.#.|###",
    ".#.|#.#|##.|..#",
    "###|#..|.#.|.##",
    "#..|.##|##.|..#",
]

# scheme -> (head colour, tail start colour)
SCHEMES: Dict[str, Tuple[Color, Color]] = {
    "green": ((200, 255, 200), (40, 255, 70)),
    "amber": ((255, 240, 190), (255, 150, 0)),
    "blue": ((200, 235, 255), (20, 130, 255)),
}


def hash3(a: int, b: int, c: int) -> int:
    """Deterministic 32-bit integer hash (no Python hash() randomisation)."""
    h = (a * 0x27D4EB2D + b * 0x165667B1 + c * 0x9E3779B1 + 0x5BD1E995) & 0xFFFFFFFF
    h ^= h >> 15
    h = (h * 0x2C1B3C6D) & 0xFFFFFFFF
    h ^= h >> 12
    h = (h * 0x297A2D39) & 0xFFFFFFFF
    h ^= h >> 15
    return h


def tail_colors(head: Color, base: Color, length: int) -> List[Color]:
    """Colour per distance behind the head: 0 = head, then fading to dark."""
    out = [head]
    for d in range(1, length):
        f = (1.0 - (d - 1) / (length - 1)) ** 1.7
        f = 0.06 + 0.94 * f
        out.append((int(base[0] * f), int(base[1] * f), int(base[2] * f)))
    return out


class Drop:
    """One drop on a column track. Head cell at frame f is exact integer maths."""

    def __init__(self, track: int, passes: int, phase: int, tail: int) -> None:
        self.track = track  # cells, longer than the visible rows
        self.passes = passes  # full trips per LOOP
        self.phase = phase  # in 1/LOOP cell units, 0 <= phase < track * LOOP
        self.tail = tail

    def head(self, f: int) -> int:
        return ((self.phase + f * self.passes * self.track) // LOOP) % self.track


def make_columns(cols: int, rows: int, seed: int = SEED) -> List[List[Drop]]:
    rnd = random.Random(seed)
    columns = []
    for _ in range(cols):
        tail = rnd.randint(6, 11)
        drops = 1 if rnd.random() < 0.55 else 2
        track = rnd.choice([28, 32, 36]) if drops == 1 else rnd.choice([40, 44, 48])
        track = max(track, drops * (rows // 2 + tail))
        passes = rnd.choice([1, 2, 3, 3, 4, 5]) if drops == 1 else rnd.choice([1, 2, 3, 3])
        start = rnd.randrange(track * LOOP)
        span = track * LOOP // drops
        columns.append(
            [Drop(track, passes, (start + i * span) % (track * LOOP), tail) for i in range(drops)]
        )
    return columns


def column_cells(drops: List[Drop], rows: int, f: int) -> Dict[int, int]:
    """row -> distance behind the nearest head (0 = head) for visible lit cells."""
    cells: Dict[int, int] = {}
    for drop in drops:
        h = drop.head(f)
        for d in range(drop.tail):
            r = h - d
            if 0 <= r < rows and (r not in cells or d < cells[r]):
                cells[r] = d
    return cells


def glyph_at(col: int, row: int, d: int, f: int) -> int:
    """Glyph index shown in a lit cell. Head changes every frame, tails flicker."""
    n = len(GLYPHS)
    fm = f % LOOP
    if d == 0:
        return hash3(col, row, fm + 1000) % n
    bucket = fm // FLICKER_HOLD
    h = hash3(col, row, bucket)
    if h % 100 < FLICKER_PCT:
        return (h >> 8) % n
    return hash3(col, row, -1) % n


def glyph_masks() -> List[Any]:
    from PIL import Image

    masks = []
    for g in GLYPHS:
        bits = bytes(255 if ch == "#" else 0 for ch in g.replace("|", ""))
        masks.append(Image.frombytes("L", (GW, GH), bits))
    return masks


class RainPlugin(Plugin):
    name = "rain"
    fps = 12.0

    def setup(self, ctx: PluginContext) -> None:
        super().setup(ctx)
        from PIL import Image

        scheme = ctx.opt("color", "green")
        if scheme not in SCHEMES:
            raise ValueError(f"color must be one of {', '.join(SCHEMES)}, got {scheme!r}")
        self.scheme = scheme
        head, base = SCHEMES[scheme]
        self.cols = ctx.width // PITCH_X
        self.rows = (ctx.height + PITCH_Y - 1) // PITCH_Y
        self.columns = make_columns(self.cols, self.rows)

        masks = glyph_masks()
        # tiles[tail][d][glyph] -> RGB 3x4 image
        tiles: Dict[int, List[List[Any]]] = {}
        for tail in sorted({d.tail for c in self.columns for d in c}):
            levels = []
            for color in tail_colors(head, base, tail):
                row = []
                for m in masks:
                    tile = Image.new("RGB", (GW, GH))
                    tile.paste(color, (0, 0), m)
                    row.append(tile)
                levels.append(row)
            tiles[tail] = levels

        self.frames: List[Any] = []
        for f in range(LOOP):
            img = Image.new("RGB", (ctx.width, ctx.height))
            paste = img.paste
            for c, drops in enumerate(self.columns):
                levels = tiles[drops[0].tail]
                x = c * PITCH_X
                for r, d in column_cells(drops, self.rows, f).items():
                    paste(levels[d][glyph_at(c, r, d, f)], (x, r * PITCH_Y))
            self.frames.append(img)
        log.info("rain: baked %d frames (%s)", LOOP, scheme)

    def frame_index(self, t: float) -> int:
        return int(t * self.fps) % LOOP

    def render(self, canvas: Any, t: float) -> None:
        canvas.SetImage(self.frames[self.frame_index(t)])


PLUGIN = RainPlugin
