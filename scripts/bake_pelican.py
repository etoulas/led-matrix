# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "pillow"]
# ///
"""Bake the pelican plugin's animation (Mac only, not deployed).

    uv run scripts/bake_pelican.py [--preview out.png]

A pelican rides a bicycle down a country road at sunset. The scene is built from
signed-distance shapes (ellipsoids, round cones, tori) and raymarched with numpy,
SS x SS samples per LED. The ground, sky, mountains, sun, clouds and stars are analytic.

Writes src/plugins/pelican/frames.png: FRAMES RGB frames of 64x64 stacked vertically.
Every motion (pedals, wheels, road, scarf, camera swing, twinkle) runs a whole number of
cycles per loop, so the frame after the last one equals frame 0 (checked below).
Output is deterministic: same code, same bytes.
"""

from __future__ import annotations

import argparse
import math
import os
import time

import numpy as np
from PIL import Image

SIZE = 64
SS = 3  # supersampling per axis
FPS = 12
FRAMES = 192  # 16 s loop
OUT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "src", "plugins", "pelican", "frames.png"
)

TAU = 2 * math.pi

# Whole cycles per loop.
PEDAL_REVS = 8  # 30 rpm: 15 degrees of crank per frame
WHEEL_REVS = 8  # with 8 spokes, 15 degrees per frame still reads as forward rotation
SCARF_FLAPS = 24
CAM_SWINGS = 1
BLINKS = (40, 41, 139, 140)  # frames with the eyes shut

# --- geometry (x forward, y up, z towards the camera's side) ---------------------------

WHEEL_R = 0.9
REAR = np.array([-1.15, 0.95])
FRONT = np.array([1.25, 0.95])
BB = np.array([0.0, 0.88])  # bottom bracket
CRANK = 0.3
SEAT = np.array([-0.42, 2.3])  # top of the seat tube
HEAD_TOP = np.array([0.98, 2.38])
HEAD_BOT = np.array([1.08, 1.9])
BAR = np.array([1.0, 2.72])
HIP = np.array([-0.3, 2.78])
THIGH, SHIN = 1.08, 1.2
TRAVEL = WHEEL_REVS * TAU * (WHEEL_R + 0.07)  # road distance per loop
DASH = TRAVEL / 12  # road dash period: divides the loop

# --- materials -------------------------------------------------------------------------

WHITE, WING, PRIM, BILL, TIP, POUCH, CREST, EYE, LEG, SCARF = range(10)
FRAME, TIRE, METAL, SADDLE, LAMP, REFLECT, GRIP = range(10, 17)
ALBEDO = np.array(
    [
        (0.97, 0.95, 0.9),  # white plumage
        (0.78, 0.8, 0.86),  # wing coverts
        (0.12, 0.11, 0.14),  # black primaries
        (1.0, 0.72, 0.18),  # bill
        (1.0, 0.3, 0.12),  # bill tip hook
        (1.0, 0.62, 0.48),  # throat pouch
        (1.0, 0.92, 0.55),  # crest
        (0.03, 0.03, 0.04),  # eye
        (1.0, 0.5, 0.12),  # legs and feet
        (0.95, 0.06, 0.14),  # scarf
        (0.1, 0.92, 0.82),  # teal frame
        (0.07, 0.07, 0.09),  # tyres
        (0.7, 0.74, 0.8),  # rims, spokes, cranks
        (0.45, 0.22, 0.1),  # saddle
        (1.0, 0.95, 0.6),  # headlamp (glows)
        (1.0, 0.1, 0.05),  # rear reflector (glows)
        (0.15, 0.15, 0.18),  # grips
    ]
)
GLOW = {LAMP: 1.0, REFLECT: 0.8}
SHINY = {TIRE: 0.25, METAL: 0.6, FRAME: 0.5, EYE: 0.8, BILL: 0.25}

KEY = np.array([0.45, 0.72, 0.53])  # warm key light, front right above the camera
KEY /= np.linalg.norm(KEY)
SUN = np.array([-0.42, 0.06, -0.9])  # low sun behind the rider
SUN /= np.linalg.norm(SUN)
# Shadow light nearly overhead: the shadow stays under the bike and meets the tyres.
# A low sun behind the rider threw it towards the camera, a dark band below the bike.
SHADOW = np.array([-0.15, 1.0, -0.12])
SHADOW /= np.linalg.norm(SHADOW)

