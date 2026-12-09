from __future__ import annotations

from types import SimpleNamespace

import pytest

import main
from ledpanel import font
from ledpanel.backend import HeadlessCanvas, HeadlessMatrix, load_backend
from ledpanel.config import MatrixConfig
from ledpanel.plugin import Plugin, PluginContext, available_plugins, load_plugin
from ledpanel.preflight import PreflightError, ensure_module_unloaded
from ledpanel.runner import Runner
from plugins.hello import HelloPlugin
from plugins.santa import SantaPlugin
from plugins.santa3d import Santa3DPlugin, _sleigh


def ctx(**options: str) -> PluginContext:
    return PluginContext(64, 64, dict(options), "/nonexistent")


# --- font -------------------------------------------------------------------


def test_text_width():
    assert font.text_width("") == 0
    assert font.text_width("A") == 3
    assert font.text_width("AB") == 7
    assert font.text_width("AB", scale=2) == 14


def test_draw_text_clips_and_falls_back():
    c = HeadlessCanvas(8, 8)
    font.draw_text(c, 6, 6, "~", (255, 0, 0), scale=2)  # unknown char -> '?', mostly off-canvas
    assert 0 < c.lit() < len(font.GLYPHS["?"]) * 4


def test_lowercase_is_uppercase():
    a, b = HeadlessCanvas(10, 10), HeadlessCanvas(10, 10)
    font.draw_text(a, 0, 0, "hi", (1, 1, 1))
    font.draw_text(b, 0, 0, "HI", (1, 1, 1))
    assert a.pixels == b.pixels


# --- plugins ----------------------------------------------------------------


def test_hello_is_discovered_and_renders():
    assert "hello" in available_plugins()
    plugin = load_plugin("hello")
    plugin.setup(ctx(line1="HI"))
    canvas = HeadlessCanvas(64, 64)
    canvas.Fill(9, 9, 9)  # stale content must be cleared by render()
    plugin.render(canvas, 1.23)
    assert 50 < canvas.lit() < 600
    assert all(p != (9, 9, 9) for row in canvas.pixels for p in row)


def test_hello_image_and_pixels_modes_match():
    frames = []
    for mode in ("image", "pixels"):
        plugin = load_plugin("hello")
        plugin.setup(ctx(mode=mode))
        canvas = HeadlessCanvas(64, 64)
        canvas.Fill(9, 9, 9)
        plugin.render(canvas, 2.5)
        assert isinstance(plugin, HelloPlugin) and plugin.mode == mode
        frames.append(canvas.pixels)
    assert frames[0] == frames[1]


def test_hello_falls_back_to_pixels_when_setimage_fails():
    class NoImageCanvas(HeadlessCanvas):
        def SetImage(self, *a, **k):  # noqa: N802
            raise AttributeError("unsafe_ptrs")

    plugin = load_plugin("hello")
    plugin.setup(ctx(mode="image"))
    canvas = NoImageCanvas(64, 64)
    plugin.render(canvas, 1.0)
    assert isinstance(plugin, HelloPlugin) and plugin.mode == "pixels"
    assert canvas.lit() > 50


@pytest.mark.parametrize("name", ["nope", "../etc", "Hello"])
def test_bad_plugin_names(name):
    with pytest.raises(ValueError):
        load_plugin(name)


def test_context_opt_casts():
    c = ctx(speed="2.5")
    assert c.opt("speed", 1.0, float) == 2.5
    assert c.opt("missing", 7) == 7


# --- runner -----------------------------------------------------------------


class Counter(Plugin):
    fps = 200.0

    def __init__(self):
        self.renders = 0
        self.torn_down = False

    def render(self, canvas, t):
        self.renders += 1
        canvas.SetPixel(0, 0, 255, 255, 255)

    def teardown(self):
        self.torn_down = True


