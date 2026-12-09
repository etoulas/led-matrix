"""Matrix configuration: hzeller-style --led-* flags mapped to RGBMatrixOptions.

Defaults were verified flicker-free on this exact hardware (Pi 1 Model B Rev 2 +
Seengreat P3.0 64x64) on 2026-12-08: hardware pulsing on (possible because
preflight unloads snd_bcm2835), 8 PWM bits, progressive scan, refresh capped
at 100 Hz. GPIO slowdown 0 verified clean on 2026-12-09 (was 4).
Tune from the command line; see AGENTS.md "Tuning the panel".
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass


@dataclass
class MatrixConfig:
    rows: int = 64
    cols: int = 64
    chain_length: int = 1
    parallel: int = 1  # the Pi 1's 26-pin header can drive one chain only
    hardware_mapping: str = "regular"  # Pi 1 Rev 2, panel wired directly
    # A slow Pi 1 needs no slowdown. santa3d render avg 32 -> 20 ms going 4 -> 0, panel
    # clean at 0, 1 and 2 (2026-12-09). Raise it if pixels garble or rows twitch.
    gpio_slowdown: int = 0
    # Each bit doubles refresh cost. 11 bits: 7.7 fps, 8 bits: 12.9 fps for `hello`
    # at 100 Hz; 8 bits looks fine (no banding, no flicker), verified 2026-12-08.
    pwm_bits: int = 8
    pwm_lsb_nanoseconds: int = 130
    scan_mode: int = 0  # 0 = progressive, 1 = interlaced
    brightness: int = 50
    disable_hardware_pulsing: bool = False  # pulsing ON = no flicker (needs snd_bcm2835 unloaded)
    # Uncapped, the refresh thread starves the single core: 2 fps at 11 bits, and a
    # FROZEN Pi at 7 bits. 100 Hz is verified flicker-free (2026-12-08). Never use 0 here.
    limit_refresh_rate_hz: int = 100
    show_refresh_rate: bool = False
    led_rgb_sequence: str = "RGB"
    pixel_mapper_config: str = ""
    row_address_type: int = 0
    multiplexing: int = 0
    panel_type: str = ""

    def apply_to(self, options: object) -> None:
        """Copy every field onto an RGBMatrixOptions instance."""
        for name, value in self.__dict__.items():
            if name in ("pixel_mapper_config", "panel_type") and not value:
                continue
            setattr(options, name, value)

    def summary(self) -> str:
        return (
            "{rows}x{cols} mapping={hardware_mapping} slowdown={gpio_slowdown} "
            "pwm_bits={pwm_bits} lsb_ns={pwm_lsb_nanoseconds} scan={scan_mode} "
            "brightness={brightness} hw_pulse={hw} limit_hz={limit_refresh_rate_hz}"
        ).format(hw=not self.disable_hardware_pulsing, **self.__dict__)


def add_matrix_args(parser: argparse.ArgumentParser) -> None:
    d = MatrixConfig()
    g = parser.add_argument_group("matrix (same names as hzeller's --led-* flags)")
    g.add_argument("--led-rows", type=int, default=d.rows)
    g.add_argument("--led-cols", type=int, default=d.cols)
    g.add_argument("--led-gpio-mapping", default=d.hardware_mapping)
    g.add_argument("--led-slowdown-gpio", type=int, default=d.gpio_slowdown)
    g.add_argument("--led-pwm-bits", type=int, default=d.pwm_bits)
    g.add_argument("--led-pwm-lsb-nanoseconds", type=int, default=d.pwm_lsb_nanoseconds)
    g.add_argument("--led-scan-mode", type=int, default=d.scan_mode, choices=(0, 1))
    g.add_argument("--led-brightness", type=int, default=d.brightness)
    g.add_argument(
        "--led-no-hardware-pulse",
        dest="led_no_hardware_pulse",
        action="store_true",
        default=d.disable_hardware_pulsing,
        help="disable hardware pulsing (causes flicker on this Pi; for debugging only)",
    )
    # Kept so older commands keep working; pulsing is on by default now.
    g.add_argument(
        "--led-hardware-pulse",
        dest="led_no_hardware_pulse",
        action="store_false",
        help=argparse.SUPPRESS,
    )
    g.add_argument("--led-limit-refresh", type=int, default=d.limit_refresh_rate_hz)
    g.add_argument("--led-show-refresh", action="store_true")
    g.add_argument("--led-rgb-sequence", default=d.led_rgb_sequence)
    g.add_argument("--led-pixel-mapper", default=d.pixel_mapper_config)
    g.add_argument("--led-row-addr-type", type=int, default=d.row_address_type)
    g.add_argument("--led-multiplexing", type=int, default=d.multiplexing)
    g.add_argument("--led-panel-type", default=d.panel_type)


def config_from_args(args: argparse.Namespace) -> MatrixConfig:
    return MatrixConfig(
        rows=args.led_rows,
        cols=args.led_cols,
        hardware_mapping=args.led_gpio_mapping,
        gpio_slowdown=args.led_slowdown_gpio,
        pwm_bits=args.led_pwm_bits,
        pwm_lsb_nanoseconds=args.led_pwm_lsb_nanoseconds,
        scan_mode=args.led_scan_mode,
        brightness=max(1, min(100, args.led_brightness)),
        disable_hardware_pulsing=args.led_no_hardware_pulse,
        limit_refresh_rate_hz=args.led_limit_refresh,
        show_refresh_rate=args.led_show_refresh,
        led_rgb_sequence=args.led_rgb_sequence,
        pixel_mapper_config=args.led_pixel_mapper,
        row_address_type=args.led_row_addr_type,
        multiplexing=args.led_multiplexing,
        panel_type=args.led_panel_type,
    )