# --- small helpers -----------------------------------------------------------------------


def smin(a, b, k):
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0.0, 1.0)
    return b + (a - b) * h - k * h * (1.0 - h)


def rot(px, py, c, ang):
    """Point in the frame of a shape centred at c (x, y) and rotated by ang about z."""
    dx, dy = px - c[0], py - c[1]
    ca, sa = math.cos(ang), math.sin(ang)
    return dx * ca + dy * sa, -dx * sa + dy * ca


def ell(x, y, z, r):
    """Approximate ellipsoid distance (point already centred)."""
    k0 = np.sqrt((x / r[0]) ** 2 + (y / r[1]) ** 2 + (z / r[2]) ** 2)
    k1 = np.sqrt((x / r[0] ** 2) ** 2 + (y / r[1] ** 2) ** 2 + (z / r[2] ** 2) ** 2)
    return k0 * (k0 - 1.0) / np.maximum(k1, 1e-9)


def ell_at(px, py, pz, c, r, ang=0.0):
    x, y = rot(px, py, c, ang)
    return ell(x, y, pz - c[2], r)


def cone(px, py, pz, a, b, ra, rb):
    """Capsule from a to b with the radius going from ra to rb."""
    bax, bay, baz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    pax, pay, paz = px - a[0], py - a[1], pz - a[2]
    h = np.clip((pax * bax + pay * bay + paz * baz) / (bax * bax + bay * bay + baz * baz), 0, 1)
    dx, dy, dz = pax - bax * h, pay - bay * h, paz - baz * h
    return np.sqrt(dx * dx + dy * dy + dz * dz) - (ra + (rb - ra) * h)


def sph(px, py, pz, c, r):
    return np.sqrt((px - c[0]) ** 2 + (py - c[1]) ** 2 + (pz - c[2]) ** 2) - r


def torus(px, py, pz, c, big, small):
    """Torus around the z axis through c."""
    q = np.sqrt((px - c[0]) ** 2 + (py - c[1]) ** 2) - big
    return np.sqrt(q * q + (pz - c[2]) ** 2) - small


def disc(px, py, pz, c, r, half):
    """Cylinder around the z axis, radius r, half thickness half."""
    d1 = np.sqrt((px - c[0]) ** 2 + (py - c[1]) ** 2) - r
    d2 = np.abs(pz - c[2]) - half
    return np.minimum(np.maximum(d1, d2), 0) + np.sqrt(
        np.maximum(d1, 0) ** 2 + np.maximum(d2, 0) ** 2
    )


def spokes(px, py, pz, c, angle, n, r, th):
    dx, dy = px - c[0], py - c[1]
    rr = np.sqrt(dx * dx + dy * dy)
    sector = TAU / n
    a = np.mod(np.arctan2(dy, dx) - angle, sector) - sector / 2
    d = np.sqrt((rr * np.sin(a)) ** 2 + (pz - c[2]) ** 2) - th
    return np.maximum(d, rr - r)


def p3(xy, z=0.0):
    return (float(xy[0]), float(xy[1]), z)


def hash2(a, b):
    """Deterministic 0..1 per integer pair (numpy arrays)."""
    n = (a.astype(np.int64) * 73856093) ^ (b.astype(np.int64) * 19349663)
    n &= 0xFFFFFFFF
    n = ((n ^ (n >> 16)) * 0x45D9F3B) & 0xFFFFFFFF
    n = ((n ^ (n >> 16)) * 0x45D9F3B) & 0xFFFFFFFF
    n ^= n >> 16
    return (n & 0xFFFFFF) / float(0xFFFFFF)


def vnoise(x, y):
    xi, yi = np.floor(x), np.floor(y)
    xf, yf = x - xi, y - yi
    u, v = xf * xf * (3 - 2 * xf), yf * yf * (3 - 2 * yf)
    a, b = hash2(xi, yi), hash2(xi + 1, yi)
    c, d = hash2(xi, yi + 1), hash2(xi + 1, yi + 1)
    return a + (b - a) * u + (c - a) * v + (a - b - c + d) * u * v


# --- the animated rig ---------------------------------------------------------------------


