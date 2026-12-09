from __future__ import annotations

import pytest
from PIL import Image

from ledpanel import palette
from ledpanel.backend import HeadlessCanvas
from ledpanel.plugin import PluginContext, load_plugin
from plugins.plasma import FADE_STEPS, HOLD, ROT_PER_FRAME, SEGMENT, PlasmaPlugin


def ctx(**options: str) -> PluginContext:
    return PluginContext(64, 64, dict(options), "/nonexistent")


def render(plugin, t):
    canvas = HeadlessCanvas(64, 64)
    canvas.Fill(9, 9, 9)
    plugin.render(canvas, t)
    return canvas


# --- palette ----------------------------------------------------------------


def test_gradient_size_and_stops():
    pal = palette.gradient([(255, 0, 0), (0, 0, 255)])
    assert len(pal) == 768
    assert tuple(pal[0:3]) == (255, 0, 0)
    assert tuple(pal[128 * 3 : 129 * 3]) == (0, 0, 255)


def test_gradient_cyclic_has_no_seam():
    pal = palette.gradient([(0, 0, 0), (255, 255, 255)])
    last, first = pal[-3:], pal[:3]
    assert all(abs(a - b) <= 4 for a, b in zip(last, first))


def test_gradient_open_ends_on_last_stop():
    pal = palette.gradient([(0, 0, 0), (255, 255, 255)], cyclic=False)
    assert tuple(pal[-3:]) == (255, 255, 255)


def test_rotate():
    pal = palette.gradient([(255, 0, 0), (0, 255, 0), (0, 0, 255)])
    assert palette.rotate(pal, 0) == pal
    assert palette.rotate(pal, 256) == pal
    assert palette.rotate(pal, 5)[:3] == pal[15:18]
    assert palette.rotate(palette.rotate(pal, 100), 156) == pal


def test_blend_and_crossfade():
    a, b = bytes([0] * 768), bytes([200] * 768)
    assert palette.blend(a, b, 0.0) == a
    assert palette.blend(a, b, 1.0) == b
    steps = palette.crossfade(a, b, 3)
    assert [s[0] for s in steps] == [50, 100, 150]


def test_bake_matches_to_rgb():
    img = palette.index_image(list(range(256)) * 16, 64, 64)
    pals = [palette.gradient([(255, 0, 0), (0, 0, 255)]), palette.gradient([(0, 255, 0)])]
    baked = palette.bake_rgb_frames(img, pals)
    assert [im.mode for im in baked] == ["RGB", "RGB"]
    assert baked[1].getpixel((10, 10)) == (0, 255, 0)
    assert baked[0].tobytes() == palette.to_rgb(img, pals[0]).tobytes()


def test_index_image_checks_size():
    with pytest.raises(ValueError):
        palette.index_image([0, 1, 2], 2, 2)
    assert isinstance(palette.index_image([0, 1, 2, 3], 2, 2), Image.Image)


# --- plasma -----------------------------------------------------------------


def setup(**options: str) -> PlasmaPlugin:
    plugin = load_plugin("plasma")
    plugin.setup(ctx(**options))
    assert isinstance(plugin, PlasmaPlugin)
    return plugin


def test_plasma_fills_the_whole_panel():
    canvas = render(setup(), 1.0)
    assert canvas.lit() > 4000
    assert all(p != (9, 9, 9) for row in canvas.pixels for p in row)


@pytest.mark.parametrize("t", [0.0, 25.0, 50.0, 70.0])
def test_plasma_static_palette_mode_matches_baked(t):
    # speed=2 rotates 4 indices per frame, like baked mode; motion off = same still shape
    a, b = setup(motion="0", speed="2"), setup(mode="baked")
    for _ in range(5):
        assert render(a, t).pixels == render(b, t).pixels


def test_plasma_moves_every_frame():
    plugin = setup()
    frames = [render(plugin, 1.0).pixels for _ in range(4)]
    assert all(frames[i] != frames[i + 1] for i in range(3))


def circular_diffs(a, b):
    return [min(d, 256 - d) for d in (abs(x - y) for x, y in zip(a.tobytes(), b.tobytes()))]


def test_plasma_waves_travel_smoothly():
    # the shape (palette indices) changes every frame or two, by tiny amounts per pixel:
    # no pixel-grid snapping
    plugin = setup()
    frames = [plugin.index_image(0, f) for f in range(60)]
    steps = [max(circular_diffs(frames[f], frames[f + 1])) for f in range(59)]
    assert max(steps) <= 12
    assert sum(1 for s in steps if s > 0) >= 55
    assert sum(circular_diffs(frames[0], frames[59])) > 64 * 64 * 5  # but it really moves


def test_plasma_motion_off_is_still():
    plugin = setup(motion="0")
    assert not plugin.motion
    assert plugin.stills[0].tobytes() == plugin.index_image(0, 0).tobytes()


def test_plasma_rotation_without_motion_is_periodic():
    plugin = setup(motion="0", speed="1")
    period = palette.SIZE // ROT_PER_FRAME
    frames = [render(plugin, 1.0).pixels for _ in range(period + 1)]
    assert frames[0] == frames[period]
    assert frames[0] != frames[1]


def test_plasma_schedule():
    plugin = setup()
    assert plugin.state(0.0) == (0, 0, -1)
    assert plugin.state(HOLD + 0.01)[2] == 0
    assert plugin.state(SEGMENT - 0.01)[2] == FADE_STEPS - 1
    assert plugin.state(SEGMENT) == (0, 1, -1)
    assert plugin.state(2 * SEGMENT) == (1, 2, -1)


def test_plasma_rejects_unknown_mode():
    with pytest.raises(ValueError):
        setup(mode="nope")