def test_runner_runs_for_duration_and_cleans_up():
    matrix = HeadlessMatrix(64, 64)
    plugin = Counter()
    Runner(matrix, plugin, duration=0.1).run()
    assert plugin.renders > 3
    assert matrix.swaps == plugin.renders
    assert plugin.torn_down
    assert matrix.lit() == 0  # cleared on exit


def test_runner_tears_down_after_crash():
    class Boom(Counter):
        def render(self, canvas, t):
            raise RuntimeError("boom")

    plugin = Boom()
    with pytest.raises(RuntimeError):
        Runner(HeadlessMatrix(4, 4), plugin, duration=1).run()
    assert plugin.torn_down


# --- preflight --------------------------------------------------------------


def _modules(tmp_path, *names):
    p = tmp_path / "modules"
    p.write_text("".join(f"{n} 16384 0 - Live 0x0\n" for n in names))
    return p


def test_preflight_noop_when_not_loaded(tmp_path):
    path = _modules(tmp_path, "i2c_dev")
    ensure_module_unloaded(modules_path=str(path), remove=lambda m: pytest.fail("called"))


def test_preflight_unloads_sound_module(tmp_path):
    path = _modules(tmp_path, "snd_bcm2835", "i2c_dev")
    removed = []

    def remove(m):
        removed.append(m)
        path.write_text("i2c_dev 16384 0 - Live 0x0\n")
        return True

    ensure_module_unloaded(modules_path=str(path), remove=remove)
    assert removed == ["snd_bcm2835"]


def test_preflight_fails_when_unload_fails(tmp_path):
    path = _modules(tmp_path, "snd_bcm2835")
    with pytest.raises(PreflightError):
        ensure_module_unloaded(modules_path=str(path), remove=lambda m: False)


# --- config / main ----------------------------------------------------------


def test_config_applies_to_options():
    o = SimpleNamespace()
    MatrixConfig().apply_to(o)
    assert o.rows == 64 and o.cols == 64 and o.hardware_mapping == "regular"
    assert not hasattr(o, "panel_type")  # empty strings are not set


@pytest.mark.parametrize(
    "argv, disabled",
    [([], False), (["--led-no-hardware-pulse"], True), (["--led-hardware-pulse"], False)],
)
def test_hardware_pulse_flags(argv, disabled):
    from ledpanel.config import config_from_args

    cfg = config_from_args(main.parse_args(argv))
    assert cfg.disable_hardware_pulsing is disabled
    assert (cfg.pwm_bits, cfg.scan_mode, cfg.gpio_slowdown) == (8, 0, 0)
    assert cfg.limit_refresh_rate_hz == 100


def test_main_headless_smoke():
    assert main.main(["--backend", "headless", "--duration", "0.2", "-o", "speed=3"]) == 0


def test_main_unknown_plugin():
    assert main.main(["--backend", "headless", "--plugin", "nope"]) == 1


def test_load_backend_headless():
    assert load_backend("headless").name == "headless"


# --- santa ------------------------------------------------------------------


def _santa_frame(t: float, **options: str) -> HeadlessCanvas:
    plugin = load_plugin("santa")
    plugin.setup(ctx(**options))
    canvas = HeadlessCanvas(64, 64)
    canvas.Fill(9, 9, 9)  # stale content must be cleared by render()
    plugin.render(canvas, t)
    return canvas


def test_santa_renders_deterministically_within_budget():
    assert "santa" in available_plugins()
    a, b = _santa_frame(3.0), _santa_frame(3.0)
    assert a.pixels == b.pixels
    assert all(p != (9, 9, 9) for row in a.pixels for p in row)
    # Sparse SetPixel path: stay in hello's league (~370 px) so the Pi 1 keeps ~15 fps.
    assert 250 < a.lit() < 500


def test_santa_pause_shows_only_the_scene():
    plugin = load_plugin("santa")
    assert isinstance(plugin, SantaPlugin)
    plugin.setup(ctx())
    in_pause = plugin.pass_time + 0.5
    flying, quiet = _santa_frame(3.0), _santa_frame(in_pause)
    assert quiet.lit() < flying.lit() - 100
    assert _santa_frame(in_pause, scene="none").lit() == 0