class Pose:
    """Everything that moves, for loop phase f in [0, 1)."""

    def __init__(self, frame: int) -> None:
        f = frame / FRAMES
        self.frame = frame
        self.psi = -TAU * PEDAL_REVS * f  # crank angle; minus = clockwise seen from +z
        self.wheel = -TAU * WHEEL_REVS * f
        self.travel = TRAVEL * f
        self.bob = 0.035 * math.sin(2 * self.psi + 0.6)
        self.sag = 0.035 * math.sin(2 * self.psi - 0.4)
        self.flap = TAU * SCARF_FLAPS * f
        self.nod = 0.04 * math.sin(2 * self.psi)
        self.blink = frame % FRAMES in BLINKS
        self.pedals = []
        self.knees = []
        for side, off in ((1.0, 0.0), (-1.0, math.pi)):
            a = self.psi + off
            pedal = BB + CRANK * np.array([math.cos(a), math.sin(a)])
            hip = HIP + np.array([0.0, self.bob])
            d = pedal - hip
            dist = min(float(np.linalg.norm(d)), 0.985 * (THIGH + SHIN))
            base = math.atan2(d[1], d[0])
            bend = math.acos((THIGH**2 + dist**2 - SHIN**2) / (2 * THIGH * dist))
            knee = hip + THIGH * np.array([math.cos(base + bend), math.sin(base + bend)])
            self.pedals.append((pedal, side))
            self.knees.append((hip, knee, side))
        # Scarf tail: a chain trailing back from the collar, waving.
        self.scarf = []
        for k in range(6):
            w = math.sin(self.flap - 0.9 * k) * (0.02 + 0.035 * k)
            self.scarf.append(
                (0.56 - 0.27 * k, 4.0 + 0.015 * k + w, 0.24 + 0.03 * k + 0.6 * w * (k > 0))
            )


