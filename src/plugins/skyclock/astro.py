"""Low-precision sun and moon positions, stdlib math only.

Sun: the Astronomical Almanac's low-precision solar coordinates (the basis of
the NOAA calculator; about 0.01 deg between 1950 and 2050). Declination and
right ascension come from the ecliptic longitude, the hour angle from Greenwich
mean sidereal time, so the equation of time is built in.

Moon: Paul Schlyter's "How to compute planetary positions" (mean orbital
elements plus the largest perturbation terms, a few arc minutes), with a
simple topocentric parallax correction on the altitude.

Phase: the mean synodic month counted from the new moon of 2000-01-06 18:14 UTC.
It is off by up to about half a day from the true phase, which is invisible
on a 9 px moon.

All angles are degrees. Azimuth is measured from north through east.
"""

from __future__ import annotations

import math
from typing import Tuple

RAD = math.pi / 180.0
J2000 = 2451545.0
SYNODIC_MONTH = 29.530588853  # days
NEW_MOON_EPOCH = 2451550.26  # JD of the new moon on 2000-01-06 18:14 UTC


def julian_day(ts: float) -> float:
    """Julian day for a unix timestamp (UTC)."""
    return ts / 86400.0 + 2440587.5


def _sind(a: float) -> float:
    return math.sin(a * RAD)


def _cosd(a: float) -> float:
    return math.cos(a * RAD)


def gmst(jd: float) -> float:
    """Greenwich mean sidereal time in degrees."""
    return (280.46061837 + 360.98564736629 * (jd - J2000)) % 360.0


def sun_ecliptic(jd: float) -> Tuple[float, float]:
    """(ecliptic longitude, obliquity of the ecliptic) of the sun."""
    n = jd - J2000
    mean_lon = 280.460 + 0.9856474 * n
    g = 357.528 + 0.9856003 * n
    lam = mean_lon + 1.915 * _sind(g) + 0.020 * _sind(2 * g)
    eps = 23.439 - 0.0000004 * n
    return lam % 360.0, eps


def sun_equatorial(jd: float) -> Tuple[float, float]:
    """(right ascension, declination) of the sun."""
    lam, eps = sun_ecliptic(jd)
    ra = math.atan2(_cosd(eps) * _sind(lam), _cosd(lam)) / RAD
    dec = math.asin(_sind(eps) * _sind(lam)) / RAD
    return ra % 360.0, dec


def horizontal(ra: float, dec: float, jd: float, lat: float, lon: float) -> Tuple[float, float]:
    """(altitude, azimuth) of an object at (ra, dec) seen from (lat, lon east)."""
    ha = gmst(jd) + lon - ra
    sin_alt = _sind(lat) * _sind(dec) + _cosd(lat) * _cosd(dec) * _cosd(ha)
    alt = math.asin(max(-1.0, min(1.0, sin_alt))) / RAD
    az = math.atan2(_sind(ha), _cosd(ha) * _sind(lat) - math.tan(dec * RAD) * _cosd(lat)) / RAD
    return alt, (az + 180.0) % 360.0


def sun_position(ts: float, lat: float, lon: float) -> Tuple[float, float]:
    """(altitude, azimuth) of the sun's centre, without refraction."""
    jd = julian_day(ts)
    ra, dec = sun_equatorial(jd)
    return horizontal(ra, dec, jd, lat, lon)


def moon_ecliptic(jd: float) -> Tuple[float, float, float]:
    """Geocentric (ecliptic longitude, latitude, distance in earth radii) of the moon."""
    d = jd - 2451543.5  # Schlyter's day number (epoch 1999-12-31 0h)
    node = 125.1228 - 0.0529538083 * d
    incl = 5.1454
    peri = 318.0634 + 0.1643573223 * d
    a = 60.2666
    e = 0.054900
    m = (115.3654 + 13.0649929509 * d) % 360.0
    ecc = m + e / RAD * _sind(m) * (1.0 + e * _cosd(m))
    for _ in range(3):
        ecc -= (ecc - e / RAD * _sind(ecc) - m) / (1.0 - e * _cosd(ecc))
    xv = a * (_cosd(ecc) - e)
    yv = a * math.sqrt(1.0 - e * e) * _sind(ecc)
    v = math.atan2(yv, xv) / RAD
    r = math.hypot(xv, yv)
    vw = v + peri
    xh = r * (_cosd(node) * _cosd(vw) - _sind(node) * _sind(vw) * _cosd(incl))
    yh = r * (_sind(node) * _cosd(vw) + _cosd(node) * _sind(vw) * _cosd(incl))
    zh = r * _sind(vw) * _sind(incl)
    lon = math.atan2(yh, xh) / RAD
    lat = math.atan2(zh, math.hypot(xh, yh)) / RAD

    ms = 356.0470 + 0.9856002585 * d  # sun's mean anomaly
    ls = ms + 282.9404 + 4.70935e-5 * d  # sun's mean longitude
    lm = node + peri + m  # moon's mean longitude
    dd = lm - ls  # mean elongation
    f = lm - node  # argument of latitude
    lon += (
        -1.274 * _sind(m - 2 * dd)
        + 0.658 * _sind(2 * dd)
        - 0.186 * _sind(ms)
        - 0.059 * _sind(2 * m - 2 * dd)
        - 0.057 * _sind(m - 2 * dd + ms)
        + 0.053 * _sind(m + 2 * dd)
        + 0.046 * _sind(2 * dd - ms)
        + 0.041 * _sind(m - ms)
        - 0.035 * _sind(dd)
        - 0.031 * _sind(m + ms)
        - 0.015 * _sind(2 * f - 2 * dd)
        + 0.011 * _sind(m - 4 * dd)
    )
    lat += (
        -0.173 * _sind(f - 2 * dd)
        - 0.055 * _sind(m - f - 2 * dd)
        - 0.046 * _sind(m + f - 2 * dd)
        + 0.033 * _sind(f + 2 * dd)
        + 0.017 * _sind(2 * m + f)
    )
    r += -0.58 * _cosd(m - 2 * dd) - 0.46 * _cosd(2 * dd)
    return lon % 360.0, lat, r


def moon_position(ts: float, lat: float, lon: float) -> Tuple[float, float]:
    """Topocentric (altitude, azimuth) of the moon's centre, without refraction."""
    jd = julian_day(ts)
    mlon, mlat, dist = moon_ecliptic(jd)
    eps = 23.4393 - 3.563e-7 * (jd - 2451543.5)
    xe = _cosd(mlon) * _cosd(mlat)
    ye = _sind(mlon) * _cosd(mlat)
    ze = _sind(mlat)
    yq = ye * _cosd(eps) - ze * _sind(eps)
    zq = ye * _sind(eps) + ze * _cosd(eps)
    ra = math.atan2(yq, xe) / RAD
    dec = math.atan2(zq, math.hypot(xe, yq)) / RAD
    alt, az = horizontal(ra % 360.0, dec, jd, lat, lon)
    alt -= math.asin(1.0 / dist) / RAD * _cosd(alt)  # parallax: about 1 deg near the horizon
    return alt, az


def moon_age(ts: float) -> float:
    """Days since the last mean new moon, 0 <= age < SYNODIC_MONTH."""
    return (julian_day(ts) - NEW_MOON_EPOCH) % SYNODIC_MONTH


def moon_phase(ts: float) -> Tuple[float, bool]:
    """(lit fraction 0..1, waxing?) from the mean synodic month."""
    angle = 2.0 * math.pi * moon_age(ts) / SYNODIC_MONTH
    return (1.0 - math.cos(angle)) / 2.0, angle < math.pi
