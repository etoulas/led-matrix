"""Pistats: the Pi's own vital signs as labelled, scrolling bar sparklines.

One row per metric: a text line (label left, current value right, built-in 3x5
font) and below it a bar sparkline with one column per sample, newest on the
right. A sample is taken every 2 s (driven by t), so 64 columns are about two
minutes of history. Metrics:

  cpu   CPU %, from /proc/stat deltas (busy = total - idle - iowait)
  temp  SoC temperature, /sys/class/thermal/thermal_zone0/temp / 1000
  load  1-minute load average, /proc/loadavg (scale 1/2/4/8/... by history)
  mem   available memory in MB, /proc/meminfo MemAvailable (scale MemTotal)
  net   rx+tx KB/s over all non-lo interfaces, /proc/net/dev (auto scale)
  fps   frames per second this plugin actually got (from t between renders)

CPU and TEMP bars shift green -> yellow -> red with the value. Every file is
opened and read per sample: they are tiny and world-readable, which matters
because the process runs as user `daemon` once the matrix exists. A missing or
unparsable file shows "N/A" and an empty column, never an exception.

Options:
  --opt metrics=cpu,temp,load,mem   rows, top to bottom (2-6 of the keys above)
  --opt interval=2.0                seconds between samples
  --opt proc_root=/                 root for /proc and /sys (tests, snapshots)

Drawing path: SetImage of a cached frame, NOT SetPixel. Four full-width
sparklines are 4 x 64 columns, plus ~250 text pixels: far beyond the ~350
SetPixel budget even as one-pixel lines, and filled bars read much better on
the panel. The frame only changes when a sample arrives, so it is composed
then, with Pillow calls in C: each bar strip scrolls left by one column
(crop + paste) and gets one new column; value text is pasted from per-glyph
masks onto a pre-drawn label background. A strip is redrawn completely only
when its scale changes (load, net, fps). render() itself is a float compare
plus one SetImage of the cached 64x64 image (about 23 ms on the Pi, cheaper
than ~350 SetPixel calls), at fps 2.
"""

from __future__ import annotations

import logging
import os
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from ledpanel.plugin import Plugin, PluginContext

log = logging.getLogger(__name__)

Color = Tuple[int, int, int]

INTERVAL = 2.0
DEFAULT_METRICS = "cpu,temp,load,mem"
LABEL_DIM = 0.55  # label brightness relative to the metric colour
BAR_DIM = 0.4  # bar body brightness; the top pixel of each column is full
TEXT_H = 5
TEXT_GAP = 1  # rows between text line and bars

GREEN: Color = (0, 220, 60)
YELLOW: Color = (255, 190, 0)
RED: Color = (255, 20, 0)


def _scale(c: Color, f: float) -> Color:
    return (int(c[0] * f), int(c[1] * f), int(c[2] * f))


def _mix(a: Color, b: Color, f: float) -> Color:
    return (
        int(a[0] + (b[0] - a[0]) * f),
        int(a[1] + (b[1] - a[1]) * f),
        int(a[2] + (b[2] - a[2]) * f),
    )


def heat(frac: float) -> Color:
    """Green at 0, yellow at 0.5, red at 1."""
    frac = min(1.0, max(0.0, frac))
    if frac < 0.5:
        return _mix(GREEN, YELLOW, frac * 2)
    return _mix(YELLOW, RED, (frac - 0.5) * 2)


# --- /proc readers (pure functions, take the file text) ----------------------


def parse_cpu_times(text: str) -> Optional[Tuple[int, int]]:
    """(total, idle incl. iowait) jiffies from the aggregate "cpu" line of /proc/stat."""
    for line in text.splitlines():
        if line.startswith("cpu "):
            vals = [int(v) for v in line.split()[1:]]
            if len(vals) < 4:
                return None
            # user nice system idle iowait irq softirq steal (guest is inside user)
            total = sum(vals[:8])
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
            return total, idle
    return None


def cpu_percent(prev: Tuple[int, int], cur: Tuple[int, int]) -> Optional[float]:
    dtotal = cur[0] - prev[0]
    if dtotal <= 0:
        return None
    busy = dtotal - (cur[1] - prev[1])
    return min(100.0, max(0.0, 100.0 * busy / dtotal))


def parse_temp(text: str) -> float:
    return int(text.strip()) / 1000.0


def parse_load(text: str) -> float:
    return float(text.split()[0])


def parse_meminfo(text: str) -> Tuple[float, float]:
    """(available MB, total MB). Falls back to MemFree + Buffers + Cached on old kernels."""
    kb: Dict[str, int] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":"):
            kb[parts[0][:-1]] = int(parts[1])
    total = kb["MemTotal"]
    if "MemAvailable" in kb:
        avail = kb["MemAvailable"]
    else:
        avail = kb["MemFree"] + kb.get("Buffers", 0) + kb.get("Cached", 0)
    return avail / 1024.0, total / 1024.0


def parse_net_bytes(text: str) -> int:
    """rx + tx bytes summed over every interface except lo."""
    total = 0
    for line in text.splitlines()[2:]:
        if ":" not in line:
            continue
        name, data = line.split(":", 1)
        if name.strip() == "lo":
            continue
        fields = data.split()
        total += int(fields[0]) + int(fields[8])
    return total