def scene(px, py, pz, s: Pose, want_mat: bool = False):
    """Distance to the rig (and the material of the nearest part)."""
    az = np.abs(pz)
    parts = []
    y = py - s.bob  # the bird bobs, the bike doesn't

    # body: torso, chest, tail, merged
    body = ell_at(px, y, pz, (-0.25, 3.3, 0.0), (0.92, 0.58, 0.55), 0.2)
    body = smin(body, sph(px, y, pz, (0.32, 3.5, 0.0), 0.42), 0.25)
    body = smin(body, ell_at(px, y, pz, (-1.18, 3.2, 0.0), (0.38, 0.07, 0.24), -0.25), 0.12)
    # neck: an S curve up to the head
    neck = cone(px, y, pz, (0.4, 3.6, 0.0), (0.88, 4.02, 0.0), 0.2, 0.15)
    neck = smin(neck, cone(px, y, pz, (0.88, 4.02, 0.0), (0.62, 4.42, 0.0), 0.15, 0.13), 0.1)
    hy = y - s.nod
    head = ell_at(px, hy, pz, (0.8, 4.64, 0.0), (0.36, 0.28, 0.26), 0.15)
    white = smin(smin(body, neck, 0.12), smin(neck, head, 0.08), 0.05)
    parts.append((white, WHITE))
    parts.append((sph(px, hy, az, (0.66, 4.82, 0.06), 0.13), CREST))
    eye_r = 0.0 if s.blink else 0.08
    parts.append((sph(px, hy, az, (0.96, 4.71, 0.2), eye_r) if eye_r else body + 9, EYE))

    # bill and pouch, pointing forward and down from the face
    ang = -0.33
    parts.append((ell_at(px, hy, pz, (1.74, 4.4, 0.0), (0.76, 0.085, 0.12), ang), BILL))
    parts.append((sph(px, hy, pz, (2.46, 4.13, 0.0), 0.085), TIP))
    pouch = ell_at(
        px, hy, pz, (1.5, 4.2 - 0.5 * s.sag, 0.0), (0.62, 0.21 + s.sag, 0.15 + 0.3 * s.sag), ang
    )
    parts.append((pouch, POUCH))

    # wings folded at the sides, the tips reach for the handlebar
    wing = ell_at(px, y, az, (-0.32, 3.42, 0.5), (0.78, 0.33, 0.12), 0.12)
    parts.append((wing, WING))
    parts.append((ell_at(px, y, az, (-0.98, 3.32, 0.5), (0.42, 0.11, 0.08), 0.1), PRIM))
    grip_y = BAR[1] - s.bob
    arm = cone(px, y, az, (0.15, 3.5, 0.52), (0.62, 3.0, 0.58), 0.12, 0.08)
    arm = np.minimum(
        arm, cone(px, y, az, (0.62, 3.0, 0.58), (BAR[0], grip_y + 0.06, 0.42), 0.08, 0.06)
    )
    parts.append((arm, WING))

    # scarf: collar plus a waving tail
    parts.append((ell_at(px, y, pz, (0.74, 3.98, 0.0), (0.1, 0.24, 0.24), 0.72), SCARF))
    tail = None
    for a, b in zip(s.scarf, s.scarf[1:]):
        d = cone(px, y, pz, a, b, 0.075, 0.06)
        tail = d if tail is None else np.minimum(tail, d)
    parts.append((tail, SCARF))

    # legs: feathered thigh, orange shin, webbed foot on the pedal
    for hip, knee, side in s.knees:
        z0, z1 = 0.26 * side, 0.32 * side
        parts.append((cone(px, py, pz, p3(hip, z0), p3(knee, z1), 0.13, 0.08), WHITE))
    for (pedal, side), (_, knee, _) in zip(s.pedals, s.knees):
        z1 = 0.32 * side
        legs = cone(px, py, pz, p3(knee, z1), p3(pedal + np.array([0.0, 0.06]), z1), 0.06, 0.045)
        foot = ell(px - pedal[0] - 0.1, py - pedal[1] - 0.05, pz - 0.36 * side, (0.22, 0.03, 0.12))
        parts.append((np.minimum(legs, foot), LEG))

    # bicycle: wheels
    tyres = np.minimum(
        torus(px, py, pz, p3(REAR), WHEEL_R, 0.075), torus(px, py, pz, p3(FRONT), WHEEL_R, 0.075)
    )
    parts.append((tyres, TIRE))
    metal = np.minimum(
        torus(px, py, pz, p3(REAR), WHEEL_R - 0.09, 0.03),
        torus(px, py, pz, p3(FRONT), WHEEL_R - 0.09, 0.03),
    )
    for hub in (REAR, FRONT):
        metal = np.minimum(metal, spokes(px, py, pz, p3(hub), s.wheel, 8, WHEEL_R - 0.08, 0.02))
        metal = np.minimum(metal, cone(px, py, pz, p3(hub, -0.12), p3(hub, 0.12), 0.07, 0.07))
    # frame
    fr = cone(px, py, pz, p3(BB), p3(SEAT), 0.06, 0.05)
    fr = np.minimum(fr, cone(px, py, pz, p3(SEAT), p3(HEAD_TOP), 0.055, 0.05))
    fr = np.minimum(fr, cone(px, py, pz, p3(BB), p3(HEAD_BOT), 0.065, 0.055))
    fr = np.minimum(fr, cone(px, py, pz, p3(HEAD_BOT), p3(HEAD_TOP), 0.075, 0.075))
    fr = np.minimum(fr, cone(px, py, az, p3(BB, 0.07), p3(REAR, 0.1), 0.04, 0.03))
    fr = np.minimum(fr, cone(px, py, az, p3(SEAT, 0.04), p3(REAR, 0.1), 0.035, 0.03))
    fr = np.minimum(fr, cone(px, py, az, p3(HEAD_BOT, 0.06), p3(FRONT, 0.11), 0.045, 0.035))
    parts.append((fr, FRAME))
    # seat post, stem, bar, cranks, chain ring
    metal = np.minimum(metal, cone(px, py, pz, p3(SEAT), (-0.47, 2.48, 0.0), 0.035, 0.035))
    metal = np.minimum(metal, cone(px, py, pz, p3(HEAD_TOP), p3(BAR), 0.04, 0.04))
    metal = np.minimum(metal, cone(px, py, pz, p3(BAR, -0.42), p3(BAR, 0.42), 0.035, 0.035))
    metal = np.minimum(metal, disc(px, py, pz, p3(BB, 0.12), 0.24, 0.015))
    for pedal, side in s.pedals:
        metal = np.minimum(
            metal, cone(px, py, pz, p3(BB, 0.16 * side), p3(pedal, 0.3 * side), 0.035, 0.03)
        )
    chain = np.minimum(
        cone(px, py, pz, (BB[0], BB[1] + 0.24, 0.12), (REAR[0], REAR[1] + 0.1, 0.12), 0.02, 0.02),
        cone(px, py, pz, (BB[0], BB[1] - 0.24, 0.12), (REAR[0], REAR[1] - 0.1, 0.12), 0.02, 0.02),
    )
    parts.append((np.minimum(metal, chain), METAL))
    parts.append((ell(px + 0.5, py - 2.52, pz, (0.3, 0.065, 0.13)), SADDLE))
    parts.append((cone(px, py, az, p3(BAR, 0.32), p3(BAR, 0.46), 0.055, 0.055), GRIP))
    parts.append((sph(px, py, pz, (1.18, 2.2, 0.0), 0.08), LAMP))
    parts.append((ell(px + 0.62, py - 2.12, pz, (0.03, 0.06, 0.06)), REFLECT))

    d = parts[0][0]
    for p, _ in parts[1:]:
        d = np.minimum(d, p)
    if not want_mat:
        return d
    stack = np.stack([p for p, _ in parts])
    mats = np.array([m for _, m in parts])
    return d, mats[np.argmin(stack, axis=0)]


