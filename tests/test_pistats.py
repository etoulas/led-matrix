from __future__ import annotations

import os

import pytest

from ledpanel.backend import HeadlessCanvas
from ledpanel.plugin import PluginContext, load_plugin
from plugins.pistats import (
    INTERVAL,
    PistatsPlugin,
    Sampler,
    cpu_percent,
    heat,
    parse_cpu_times,
    parse_load,
    parse_meminfo,
    parse_net_bytes,
    parse_temp,
)

STAT = "cpu  {user} 0 {sys} {idle} {iowait} 0 0 0 0 0\ncpu0 1 2 3 4 5 6 7 8 0 0\nintr 1\n"
NETDEV = (
    "Inter-|   Receive                |  Transmit\n"
    " face |bytes packets ...\n"
    "    lo: 5000 10 0 0 0 0 0 0 5000 10 0 0 0 0 0 0\n"
    "  eth0: {rx} 5 0 0 0 0 0 0 {tx} 5 0 0 0 0 0 0\n"
)
MEMINFO = "MemTotal:  443000 kB\nMemFree:  100000 kB\nMemAvailable:  {avail} kB\n"


def write_proc(
    root,
    user=100,
    idle=300,
    iowait=0,
    temp=52300,
    load="0.42",
    avail=204800,
    rx=0,
    tx=0,
) -> None:
    files = {
        "proc/stat": STAT.format(user=user, sys=0, idle=idle, iowait=iowait),
        "sys/class/thermal/thermal_zone0/temp": f"{temp}\n",
        "proc/loadavg": f"{load} 0.30 0.20 1/80 999\n",
        "proc/meminfo": MEMINFO.format(avail=avail),
        "proc/net/dev": NETDEV.format(rx=rx, tx=tx),
    }
    for rel, text in files.items():
        path = os.path.join(str(root), rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)


def ctx(**options: str) -> PluginContext:
    return PluginContext(64, 64, dict(options), "/nonexistent")


def make(root, **options: str) -> PistatsPlugin:
    plugin = load_plugin("pistats")
    assert isinstance(plugin, PistatsPlugin)
    plugin.setup(ctx(proc_root=str(root), **options))
    return plugin


def render(plugin, t):
    canvas = HeadlessCanvas(64, 64)
    canvas.Fill(9, 9, 9)
    plugin.render(canvas, t)
    return canvas


class CountingCanvas:
    width = height = 64

    def __init__(self) -> None:
        self.set_pixel = 0
        self.set_image = 0

    def SetPixel(self, *a) -> None:  # noqa: N802
        self.set_pixel += 1

    def SetImage(self, *a, **k) -> None:  # noqa: N802
        self.set_image += 1

    def Clear(self) -> None:  # noqa: N802
        pass


# --- parsing ------------------------------------------------------------------


def test_cpu_percent_from_two_snapshots():
    a = parse_cpu_times(STAT.format(user=100, sys=0, idle=300, iowait=0))
    b = parse_cpu_times(STAT.format(user=175, sys=0, idle=310, iowait=15))
    assert a == (400, 300)
    assert b == (500, 325)
    # 100 jiffies passed, 10 idle + 15 iowait -> 75 % busy
    assert cpu_percent(a, b) == pytest.approx(75.0)
    assert cpu_percent(a, a) is None


def test_temp_load_mem_net_parsing():
    assert parse_temp("52300\n") == pytest.approx(52.3)
    assert parse_load("1.25 0.80 0.50 2/90 123\n") == pytest.approx(1.25)
    assert parse_meminfo(MEMINFO.format(avail=204800)) == pytest.approx((200.0, 443000 / 1024))
    old = "MemTotal: 1024 kB\nMemFree: 100 kB\nBuffers: 20 kB\nCached: 4 kB\n"
    assert parse_meminfo(old) == pytest.approx((124 / 1024, 1.0))
    assert parse_net_bytes(NETDEV.format(rx=1000, tx=24)) == 1024  # lo excluded


def test_heat_colours():
    assert heat(0.0)[1] > heat(0.0)[0]  # green
    assert heat(1.0)[0] > 200 and heat(1.0)[1] < 50  # red
    assert heat(-5) == heat(0.0) and heat(5) == heat(1.0)


def test_sampler_reads_fake_proc(tmp_path):
    write_proc(tmp_path, rx=0, tx=0)
    s = Sampler(str(tmp_path))
    v = s.sample(["cpu", "temp", "load", "mem", "net"], 0.0, None)
    assert v["cpu"] is None and v["net"] is None  # need two samples
    assert v["temp"] == pytest.approx(52.3)
    assert v["load"] == pytest.approx(0.42)
    assert v["mem"] == pytest.approx(200.0)
    write_proc(tmp_path, user=150, idle=350, rx=4096, tx=4096)
    v = s.sample(["cpu", "net"], 2.0, None)
    assert v["cpu"] == pytest.approx(50.0)
    assert v["net"] == pytest.approx(4.0)  # 8 KB over 2 s