def test_santa_directions_mirror():
    left, right = (
        _santa_frame(3.0, direction="left", scene="none"),
        _santa_frame(3.0, direction="right", scene="none"),
    )
    assert left.lit() > 100 and right.lit() > 100
    assert left.pixels != right.pixels


@pytest.mark.parametrize("n", ["1", "4"])
def test_santa_reindeer_count(n):
    assert _santa_frame(3.0, reindeer=n, scene="none").lit() > 50


# --- santa3d ----------------------------------------------------------------


def _santa3d_frame(t: float, **options: str) -> HeadlessCanvas:
    plugin = load_plugin("santa3d")
    plugin.setup(ctx(**options))
    canvas = HeadlessCanvas(64, 64)
    canvas.Fill(9, 9, 9)  # stale content must be cleared by render()
    plugin.render(canvas, t)
    return canvas


def test_santa3d_renders_deterministically_within_budget():
    assert "santa3d" in available_plugins()
    a, b = _santa3d_frame(2.0), _santa3d_frame(2.0)
    assert a.pixels == b.pixels
    assert all(p != (9, 9, 9) for row in a.pixels for p in row)
    # A whole orbit stays in the sparse SetPixel league (see AGENTS.md).
    plugin = load_plugin("santa3d")
    plugin.setup(ctx())
    lit = []
    for i in range(0, 200, 5):
        canvas = HeadlessCanvas(64, 64)
        plugin.render(canvas, i / 10)
        lit.append(canvas.lit())
    assert 200 < min(lit) and max(lit) < 600


def test_santa3d_team_is_seen_from_changing_sides():
    plugin = load_plugin("santa3d")
    assert isinstance(plugin, Santa3DPlugin)
    plugin.setup(ctx())
    loop = plugin.loop
    frames = [_santa3d_frame(f * loop, scene="none", text="") for f in (0.0, 0.25, 0.5, 0.75)]
    assert all(f.lit() > 40 for f in frames)
    assert frames[0].lit() > 1.5 * frames[2].lit()  # near pass vs far side of the orbit


def test_santa3d_backface_culling_hides_far_sides():
    plugin = load_plugin("santa3d")
    assert isinstance(plugin, Santa3DPlugin)
    plugin.setup(ctx())
    sleigh = plugin.team[0]
    total = sum(len(pts) for _, pts in sleigh.by_view[0])
    everything = sum(len(pts) for _, pts in _sleigh().groups())
    assert total < everything


def test_santa3d_scroller_and_scene_options():
    bare = _santa3d_frame(12.0, scene="none", text="")
    assert _santa3d_frame(12.0, scene="none").lit() > bare.lit() + 30
    assert _santa3d_frame(12.0, scene="sky", text="").lit() > bare.lit()
    with pytest.raises(ValueError):
        _santa3d_frame(0.0, scene="disco")


@pytest.mark.parametrize("n", ["1", "2", "7"])
def test_santa3d_reindeer_count(n):
    plugin = load_plugin("santa3d")
    assert isinstance(plugin, Santa3DPlugin)
    plugin.setup(ctx(reindeer=n))
    assert len(plugin.team) == 1 + int(n)
    assert len(plugin.reins) >= int(n)
    assert _santa3d_frame(0.0, reindeer=n, scene="none", text="").lit() > 40


@pytest.mark.parametrize("options", [{}, {"reindeer": "6", "speed": "9"}])
def test_santa3d_baked_loop_is_seamless(options):
    # The 3D scene is baked in setup(); the frame after the last one must equal frame 0.
    plugin = load_plugin("santa3d")
    assert isinstance(plugin, Santa3DPlugin)
    plugin.setup(ctx(**options))
    assert len(plugin.frames) % 16 == 0
    assert set(plugin._bake(plugin.loop)) == set(plugin.frames[0])
