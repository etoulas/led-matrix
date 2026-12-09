"""Life: Conway's Game of Life (B3/S23) on a 64x64 torus, coloured by cell age.

Colours: newborn cells are bright cyan, young cells (alive 1-2 generations)
green, then yellow (3-5), old cells (6+) red-orange, and cells that died in the last two generations
leave a dim purple trail. The board advances 4 generations per second and
reseeds (random, ~30 % density) when the population gets tiny, when the board
repeats a recent state (cycle of period <= 30, i.e. it has settled), or after
3 minutes. A settled board is held for 3 s before the reseed so you can see it.

Options:
  --opt seed=N        RNG seed (default: from the clock, logged); runs are reproducible
  --opt density=0.3   initial live-cell fraction (quantised to 1/256)
  --opt catchup=4     max generations computed in one render() after skipped frames

Simulation: the whole board is ONE Python int of W*H bits (row-major, cell
(0, 0) is the most significant bit), so every step is a few dozen big-int
operations that run in C, with no per-cell Python loop: rotate west/east within
each row (shift plus column masks for the wraparound), build the horizontal
3-cell sum as two bit-planes, rotate those north/south, add the three 2-bit sums
with bit-sliced full adders and apply B3/S23 as "sum of the 3x3 block == 3, or
== 4 and alive". Ages are a saturating 3-bit bit-sliced counter (three more
ints), the trail is two "died" planes.

Drawing: only when the generation changes (every 3rd frame at 12 fps), build
an RGB image: per band refill a "1" mask image with `mask.frombytes(band.to_bytes(...))`
as the mask and `paste(colour, mask=...)` onto black, 6 pastes, all C. Every frame is
then a single full-frame SetImage of the cached image, so the cost does not
depend on how many cells are alive.
"""

from __future__ import annotations

import collections
import logging
import random
import time
from typing import Any, Deque, Dict, List, Tuple

from PIL import Image

from ledpanel.plugin import Plugin, PluginContext

log = logging.getLogger(__name__)

FRAMES_PER_GEN = 3
CYCLE_WINDOW = 30  # generations of history checked for repeats
MIN_POPULATION = 24  # below this the board is "dead"
HOLD_GENS = 12  # generations a settled board stays visible before the reseed (3 s)
MAX_GENS = 720  # reseed after this many generations (3 min at 4 gens/s)
OLD_AGE = 6  # generations alive from which a cell counts as old

# (band name, colour). Order matters only in that bands are disjoint anyway.
COLOURS: List[Tuple[str, Tuple[int, int, int]]] = [
    ("trail2", (22, 0, 34)),
    ("trail1", (60, 0, 90)),
    ("newborn", (60, 230, 255)),
    ("young", (40, 220, 40)),
    ("mature", (220, 190, 0)),
    ("old", (255, 70, 0)),
]


