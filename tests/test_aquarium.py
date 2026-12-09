from __future__ import annotations

import pytest
from PIL import Image

from ledpanel.backend import HeadlessCanvas
from ledpanel.plugin import PluginContext, load_plugin
from plugins.aquarium import FISH_ART, FLIP_LR, LOOP_STEPS, STEP_RATE, AquariumPlugin, make_fish


def ctx(**options: str) -> PluginContext:
    return PluginContext(64, 64, dict(options), "/nonexistent")


def make(**options: str) -> AquariumPlugin:
    plugin = load_plugin("aquarium")
    assert isinstance(plugin, AquariumPlugin)
    plugin.setup(ctx(**options))
    return plugin


def render(plugin, t):
    canvas = HeadlessCanvas(64, 64)
    canvas.Fill(9, 9, 9)
    plugin.render(canvas, t)
    return canvas


def test_renders_full_frame_without_stale_pixels():
    canvas = render(make(), 1.0)
    assert all(p != (9, 9, 9) for row in canvas.pixels for p in row)
    assert canvas.lit() == 64 * 64


def test_deterministic():
    a, b = make(), make()
    for t in (0.0, 3.3, 47.9):
        assert a.compose(t).tobytes() == b.compose(t).tobytes()
        assert a.compose(t).tobytes() == a.compose(t).tobytes()


def test_frames_change_over_time():
    plugin = make()
    assert plugin.compose(5.0).tobytes() != plugin.compose(6.0).tobytes()


def test_fish_move_between_t_and_t_plus_1():
    plugin = make()
    for fish in plugin.back_fish + plugin.front_fish:
        x0, _, _ = plugin.fish_pos(fish, 10.0)
        x1, _, _ = plugin.fish_pos(fish, 11.0)
        assert x0 != x1


def test_fish_turn_and_stay_near_panel():
    plugin = make()
    for fish in plugin.back_fish + plugin.front_fish:
        w = fish[1]
        dirs = set()
        for i in range(600):
            x, y, idx = plugin.fish_pos(fish, i * 0.5)
            assert -w - 8 <= x <= 64 + 8
            assert 0 <= y < 56
            dirs.add(idx // 2)
        assert dirs == {0, 1}  # swims both ways


def test_sprites_flipped_and_tail_wags():
    for art in FISH_ART:
        r0, r1, l0, _ = make_fish(art, 1.0)
        assert r0[0].transpose(FLIP_LR).tobytes() == l0[0].tobytes()
        assert r0[0].tobytes() != r1[0].tobytes()
        w = r0[0].size[0]
        assert 5 <= w <= 12


def test_paste_calls_bounded(monkeypatch):
    plugin = make()
    calls = []
    orig = Image.Image.paste

    def spy(self, *args, **kwargs):
        calls.append(1)
        return orig(self, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "paste", spy)
    plugin.compose(7.0)
    assert len(calls) == 1 + 6  # overlay + one per fish


def test_overlay_loop_has_no_seam():
    plugin = make(fish="0")
    period = LOOP_STEPS / STEP_RATE
    for t in (0.05, 5.3, 15.95):
        assert plugin.compose(t).tobytes() == plugin.compose(t + period).tobytes()
    assert plugin.compose(0.05).tobytes() != plugin.compose(0.6).tobytes()


def test_options():
    plugin = make(fish="2", bubbles="0", speed="2")
    assert len(plugin.back_fish) + len(plugin.front_fish) == 2
    assert plugin.bubbles == []
    with pytest.raises(ValueError):
        make(fish="7")
    with pytest.raises(ValueError):
        make(bubbles="-1")
