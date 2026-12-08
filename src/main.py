#!/usr/bin/env python3
"""LED panel entry point: pick a backend, run preflight, run one plugin.

On the Pi:   sudo python3 -B ~/led-app/main.py --plugin hello   (./deploy.sh run does this)
On the Mac:  uv run src/main.py --plugin hello                  (RGBMatrixEmulator, browser)
Headless:    uv run src/main.py --backend headless --duration 3
"""

from __future__ import annotations

import argparse
import logging
import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
# Prebuilt hzeller bindings are copied here by './deploy.sh bootstrap' (Pi only).
VENDOR_DIR = os.path.join(APP_DIR, "vendor")
if os.path.isdir(VENDOR_DIR):
    sys.path.insert(0, VENDOR_DIR)

from ledpanel import HEIGHT, WIDTH  # noqa: E402
from ledpanel.backend import BACKENDS, load_backend  # noqa: E402
from ledpanel.config import add_matrix_args, config_from_args  # noqa: E402
from ledpanel.plugin import PluginContext, available_plugins, load_plugin  # noqa: E402
from ledpanel.preflight import PreflightError, run_preflight  # noqa: E402
from ledpanel.runner import Runner  # noqa: E402

log = logging.getLogger("led-app")


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run a plugin on the 64x64 RGB LED panel.")
    p.add_argument("--plugin", "-p", default="hello", help="plugin name (default: hello)")
    p.add_argument(
        "--opt",
        "-o",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="plugin option, repeatable",
    )
    p.add_argument("--backend", choices=BACKENDS, default="auto")
    p.add_argument("--duration", type=float, default=None, help="stop after N seconds")
    p.add_argument("--list-plugins", action="store_true")
    p.add_argument("--log-level", default="INFO")
    add_matrix_args(p)
    return p.parse_args(argv)


def parse_opts(pairs) -> dict:
    opts = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise SystemExit(f"--opt expects KEY=VALUE, got {pair!r}")
        opts[key.strip()] = value
    return opts


def main(argv=None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=args.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    if args.list_plugins:
        print("\n".join(available_plugins()))
        return 0

    cfg = config_from_args(args)
    try:
        backend = load_backend(args.backend)
        if backend.is_hardware:
            run_preflight()
        plugin = load_plugin(args.plugin)
    except PreflightError as e:
        log.error("preflight failed: %s", e)
        return 2
    except (ValueError, TypeError, RuntimeError) as e:
        log.error("%s", e)
        return 1

    ctx = PluginContext(cfg.cols or WIDTH, cfg.rows or HEIGHT, parse_opts(args.opt), APP_DIR)
    try:
        # Setup happens BEFORE the matrix exists: hzeller drops root privileges
        # to 'daemon' right after init, so files must be opened first.
        plugin.setup(ctx)
    except Exception:
        log.exception("plugin %s failed in setup()", plugin.name)
        return 1
    matrix = backend.create_matrix(cfg)

    log.info("READY plugin=%s backend=%s %s", plugin.name, backend.name, cfg.summary())
    runner = Runner(matrix, plugin, duration=args.duration)
    runner.install_signal_handlers()
    try:
        runner.run()
    except Exception:
        log.exception("plugin %s crashed", plugin.name)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
