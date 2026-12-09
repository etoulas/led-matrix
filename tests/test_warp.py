from __future__ import annotations

import math

import pytest

from ledpanel.backend import HeadlessCanvas
from ledpanel.plugin import PluginContext, load_plugin
from plugins.warp import (
    BURST_AT,
    BURST_LEN,
    CALM_SPEED,
    DEPTH,
    FPS,
    LOOP,
    MAX_PIXELS,
    PERIOD,
    WRAPS,
    WarpPlugin,
    burst,
    make_stars,
    speed,
    star_pixels,
    travel,
)


def ctx(**options: str) -> PluginContext:
    return PluginContext(64, 64, dict(options), "/nonexistent")


def setup(**options: str) -> WarpPlugin:
    plugin = load_plugin("warp")
    plugin.setup(ctx(**options))
    assert isinstance(plugin, WarpPlugin)
    return plugin


class CountingCanvas(HeadlessCanvas):
    def __init__(self) -> None:
        super().__init__(64, 64)
        self.set_pixels = 0
        self.set_images = 0

    def SetPixel(self, x, y, r, g, b):  # noqa: N802
        self.set_pixels += 1
        super().SetPixel(x, y, r, g, b)

    def SetImage(self, image, offset_x=0, offset_y=0, unsafe=True):  # noqa: N802
        self.set_images += 1
        super().SetImage(image, offset_x, offset_y, unsafe)


def render(plugin, t):
    canvas = CountingCanvas()
    canvas.Fill(9, 9, 9)
    plugin.render(canvas, t)
    return canvas


@pytest.fixture(scope="module")
def stars():
    return setup()


@pytest.fixture(scope="module")
def tunnel():
    return setup(mode="tunnel")


# --- stars -------------------------------------------------------------------


def test_travel_is_the_integral_of_speed():
    dt = 0.001
    for t in (1.0, BURST_AT + 1.0, BURST_AT + BURST_LEN / 2, 45.0):
        numeric = (travel(t + dt) - travel(t - dt)) / (2 * dt)
        assert numeric == pytest.approx(speed(t), rel=1e-4)
    assert travel(0.0) == 0.0
    assert travel(PERIOD) == pytest.approx(WRAPS * DEPTH)
    assert speed(1.0) == pytest.approx(CALM_SPEED)


def test_burst_schedule():
    assert burst(BURST_AT - 1) == 0.0
    assert burst(BURST_AT + BURST_LEN / 2) == pytest.approx(1.0)
    assert burst(BURST_AT + BURST_LEN + 0.1) == 0.0
    assert burst(PERIOD + BURST_AT + BURST_LEN / 2) == pytest.approx(1.0)


def test_star_scene_is_periodic():
    st = make_stars()
    for t in (0.0, 7.25, BURST_AT + 2.0):
        assert star_pixels(st, t) == star_pixels(st, t + PERIOD)
    assert star_pixels(st, 1.0) != star_pixels(st, 1.5)


def test_stars_draw_and_overwrite_stale_pixels(stars):
    canvas = render(stars, 1.0)
    assert canvas.lit() > 60
    assert all(p != (9, 9, 9) for row in canvas.pixels for p in row)


def test_stars_setpixel_budget_over_the_whole_loop(stars):
    counts = [len(f) for f in stars.frames]
    assert len(counts) == round(PERIOD * FPS)
    assert max(counts) <= MAX_PIXELS
    worst = max(range(len(counts)), key=counts.__getitem__)
    canvas = render(stars, worst / FPS + 0.01)
    assert canvas.set_pixels == counts[worst] <= MAX_PIXELS
    assert canvas.set_images == 0
    # the worst moment is inside the burst
    assert BURST_AT < worst / FPS < BURST_AT + BURST_LEN


def test_burst_has_longer_streaks():
    st = make_stars()
    calm = len(star_pixels(st, 5.0))
    peak = len(star_pixels(st, BURST_AT + BURST_LEN / 2))
    assert peak > 1.5 * calm


def test_stars_loop_seam(stars):
    t = 3.0 + 0.01
    assert render(stars, t).pixels == render(stars, t + PERIOD).pixels


# --- tunnel ------------------------------------------------------------------


def test_tunnel_is_one_setimage_and_overwrites_stale_pixels(tunnel):
    canvas = render(tunnel, 0.5)
    assert canvas.set_images == 1 and canvas.set_pixels == 4096  # headless SetImage fans out
    assert all(p != (9, 9, 9) for row in canvas.pixels for p in row)
    assert canvas.pixels[31][31] == (0, 0, 0)  # dark far end
    assert canvas.lit() > 3000


def test_tunnel_loop_seam(tunnel):
    first = tunnel.images[0].tobytes()
    assert tunnel.tunnel_frame(LOOP).tobytes() == first
    assert tunnel.images[1].tobytes() != first
    assert tunnel.images[LOOP - 1].tobytes() != first
    t = 0.3
    assert render(tunnel, t).pixels == render(tunnel, t + LOOP / FPS).pixels


def test_tunnel_moves(tunnel):
    frames = {im.tobytes() for im in tunnel.images}
    assert len(frames) == LOOP


# --- options -----------------------------------------------------------------


def test_default_mode_is_stars(stars):
    assert stars.mode == "stars"


def test_rejects_unknown_mode():
    with pytest.raises(ValueError):
        load_plugin("warp").setup(ctx(mode="hyperdrive"))


def test_frame_index_handles_long_runs(stars, tunnel):
    for plugin in (stars, tunnel):
        render(plugin, 1e6 + math.pi)