# --- value formatting --------------------------------------------------------


def _fmt_num(v: float) -> str:
    """Up to 4 characters: 0.42, 3.17, 12.5, 123, 1234, 12K."""
    if v < 10:
        return f"{v:.2f}"
    if v < 100:
        return f"{v:.1f}"
    if v < 10000:
        return str(int(round(v)))
    return f"{int(round(v / 1000))}K"


def _next_pow2(v: float, floor: float) -> float:
    s = floor
    while s < v:
        s *= 2
    return s


class Metric:
    """One row: how to sample it, format it, scale and colour its bars."""

    def __init__(
        self,
        key: str,
        label: str,
        color: Color,
        fmt: Callable[[float], str],
        heat_range: Optional[Tuple[float, float]] = None,
        fixed_max: Optional[float] = None,
        auto_floor: float = 1.0,
        base: float = 0.0,
    ) -> None:
        self.key = key
        self.label = label
        self.color = color
        self.fmt = fmt
        self.heat_range = heat_range
        self.fixed_max = fixed_max
        self.auto_floor = auto_floor
        self.base = base  # value at an empty bar (temp: 30 °C)

    def color_for(self, v: float) -> Color:
        if self.heat_range is None:
            return self.color
        lo, hi = self.heat_range
        return heat((v - lo) / (hi - lo))

    def scale_for(self, history: Deque[Optional[float]]) -> float:
        if self.fixed_max is not None:
            return self.fixed_max
        peak = max([v for v in history if v is not None] or [0.0])
        return _next_pow2(peak, self.auto_floor)


def _make_metrics() -> Dict[str, Metric]:
    return {
        "cpu": Metric("cpu", "CPU", GREEN, lambda v: f"{int(round(v))}%", (0, 100), 100.0),
        "temp": Metric(
            "temp", "TEMP", YELLOW, lambda v: f"{int(round(v))}°C", (40, 80), 85.0, base=30.0
        ),
        "load": Metric("load", "LOAD", (0, 160, 255), _fmt_num, auto_floor=1.0),
        "mem": Metric("mem", "MEM", (190, 70, 255), lambda v: f"{int(round(v))}M"),
        "net": Metric("net", "NET K/S", (255, 120, 0), _fmt_num, auto_floor=8.0),
        "fps": Metric("fps", "FPS", (0, 220, 200), _fmt_num, auto_floor=2.0),
    }


METRIC_KEYS = tuple(_make_metrics())


class Sampler:
    """Reads the files under `proc_root`. Every read is guarded: missing -> None."""

    def __init__(self, proc_root: str = "/") -> None:
        self.proc_root = proc_root
        self.mem_total: Optional[float] = None
        self._cpu_prev: Optional[Tuple[int, int]] = None
        self._net_prev: Optional[Tuple[float, int]] = None

    def _read(self, rel: str) -> Optional[str]:
        try:
            with open(os.path.join(self.proc_root, rel)) as f:
                return f.read()
        except (OSError, UnicodeDecodeError):
            return None

    def _guard(self, fn: Callable[[str], Any], rel: str) -> Any:
        text = self._read(rel)
        if text is None:
            return None
        try:
            return fn(text)
        except (ValueError, KeyError, IndexError):
            return None

    def cpu(self) -> Optional[float]:
        cur = self._guard(parse_cpu_times, "proc/stat")
        prev, self._cpu_prev = self._cpu_prev, cur
        if cur is None or prev is None:
            return None
        return cpu_percent(prev, cur)

    def temp(self) -> Optional[float]:
        return self._guard(parse_temp, "sys/class/thermal/thermal_zone0/temp")

    def load(self) -> Optional[float]:
        return self._guard(parse_load, "proc/loadavg")

    def mem(self) -> Optional[float]:
        res = self._guard(parse_meminfo, "proc/meminfo")
        if res is None:
            return None
        self.mem_total = res[1]
        return res[0]

    def net(self, t: float) -> Optional[float]:
        cur = self._guard(parse_net_bytes, "proc/net/dev")
        prev = self._net_prev
        self._net_prev = None if cur is None else (t, cur)
        if cur is None or prev is None or t <= prev[0] or cur < prev[1]:
            return None
        return (cur - prev[1]) / 1024.0 / (t - prev[0])

    def sample(self, keys: List[str], t: float, fps: Optional[float]) -> Dict[str, Optional[float]]:
        out: Dict[str, Optional[float]] = {}
        for key in keys:
            if key == "net":
                out[key] = self.net(t)
            elif key == "fps":
                out[key] = fps
            else:
                out[key] = getattr(self, key)()
        return out


class Row:
    """Layout and history of one metric on the panel."""

    def __init__(self, metric: Metric, y: int, bar_h: int, width: int) -> None:
        self.metric = metric
        self.y = y
        self.bar_y = y + TEXT_H + TEXT_GAP
        self.bar_h = bar_h
        self.history: Deque[Optional[float]] = deque([None] * width, maxlen=width)
        self.scale = 0.0
        self.strip: Any = None  # Pillow "RGB" image width x bar_h


