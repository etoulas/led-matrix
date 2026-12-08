# Architecture

## Overview

```
 Mac (source of truth)                          Raspberry Pi 1 (retropie)
 ─────────────────────                          ──────────────────────────
 src/ ─────── ./deploy.sh (rsync over ssh) ───▶ /home/pi/led-app/
 tests/, scripts/ (dev only)                      main.py, ledpanel/, plugins/
 uv + RGBMatrixEmulator / headless                vendor/rgbmatrix  ◀─ copied once from
                                                  vendor/fonts/*.bdf    ~/projects/rpi-rgb-led-matrix
                                                  run.log (dev mode) / journald (service)
```

One process drives the panel and runs exactly one plugin. Only one process may drive
the GPIO pins at a time.

```
main.py
  ├─ parse args (--plugin, --opt k=v, --backend, --duration, all --led-* flags)
  ├─ backend.load_backend()         hardware (rgbmatrix) → emulator → headless
  ├─ preflight.run_preflight()      hardware only: root? snd_bcm2835 loaded → modprobe -r; warn w1_gpio
  ├─ plugin.load_plugin(name)       import plugins.<name>, take PLUGIN class
  ├─ plugin.setup(ctx)              BEFORE matrix init (root privileges still held)
  ├─ backend.create_matrix(cfg)     RGBMatrix(options); hzeller then drops to user 'daemon'
  ├─ log "READY …"
  └─ Runner.run()                   loop: render(canvas, t) → canvas = SwapOnVSync(canvas)
                                     → sleep to next frame (0.25 s chunks) → stats every 60 s
                                     on SIGTERM/SIGINT: teardown(), matrix.Clear(), exit 0
```

## Modules (`src/`)

| File | Responsibility |
|---|---|
| `main.py` | Entry point. Adds `vendor/` to `sys.path`, wires everything, maps errors to exit codes (1 = error, 2 = preflight failed). |
| `ledpanel/config.py` | `MatrixConfig` dataclass (defaults tuned for this Pi and panel), `--led-*` argparse group, `apply_to(RGBMatrixOptions)`. |
| `ledpanel/backend.py` | Picks the backend. `HeadlessCanvas`/`HeadlessMatrix` are a pure-Python implementation of the canvas API, used by tests, snapshots and `--backend headless`. |
| `ledpanel/preflight.py` | Hardware-only checks before init. Unloads `snd_bcm2835` for the current boot; never blacklists it. |
| `ledpanel/plugin.py` | `Plugin` base class, `PluginContext`, discovery (`available_plugins`) and loading (`load_plugin`). |
| `ledpanel/runner.py` | Frame loop with frame pacing, no catch-up spiral, responsive shutdown, periodic stats log. |
| `ledpanel/font.py` | Built-in 3x5 bitmap font (`draw_text`, `text_width`, `scale`), no files and no Pillow. |
| `plugins/<name>/` | One package per plugin. `__init__.py` exposes `PLUGIN`. |

Outside `src/` (never deployed): `tests/` (pytest, headless), `scripts/snapshot.py`
(render frames to PNG), `systemd/led-app.service`, `deploy.sh`.

## Backends

All three expose the subset of the hzeller API that plugins may use:

| Canvas (what `render` receives) | Matrix (framework only) |
|---|---|
| `width`, `height`, `SetPixel(x,y,r,g,b)`, `Fill(r,g,b)`, `Clear()`, `SetImage(pil_rgb_image, x, y)` | `CreateFrameCanvas()`, `SwapOnVSync(canvas)`, `Clear()`, `brightness` |

`rgbmatrix.graphics` (BDF `Font`, `DrawText`, `DrawLine`, `DrawCircle`, `Color`) works on
hardware and emulator but **not** on headless. Plugins using it should guard the import or
fall back to `ledpanel.font`.

- **hardware**: `rgbmatrix` from `vendor/` (or system-wide). Needs root. Real timing.
- **emulator**: `RGBMatrixEmulator` on the Mac. It renders in a browser at http://localhost:8888 and is good for animation feel. Its speed says nothing about the Pi.
- **headless**: in-memory. Used for tests, CI and PNG snapshots.

