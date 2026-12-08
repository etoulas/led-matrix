"""Frame loop: render -> SwapOnVSync -> sleep, with clean shutdown and stats.

The agent cannot see the panel, so the runner logs a periodic stats line
(fps achieved, average render time). That line is the main health signal.
"""

from __future__ import annotations

import logging
import signal
import time
from typing import Any, Optional

from ledpanel.plugin import Plugin

log = logging.getLogger(__name__)

STATS_INTERVAL = 60.0
FIRST_STATS_AFTER = 10.0  # early first line, so a stuck or starved loop shows up quickly
MAX_SLEEP_CHUNK = 0.25  # keep SIGTERM/SIGINT handling responsive


class Runner:
    def __init__(self, matrix: Any, plugin: Plugin, duration: Optional[float] = None) -> None:
        self.matrix = matrix
        self.plugin = plugin
        self.duration = duration
        self.running = False
        self.frames = 0

    def install_signal_handlers(self) -> None:
        signal.signal(signal.SIGINT, self.stop)
        signal.signal(signal.SIGTERM, self.stop)

    def stop(self, *_: Any) -> None:
        if self.running:
            log.info("stop requested")
        self.running = False

    def _sleep_until(self, deadline: float) -> None:
        while self.running:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(remaining, MAX_SLEEP_CHUNK))

    def run(self) -> None:
        plugin = self.plugin
        frame_time = 1.0 / plugin.fps if plugin.fps > 0 else 1.0
        canvas = self.matrix.CreateFrameCanvas()
        start = time.monotonic()
        next_frame = start
        stats_start = start
        stats_at = start + FIRST_STATS_AFTER
        stats_frames = 0
        render_total = 0.0
        late = 0
        self.running = True
        try:
            while self.running:
                now = time.monotonic()
                if self.duration is not None and now - start >= self.duration:
                    break
                t0 = time.monotonic()
                plugin.render(canvas, now - start)
                render_total += time.monotonic() - t0
                # SwapOnVSync returns the *next* back buffer: always reassign.
                canvas = self.matrix.SwapOnVSync(canvas)
                self.frames += 1
                stats_frames += 1

                next_frame += frame_time
                if next_frame < time.monotonic():
                    late += 1
                    next_frame = time.monotonic()  # fell behind: don't try to catch up
                self._sleep_until(next_frame)

                if time.monotonic() >= stats_at:
                    elapsed = time.monotonic() - stats_start
                    log.info(
                        "stats: %.1f fps (target %.1f), render avg %.1f ms, late frames %d",
                        stats_frames / elapsed,
                        plugin.fps,
                        1000.0 * render_total / max(stats_frames, 1),
                        late,
                    )
                    stats_start = time.monotonic()
                    stats_at = stats_start + STATS_INTERVAL
                    stats_frames, render_total, late = 0, 0.0, 0
        finally:
            self.running = False
            try:
                plugin.teardown()
            finally:
                self.matrix.Clear()
                log.info("stopped after %d frames", self.frames)
