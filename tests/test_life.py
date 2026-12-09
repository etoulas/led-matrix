from __future__ import annotations

import random

import pytest

from ledpanel.backend import HeadlessCanvas
from ledpanel.plugin import PluginContext, load_plugin
from plugins.life import (
    COLOURS,
    HOLD_GENS,
    MAX_GENS,
    Board,
    Life,
    LifePlugin,
    popcount,
)


def ctx(**options: str) -> PluginContext:
    return PluginContext(64, 64, dict(options), "/nonexistent")


def render(plugin, t):
    canvas = HeadlessCanvas(64, 64)
    canvas.Fill(9, 9, 9)
    plugin.render(canvas, t)
    return canvas


def naive_step(cells, w, h):
    alive = set(cells)
    out = set()
    for y in range(h):
        for x in range(w):
            n = sum(
                ((x + dx) % w, (y + dy) % h) in alive
                for dx in (-1, 0, 1)
                for dy in (-1, 0, 1)
                if dx or dy
            )
            if n == 3 or (n == 2 and (x, y) in alive):
                out.add((x, y))
    return sorted(out, key=lambda c: (c[1], c[0]))


# --- board ------------------------------------------------------------------


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("size", [(64, 64), (16, 8)])
def test_step_matches_naive(seed, size):
    w, h = size
    board = Board(w, h)
    b = board.randomize(random.Random(seed), 0.35)
    for _ in range(3):
        expected = naive_step(board.cells(b), w, h)
        b = board.step(b)
        assert board.cells(b) == expected


def test_shifts_wrap():
    board = Board(64, 64)
    b = board.bit(0, 0)
    assert board.west(b) == board.bit(1, 0)  # (1,0)'s west neighbour is (0,0)
    assert board.east(b) == board.bit(63, 0)
    assert board.north(b) == board.bit(0, 1)
    assert board.south(b) == board.bit(0, 63)


def test_blinker_oscillates_across_the_seam():
    board = Board(64, 64)
    horiz = board.from_cells([(63, 0), (0, 0), (1, 0)])
    vert = board.from_cells([(0, 63), (0, 0), (0, 1)])
    assert board.step(horiz) == vert
    assert board.step(vert) == horiz


def test_glider_travels_around_the_torus():
    board = Board(64, 64)
    glider = [(1, 0), (2, 1), (0, 2), (1, 2), (2, 2)]
    b = board.from_cells(glider)
    for _ in range(4):
        b = board.step(b)
    assert b == board.from_cells([(x + 1, y + 1) for x, y in glider])
    for _ in range(4 * 63):  # 64 diagonal moves in total: back home
        b = board.step(b)
    assert b == board.from_cells(glider)


def test_random_density():
    board = Board(64, 64)
    n = popcount(board.randomize(random.Random(7), 0.3))
    assert 0.27 * 4096 < n < 0.33 * 4096
    assert board.randomize(random.Random(7), 1.0) == board.full


def test_bytes_layout_matches_pil():
    from PIL import Image

    board = Board(64, 64)
    b = board.from_cells([(0, 0), (5, 3), (63, 63)])
    img = Image.frombytes("1", (64, 64), board.to_bytes(b))
    lit = [(x, y) for y in range(64) for x in range(64) if img.getpixel((x, y))]
    assert lit == [(0, 0), (5, 3), (63, 63)]


# --- ages and reseeding -----------------------------------------------------


def test_age_bands_and_trail():
    board = Board(64, 64)
    life = Life(board, 1, 0.3)
    block = board.from_cells([(10, 10), (11, 10), (10, 11), (11, 11)])
    blinker = board.from_cells([(30, 30), (31, 30), (32, 30)])
    life.cur = block | blinker
    life.newborn = life.cur
    life.age = [0, 0, 0]
    life.advance()
    bands = life.bands()
    assert bands["young"] == block | board.from_cells([(31, 30)])
    assert bands["newborn"] == board.from_cells([(31, 29), (31, 31)])
    assert bands["trail1"] == board.from_cells([(30, 30), (32, 30)])
    life.advance()
    life.advance()
    assert life.bands()["mature"] & block == block  # age 3
    life.advance()
    life.advance()
    assert life.bands()["mature"] & block == block  # age 5
    life.advance()
    bands = life.bands()
    assert bands["old"] & block == block
    # bands are disjoint
    seen = 0
    for name, _ in COLOURS:
        assert bands[name] & seen == 0
        seen |= bands[name]