# --- plugin -------------------------------------------------------------------


def test_missing_files_do_not_crash(tmp_path):
    plugin = make(tmp_path / "nothing", metrics="cpu,temp,load,mem,net,fps")
    for i in range(5):
        canvas = render(plugin, i * INTERVAL)
    assert plugin.samples == 5
    assert all(v is None for row in plugin.rows[:5] for v in row.history)
    assert canvas.lit() > 0  # labels and N/A are drawn


def test_garbage_files_do_not_crash(tmp_path):
    write_proc(tmp_path, load="banana")
    with open(tmp_path / "proc/stat", "w") as f:
        f.write("cpu x y\n")
    plugin = make(tmp_path)
    render(plugin, 0.0)
    render(plugin, 2.0)
    assert plugin.rows[0].history[-1] is None
    assert plugin.rows[2].history[-1] is None
    assert plugin.rows[1].history[-1] == pytest.approx(52.3)


def test_discovered_and_overwrites_stale_pixels(tmp_path):
    write_proc(tmp_path)
    plugin = make(tmp_path)
    canvas = render(plugin, 0.0)
    assert all(p != (9, 9, 9) for row in canvas.pixels for p in row)
    assert canvas.lit() > 50


def test_samples_every_interval(tmp_path):
    write_proc(tmp_path)
    plugin = make(tmp_path)
    for i in range(9):  # fps 2: 0.0 .. 4.0
        render(plugin, i * 0.5)
    assert plugin.samples == 3  # t = 0, 2, 4
    render(plugin, 100.0)  # skipped frames: one sample, no backfill
    assert plugin.samples == 4


def test_history_scrolls(tmp_path):
    write_proc(tmp_path, user=100, idle=300)
    plugin = make(tmp_path, metrics="cpu,temp")
    render(plugin, 0.0)
    write_proc(tmp_path, user=200, idle=300)  # 100 % busy
    render(plugin, 2.0)
    write_proc(tmp_path, user=200, idle=400)  # 0 % busy
    canvas = render(plugin, 4.0)
    cpu = plugin.rows[0]
    assert list(cpu.history)[-3:] == [None, 100.0, 0.0]
    bottom = cpu.bar_y + cpu.bar_h - 1
    top = cpu.bar_y
    assert canvas.pixels[top][62] != (0, 0, 0)  # full bar one column left of newest
    assert canvas.pixels[bottom][63] == (0, 0, 0)  # 0 % -> empty column
    assert canvas.pixels[bottom][61] == (0, 0, 0)  # first sample had no CPU value
    write_proc(tmp_path, user=200, idle=500)
    canvas = render(plugin, 6.0)
    assert canvas.pixels[top][61] != (0, 0, 0)  # the full bar moved left
    assert canvas.pixels[top][62] == (0, 0, 0)


def test_worst_case_draw_budget(tmp_path):
    """All bars full, longest values: still one SetImage and no SetPixel per frame."""
    write_proc(tmp_path, user=0, idle=0, rx=0, tx=0)
    plugin = make(tmp_path, metrics="cpu,temp,load,mem,net")
    counter = CountingCanvas()
    for i in range(80):
        write_proc(
            tmp_path,
            user=1000 * (i + 1),
            idle=0,
            temp=99000,
            load="16.00",  # exactly the auto scale step
            avail=443000,
            rx=10**9 * (i + 1),
        )
        plugin.render(counter, i * INTERVAL)
    assert counter.set_pixel == 0
    assert counter.set_image == 80
    canvas = render(plugin, 80 * INTERVAL)
    for row in plugin.rows:
        assert canvas.pixels[row.bar_y][10] != (0, 0, 0), row.metric.key  # bars full


def test_options(tmp_path):
    plugin = make(tmp_path, metrics="load, fps", interval="5")
    assert [r.metric.key for r in plugin.rows] == ["load", "fps"]
    assert plugin.interval == 5.0
    with pytest.raises(ValueError):
        make(tmp_path, metrics="cpu,bogus")
    with pytest.raises(ValueError):
        make(tmp_path, interval="0")


def test_fps_metric(tmp_path):
    plugin = make(tmp_path, metrics="fps,cpu")
    for i in range(20):
        render(plugin, i * 0.5)
    assert plugin.rows[0].history[-1] == pytest.approx(2.0)