BOX_LO = np.array([-2.25, -0.05, -0.8])
BOX_HI = np.array([2.65, 5.05, 0.8])


def march(ro, rd, s: Pose, steps: int = 110):
    """Sphere-trace the rig. Returns hit distance (inf = miss)."""
    n = rd.shape[0]
    inv = 1.0 / np.where(np.abs(rd) < 1e-9, 1e-9, rd)
    t0 = (BOX_LO - ro) * inv
    t1 = (BOX_HI - ro) * inv
    tn = np.max(np.minimum(t0, t1), axis=1)
    tf = np.min(np.maximum(t0, t1), axis=1)
    hit = np.full(n, np.inf)
    idx = np.flatnonzero(tf > np.maximum(tn, 0))
    t = np.maximum(tn[idx], 0)
    far = tf[idx]
    for _ in range(steps):
        if idx.size == 0:
            break
        p = ro + rd[idx] * t[:, None]
        d = scene(p[:, 0], p[:, 1], p[:, 2], s)
        done = d < 0.002 * (1 + 0.5 * t / 10)
        hit[idx[done]] = t[done]
        keep = ~done & (t < far)
        idx, t, far = idx[keep], t[keep] + d[keep] * 0.9, far[keep]
    return hit


def soft_shadow(p, s: Pose):
    """Soft shadow of the rig on ground points p, 0 = dark, 1 = lit."""
    res = np.ones(p.shape[0])
    t = np.full(p.shape[0], 0.05)
    for _ in range(48):
        q = p + SHADOW * t[:, None]
        d = scene(q[:, 0], q[:, 1], q[:, 2], s)
        res = np.minimum(res, np.clip(6.0 * d / t, 0, 1))
        t = t + np.clip(d, 0.03, 0.4)
    return res


# --- world ----------------------------------------------------------------------------------


# The panel shows the background much brighter than a screen does (seen on the Pi,
# 2026-12-10): scale sky and ground down so the rider stands out. The rig is not dimmed.
SKY_DIM = 0.45
SUN_DIM = 0.75
GROUND_DIM = 0.5
SKY_TOP = np.array([0.1, 0.06, 0.26])
SKY_MID = np.array([0.5, 0.16, 0.42])
SKY_LOW = np.array([1.0, 0.45, 0.25])
SUN_LOW = np.array([1.0, 0.25, 0.35])
SUN_HIGH = np.array([1.0, 0.9, 0.35])