class Board:
    """Bit-parallel Game of Life on a W x H torus, the whole board in one int."""

    def __init__(self, width: int, height: int) -> None:
        if width < 3 or height < 3:
            raise ValueError("board must be at least 3x3")
        self.w = width
        self.h = height
        self.n = width * height
        self.full = (1 << self.n) - 1
        row_msb = 1 << (width - 1)  # x = 0 within a row
        col0 = 0
        for y in range(height):
            col0 |= row_msb << (width * y)
        self.col_first = col0  # every row's x = 0 bit
        self.col_last = col0 >> (width - 1)  # every row's x = W-1 bit
        self.top_shift = self.n - width

    # --- shifts: result[x, y] = board[x -/+ 1, y] or board[x, y -/+ 1], wrapping

    def west(self, b: int) -> int:
        """Value of the west neighbour (x - 1) at every cell."""
        return ((b >> 1) & ~self.col_first) | ((b << (self.w - 1)) & self.col_first)

    def east(self, b: int) -> int:
        """Value of the east neighbour (x + 1) at every cell."""
        return ((b << 1) & ~self.col_last & self.full) | ((b >> (self.w - 1)) & self.col_last)

    def north(self, b: int) -> int:
        """Value of the north neighbour (y - 1) at every cell."""
        return (b >> self.w) | ((b << self.top_shift) & self.full)

    def south(self, b: int) -> int:
        """Value of the south neighbour (y + 1) at every cell."""
        return ((b << self.w) & self.full) | (b >> self.top_shift)

    def step(self, b: int) -> int:
        """One B3/S23 generation, all bitwise."""
        w, e = self.west(b), self.east(b)
        # horizontal 3-sum (w + b + e) as bits h0 (1s) and h1 (2s)
        we = w ^ e
        h0 = we ^ b
        h1 = (w & e) | (b & we)
        # add the 2-bit sums of the rows above, here and below
        a0, a1 = self.north(h0), self.north(h1)
        c0, c1 = self.south(h0), self.south(h1)
        ac = a0 ^ c0
        t0 = ac ^ h0  # bit 0 of the 3x3 sum
        k0 = (a0 & c0) | (h0 & ac)  # carry into bit 1
        x1 = a1 ^ c1 ^ h1
        k1 = (a1 & c1) | (h1 & (a1 ^ c1))  # carry into bit 2 from the 2s column
        t1 = x1 ^ k0
        k2 = x1 & k0  # second carry into bit 2
        t2 = k1 ^ k2
        t3 = k1 & k2
        # 3x3 sum (cell included) == 3 -> alive; == 4 -> keep the cell's state
        nt3 = ~t3
        return ((t0 & t1 & ~t2 & nt3) | (b & ~t0 & ~t1 & t2 & nt3)) & self.full

    def randomize(self, rng: random.Random, density: float) -> int:
        """Random board, each cell alive with probability ~density (1/256 steps), bitwise."""
        level = max(0, min(256, int(round(density * 256))))
        if level >= 256:
            return self.full
        b = 0
        for i in range(8):  # binary fraction level/256, least significant bit first
            r = rng.getrandbits(self.n)
            b = (b | r) if (level >> i) & 1 else (b & r)
        return b

    def from_cells(self, cells: List[Tuple[int, int]]) -> int:
        b = 0
        for x, y in cells:
            b |= self.bit(x, y)
        return b

    def bit(self, x: int, y: int) -> int:
        return 1 << (self.n - 1 - ((y % self.h) * self.w + (x % self.w)))

    def cells(self, b: int) -> List[Tuple[int, int]]:
        """(x, y) of every set bit, sorted (slow; for tests)."""
        return [(x, y) for y in range(self.h) for x in range(self.w) if b & self.bit(x, y)]

    def to_bytes(self, b: int) -> bytes:
        return b.to_bytes(self.n // 8, "big")


def popcount(b: int) -> int:
    return bin(b).count("1")


class Life:
    """Board plus age planes, trail planes and reseed logic."""

    def __init__(self, board: Board, seed: int, density: float) -> None:
        self.board = board
        self.seed = seed
        self.density = density
        self.reseeds = 0
        self.reset(0)

    def reset(self, counter: int) -> None:
        self.reseeds = counter
        rng = random.Random(self.seed * 1000003 + counter)
        self.cur = self.board.randomize(rng, self.density)
        self.age = [0, 0, 0]  # bit-sliced saturating counter: generations survived
        self.trail1 = 0  # died in the last generation
        self.trail2 = 0  # died the generation before
        self.newborn = self.cur  # a fresh board shows as all newborn
        self.gens = 0  # generations since this seed
        self.history: Deque[int] = collections.deque()
        self.seen: Dict[int, int] = {}  # board -> times in history
        self.settled_at = -1  # generation the board was found dead or cycling
        self._remember(self.cur)

    def _remember(self, b: int) -> None:
        self.history.append(b)
        self.seen[b] = self.seen.get(b, 0) + 1
        if len(self.history) > CYCLE_WINDOW:
            old = self.history.popleft()
            left = self.seen[old] - 1
            if left:
                self.seen[old] = left
            else:
                del self.seen[old]

    def advance(self) -> None:
        """One generation, or a reseed when it is due."""
        if self.reseed_due():
            self.reset(self.reseeds + 1)
            return
        board = self.board
        cur = self.cur
        nxt = board.step(cur)
        survivors = cur & nxt
        died = cur & ~nxt
        # saturating increment of the age counter for survivors, zero elsewhere
        c0, c1, c2 = self.age
        inc = survivors & ~(c0 & c1 & c2)
        n0 = c0 ^ inc
        carry = c0 & inc
        n1 = c1 ^ carry
        carry &= c1
        n2 = c2 ^ carry
        self.age = [n0 & survivors, n1 & survivors, n2 & survivors]
        self.newborn = nxt & ~cur
        self.trail2 = self.trail1 & ~nxt
        self.trail1 = died
        self.cur = nxt
        self.gens += 1
        if self.settled_at < 0 and (nxt in self.seen or popcount(nxt) < MIN_POPULATION):
            self.settled_at = self.gens
        self._remember(nxt)

    def reseed_due(self) -> bool:
        if self.gens >= MAX_GENS:
            return True
        return self.settled_at >= 0 and self.gens - self.settled_at >= HOLD_GENS

    def bands(self) -> Dict[str, int]:
        c0, c1, c2 = self.age
        # with a 3-bit counter, age >= OLD_AGE (6) is c2 & c1
        old = c2 & c1 & self.cur
        mature = ((c1 & c0 & ~c2) | (c2 & ~c1)) & self.cur  # age 3, 4, 5
        young = self.cur & ~self.newborn & ~old & ~mature  # age 1, 2
        return {
            "newborn": self.newborn,
            "young": young,
            "mature": mature,
            "old": old,
            "trail1": self.trail1 & ~self.cur,
            "trail2": self.trail2 & ~self.cur & ~self.trail1,
        }


class LifePlugin(Plugin):
    name = "life"
    fps = 12.0

    def setup(self, ctx: PluginContext) -> None:
        super().setup(ctx)
        if ctx.width % 8:
            raise ValueError("life needs a width that is a multiple of 8")
        seed = ctx.opt("seed", None, int)
        if seed is None:
            seed = int(time.time()) % 1000000
        self.seed = seed
        self.density = ctx.opt("density", 0.3, float)
        if not 0.0 < self.density <= 1.0:
            raise ValueError(f"density must be in (0, 1], got {self.density}")
        self.catchup = max(1, ctx.opt("catchup", 4, int))
        self.board = Board(ctx.width, ctx.height)
        self.size = (ctx.width, ctx.height)
        self.black = Image.new("RGB", self.size, (0, 0, 0))
        self.mask = Image.new("1", self.size, 0)
        self.gen_rate = self.fps / FRAMES_PER_GEN
        log.info("life: seed=%d density=%.2f", self.seed, self.density)
        self._restart()

    def _restart(self) -> None:
        self.life = Life(self.board, self.seed, self.density)
        self.gen = 0  # wall-clock generation index last shown
        self.image = self._draw()

    def _draw(self) -> Any:
        img = self.black.copy()
        bands = self.life.bands()
        mask = self.mask
        for band, colour in COLOURS:
            bits = bands[band]
            if bits:
                # refill the one mask image in place: cheaper than Image.frombytes()
                mask.frombytes(self.board.to_bytes(bits))
                img.paste(colour, (0, 0), mask)
        return img

    def update(self, t: float) -> None:
        """Advance the simulation to the generation that time t implies."""
        target = int(t * self.gen_rate)
        if target < self.gen:  # time went backwards: start over
            self._restart()
        steps = target - self.gen
        if steps <= 0:
            return
        for _ in range(min(steps, self.catchup)):
            self.life.advance()
        self.gen = target
        self.image = self._draw()

    def render(self, canvas: Any, t: float) -> None:
        self.update(t)
        canvas.SetImage(self.image)


PLUGIN = LifePlugin
