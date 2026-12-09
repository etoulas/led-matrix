from __future__ import annotations

import os

import pytest
from PIL import Image

from ledpanel.backend import HeadlessCanvas
from ledpanel.plugin import PluginContext, load_plugin
from plugins.fractal import (
    CYCLE_STEP,
    HERE,
    HOLD,
    PALETTES,
    FractalPlugin,
    frame_order,
    make_palette,
    rotate_colors,
)

EXPECTED_FRAMES = {"julia": 160, "mandel": 120}


def ctx(**options: str) -> PluginContext:
    return PluginContext(64, 64, dict(options), "/nonexistent")


def setup(**options: str) -> FractalPlugin:
    plugin = load_plugin("fractal")
    assert isinstance(plugin, FractalPlugin)
    plugin.setup(ctx(**options))
    return plugin


def render(plugin, n):
    """Rendered frame n."""
    canvas = HeadlessCanvas(64, 64)
    canvas.Fill(9, 9, 9)
    plugin.show(canvas, n)
    return canvas


# --- sheets -----------------------------------------------------------------


@pytest.mark.parametrize("mode", ["julia", "mandel"])
def test_sheet_shape(mode):
    img = Image.open(os.path.join(HERE, mode + ".png"))
    assert img.mode == "P"
    assert img.size == (64, 64 * EXPECTED_FRAMES[mode])
    hist = img.histogram()
    assert hist[0] > 0  # some inside-the-set pixels somewhere
    assert sum(1 for n in hist[1:] if n) > 200  # smooth gradients use most indices


def _frames(mode):
    img = Image.open(os.path.join(HERE, mode + ".png"))
    data = img.tobytes()
    return [data[i * 4096 : (i + 1) * 4096] for i in range(img.size[1] // 64)]


def _diff(a: bytes, b: bytes) -> float:
    """Mean cyclic index distance (inside vs outside counts as 128)."""
    total = 0
    for x, y in zip(a, b):
        if x and y:
            d = abs(x - y)
            total += min(d, 255 - d)
        elif x != y:
            total += 128
    return total / len(a)


def test_julia_loop_is_seamless():
    frames = _frames("julia")
    steps = [_diff(frames[i], frames[i + 1]) for i in range(len(frames) - 1)]
    seam = _diff(frames[-1], frames[0])
    assert seam <= max(steps)
    assert seam <= 2 * sum(steps) / len(steps)


# --- playback ---------------------------------------------------------------


def test_discovered_and_fills_the_panel():
    for mode in ("julia", "mandel"):
        canvas = render(setup(mode=mode), 36)
        assert all(p != (9, 9, 9) for row in canvas.pixels for p in row)
        assert canvas.lit() > 1000


def test_frame_order():
    assert frame_order("julia", 4) == [0, 1, 2, 3]
    assert frame_order("mandel", 4) == [0, 1, 2, 3, 2, 1]
    plugin = setup(mode="mandel")
    n = EXPECTED_FRAMES["mandel"]
    assert len(plugin.order) == 2 * n - 2
    h = HOLD["mandel"]
    assert plugin.frame_at(0) == 0
    assert plugin.frame_at((n - 1) * h) == n - 1
    assert plugin.frame_at((n + 9) * h) == n - 11  # on the way back out


@pytest.mark.parametrize("mode", ["julia", "mandel"])
def test_animation_is_periodic(mode):
    plugin = setup(mode=mode, cycle="0")  # with cycling, the palette has its own period
    assert render(plugin, 15).pixels == render(plugin, 15 + plugin.period).pixels
    assert render(plugin, 15).pixels != render(plugin, 40).pixels


@pytest.mark.parametrize("mode", ["julia", "mandel"])
def test_every_animation_frame_is_held_equally(mode):
    plugin = setup(mode=mode)
    shown = [plugin.frame_at(n) for n in range(plugin.period)]
    runs, count = [], 1
    for a, b in zip(shown, shown[1:]):
        if a == b:
            count += 1
        else:
            runs.append(count)
            count = 1
    assert set(runs) == {HOLD[mode]}


def test_render_advances_one_frame_per_call():
    plugin = setup(mode="mandel")
    a, b = HeadlessCanvas(64, 64), HeadlessCanvas(64, 64)
    plugin.render(a, 0.0)
    plugin.render(b, 0.0)  # same t: still the next frame
    assert a.pixels == render(plugin, 0).pixels
    assert b.pixels == render(plugin, 1).pixels


@pytest.mark.parametrize("mode", ["julia", "mandel"])
def test_cycle_off_matches_cycle_on_at_rotation_zero(mode):
    baked, live = setup(mode=mode, cycle="0"), setup(mode=mode)
    assert baked.rgb and not live.rgb
    assert render(baked, 0).pixels == render(live, 0).pixels


def test_cycle_changes_colours_but_keeps_black():
    # julia holds each frame for 2 renders: the palette still turns in between.
    # Use the first frame that has points inside the set (index 0).
    plugin = setup(cycle="1", mode="julia")
    assert CYCLE_STEP > 0
    t0 = next(
        n for n in range(0, plugin.period, 2) if 0 in plugin.frames[plugin.frame_at(n)].tobytes()
    )
    t1 = t0 + 1
    assert plugin.frame_at(t0) == plugin.frame_at(t1)
    a, b = render(plugin, t0), render(plugin, t1)
    assert a.pixels != b.pixels
    idx = plugin.frames[plugin.frame_at(t0)].tobytes()
    inside = [i for i, v in enumerate(idx) if v == 0]
    assert inside
    for t in (t0, t1, t0 + 66, t0 + 119):
        canvas = render(plugin, t)
        frame = plugin.frames[plugin.frame_at(t)].tobytes()
        for i, v in enumerate(frame):
            if v == 0:  # inside the set: black under every rotation
                assert canvas.pixels[i // 64][i % 64] == (0, 0, 0)


def test_palette_helpers():
    pal = make_palette(PALETTES["fire"])
    assert len(pal) == 768
    assert pal[:3] == b"\x00\x00\x00"
    for k in (0, 1, 100, 254, 255, 300):
        rot = rotate_colors(pal, k)
        assert len(rot) == 768
        assert rot[:3] == b"\x00\x00\x00"
        assert sorted(rot[i : i + 3] for i in range(3, 768, 3)) == sorted(
            pal[i : i + 3] for i in range(3, 768, 3)
        )
    assert rotate_colors(pal, 255) == pal
    assert rotate_colors(pal, 1)[3:6] == pal[6:9]


@pytest.mark.parametrize("name", sorted(PALETTES))
def test_every_palette_renders(name):
    canvas = render(setup(palette=name), 60)
    assert canvas.lit() > 1000


def test_rejects_bad_options():
    with pytest.raises(ValueError):
        setup(mode="nope")
    with pytest.raises(ValueError):
        setup(palette="nope")


def test_cycle_is_the_default():
    assert setup().cycle
    assert not setup(cycle="0").cycle
