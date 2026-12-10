# AGENTS.md

Guide for coding agents (Claude Code, Codex, …) working in this repo. Read
`ARCHITECTURE.md` for the design and `README.md` for the human overview.

## What this is

A small framework that drives a 64x64 RGB LED panel from a Raspberry Pi 1 and
runs **plugins** (the fun things shown on the panel). `src/ledpanel/` is the
foundation and `src/plugins/<name>/` holds the plugins. `hello` is the proof of concept.

## Golden rules

1. **The Mac repo is the source of truth.** Edit locally, deploy with
   `./deploy.sh`. Never edit files on the Pi, and never run an agent on the Pi:
   ARMv6 with 512 MB is unsupported and too slow.
2. **`src/` must run on Python 3.7** (the Pi's system Python, Debian 10 "buster"):
   - start every module with `from __future__ import annotations`
   - no walrus (`:=`), no `match`, no positional-only `/` params, no `dict | dict`
   - use `typing.List/Dict/Optional`, not `list[int]` *at runtime* (annotations are fine thanks to the future import)
   - no `importlib.metadata`, `functools.cache`, `math.dist`, `str.removeprefix`
   - runtime deps on the Pi: stdlib plus **Pillow 5.4.1** (system package). It is old: there is no
     `ImageDraw.textbbox` or `ImageFont.getbbox` (use `textsize`), and no `Image.Resampling` (use `Image.NEAREST`).
     No other third-party packages and no venv, because the app runs under `sudo`.
   `ruff` (target `py37`) catches most syntax issues. Nothing on the Mac executes 3.7, so think about it.
3. **Don't rebuild the rpi-rgb-led-matrix bindings on the Pi** unless the user asks. The standard
   build is `/home/pi/projects/rgb-nobusy` (a copy of the clone, built with sleep waiting, see
   "Rebuilding the bindings"). `./deploy.sh bootstrap` copies it into `~/led-app/vendor/` in
   seconds, while a rebuild takes a long time on a Pi 1. The original build in
   `/home/pi/projects/rpi-rgb-led-matrix` stays untouched as the fallback.
4. **Do not blacklist `snd_bcm2835` permanently.** The user decided against it.
   Preflight (`ledpanel/preflight.py`) and the systemd `ExecStartPre` unload it
   for the current boot instead.
5. **Do not touch `weather/` or `word-clock/`.** They are earlier standalone projects
   (own git repos, gitignored here), kept as reference. Porting them to plugins
   needs a dedicated session.
6. You cannot see the panel. Verify with tests, a PNG snapshot, the emulator,
   and the Pi's log (`READY` line, `stats:` lines, no tracebacks). Ask the user
   to look at the panel for anything visual.

## Commands

### Local (Mac): fast loop, no hardware

```bash
uv sync                                   # dev deps: pytest, ruff, ty, RGBMatrixEmulator, pillow
uv run pytest                             # tests (headless backend)
uv run ruff check src tests scripts && uv run ruff format src tests scripts
uv run ty check src tests

uv run src/main.py --backend headless --duration 3          # smoke run, logs only
uv run src/main.py --plugin hello                           # emulator → http://localhost:8888
uv run scripts/snapshot.py hello --at 0 1 2 -o /tmp/hello.png  # render frames to PNG, then view it
```

### Pi (via `./deploy.sh`, SSH host alias `retropie`)

| Command | What it does |
|---|---|
| `./deploy.sh` / `./deploy.sh run [args]` | rsync `src/` → `~/led-app/`, stop old process, start `sudo python3 -u -B main.py [args]` with nohup, print the first log lines |
| `./deploy.sh --plugin hello --led-brightness 30` | same as `run`, with args |
| `./deploy.sh logs [N]` | last N lines (journal if the service is active, else `~/led-app/run.log`) |
| `./deploy.sh stop` | stop the dev process and the service (SIGTERM, panel is cleared) |
| `./deploy.sh status` | process, service, `snd_bcm2835`, `vcgencmd get_throttled` (undervoltage!), temperature, load |
| `./deploy.sh sync` | rsync only |
| `./deploy.sh bootstrap` | **one-time**: copy the prebuilt `rgbmatrix` package and BDF fonts from `LED_MATRIX_SRC` (default `~/projects/rgb-nobusy`) into `~/led-app/vendor/` and test the import |
| `./deploy.sh service-install` | install and enable `systemd/led-app.service`; args live in `/etc/default/led-app` (`LED_ARGS=...`) |
| `./deploy.sh service-restart` | sync, then `systemctl restart led-app` |
| `./deploy.sh service-disable` | stop now and don't start on boot (unit stays installed) |
| `./deploy.sh service-enable` | start on boot again, and start now |
| `./deploy.sh service-remove` | disable and remove the unit |

Env overrides: `LED_HOST` (default `retropie`), `LED_REMOTE_DIR` (`/home/pi/led-app`),
`LED_MATRIX_SRC` (`/home/pi/projects/rgb-nobusy`; set it to `/home/pi/projects/rpi-rgb-led-matrix`
for the original busy-waiting build).

Healthy start in the log looks like:
```
INFO ledpanel.preflight: preflight: snd_bcm2835 unloaded for this boot     (or "not loaded")
INFO led-app: READY plugin=hello backend=hardware 64x64 mapping=regular slowdown=0 ...
INFO ledpanel.runner: stats: 14.8 fps (target 15.0), render avg 31.2 ms, late frames 3   (every 60 s)
```
`backend=emulator` or `backend=headless` on the Pi means the bindings are not importable: run `bootstrap`.

Use **dev mode** (`./deploy.sh run`) while iterating. The systemd service is for
"stable, start on boot". Both stop each other, because only one process may drive the GPIO pins.

**Current state (2026-12-08): the unit is installed but boot autostart is disabled**, at the user's
request. With the panel running from boot, the single-core Pi becomes very slow to log in to over
SSH. Re-enable with `./deploy.sh service-enable` only when the user asks.

## Hardware

| | |
|---|---|
| Board | Raspberry Pi 1 **Model B Rev 2**: ARMv6, **single core**, 512 MB, 26-pin header, USB-attached Ethernet |
| OS | Debian 10 buster (RetroPie image), Python **3.7.3**, Pillow **5.4.1** (system) |
| Panel | Seengreat RGB Matrix **P3.0 64x64**, HUB75, **1/32 scan** (needs the **E** address line), 3 mm pitch, 192×192 mm |
| Power | Panel needs its own **5 V / 4 A** supply (measured peak around 1.8 A with demo content). Never power it from the Pi. |
| Wiring | Direct ribbon to the GPIO header, hzeller **`regular`** mapping (not an Adafruit HAT) |
| Library | hzeller/rpi-rgb-led-matrix at `cb6ef3a` (2025-12-22). In use: `/home/pi/projects/rgb-nobusy` (sleep waiting). Original: `/home/pi/projects/rpi-rgb-led-matrix` |

`regular` mapping pins for one chain (BCM numbers, physical pin in brackets):
R1 11 [23], G1 27 [13], B1 7 [26], R2 8 [24], G2 9 [21], B2 10 [19],
A 22 [15], B 23 [16], C 24 [18], D 25 [22], **E 15 [10]**, CLK 17 [11], LAT/STB 4 [7], OE 18 [12].
E is on GPIO 15 (UART RXD), so the serial console must not use the UART.
`regular-pi1` exists only for **Rev 1** boards (G1 on GPIO 21). Rev 2 uses `regular`.

## Tuning the panel

Defaults in `ledpanel/config.py` were **verified flicker-free by the user on 2026-12-08**
with the `hello` plugin (slowdown lowered from 4 to 0 on 2026-12-09, see below):

```
--led-gpio-mapping regular   --led-slowdown-gpio 0   --led-brightness 50
hardware pulsing ON   --led-pwm-bits 8   --led-scan-mode 0 (progressive)
--led-limit-refresh 100
```

Measured on 2026-12-08 with `hello` (15 fps target), first 10 s `stats:` line:

| Setting | fps | render avg | Look |
|---|---|---|---|
| 11 bits, uncapped | 2.0 | 500 ms | no flicker |
| 7 bits, uncapped | — | — | **Pi froze** |
| 11 bits, 100 Hz, `SetPixel` hello | 6.0 | 159 ms | no flicker |
| 11 bits, 100 Hz, Pillow + `SetImage` hello | 7.7 | 119 ms | no flicker |
| 8 bits, 100 Hz, Pillow + `SetImage` hello | 12.9 | 72 ms | no flicker, no visible banding |
| **8 bits, 100 Hz, precomputed `SetPixel` hello** (current) | **14.4** | **37 ms** | same |

Measured on 2026-12-09 with `santa3d` (12 fps target, 8 bits, 100 Hz), one `--led-slowdown-gpio`
value at a time. The panel looked clean at 0, 1 and 2:

| Slowdown | fps | render avg | Look |
|---|---|---|---|
| 4 (previous default, 60 s line) | 12.0 | 32.4 ms | clean |
| 2 | 11.9 | 26.8 ms | clean |
| 1 | 11.9 | 22.2 ms | clean |
| **0** (current) | **11.9** | **20.3 ms** | clean |

(Rows 2/1/0 are first-10-s lines; slowdown 2's 60 s line was 27.3 ms, 0 late frames.)
Slowdown is free CPU on this Pi: a faster refresh leaves more time for `render()`.

Measured on 2026-12-09 with `plasma` (12 fps target, slowdown 0, full 64x64 frame each render,
60 s lines):

| Mode | fps | render avg | late frames |
|---|---|---|---|
| `baked`: bare `SetImage` of a pre-converted RGB image | 12.0 | **23.3 ms** | 0 |
| `palette`: `putpalette()` + `convert("RGB")` + `SetImage` | 12.0 | **34.7 ms** | 0 |

So a full-frame `SetImage` costs about 23 ms, and palette cycling (`ledpanel/palette.py`) adds
about 11 ms. Runtime palette cycling fits at 12 fps but leaves little room. A plugin that also does
other per-frame work should pre-convert its frames to RGB in `setup()` (`palette.bake_rgb_frames`).
Baking 768 RGB frames took about 1 s on the Pi.

**Smooth motion on 64 pixels: change values, don't move pixels.** Moving whole-pixel crops of a
larger layer (38.7 ms) made the plasma visibly snap along a pixel grid. Bilinear sub-pixel
`transform()` looked smooth but cost about 25 µs per call on the Mac, too much for the Pi. What
worked is the classic demoscene plasma: 3 sine waves, each a pre-baked phase image, mapped per frame
through a rotated 256-entry sine table with `point()` and summed with `add_modulo`. Each pixel's value
changes a little per frame, so the motion is smooth. Measured: **41.7 ms**, 12.0 fps, 0 late frames.
Note: modern Pillow's `point()` rounds the table in Python (about 10 µs on the Mac); 5.4.1 doesn't, so
Mac timings overstate it.

**Step motion per rendered frame, not by `t`.** The first `plasma` advanced its palette
`int(t * 8)` times per second at 12 fps, so some frames moved and some didn't (a 1-1-0 rhythm), and
the user saw it as laggy. An even step on every frame looked smooth. Use `t` for slow schedules
(palette changes, scene switches) and keep fine motion locked to frames, or make the rate a
multiple of the fps. The same goes for baked animations: `fractal` first played 8 and 10 animation
frames per second at 12 fps, so frames were held for 1 or 2 renders in turn. Hold each one for a
whole number of renders instead.

Measured on the Pi 1 on 2026-12-09/10 (slowdown 0, 8 bits, 100 Hz, 60 s lines, defaults unless
noted). Every plugin was also checked by the user on the panel.

| Plugin | fps | render avg | late frames / min | startup | Drawing path |
|---|---|---|---|---|---|
| `plasma` | 12.0 | 41.7 ms | 0 | 3.4 s | 3 `point` + 2 `add_modulo` + palette + `SetImage` |
| `life` | 12.0 | 33 ms | 0-2 | 0.4 s | 6 masked pastes per generation + `SetImage` |
| `aquarium` | 12.0 | 41 ms | 1-2 | 2.6 s | copy + 7 masked pastes + `SetImage` |
| `warp` stars | 12.0 | 5.0 ms | 0 | **15.5 s** | baked `SetPixel` lists, ≤ 350 px |
| `warp` tunnel | 12.0 | 25.6 ms | 0 | 2.4 s | baked RGB frames, `SetImage` |
| `hourglass` (`minutes=1`) | 10.0 | 44 ms | 1 | 1.1 s | image updated in place + `SetImage` |
| `skyclock` | 2.0 | 34 ms | 0 | 1.6 s | cached scene + `SetImage` + ≤ 24 `SetPixel` |
| `pistats` | 2.0 | 51 ms | 0 | 0.4 s | rebuilt per sample + `SetImage` |
| `fire` | 12.0 | 23.3 ms | 0-1 | **16.5 s** | baked RGB frames, `SetImage` |
| `rain` | 12.0 | 24 ms | 0 | 4.9 s | baked RGB frames, `SetImage` |
| `fractal` julia, `cycle=0` | 12.0 | 24.2 ms | 0 | 1.4 s | Mac-baked frames, `SetImage` |
| `fractal` mandel, `cycle=1` | 12.0 | 31.2 ms | 0 | 1.0 s | palette rotation + `SetImage` |
| `pelican` | 12.0 | 20.6 ms | 0-1 | 1.0 s | Mac-raymarched RGB frames, `SetImage` |

Baking in Python on the Pi ran slower than the "110x the Mac" rule for `warp` stars and `fire`
(15-16 s). If startup matters, bake on the Mac and ship the frames, as `fractal` does
(`scripts/bake_fractal.py`), or `pelican`, whose 3D scene is raymarched by `scripts/bake_pelican.py`.

**The panel shows backgrounds much brighter than a screen does.** `pelican`'s sky and road looked
right in the PNG snapshot but too bright on the panel, and the rider got lost against them. Scaling
the background to about half (sky 45 %, ground 50 %) and leaving the subject at full brightness fixed it
(2026-12-10). A low light behind the subject also threw its shadow towards the camera, where it showed
as a dark band below the bike. A light almost straight overhead keeps the shadow under the wheels.

The CPU budget goes almost entirely to the refresh thread. The brightness pulses cost about
32 rows × 2^bits × 130 ns per refresh, so each PWM bit doubles that. Plugin code is the
second lever: precompute everything static in `setup()`, then pick the drawing path by how much
of the panel changes (see "Python is slow on a Pi 1" below).

**Never run without a refresh cap** (`--led-limit-refresh 0`). The library's refresh thread
runs at high priority and, uncapped, refreshes nonstop and takes the whole single core. Measured on
2026-12-08 with `hello`: uncapped at 11 bits gave 2 fps (500 ms per render), and uncapped at
7 bits **froze the whole Pi** (no log, even `sudo` hung, the Pi restarted). Capped at 100 Hz,
11 bits gave 6 fps with the old `hello` and no flicker.

The old weather-project settings (pulsing off, `pwm_bits=5`, `scan_mode=1`) **flickered**.
Hardware pulsing is the key: it works because preflight unloads `snd_bcm2835`. Don't turn it
off except for debugging (`--led-no-hardware-pulse`).

All hzeller `--led-*` flags are accepted by `main.py` with the same names.

The tuning procedure. Change one thing at a time and ask the user what they see:
1. Garbled/shifted pixels or twitching lines → raise `--led-slowdown-gpio` (0..4).
   0 is verified clean on this Pi (2026-12-09); 1 and 2 were clean too, 4 was the old default.
2. Choppy animation or poor `stats:` fps → first make the plugin cheaper (precompute in
   `setup()`, pick `SetPixel` or `SetImage` by density). Then try fewer `--led-pwm-bits` *with* the cap,
   or a lower cap (watch for flicker below about 100 Hz).
3. Flicker → first check `snd_bcm2835` is unloaded (`./deploy.sh status`) and pulsing is on.
4. Wrong colours (red/blue swapped) → `--led-rgb-sequence RBG` (or `GBR`, …).
   Seengreat even ships a separate GBR panel variant.
5. Panel stays dark despite a running process → `--led-panel-type FM6126A`, check the 5 V supply,
   check `vcgencmd get_throttled` (`throttled=0x0` is good).
6. Hardware smoke test without our code: on the Pi,
   `cd ~/projects/rpi-rgb-led-matrix/examples-api-use && sudo ./demo -D 9 --led-no-hardware-pulse --led-rows=64 --led-cols=64`
   (Seengreat's documented test command).

## Rebuilding the bindings

**Sleep waiting is the standard since 2026-12-09.** With `--led-limit-refresh`, the library fills
the rest of each refresh slot by busy waiting (`lib/led-matrix.cc`), unless it is built with
`-DDISABLE_BUSY_WAITING`. The C++ flag `--led-no-busy-waiting` exists, but the Python binding has
no option for it, so it needs a rebuild. hzeller's README says busy waiting makes single-core boards
unresponsive. Measured with `santa3d` at slowdown 0 (60 s lines):

| Build | render avg | late frames |
|---|---|---|
| busy waiting (original) | 21.4 ms | 0 |
| sleep waiting (`rgb-nobusy`) | 21.2, then 20.7 ms | 2, then 0 |

The difference is within noise: at 8 bits and slowdown 0 the refresh seems to use most of each
10 ms slot, so there is little spinning left to save. Slowdown helped much more, because it shortens
the refresh itself. The user kept the sleep-waiting build as the standard: it is not worse, and it
should leave more CPU when a refresh is shorter. No new flicker was seen.

**Don't `git pull` for a rebuild.** Upstream moved the Python bindings to scikit-build-core and
CMake and now needs **Python ≥ 3.11 and CMake ≥ 3.22**, which won't build on buster with
Python 3.7. Use the clone's commit `cb6ef3a` (2025-12-22), which still has the old Makefile build.

Recipe as used on 2026-12-09. The user runs it in an SSH session on the Pi, never Claude:
```bash
# free RAM and add a temporary 1 GB swap file (512 MB is not enough for core.cpp)
pgrep -a emulationstatio && pkill emulationstation
sudo dd if=/dev/zero of=/var/swap-build bs=1M count=1024 status=progress
sudo chmod 600 /var/swap-build && sudo mkswap /var/swap-build && sudo swapon /var/swap-build
cd ~/projects && cp -a rpi-rgb-led-matrix rgb-nobusy && cd rgb-nobusy
# python3 on the Pi has no setuptools: build with stdlib distutils instead
sed -i 's/^from setuptools import setup, Extension/from distutils.core import setup, Extension/' bindings/python/setup.py
find bindings/python/rgbmatrix -name '*.so' -delete; make -C lib clean
# pass USER_DEFINES to BOTH steps: the Python build re-runs make in lib/, and lib/ rebuilds
# whenever the compiler flags differ, which would silently drop the define
nohup sh -c 'make -C lib USER_DEFINES=-DDISABLE_BUSY_WAITING && make -C bindings/python build PYTHON=/usr/bin/python3 USER_DEFINES=-DDISABLE_BUSY_WAITING && echo BUILD-OK' > ~/build-nobusy.log 2>&1 &
# check, then remove the swap file
grep -o DISABLE_BUSY_WAITING lib/compiler-flags
sudo swapoff /var/swap-build && sudo rm /var/swap-build
```
Then run `./deploy.sh bootstrap` from the Mac. To go back to the original build, run
`LED_MATRIX_SRC=/home/pi/projects/rpi-rgb-led-matrix ./deploy.sh bootstrap`.

## Learnings from the earlier projects (weather, word-clock) and the docs

From the git history of `weather/` and `word-clock/`, plus the vendor docs:

- **GPIO slowdown went back and forth.** The weather project started at 4, then tried
  `slowdown=2, pwm_bits=7, pwm_lsb_nanoseconds=300, drop_privileges=False`
  to "fix flickering". That made it worse and was reverted to plain 4. It then added `pwm_bits=5`
  and `scan_mode=1` against "scan line twitching". The word-clock defaulted to 1 ("0-1 for Pi 1").
  The four `led_matrix_*.py` scripts all used 4. 4 was verified on 2026-12-08; **0 is verified
  and the default since 2026-12-09** (tested one setting at a time, unlike the weather attempt).
- **Hardware pulsing was the real flicker fix.** The weather project ran with
  `disable_hardware_pulsing=True`, probably because the sound module was loaded at the time.
  Seengreat's demo command also uses `--led-no-hardware-pulse`. That combination flickered on this
  panel. With `snd_bcm2835` unloaded and pulsing on (library defaults otherwise), the panel is
  flicker-free.
- **The sound module comes back after every reboot**, because it is unloaded, not blacklisted.
  The library refuses to start while it is loaded. That is why preflight exists.
- **`isolcpus=3`** (Seengreat wiki, copied into the word-clock README) is **wrong for this Pi**.
  The Pi 1 has one core, so there is no CPU 3. Don't add it.
- Also disable **1-Wire** (`dtoverlay=w1-gpio`) and don't run anything else that uses GPIO
  (pigpio etc.). Flicker sources per hzeller: ntp time jumps, cron, bluetooth daemons.
- **Shutdown must be responsive.** The weather project slept up to 60 s and ignored
  Ctrl-C and SIGTERM. Sleep in short chunks (the runner uses 0.25 s) and handle SIGTERM (systemd).
- **Python 3.7.** The word-clock needed `from __future__ import annotations` for
  `tuple[int, int, int]` hints. The same rule holds here.
- **Fonts.** hzeller's BDF fonts lack reliable umlauts, and the word-clock code guessed glyph
  sizes from file names. It ended up with its own 5x5 bitmap font. PIL's
  `ImageFont.load_default()` is about 6x11 and overflowed the weather layout. Hence the
  built-in 3x5 font in `ledpanel/font.py`. Use BDF via `rgbmatrix.graphics` from
  `ctx.fonts_dir` when you need other sizes.
- **Only redraw when something changes** (the word-clock redraws on minute change). For
  static content, use a low `fps`.
- **Cache network data** (weather: 15 min). The Pi 1 is slow, and its Ethernet hangs off USB.
- **`SwapOnVSync` returns the next back buffer.** Always do `canvas = matrix.SwapOnVSync(canvas)`.
  The canvas then has content from two frames ago, so clear it or overwrite it.
- **Privilege drop.** After `RGBMatrix(...)` the process runs as user `daemon`. Files must be
  opened before that, which is why `Plugin.setup()` runs *before* the matrix is created.
  Avoid `drop_privileges=False`, which was tried and reverted in the weather project.
- **Python is slow on a Pi 1.** hzeller quotes 30-40 % of a core for the refresh thread, but
  that is for faster Pis. On this Pi 1 it takes everything unless capped (see "Tuning the panel").
  Choose the drawing path by how much of the panel you draw each frame:
  - **Sparse** (text, sprites, a few hundred pixels): `canvas.Clear()` (C) plus `SetPixel` over
    coordinate lists **precomputed in `setup()`**. `hello` lights about 370 px (9 %) this way:
    14.4 fps, 37 ms.
  - **Dense or full-frame** (images, gradients, scrolling scenes): draw a PIL `Image("RGB")` and
    `canvas.SetImage(img)`, which copies all 4,096 pixels natively. For `hello`'s sparse content the
    fixed cost of clearing the image plus the full copy lost: 12.9 fps, 72 ms.
  - Never compute glyphs or geometry per frame. The first `hello`, which did, took 159 ms at 11 bits.
  - A full 64x64 frame via Python `SetPixel` (about 15,000 px/s) caps out at about 3 fps.
  - **A full-frame `SetImage` is not free either.** With `santa` (2026-12-09), replacing
    `Clear()` plus about 195 static `SetPixel` calls with one `SetImage` of a pre-baked background raised
    render time from 54 to 71 ms. A 64x64 `SetImage` costs about as much as 350-400 `SetPixel` calls,
    so it only pays off above that many changed pixels per frame.
  - Per-frame maths (a few dozen `sin`/hash calls) is minor next to `SetPixel`: moving it into
    lookup tables took `santa` only from 59 to 54 ms. Count `SetPixel` calls first.
  - If `late frames` stays high, lower the plugin's `fps` a little: evenly paced frames look
    smoother than a missed target. `santa` at 15 fps: 11.7 fps, 54 ms render, every third frame
    late. At 12 fps: 11.5 fps, 33 ms render, about 2.5 % late (60 s window). Render time also drops,
    because the refresh thread and the render compete less for the single core.
- **Mac timings don't scale evenly to the Pi.** With `santa3d` (2026-12-09), the same Python
  ran about **110x** slower on the Pi in `setup()` (baking: 11.2 s vs 0.1 s) but about **1400x**
  slower inside `render()` (live 3D: 431 ms vs 0.3 ms), because the refresh thread is busy on
  the single core while render runs. Budget `render()` at roughly 1 ms of Pi time per µs of Mac time.
- **Precalc like a demo.** If a scene can be made periodic, bake its frames in `setup()`
  (before the matrix exists) into per-frame `(x, y, r, g, b)` lists. `render()` is then just
  `Clear()` plus the `SetPixel` calls. `santa3d` went from 2.3 to 11.9 fps (render 431 → 26 ms) for
  11 s of startup and a few MB of RAM. Tune every rate so a whole number of cycles fits the loop,
  and test that the frame after the last one equals frame 0.
- **Root is required.** Without root the library falls back to `/dev/gpiomem` with flicker and
  colour degradation. `deploy.sh` and the unit run as root, and `-B` stops Python from writing
  root-owned `__pycache__` directories into pi's tree (they would break `rsync --delete`).
- **RetroPie image: EmulationStation autostarts on boot** and badly hurts panel performance. An
  earlier check (load 0.3, no ES) only caught a moment when it wasn't running. After the next reboot
  it was there again, and the user killed it with `pkill emulationstation` (temporary, until the
  next boot). RetroPie starts it from `/opt/retropie/configs/all/autostart.sh` via autologin on tty1.
  After a reboot, check for it (`pgrep -a emulationstatio`; the process name is truncated) before
  judging performance. Disabling it permanently is the user's call.
  **`serial-getty@ttyAMA0` was also running**:
  a login console on the UART, whose RX pin (GPIO 15) is the panel's E line.
- **Pi services changed by the user (2026-12-08), all reversible:**
  - `sudo systemctl mask --now serial-getty@ttyAMA0.service`. Use **mask**, not disable: systemd's
    getty generator recreates the unit at every boot from `console=serial0,115200` in
    `/boot/cmdline.txt`. Undo with `sudo systemctl unmask serial-getty@ttyAMA0`.
  - `sudo systemctl disable --now triggerhappy.service triggerhappy.socket`. It's a hotkey daemon
    for input devices, useless here and on hzeller's flicker list. Undo with `enable --now`.
  - Deliberately left alone: the kernel console on the UART (`console=serial0,115200` in
    `/boot/cmdline.txt`, mostly boot messages, before the app runs), `cron`, Samba, avahi.
    Don't change these without asking.

## Plugins

See ARCHITECTURE.md → "Writing a plugin". Short version:

```python
# src/plugins/<name>/__init__.py
from __future__ import annotations
from ledpanel.plugin import Plugin, PluginContext

class MyPlugin(Plugin):
    name = "myplugin"
    fps = 10.0
    def setup(self, ctx: PluginContext) -> None:      # before matrix init: load files here
        super().setup(ctx)
    def render(self, canvas, t: float) -> None:        # draw one frame
        canvas.Clear()
        self.ctx.font.draw_text(canvas, 2, 2, "HI", (255, 0, 0))

PLUGIN = MyPlugin
```
Add a test in `tests/` that renders on `HeadlessCanvas`, and check a PNG via
`scripts/snapshot.py` before deploying.

## References

- Panel: https://seengreat.com/wiki/74/rgb-matrix-p3-0-64x64 (specs, Pi pin table, cautions);
  demo repos https://github.com/seengreat (`RGB-Matrix-P3.0-64x64`, `RGB-Matrix-P3.0-64x64-GBR`).
- Library: https://github.com/hzeller/rpi-rgb-led-matrix (README: flags, troubleshooting),
  `bindings/python/README.md` (Python API, performance), `wiring.md` (mappings), `fonts/` (BDF),
  `bindings/python/samples/` (`samplebase.py`, `runtext.py`, `image-scroller.py`, …).
  On the Pi: `/home/pi/projects/rpi-rgb-led-matrix` (original) and `/home/pi/projects/rgb-nobusy` (in use).
- Emulator: RGBMatrixEmulator (drop-in API, browser adapter on port 8888, config in
  `emulator_config.json` written to the working directory).
- Video: https://www.youtube.com/watch?v=7sL1TUR2JeM, "How to: Adafruit RGB Bonnet and P3 led
  64x64 Matrix". It uses a Bonnet (mapping `adafruit-hat`, E jumper); our panel is wired
  directly, hence `regular`.
- Arduino walkthrough (German) with shapes, colours and current measurements for the same panel:
  https://www.meine-schaltung.de/schaltung/soft/anzeige/formen_und_farben_mit_rgb_matrix_64x64/

## Verified on the Pi (2026-12-08)

- Python 3.7.3, and Pillow 5.4.1 is importable by the system `python3`.
- The bindings are built in place: `~/projects/rpi-rgb-led-matrix/bindings/python/rgbmatrix/`
  contains `core.cpython-37m-arm-linux-gnueabihf.so` and `graphics.cpython-37m-arm-linux-gnueabihf.so`.
  Since 2026-12-09 `./deploy.sh bootstrap` copies the same package from `~/projects/rgb-nobusy` instead.
- The earlier example scripts are single files directly in `~/projects/rpi-rgb-led-matrix/`:
  `led_matrix_demo.py`, `led_matrix_demo_enhanced.py`, `led_matrix_swiss_clock.py`,
  `led_matrix_swiss_clock2.py`. Read them for reference only and never edit them.
  All four set only `rows/cols=64`, `chain_length=1`, `parallel=1`, `hardware_mapping='regular'`,
  **`gpio_slowdown=4`** and `brightness` 50-60. Everything else is library default: 11 PWM bits,
  progressive scan and **hardware pulsing on**. That confirmed `regular` (and slowdown 4, since
  lowered to 0) on this Pi. Pulsing on and progressive scan were adopted from them. 11 bits was
  later lowered to 8, and the 100 Hz cap was added for CPU (see "Tuning the panel").
- First hardware run (2026-12-08): `READY plugin=hello backend=hardware … hw_pulse=True`.
- `canvas.SetImage(img)` (unsafe fast path) works with Pillow 5.4.1 and this bindings build.
- Preflight in action: after a reboot `snd_bcm2835` was loaded again and was unloaded automatically.

## Open questions

- `hello` reaches 14.4 of 15 fps, and `santa` and `santa3d` about 12 of 12. Would 7 bits buy headroom for busier plugins without visible banding? Not tested yet.
- Is 1-Wire off? (`w1_gpio` was not flagged by preflight so far, which only warns when the module is loaded.)
