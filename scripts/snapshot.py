"""Render a plugin headlessly to a PNG (Mac only, not deployed).

    uv run scripts/snapshot.py hello --at 0 1.5 3 -o /tmp/hello.png [-x line1=HI]

Frames at the given times are placed side by side, each upscaled 6x with a
1px gap so individual LEDs stay visible. An agent can open the PNG to check
layout and colours without the panel.
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from PIL import Image  # noqa: E402

from ledpanel.backend import HeadlessCanvas  # noqa: E402
from ledpanel.plugin import PluginContext, load_plugin  # noqa: E402

SCALE = 6


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("plugin")
    p.add_argument("--at", type=float, nargs="+", default=[0.0], help="frame times (s)")
    p.add_argument("-o", "--output", default="snapshot.png")
    p.add_argument("-x", "--opt", action="append", default=[], metavar="KEY=VALUE")
    p.add_argument("--size", type=int, default=64)
    args = p.parse_args()

    opts = dict(o.split("=", 1) for o in args.opt)
    plugin = load_plugin(args.plugin)
    plugin.setup(PluginContext(args.size, args.size, opts, "/nonexistent"))

    tile = args.size * SCALE
    out = Image.new("RGB", (len(args.at) * (tile + 8) - 8, tile), (40, 40, 40))
    for i, t in enumerate(args.at):
        canvas = HeadlessCanvas(args.size, args.size)
        plugin.render(canvas, t)
        frame = Image.new("RGB", (tile, tile), (0, 0, 0))
        for y, row in enumerate(canvas.pixels):
            for x, color in enumerate(row):
                frame.paste(color, (x * SCALE, y * SCALE, (x + 1) * SCALE - 1, (y + 1) * SCALE - 1))
        out.paste(frame, (i * (tile + 8), 0))
    out.save(args.output)
    print(args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
