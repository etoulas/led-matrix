from __future__ import annotations

import pytest

from ledpanel.backend import HeadlessCanvas
from ledpanel.plugin import PluginContext, load_plugin
from plugins.fire import FRAMES, FirePlugin, index_frames, loop_frames


def ctx(**options: str) -> PluginContext:
    return PluginContext(64, 64, dict(options), "/nonexistent")


def render(plugin, t):
    canvas = HeadlessCanvas(64, 64)
    canvas.Fill(9, 9, 9)
    plugin.render(canvas, t)
    return canvas


@pytest.fixture(scope="module")
def fire():
    plugin = load_plugin("fire")
    plugin.setup(ctx())
    return plugin


def brightness(row):
    return sum(sum(p) for p in row) / len(row)


def test_fire_is_discovered_and_overwrites_the_whole_frame(fire):
    assert isinstance(fire, FirePlugin)
    canvas = render(fire, 1.0)
    assert all(p != (9, 9, 9) for row in canvas.pixels for p in row)
    assert len(fire.frames) == FRAMES
    assert all(img.mode == "RGB" and img.size == (64, 64) for img in fire.frames)


def test_fire_loops(fire):
    period = FRAMES / fire.fps
    assert render(fire, 0.5).pixels == render(fire, 0.5 + period).pixels
    assert render(fire, 0.5).pixels != render(fire, 1.0).pixels


def test_loop_seam_is_no_bigger_than_a_normal_step():
    frames = [img.tobytes() for img in index_frames(64, 64)]

    def diff(a, b):
        return sum(abs(x - y) for x, y in zip(a, b)) / len(a)

    steps = [diff(frames[i], frames[i + 1]) for i in range(FRAMES - 1)]
    seam = diff(frames[-1], frames[0])
    assert seam <= 1.5 * sum(steps) / len(steps)


def test_loop_frames_blends_overflow_into_start():
    sim = [[i] * 4 for i in range(10)]  # frame i has value i everywhere
    out = loop_frames(sim, 6, 3)
    assert len(out) == 6
    assert out[0] == sim[6]  # natural successor of frame 5
    assert out[3:] == sim[3:6]
    assert sim[6][0] > out[1][0] > sim[1][0]
    with pytest.raises(ValueError):
        loop_frames(sim, 9, 3)


def test_fire_is_deterministic():
    a = [img.tobytes() for img in index_frames(64, 64)]
    b = [img.tobytes() for img in index_frames(64, 64)]
    assert a == b


def test_bottom_is_brighter_than_top(fire):
    for t in (0.0, 2.0, 5.5):
        rows = render(fire, t).pixels
        bottom = sum(brightness(r) for r in rows[-16:]) / 16
        top = sum(brightness(r) for r in rows[:16]) / 16
        assert bottom > 3 * top
        assert bottom > 200  # the base really burns


def test_top_has_dark_sky_and_rare_white(fire):
    whites = 0
    for img in fire.frames:
        data = img.tobytes()
        whites += sum(1 for i in range(0, len(data), 3) if min(data[i : i + 3]) > 200)
    assert whites / (FRAMES * 4096) < 0.02


@pytest.mark.parametrize("name,channel", [("ember", 0), ("blue", 2), ("green", 1)])
def test_palette_option(name, channel):
    plugin = FirePlugin()
    plugin.setup(ctx(palette=name))
    assert plugin.palette_name == name
    rows = render(plugin, 1.0).pixels
    # the dominant channel of the flame body matches the palette
    totals = [sum(p[c] for row in rows[40:] for p in row) for c in range(3)]
    assert max(range(3), key=lambda c: totals[c]) == channel


def test_rejects_unknown_palette():
    with pytest.raises(ValueError):
        load_plugin("fire").setup(ctx(palette="purple"))