def test_reseed_on_still_life():
    board = Board(64, 64)
    life = Life(board, 1, 0.3)
    life.cur = board.from_cells([(10, 10), (11, 10), (10, 11), (11, 11)])
    life.advance()
    assert life.settled_at == 1
    for _ in range(HOLD_GENS):  # the settled board stays on screen
        life.advance()
    assert life.reseeds == 0
    life.advance()
    assert life.reseeds == 1 and popcount(life.cur) > 1000


def test_reseed_on_cycle():
    board = Board(64, 64)
    life = Life(board, 1, 0.3)
    # 40 blinkers: population above the minimum, period 2
    cells = []
    for i in range(10):
        cells += [(i * 6, 5), (i * 6 + 1, 5), (i * 6 + 2, 5)]
        cells += [(i * 6, 40), (i * 6 + 1, 40), (i * 6 + 2, 40)]
    life.cur = board.from_cells(cells)
    life.history.clear()
    life.seen.clear()
    life._remember(life.cur)
    for _ in range(2):
        life.advance()
    assert life.settled_at == 2
    for _ in range(HOLD_GENS):
        life.advance()
    assert life.reseeds == 0
    life.advance()
    assert life.reseeds == 1


def test_reseed_after_max_gens():
    life = Life(Board(64, 64), 3, 0.3)
    life.gens = MAX_GENS
    life.advance()
    assert life.reseeds == 1 and life.gens == 0


def test_reseeds_differ_and_are_deterministic():
    a = Life(Board(64, 64), 5, 0.3)
    b = Life(Board(64, 64), 5, 0.3)
    assert a.cur == b.cur
    a.reset(1)
    assert a.cur != b.cur


# --- plugin -----------------------------------------------------------------


def test_discovered_and_overwrites_stale_pixels():
    plugin = load_plugin("life")
    assert isinstance(plugin, LifePlugin)
    plugin.setup(ctx(seed="1"))
    canvas = render(plugin, 2.0)
    assert all(p != (9, 9, 9) for row in canvas.pixels for p in row)
    assert 300 < canvas.lit() < 3000


def test_options():
    plugin = LifePlugin()
    plugin.setup(ctx(seed="42", density="0.5", catchup="2"))
    assert (plugin.seed, plugin.density, plugin.catchup) == (42, 0.5, 2)
    assert 0.45 < popcount(plugin.life.cur) / 4096 < 0.55
    with pytest.raises(ValueError):
        LifePlugin().setup(ctx(density="0"))


def test_generation_timing_and_catchup():
    plugin = LifePlugin()
    plugin.setup(ctx(seed="1", catchup="3"))
    plugin.render(HeadlessCanvas(64, 64), 0.2)  # gen 0 still
    assert plugin.life.gens == 0
    plugin.render(HeadlessCanvas(64, 64), 0.5)  # 4 gens/s -> gen 2
    assert plugin.life.gens == 2
    plugin.render(HeadlessCanvas(64, 64), 10.0)  # 38 gens behind: only 3 computed
    assert plugin.life.gens == 5 and plugin.gen == 40
    plugin.render(HeadlessCanvas(64, 64), 1.0)  # time went backwards: restart
    assert plugin.life.gens == 3  # min(4, catchup)


def test_same_seed_same_frames():
    frames = []
    for _ in range(2):
        plugin = LifePlugin()
        plugin.setup(ctx(seed="9"))
        frames.append([render(plugin, t).pixels for t in (0.0, 0.3, 0.6)])
    assert frames[0] == frames[1]