class PistatsPlugin(Plugin):
    name = "pistats"
    fps = 2.0

    def setup(self, ctx: PluginContext) -> None:
        super().setup(ctx)
        from PIL import Image

        self._Image = Image
        self.interval = ctx.opt("interval", INTERVAL, float)
        if self.interval <= 0:
            raise ValueError("pistats: interval must be > 0")
        self.sampler = Sampler(ctx.opt("proc_root", "/"))
        keys = [k.strip().lower() for k in ctx.opt("metrics", DEFAULT_METRICS).split(",")]
        keys = [k for k in keys if k]
        bad = [k for k in keys if k not in METRIC_KEYS]
        if bad or not keys:
            raise ValueError(
                "pistats: unknown metrics {}; choose from {}".format(bad, ",".join(METRIC_KEYS))
            )
        row_h = ctx.height // len(keys)
        bar_h = row_h - TEXT_H - TEXT_GAP - 1
        if bar_h < 2:
            raise ValueError("pistats: too many metrics for the panel height")
        metrics = _make_metrics()
        w = ctx.width
        self.rows = [Row(metrics[k], i * row_h, bar_h, w) for i, k in enumerate(keys)]

        # Glyph masks: one 3x5 "L" image per character, pasted with a colour.
        self._masks: Dict[str, Any] = {}
        for ch, pixels in ctx.font.GLYPHS.items():
            m = Image.new("L", (ctx.font.GLYPH_W, ctx.font.GLYPH_H), 0)
            for gx, gy in pixels:
                m.putpixel((gx, gy), 255)
            self._masks[ch] = m

        # Static background: the labels.
        self.background = Image.new("RGB", (w, ctx.height), (0, 0, 0))
        for row in self.rows:
            self._text(
                self.background, 0, row.y, row.metric.label, _scale(row.metric.color, LABEL_DIM)
            )
            row.strip = Image.new("RGB", (w, bar_h), (0, 0, 0))
        self.frame = self.background.copy()

        self._next_sample: Optional[float] = None
        self._last_t: Optional[float] = None
        self._fps_est: Optional[float] = None
        self.samples = 0

    # --- drawing helpers (only run when a sample arrives) ---

    def _text(self, img: Any, x: int, y: int, text: str, color: Color) -> None:
        step = self.ctx.font.GLYPH_W + 1
        for ch in text.upper():
            mask = self._masks.get(ch, self._masks["?"])
            if ch != " ":
                img.paste(color, (x, y), mask)
            x += step

    def _column(self, row: Row, x: int, v: Optional[float]) -> None:
        strip = row.strip
        h = row.bar_h
        strip.paste((0, 0, 0), (x, 0, x + 1, h))
        if v is None or row.scale <= 0:
            return
        base = row.metric.base
        n = int(round(h * min(1.0, max(0.0, (v - base) / (row.scale - base)))))
        if v > base and n == 0:
            n = 1  # anything above zero is visible
        if n == 0:
            return
        c = row.metric.color_for(v)
        top = h - n
        if n > 1:
            strip.paste(_scale(c, BAR_DIM), (x, top + 1, x + 1, h))
        strip.paste(c, (x, top, x + 1, top + 1))

    def _push(self, row: Row, v: Optional[float]) -> None:
        row.history.append(v)
        w = len(row.history)
        if row.metric.key == "mem" and self.sampler.mem_total:
            scale = self.sampler.mem_total
        else:
            scale = row.metric.scale_for(row.history)
        if scale != row.scale:
            row.scale = scale
            for x, hv in enumerate(row.history):
                self._column(row, x, hv)
        else:
            row.strip.paste(row.strip.crop((1, 0, w, row.bar_h)), (0, 0))
            self._column(row, w - 1, v)

    def _compose(self) -> None:
        frame = self.background.copy()
        font = self.ctx.font
        for row in self.rows:
            v = row.history[-1]
            if v is None:
                text, color = "N/A", (90, 90, 90)
            else:
                text, color = row.metric.fmt(v), row.metric.color_for(v)
            x = self.ctx.width - font.text_width(text)
            self._text(frame, x, row.y, text, color)
            frame.paste(row.strip, (0, row.bar_y))
        self.frame = frame

    def sample(self, t: float) -> None:
        values = self.sampler.sample([r.metric.key for r in self.rows], t, self._fps_est)
        for row in self.rows:
            self._push(row, values[row.metric.key])
        self._compose()
        self.samples += 1

    # --- frame ---

    def render(self, canvas: Any, t: float) -> None:
        if self._last_t is not None and t > self._last_t:
            inst = 1.0 / (t - self._last_t)
            self._fps_est = inst if self._fps_est is None else self._fps_est * 0.8 + inst * 0.2
        self._last_t = t
        if (
            self._next_sample is None
            or t >= self._next_sample
            or t < self._next_sample - 2 * self.interval
        ):
            self.sample(t)
            self._next_sample = (int(t / self.interval) + 1) * self.interval
        canvas.SetImage(self.frame)  # overwrites the whole canvas: no Clear() needed


PLUGIN = PistatsPlugin
