from __future__ import annotations

from PIL import Image

from ledpanel.backend import HeadlessCanvas
from ledpanel.plugin import PluginContext, load_plugin
from plugins.pelican import SHEET, PelicanPlugin

FRAMES = 192


def setup() -> PelicanPlugin:
    plugin = load_plugin("pelican")
    assert isinstance(plugin, PelicanPlugin)
    plugin.setup(PluginContext(64, 64, {}, "/nonexistent"))
    return plugin


def test_sheet_shape():
    img = Image.open(SHEET)
    assert img.mode == "RGB"
    assert img.size == (64, 64 * FRAMES)


def test_fills_the_panel_and_advances_per_render():
    plugin = setup()
    assert len(plugin.frames) == FRAMES
    a, b = HeadlessCanvas(64, 64), HeadlessCanvas(64, 64)
    a.Fill(9, 9, 9)
    plugin.render(a, 0.0)
    plugin.render(b, 0.0)  # same t: still the next frame
    assert all(p != (9, 9, 9) for row in a.pixels for p in row)
    assert a.pixels != b.pixels


def test_loops():
    plugin = setup()
    first = HeadlessCanvas(64, 64)
    plugin.render(first, 0.0)
    for _ in range(FRAMES - 1):
        plugin.render(HeadlessCanvas(64, 64), 0.0)
    again = HeadlessCanvas(64, 64)
    plugin.render(again, 0.0)
    assert again.pixels == first.pixels


def test_seam_is_no_bigger_than_a_normal_step():
    frames = setup().frames

    def diff(a, b):
        return sum(abs(x - y) for x, y in zip(a.tobytes(), b.tobytes()))

    steps = [diff(frames[i], frames[i + 1]) for i in range(0, FRAMES - 1, 8)]
    assert diff(frames[-1], frames[0]) <= 1.5 * max(steps)
