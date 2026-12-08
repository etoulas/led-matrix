"""Plugin contract and loader.

A plugin is a package under src/plugins/<name>/ whose __init__.py exposes
PLUGIN = <subclass of Plugin>. See ARCHITECTURE.md "Writing a plugin".
"""

from __future__ import annotations

import importlib
import logging
import os
import pkgutil
import re
from typing import Any, Dict, List

from ledpanel import font

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")


class PluginContext:
    """What a plugin gets at setup time."""

    def __init__(self, width: int, height: int, options: Dict[str, str], app_dir: str) -> None:
        self.width = width
        self.height = height
        self.options = options  # from repeated --opt key=value
        self.app_dir = app_dir
        self.fonts_dir = os.path.join(app_dir, "vendor", "fonts")  # BDF fonts (Pi only)
        self.font = font  # built-in 3x5 pixel font: font.draw_text(...)

    def opt(self, key: str, default: Any = None, cast: Any = str) -> Any:
        if key not in self.options:
            return default
        return cast(self.options[key])


class Plugin:
    """Base class. Override render(); the rest is optional."""

    name = ""
    #: Target frames per second. The Pi 1 manages a few hundred SetPixel calls
    #: per frame at ~15 fps; full-frame drawing should use SetImage. For static
    #: content use a low value (e.g. 1) and keep render() cheap.
    fps = 10.0

    def setup(self, ctx: PluginContext) -> None:
        """Called once BEFORE the matrix exists (and before root privileges are
        dropped). Load fonts, images and config files here."""
        self.ctx = ctx

    def render(self, canvas: Any, t: float) -> None:
        """Draw one frame onto `canvas` (an off-screen FrameCanvas).

        `t` is seconds since start. The canvas holds stale content from two
        frames ago: clear it or overwrite every pixel you care about.
        """
        raise NotImplementedError

    def teardown(self) -> None:
        """Called once on shutdown, also after errors."""


def available_plugins() -> List[str]:
    import plugins

    return sorted(m.name for m in pkgutil.iter_modules(plugins.__path__) if m.ispkg)


def load_plugin(name: str) -> Plugin:
    if not _NAME_RE.match(name):
        raise ValueError(f"invalid plugin name: {name!r}")
    try:
        module = importlib.import_module("plugins." + name)
    except ModuleNotFoundError as e:
        if e.name == "plugins." + name:
            raise ValueError(
                "unknown plugin {!r}; available: {}".format(name, ", ".join(available_plugins()))
            ) from None
        raise
    cls = getattr(module, "PLUGIN", None)
    if not (isinstance(cls, type) and issubclass(cls, Plugin)):
        raise TypeError(f"plugins.{name} must define PLUGIN = <Plugin subclass>")
    instance = cls()
    if not instance.name:
        instance.name = name
    logging.getLogger(__name__).debug("loaded plugin %s", name)
    return instance
