from __future__ import annotations

import pytest

from ledpanel.backend import HeadlessCanvas
from ledpanel.plugin import PluginContext, load_plugin
from plugins.hourglass import (
    FLIP_PAUSE,
    FLIP_TIME,
    NECK_Y,
    HourglassPlugin,
    W,
    half_widths,
    interior_rows,
)


class NullCanvas:
    width = height = 64

    def SetImage(self, img, *a) -> None:  # noqa: N802 (hzeller API)
        self.img = img


def make(**options: str) -> HourglassPlugin:
    plugin = load_plugin("hourglass")
    assert isinstance(plugin, HourglassPlugin)
    plugin.setup(PluginContext(64, 64, dict(options), "/nonexistent"))
    return plugin


def run(plugin: HourglassPlugin, t0: float, t1: float, fps: float = 10.0) -> NullCanvas:
    canvas = NullCanvas()
    f = int(round(t0 * fps))
    while f / fps <= t1 + 1e-9:
        plugin.render(canvas, f / fps)
        f += 1
    return canvas


def test_discovered_and_overwrites_stale_pixels():
    plugin = make()
    canvas = HeadlessCanvas(64, 64)
    canvas.Fill(9, 9, 9)
    plugin.render(canvas, 0.0)
    assert all(p != (9, 9, 9) for row in canvas.pixels for p in row)
    assert canvas.lit() > 600  # frame, glass, sand, timer


def test_options():
    plugin = make(minutes="0.5", loop="0", timer="0", catchup="50", seed="3")
    assert plugin.duration == 30.0
    assert not plugin.loop and not plugin.show_timer
    assert plugin.catchup == 50
    with pytest.raises(ValueError):
        make(minutes="0")


def test_shape_is_symmetric_and_flows():
    hw = half_widths()
    assert all(b - a <= 1 for a, b in zip(hw, hw[1:]))  # no ledges in the funnel
    rows = interior_rows()
    for y, (x0, x1) in rows.items():
        assert rows[63 - y] == (63 - x1, 63 - x0)


def test_initial_state():
    plugin = make()
    assert 200 <= plugin.total <= 600
    assert plugin.grains() == plugin.total == plugin.top_grains()


def test_grains_conserved_and_top_empty_on_time():
    plugin = make(minutes="0.5", loop="0")
    run(plugin, 0.0, 15.0)
    assert plugin.grains() == plugin.total
    half = plugin.top_grains()
    assert abs(half - plugin.total / 2) <= plugin.total * 0.05
    run(plugin, 15.1, 29.0)
    assert plugin.top_grains() > 0
    run(plugin, 29.1, 30.5)
    assert plugin.top_grains() == 0
    assert plugin.grains() == plugin.total


def test_neck_never_releases_early():
    plugin = make(minutes="0.5", loop="0")
    run(plugin, 0.0, 10.0)
    released = plugin.total - plugin.top_grains()
    assert released <= plugin.total * 10.0 / 30.0 + 1


def test_loop_flips_and_restarts():
    plugin = make(minutes="0.25")
    run(plugin, 0.0, 15.0)
    run(plugin, 15.1, 18.0)
    assert plugin.done_at is not None
    end = plugin.done_at + FLIP_PAUSE + FLIP_TIME
    run(plugin, 18.1, end + 0.2)
    assert plugin.done_at is None
    assert plugin.cycle_start == pytest.approx(end)
    assert plugin.grains() == plugin.total
    assert plugin.top_grains() >= plugin.total - 10  # refilled; the first grains run
    assert plugin.text.startswith("00:1")  # timer restarted (15 s)
    run(plugin, end + 0.3, end + 16.5)
    assert plugin.top_grains() == 0  # the second cycle empties too


def test_flip_frames_are_rotated():
    plugin = make(minutes="0.25")
    canvas = NullCanvas()
    t = 0.0
    while plugin.done_at is None:
        plugin.render(canvas, t)
        t += 0.1
    mid = plugin.done_at + FLIP_PAUSE + FLIP_TIME * 0.3
    plugin.render(canvas, mid)
    assert canvas.img is not plugin.img  # a rotated copy, not the live image


def test_stays_finished_without_loop():
    plugin = make(minutes="0.25", loop="0")
    run(plugin, 0.0, 18.0)
    assert plugin.done_at is not None
    before = run(plugin, 18.1, 30.0).img.tobytes()
    assert plugin.top_grains() == 0
    assert plugin.text == "00:00"
    after = run(plugin, 30.1, 31.0).img.tobytes()
    assert before == after


def test_gate_is_the_neck():
    plugin = make()
    gate = [i for i in range(NECK_Y * W, (NECK_Y + 1) * W) if plugin.walls[i] == 0]
    assert len(gate) == 2


def test_rewind_resets():
    plugin = make(minutes="0.5")
    run(plugin, 0.0, 10.0)
    plugin.render(NullCanvas(), 0.0)
    assert plugin.top_grains() == plugin.total
