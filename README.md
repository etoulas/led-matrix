# LED Matrix

Fun things on a 64x64 RGB LED panel driven by a Raspberry Pi 1. A small foundation
drives the panel, and **plugins** are the things that actually run on it.

- Panel: [Seengreat RGB Matrix P3.0 64x64](https://seengreat.com/wiki/74/rgb-matrix-p3-0-64x64) (HUB75, 1/32 scan)
- Controller: Raspberry Pi 1 Model B Rev 2 (RetroPie / Debian buster, Python 3.7)
- Library: [hzeller/rpi-rgb-led-matrix](https://github.com/hzeller/rpi-rgb-led-matrix)

Plugins so far:
- `hello`: rainbow "HELLO WORLD" with a light running around the border.
- `santa`: Santa's sleigh and reindeer (Rudolph leading) fly across a starry winter night, over
  snowy hills and a little house. Options: `speed`, `pause`, `reindeer`, `direction`, `scene`
  (see the docstring in `src/plugins/santa/__init__.py`).
- `santa3d`: the same team as a demo scene 3D dot-vector object, lit by the moon and banking
  around an orbit through falling 3D snow, above a dot floor, with a rainbow sine scroller.
  Options: `speed`, `reindeer` (1..7), `scene`, `text` (see `src/plugins/santa3d/__init__.py`).
- `plasma`: demoscene sine plasma, travelling waves plus palette cycling.
  Options: `mode`, `motion`, `speed`, `drift`.
- `fire`: flames with rising sparks, a baked seamless loop. Options: `palette` (ember, blue, green).
- `rain`: falling columns of tiny original glyphs. Options: `color` (green, amber, blue).
- `life`: Game of Life with ageing colours and fading trails, reseeds itself. Options: `seed`, `density`.
- `warp`: starfield with hyperspace bursts, or a neon tunnel flight. Options: `mode` (stars, tunnel).
- `skyclock`: real sun, moon (with phase) and sky colour over hills, plus the time.
  Options: `lat`, `lon`, `clock` (24, 12), `at`, `warp`.
- `hourglass`: falling-sand hourglass timer that flips itself. Options: `minutes`, `loop`, `timer`.
- `fractal`: Julia morph or Mandelbrot zoom, baked on the Mac by `scripts/bake_fractal.py`.
  Options: `mode` (julia, mandel), `palette`, `cycle`.
- `pelican`: a 3D pelican riding a bicycle down a road at sunset, raymarched on the Mac by
  `scripts/bake_pelican.py` into a seamless 16 s loop. No options.
- `aquarium`: pixel-art fish, swaying seaweed and bubbles. Options: `fish`, `bubbles`, `speed`.
- `pistats`: the Pi's CPU, temperature, load and memory as scrolling bar graphs.
  Options: `metrics`, `interval`.

Each plugin's docstring in `src/plugins/<name>/__init__.py` lists all options and its drawing cost.

## Workflow

Develop on the Mac, deploy to the Pi over SSH. Nothing is edited on the Pi.

```bash
# on the Mac
uv sync                                       # once
uv run pytest                                 # tests
uv run src/main.py --plugin hello             # emulator: open http://localhost:8888

# on the panel
./deploy.sh bootstrap                         # once: copy prebuilt bindings + fonts on the Pi
./deploy.sh                                   # sync + (re)start the hello plugin
./deploy.sh --plugin hello --led-brightness 30 --opt line1=HI
./deploy.sh --plugin santa --opt reindeer=4
./deploy.sh --plugin santa3d --opt text="HAPPY HOLIDAYS"
./deploy.sh logs                              # what is it doing?
./deploy.sh stop                              # panel off
```

When it's stable, run it as a service (starts on boot, restarts on crash):

```bash
./deploy.sh service-install                   # plugin/flags in /etc/default/led-app (LED_ARGS=...)
./deploy.sh service-restart                   # deploy step from then on
```

## Pi prerequisites

- SSH host alias `retropie` with key-based login, and passwordless `sudo` for user `pi`.
- rpi-rgb-led-matrix **already built** in `/home/pi/projects/rgb-nobusy` (sleep-waiting build, the
  standard) and `/home/pi/projects/rpi-rgb-led-matrix` (original). Do not rebuild casually: see AGENTS.md.
- Onboard sound off: the app unloads `snd_bcm2835` on every start (it is not blacklisted).
- 1-Wire disabled, serial console off (GPIO 15 is the panel's E line), separate 5 V / 4 A panel supply.

## Layout

```
src/            deployed to the Pi
  main.py       entry point
  ledpanel/     foundation: config, backends, preflight, plugin API, frame loop, 3x5 font
  plugins/      one package per plugin
tests/          pytest (headless)
scripts/        dev tools (snapshot.py renders a plugin to PNG)
systemd/        led-app.service
deploy.sh       sync / run / logs / stop / service management
weather/, word-clock/   earlier standalone projects (separate repos, not yet plugins)
```

More detail: [ARCHITECTURE.md](ARCHITECTURE.md) (design, how to write a plugin) and
[AGENTS.md](AGENTS.md) (commands, hardware, tuning, learnings). `CLAUDE.md` imports `AGENTS.md`.

## License

MIT