`--backend auto` tries hardware, then emulator, then headless.

## Writing a plugin

```python
# src/plugins/clock/__init__.py
from __future__ import annotations          # Python 3.7 on the Pi!
import time
from ledpanel.plugin import Plugin, PluginContext

class ClockPlugin(Plugin):
    name = "clock"
    fps = 2.0                                # static-ish content: keep it low

    def setup(self, ctx: PluginContext) -> None:
        super().setup(ctx)                   # sets self.ctx
        self.color = (255, 160, 40)
        # load fonts/images/config files HERE (privileges are dropped later)

    def render(self, canvas, t: float) -> None:
        canvas.Clear()                       # canvas holds a stale frame
        text = time.strftime("%H:%M")
        f = self.ctx.font
        x = (canvas.width - f.text_width(text, 2)) // 2
        f.draw_text(canvas, x, 27, text, self.color, scale=2)

    def teardown(self) -> None:
        pass                                 # close sockets, stop threads

PLUGIN = ClockPlugin
```

Run it with `--plugin clock --opt key=value`. Options arrive as strings in `ctx.options`,
and `ctx.opt("speed", 1.0, float)` casts them.

### Plugin rules

- `render()` must be quick. Budget at most `1/fps` seconds on the Pi 1, and less in practice:
  even capped at 100 Hz the refresh thread takes most of the only core. Precompute everything
  static in `setup()`. For **sparse** content, use `Clear()` plus `SetPixel` over precomputed
  coordinates. For **dense or full-frame** content, draw a PIL `Image("RGB", (64, 64))` and
  call `canvas.SetImage(img)`. `plugins/hello` has both (`--opt mode=pixels|image`). Measured
  numbers are in AGENTS.md. The Pi has Pillow **5.4.1**, so stick to old APIs (`textsize`,
  `Image.NEAREST`).
- Never block in `render()`. Do network/IO in `setup()` or a background thread with cached
  results (weather: refresh every 15 min). Make threads daemon threads and stop them in `teardown()`.
- Never call `SwapOnVSync` or sleep in a plugin. The runner owns timing.
- Derive animation from `t` (seconds since start), not from a frame counter: the frame rate
  on the Pi will be lower and uneven.
- Stdlib plus Pillow only. Anything else must first be confirmed installed on the Pi.

## Deployment model

- **Dev mode** (`./deploy.sh run`): `sudo nohup python3 -u -B main.py … > run.log`. Restarts
  on every deploy; doesn't survive a reboot.
- **Service mode** (`systemd/led-app.service`): starts on boot and restarts on failure (rate-limited:
  5 starts per 5 min). `ExecStartPre=-modprobe -r snd_bcm2835`. Plugin and flags come from
  `LED_ARGS` in `/etc/default/led-app`. Logs go to journald (`./deploy.sh logs`).
- `vendor/` and `run.log` exist only on the Pi. rsync excludes them, which also protects them
  from `--delete`.

## Design decisions

- **Prebuilt bindings, copied.** Building the C++ library plus the Cython bindings on a Pi 1 takes
  very long. `bootstrap` copies `bindings/python/rgbmatrix/` (with its `core*.so` and
  `graphics*.so`) next to the app, so the app does not depend on how or where the library was
  installed.
- **System Python, no venv on the Pi.** It must run under `sudo`, and the runtime has no
  third-party dependencies.
- **One plugin per process.** It keeps things simple and a crash is isolated by systemd.
- **Setup before init.** This works with hzeller's privilege drop instead of disabling it.
- **Logs as the health signal.** The `READY` line and the minute-by-minute `stats:` line let an agent
  confirm the panel loop runs at the intended rate without seeing it.

## Roadmap (not built yet)

- Playlist or rotation of several plugins in one process (`Runner` per plugin with a duration, or
  a `playlist` meta-plugin).
- Port `weather/` and `word-clock/` to plugins. This is a dedicated session with major refactoring:
  split data, layout and render; Python 3.7 rules; caching.
- Config file (JSON, since 3.7 has no `tomllib`) instead of the long `LED_ARGS`.
- Brightness schedule (dim at night).
- Optional C++ fast paths if Python becomes the bottleneck.
