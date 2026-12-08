"""Checks that run before the hardware matrix is created.

The hzeller library refuses to run while the onboard sound driver (snd_bcm2835)
is loaded: both use the same PWM hardware. The module is NOT blacklisted
permanently on this Pi (deliberate decision), so it comes back after every
reboot. This preflight unloads it for the current boot instead.
"""

from __future__ import annotations

import logging
import os
import subprocess
from typing import Callable, Set

log = logging.getLogger(__name__)

SOUND_MODULE = "snd_bcm2835"
# Modules that are known to interfere but are not fatal.
WARN_MODULES = {"w1_gpio": "1-Wire is enabled; disable it in raspi-config (GPIO conflict)."}


class PreflightError(RuntimeError):
    pass


def loaded_modules(path: str = "/proc/modules") -> Set[str]:
    try:
        with open(path) as f:
            return {line.split(" ", 1)[0] for line in f if line.strip()}
    except OSError:
        return set()


def _modprobe_remove(module: str) -> bool:
    try:
        result = subprocess.run(
            ["modprobe", "-r", module], stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
    except OSError as e:
        log.error("could not run modprobe: %s", e)
        return False
    if result.returncode != 0:
        log.error(
            "modprobe -r %s failed: %s", module, result.stdout.decode(errors="replace").strip()
        )
    return result.returncode == 0


def ensure_module_unloaded(
    module: str = SOUND_MODULE,
    modules_path: str = "/proc/modules",
    remove: Callable[[str], bool] = _modprobe_remove,
) -> None:
    if module not in loaded_modules(modules_path):
        log.info("preflight: %s not loaded", module)
        return
    log.warning("preflight: %s is loaded (it returns after every reboot); unloading it", module)
    remove(module)
    if module in loaded_modules(modules_path):
        raise PreflightError(
            f"{module} is still loaded and the LED library will refuse to start. "
            f"Run 'sudo modprobe -r {module}' on the Pi (or stop whatever uses audio)."
        )
    log.info("preflight: %s unloaded for this boot", module)


def run_preflight(modules_path: str = "/proc/modules") -> None:
    """Hardware-only checks. Raises PreflightError on a fatal problem."""
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        raise PreflightError(
            "the LED library needs root for GPIO timing: run with sudo (./deploy.sh run does this)."
        )
    ensure_module_unloaded(SOUND_MODULE, modules_path)
    loaded = loaded_modules(modules_path)
    for module, hint in WARN_MODULES.items():
        if module in loaded:
            log.warning("preflight: %s", hint)
