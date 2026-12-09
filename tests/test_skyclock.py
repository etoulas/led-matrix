from __future__ import annotations

import calendar
import time

import pytest

from ledpanel.backend import HeadlessCanvas
from ledpanel.plugin import PluginContext, load_plugin
from plugins.skyclock import (
    STARS,
    TEXT_Y,
    SkyClockPlugin,
    alt_to_y,
    astro,
    format_time,
    moon_masks,
    sky_colors,
)

ZURICH = (47.37, 8.54)


def utc(*parts: int) -> float:
    return float(calendar.timegm(parts + (0,) * (6 - len(parts))))


def ctx(**options: str) -> PluginContext:
    return PluginContext(64, 64, dict(options), "/nonexistent")


def make(at: float, **options: str) -> SkyClockPlugin:
    plugin = load_plugin("skyclock")
    assert isinstance(plugin, SkyClockPlugin)
    plugin.setup(ctx(at=repr(at), **options))
    return plugin


def render(plugin, t=0.0):
    canvas = HeadlessCanvas(64, 64)
    canvas.Fill(9, 9, 9)
    plugin.render(canvas, t)
    return canvas


def max_altitude(day_start: float, lat: float, lon: float) -> float:
    return max(astro.sun_position(day_start + m * 60, lat, lon)[0] for m in range(1440))


# --- astronomy ----------------------------------------------------------------


@pytest.mark.parametrize(
    "date, lat, lon, expected",
    [
        ((2024, 6, 21), *ZURICH, 90 - 47.37 + 23.44),  # June solstice, ~66.1
        ((2024, 12, 21), *ZURICH, 90 - 47.37 - 23.44),  # December solstice, ~19.2
        ((2024, 3, 20), *ZURICH, 90 - 47.37),  # March equinox, ~42.6
        ((2024, 6, 21), -33.87, 151.21, 90 - 33.87 - 23.44),  # Sydney, winter
    ],
)
def test_noon_sun_altitude(date, lat, lon, expected):
    assert max_altitude(utc(*date), lat, lon) == pytest.approx(expected, abs=1.0)


def test_solar_noon_time_in_zurich():
    # Solar noon on the June solstice is about 11:28 UTC (longitude plus equation of time).
    start = utc(2024, 6, 21)
    noon = max(range(1440), key=lambda m: astro.sun_position(start + m * 60, *ZURICH)[0])
    assert abs(noon - (11 * 60 + 28)) <= 3
    assert astro.sun_position(start + noon * 60, *ZURICH)[1] == pytest.approx(180, abs=1.5)


def test_sun_below_horizon_at_midnight_and_rises_in_the_east():
    alt, _ = astro.sun_position(utc(2024, 3, 20, 23), *ZURICH)
    assert alt < -30
    alt, az = astro.sun_position(utc(2024, 3, 20, 5, 22), *ZURICH)  # sunrise ~06:22 CET
    assert -3 < alt < 3
    assert 85 < az < 95


def test_moon_phase_full_and_new():
    full = utc(2024, 1, 25, 17, 54)  # full moon
    new = utc(2024, 1, 11, 11, 57)  # new moon
    frac, _ = astro.moon_phase(full)
    assert frac > 0.97
    frac, _ = astro.moon_phase(new)
    assert frac < 0.03
    frac, waxing = astro.moon_phase(new + 7.4 * 86400)  # first quarter
    assert frac == pytest.approx(0.5, abs=0.05) and waxing
    frac, waxing = astro.moon_phase(full + 7.4 * 86400)  # last quarter
    assert frac == pytest.approx(0.5, abs=0.05) and not waxing


def test_moon_position_agrees_with_phase():
    full, new = utc(2024, 1, 25, 17, 54), utc(2024, 1, 11, 11, 57)
    for ts, elongation in ((full, 180.0), (new, 0.0)):
        jd = astro.julian_day(ts)
        diff = (astro.moon_ecliptic(jd)[0] - astro.sun_ecliptic(jd)[0] - elongation) % 360
        assert min(diff, 360 - diff) < 3
    # the full moon is up around midnight and the sun is not
    assert astro.moon_position(full + 5 * 3600, *ZURICH)[0] > 30


# --- scene ------------------------------------------------------------------


def brightness(c):
    return sum(c)