def sky(rd, frame):
    e = rd[:, 1]
    az = np.arctan2(rd[:, 0], -rd[:, 2])
    h = np.clip(e / 0.45, 0, 1)[:, None]
    top, mid, low = SKY_TOP, SKY_MID, SKY_LOW
    lower = low + (mid - low) * (h / 0.35)
    col = np.where(h < 0.35, lower, mid + (top - mid) * ((h - 0.35) / 0.65))
    sd = rd @ SUN
    col = col + np.array([1.0, 0.5, 0.15])[None] * (np.clip(sd, 0, 1) ** 12)[:, None] * 0.55
    # stars, twinkling a whole number of times per loop
    gx, gy = np.floor(az * 70), np.floor(e * 70)
    hs = hash2(gx, gy)
    tw = 0.5 + 0.5 * np.sin(TAU * (2 + np.floor(hs * 5000) % 4) * frame / FRAMES + hs * 90)
    star = (hs > 0.985) & (e > 0.2)
    col = np.where(star[:, None], col + (0.5 * tw * (e - 0.2) * 3)[:, None], col)
    # clouds: long thin streaks lit pink from below
    n = 0.6 * vnoise(az * 3.0 + 4.0, e * 18) + 0.4 * vnoise(az * 7.0, e * 40 + 3)
    cl = np.clip((n - 0.58) * 6, 0, 1) * ((e > 0.07) & (e < 0.32))
    ccol = np.array([1.0, 0.45, 0.55]) * (0.55 + 0.6 * np.clip(sd, 0, 1) ** 3)[:, None]
    col = col + (ccol - col) * cl[:, None] * 0.75
    col = col * SKY_DIM
    # sun: a big disc with retro stripes across its lower half
    sang = np.arccos(np.clip(sd, -1, 1))
    up = e - SUN[1] * sd
    stripes = (up < 0) & (np.mod(up * 90, 1.0) < 0.3 + 0.5 * (-up / 0.12))
    disc_ = (sang < 0.12) & ~stripes
    grad = np.clip(0.5 + up / 0.24, 0, 1)[:, None]
    scol = (SUN_LOW + (SUN_HIGH - SUN_LOW) * grad) * SUN_DIM
    col = np.where(disc_[:, None], scol, col)
    # two mountain ranges, far and pale, near and dark
    hf = 0.07 + 0.03 * np.sin(az * 2.2 + 2.1) + 0.02 * np.sin(az * 5.7) + 0.01 * np.sin(az * 13.3)
    hn = 0.03 + 0.025 * np.sin(az * 3.1 + 0.7) + 0.015 * np.sin(az * 7.3 + 1.3)
    hn = hn + 0.006 * np.sin(az * 19)
    far = np.array([0.42, 0.2, 0.42]) + np.array([0.3, 0.1, 0.0]) * np.clip(sd, 0, 1)[:, None] ** 6
    col = np.where((e < hf)[:, None], far * SKY_DIM, col)
    col = np.where((e < hn)[:, None], np.array([0.2, 0.09, 0.24]) * SKY_DIM, col)
    return col


HAZE = np.array([0.45, 0.2, 0.35])


def ground(ro, rd, t, s: Pose):
    p = ro + rd * t[:, None]
    x, z = p[:, 0] + s.travel, p[:, 2]
    az = np.abs(z)
    grass_tone = 0.75 + 0.25 * hash2(np.floor(np.mod(x, TRAVEL) / 0.5), np.floor(z / 0.5))
    tuft = hash2(np.floor(np.mod(x, TRAVEL) / 0.25) + 7, np.floor(z / 0.25)) > 0.9
    grass = np.array([0.2, 0.55, 0.22])[None] * np.where(tuft, 1.35, grass_tone)[:, None]
    col = grass
    col = np.where((az < 2.0)[:, None], np.array([0.6, 0.45, 0.3]), col)  # sandy shoulder
    col = np.where((az < 1.7)[:, None], np.array([0.24, 0.23, 0.3]), col)  # asphalt
    edge = (az > 1.45) & (az < 1.55)
    col = np.where(edge[:, None], np.array([0.85, 0.85, 0.8]), col)
    dash = (az < 0.07) & (np.mod(x, DASH) < DASH * 0.5)
    col = np.where(dash[:, None], np.array([1.0, 0.8, 0.2]), col)
    # roadside posts would need marching; little reflector dots on the edge line instead
    refl = edge & (np.mod(x + 1.0, DASH) < 0.12)
    col = np.where(refl[:, None], np.array([1.0, 0.3, 0.1]) * 1.6, col)
    light = 0.62 + 0.35 * KEY[1]
    col = col * light
    # the rig's shadow, only near it
    near = np.flatnonzero((np.abs(p[:, 0]) < 4.5) & (np.abs(z) < 4.5))
    if near.size:
        sh = soft_shadow(p[near], s)
        col[near] *= (0.62 + 0.38 * sh)[:, None]
    fog = 1 - np.exp(-np.maximum(t - 6, 0) * 0.035)
    return (col + (HAZE - col) * fog[:, None]) * GROUND_DIM


