from __future__ import annotations

import pytest

from ledpanel.backend import HeadlessCanvas
from ledpanel.plugin import PluginContext, load_plugin
from plugins.rain import (
    GH,
    GLYPHS,
    GW,
    LOOP,
    SCHEMES,
    RainPlugin,
    column_cells,
    glyph_at,
    make_columns,
)


def ctx(**options: str) -> PluginContext:
    return PluginContext(64, 64, dict(options), "/nonexistent")


def render(plugin, t):
    canvas = HeadlessCanvas(64, 64)
    canvas.Fill(9, 9, 9)
    plugin.render(canvas, t)
    return canvas


@pytest.fixture(scope="module")
def rain():
    plugin = load_plugin("rain")
    plugin.setup(ctx())
    return plugin


def test_discovered_and_overwrites_everything(rain):
    assert isinstance(rain, RainPlugin)
    canvas = render(rain, 1.3)
    assert all(p != (9, 9, 9) for row in canvas.pixels for p in row)
    assert 200 < canvas.lit() < 3000


def test_loop_seam(rain):
    period = LOOP / rain.fps
    for t in (0.04, 2.5, 7.9):
        assert render(rain, t).pixels == render(rain, t + period).pixels
    assert render(rain, 0.04).pixels != render(rain, 0.5).pixels


def test_periodic_by_construction():
    columns = make_columns(16, 13)
    for f in (0, 17, 119):
        for c, drops in enumerate(columns):
            cells = column_cells(drops, 13, f)
            assert cells == column_cells(drops, 13, f + LOOP)
            for r, d in cells.items():
                assert glyph_at(c, r, d, f) == glyph_at(c, r, d, f + LOOP)


def test_drops_move_and_cover_panel():
    columns = make_columns(16, 13)
    for drops in columns:
        heads = {drops[0].head(f) for f in range(LOOP)}
        assert len(heads) > 13  # the drop really travels
    lit = [sum(len(column_cells(d, 13, f)) for d in columns) for f in range(LOOP)]
    assert min(lit) > 20 and max(lit) < 16 * 13


def test_head_is_brightest_and_tail_flickers(rain):
    img = rain.frames[5]
    # head cells are near-white: every channel high
    heads = 0
    for c, drops in enumerate(rain.columns):
        for r, d in column_cells(drops, rain.rows, 5).items():
            if d == 0:
                px = [img.getpixel((c * 4 + x, r * 5 + y)) for x in range(GW) for y in range(GH)]
                assert max(min(p) for p in px) > 150
                heads += 1
    assert heads > 0
    changed = sum(
        glyph_at(c, r, 3, f) != glyph_at(c, r, 3, 0)
        for c in range(16)
        for r in range(13)
        for f in range(0, LOOP, 2)
    )
    assert 0 < changed < 16 * 13 * LOOP // 2 // 3


def test_glyphs_are_3x4_and_distinct():
    shapes = [g.replace("|", "") for g in GLYPHS]
    assert all(len(s) == GW * GH for s in shapes)
    assert len(set(shapes)) == len(shapes)


@pytest.mark.parametrize("color", list(SCHEMES))
def test_color_option(color):
    plugin = RainPlugin()
    plugin.setup(ctx(color=color))
    head, base = SCHEMES[color]
    channel = max(range(3), key=lambda i: base[i])
    colors = plugin.frames[0].getcolors(4096)
    lit = [c for _, c in colors if c != (0, 0, 0)]
    assert lit and all(c[channel] == max(c) for c in lit)


def test_rejects_unknown_color():
    with pytest.raises(ValueError):
        load_plugin("rain").setup(ctx(color="pink"))