def test_sky_colours_night_vs_day():
    night_top, night_hor = sky_colors(-30)
    day_top, day_hor = sky_colors(40)
    assert brightness(night_top) < 20 and brightness(night_hor) < 30
    assert day_top[2] > 150 and day_top[2] > day_top[0]
    dusk_top, dusk_hor = sky_colors(-2)
    assert dusk_hor[0] > dusk_hor[2]  # orange horizon


def test_rendered_day_and_night():
    day = render(make(utc(2026, 6, 21, 11, 30)))
    night = render(make(utc(2026, 12, 9, 23, 0)))
    assert day.pixels[2][32][2] > 150  # blue day sky
    assert brightness(night.pixels[2][32]) < 40 or night.pixels[2][32][2] > 80  # dark (or a star)
    sky_day = sum(brightness(day.pixels[y][x]) for y in range(30) for x in range(64))
    sky_night = sum(brightness(night.pixels[y][x]) for y in range(30) for x in range(64))
    assert sky_night * 10 < sky_day


def test_no_stale_pixels():
    plugin = make(utc(2026, 12, 18, 20))
    canvas = render(plugin)
    assert all(p != (9, 9, 9) for row in canvas.pixels for p in row)


def test_scene_cached_within_a_minute():
    at = utc(2026, 12, 18, 20, 0, 5)
    plugin = make(at)
    first = render(plugin, 0.0)
    render(plugin, 30.0)
    assert plugin.composes == 1
    render(plugin, 55.0)  # 20:01:00
    assert plugin.composes == 2
    assert first.pixels[TEXT_Y:] != render(plugin, 56.0).pixels[TEXT_Y:]  # clock text changed


def test_clock_attribute_is_used_without_at():
    plugin = SkyClockPlugin()
    plugin.setup(ctx())
    plugin.clock = lambda: utc(2026, 6, 21, 11, 30)
    assert plugin.now(123.0) == utc(2026, 6, 21, 11, 30)
    assert render(plugin).pixels[2][32][2] > 150


def test_at_and_warp():
    plugin = make(1000.0, warp="60")
    assert plugin.now(2.0) == 1120.0


def test_stars_twinkle_at_night_only():
    night = make(utc(2026, 12, 9, 23, 0))
    render(night)
    assert 10 < len(night.visible_stars) <= STARS
    frames = [render(night, k / night.fps).pixels for k in range(4)]
    assert any(a != b for a, b in zip(frames, frames[1:]))
    day = make(utc(2026, 6, 21, 11, 30))
    render(day)
    assert day.visible_stars == []


def test_sun_shown_only_above_horizon():
    plugin = make(utc(2026, 6, 21, 11, 28))
    render(plugin)
    alt, _ = astro.sun_position(utc(2026, 6, 21, 11, 28), *ZURICH)
    y = alt_to_y(alt)
    assert plugin.image.getpixel((32, y))[0] > 240  # sun at the centre (south)
    night = make(utc(2026, 6, 21, 23, 0))
    render(night)
    assert all(night.image.getpixel((x, y))[0] < 100 for x in range(64))


def test_moon_masks_phase():
    lit, dark = moon_masks(1.0, True)
    assert sum(lit.tobytes()) > 50 * 255 and sum(dark.tobytes()) < 2 * 255
    lit, dark = moon_masks(0.0, True)
    assert sum(lit.tobytes()) < 2 * 255
    lit, _ = moon_masks(0.5, True)  # first quarter: right half lit
    assert lit.getpixel((7, 4)) == 255 and lit.getpixel((1, 4)) == 0
    lit, _ = moon_masks(0.5, False)  # last quarter: left half lit
    assert lit.getpixel((1, 4)) == 255 and lit.getpixel((7, 4)) == 0


def test_format_time():
    tm = time.struct_time((2026, 1, 1, 0, 5, 0, 3, 1, 0))
    assert format_time(tm, 24) == "00:05"
    assert format_time(tm, 12) == "12:05"
    tm = time.struct_time((2026, 1, 1, 13, 45, 0, 3, 1, 0))
    assert format_time(tm, 12) == "1:45"


def test_options():
    plugin = make(0.0, lat="-33.9", lon="151.2", clock="12")
    assert (plugin.lat, plugin.lon, plugin.hours) == (-33.9, 151.2, 12)
    with pytest.raises(ValueError):
        load_plugin("skyclock").setup(ctx(clock="13"))