def shade(ro, rd, t, s: Pose):
    p = ro + rd * t[:, None]
    px, py, pz = p[:, 0], p[:, 1], p[:, 2]
    _, mat = scene(px, py, pz, s, want_mat=True)
    e = 0.004
    nx = scene(px + e, py, pz, s) - scene(px - e, py, pz, s)
    ny = scene(px, py + e, pz, s) - scene(px, py - e, pz, s)
    nz = scene(px, py, pz + e, s) - scene(px, py, pz - e, s)
    n = np.stack([nx, ny, nz], axis=1)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
    alb = ALBEDO[mat]
    dif = np.clip(n @ KEY, 0, 1)
    amb = 0.5 + 0.5 * n[:, 1]
    view = -rd
    ndv = np.clip(np.sum(n * view, axis=1), 0, 1)
    rim = (1 - ndv) ** 3 * np.clip(n @ SUN + 0.35, 0, 1)
    half = KEY + view
    half /= np.linalg.norm(half, axis=1, keepdims=True)
    spec_k = np.array([SHINY.get(int(m), 0.05) for m in range(len(ALBEDO))])[mat]
    spec = spec_k * np.clip(np.sum(n * half, axis=1), 0, 1) ** 24
    col = alb * (
        np.array([1.0, 0.9, 0.78])[None] * (0.85 * dif)[:, None]
        + np.array([0.42, 0.32, 0.5])[None] * amb[:, None]
    )
    col += np.array([1.0, 0.55, 0.25])[None] * (rim * 0.9)[:, None]
    col += spec[:, None]
    glow = np.array([GLOW.get(int(m), 0.0) for m in range(len(ALBEDO))])[mat]
    return col * (1 - glow[:, None]) + alb * glow[:, None] * 1.1


def camera(frame):
    f = frame / FRAMES
    yaw = 0.5 - 0.48 * math.cos(TAU * CAM_SWINGS * f)  # side view -> three-quarter front
    pitch = 0.13 + 0.07 * math.sin(TAU * 2 * f)
    dist = 8.6 - 0.6 * math.cos(TAU * CAM_SWINGS * f)
    target = np.array([0.15, 2.45, 0.0])
    ro = target + dist * np.array(
        [math.cos(pitch) * math.sin(yaw), math.sin(pitch), math.cos(pitch) * math.cos(yaw)]
    )
    fwd = target - ro
    fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, [0.0, 1.0, 0.0])
    right /= np.linalg.norm(right)
    up = np.cross(right, fwd)
    return ro, fwd, right, up


TANF = 0.37


def render(frame: int) -> np.ndarray:
    s = Pose(frame)
    ro, fwd, right, up = camera(frame)
    n = SIZE * SS
    c = (np.arange(n) + 0.5) / n * 2 - 1
    u, v = np.meshgrid(c * TANF, -c * TANF)
    rd = fwd[None] + right[None] * u.reshape(-1, 1) + up[None] * v.reshape(-1, 1)
    rd /= np.linalg.norm(rd, axis=1, keepdims=True)
    col = sky(rd, s.frame)
    t_ground = np.where(rd[:, 1] < -1e-4, -ro[1] / np.minimum(rd[:, 1], -1e-4), np.inf)
    t_rig = march(ro, rd, s)
    g = np.flatnonzero(np.isfinite(t_ground) & (t_ground < t_rig))
    if g.size:
        col[g] = ground(ro, rd[g], t_ground[g], s)
    r = np.flatnonzero(np.isfinite(t_rig) & (t_rig <= t_ground))
    if r.size:
        col[r] = shade(ro, rd[r], t_rig[r], s)
    img = np.clip(col, 0, 1).reshape(SIZE, SS, SIZE, SS, 3).mean(axis=(1, 3))
    return np.round(img * 255).astype(np.uint8)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", help="render a few frames side by side to this PNG and stop")
    ap.add_argument("--frames", type=int, nargs="*", default=[0, 24, 48, 72, 96, 144])
    args = ap.parse_args()
    if args.preview:
        tiles = [render(k) for k in args.frames]
        strip = np.concatenate(tiles, axis=1)
        Image.fromarray(strip).resize((strip.shape[1] * 6, SIZE * 6), Image.NEAREST).save(
            args.preview
        )
        print(args.preview)
        return
    start = time.time()
    frames = []
    for k in range(FRAMES):
        frames.append(render(k))
        if k % 24 == 0:
            print(f"frame {k}/{FRAMES} ({time.time() - start:.0f} s)", flush=True)
    assert np.array_equal(render(FRAMES), frames[0]), "loop is not seamless"
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    Image.fromarray(np.concatenate(frames, axis=0)).save(OUT, optimize=True)
    print(f"{OUT}: {FRAMES} frames, {os.path.getsize(OUT)} bytes, {time.time() - start:.0f} s")


if __name__ == "__main__":
    main()
