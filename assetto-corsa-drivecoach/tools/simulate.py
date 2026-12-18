"""
Synthetic lap generator for testing DriveCoach without Assetto Corsa.

Builds a physically plausible speed trace for a made-up track (acceleration
and braking limits, apex speed limits), derives pedal inputs from it, and lets
you inject specific driving mistakes per corner so the tests can check that
the coach spots them.
"""

import math

TRACK_LEN = 3000.0

# apex position (m from the timing line), apex speed (km/h), corner length (m)
CORNERS = [
    (400.0, 90.0, 30.0),
    (900.0, 140.0, 40.0),
    (1300.0, 70.0, 20.0),
    (1700.0, 160.0, 50.0),
    (2200.0, 110.0, 30.0),
    (2750.0, 80.0, 25.0),
]

# direction (+1 right, -1 left) and rough heading change of each corner;
# right-hand angles get scaled so the lap closes into a loop
SHAPE = [(1, 110.0), (-1, 60.0), (1, 140.0), (1, 30.0), (-1, 40.0), (1, 110.0)]
SPIRAL_M = 25.0

V_MAX = 250.0
BRAKE_DECEL = 12.0    # m/s^2 at 100% pedal (pedal = decel / 13)
COAST_DECEL = 0.6


def accel(v_kmh):
    return max(1.0, 9.0 - 0.025 * v_kmh)


def default_driver():
    return [dict(v_apex=c[1], decel=BRAKE_DECEL, coast_m=0.0, thr_delay_m=0.0,
                 early_m=0.0, gear_add=0, lock=False, spin=False,
                 taper_m=30.0)
            for c in CORNERS]


def geometry(dx=1.0):
    """Closed track centre line: per metre (x, z, curvature)."""
    L = TRACK_LEN
    n = int(L / dx)
    left = sum(a for d, a in SHAPE if d < 0)
    right = sum(a for d, a in SHAPE if d > 0)
    scale = (360.0 + left) / right
    kappa = [0.0] * n
    for (apex, _v, clen), (d, ang) in zip(CORNERS, SHAPE):
        theta = math.radians(ang * (scale if d > 0 else 1.0)) * d
        arc = max(2 * clen, 60.0)
        kmax = theta / (arc + SPIRAL_M)
        a0 = apex - arc / 2 - SPIRAL_M
        a3 = apex + arc / 2 + SPIRAL_M
        for i in range(int(a0), int(a3) + 1):
            s_ = float(i)
            if s_ < apex - arc / 2:
                k = kmax * (s_ - a0) / SPIRAL_M
            elif s_ > apex + arc / 2:
                k = kmax * (a3 - s_) / SPIRAL_M
            else:
                k = kmax
            kappa[i % n] += k
    x = [0.0] * n
    z = [0.0] * n
    h = 0.0
    for i in range(1, n):
        h += kappa[i - 1] * dx
        x[i] = x[i - 1] + math.cos(h) * dx
        z[i] = z[i - 1] + math.sin(h) * dx
    hend = h + kappa[n - 1] * dx
    ex = x[n - 1] + math.cos(hend) * dx - x[0]
    ez = z[n - 1] + math.sin(hend) * dx - z[0]
    for i in range(n):
        f = i / float(n)
        x[i] -= ex * f
        z[i] -= ez * f
    return x, z, kappa


_GEOM = {}


def _geom():
    if "g" not in _GEOM:
        _GEOM["g"] = geometry()
    return _GEOM["g"]


def build_profile(driver, dx=1.0):
    """Return per-metre arrays (x, v_kmh, gas, brake, gear, lock, spin)."""
    L = TRACK_LEN
    n = int(L / dx)
    big = 2 * n  # two laps so the start/finish wraps cleanly
    vlim = [V_MAX] * big
    zone = [None] * big          # which corner's approach a metre belongs to
    hold = [False] * big         # throttle-delay (maintenance) zone
    coast = [False] * big
    corner_of = [None] * big
    for lap in range(2):
        for k, (apex, _v, clen) in enumerate(CORNERS):
            d = driver[k]
            a0 = int((lap * L + apex - clen / 2 - d["early_m"]) / dx)
            a1 = int((lap * L + apex + clen / 2) / dx)
            for i in range(max(0, a0), min(big, a1 + 1)):
                vlim[i] = min(vlim[i], d["v_apex"])
                corner_of[i] = k
            h1 = int((lap * L + apex + clen / 2 + d["thr_delay_m"]) / dx)
            for i in range(max(0, a1), min(big, h1 + 1)):
                hold[i] = True
                corner_of[i] = k
            c0 = int((lap * L + apex - clen / 2 - d["early_m"] - d["coast_m"]) / dx)
            for i in range(max(0, c0), min(big, a0)):
                coast[i] = True
    # approach zones: metres before each corner belong to that corner's braking
    nxt = None
    for i in range(big - 1, -1, -1):
        if corner_of[i] is not None:
            nxt = corner_of[i]
        zone[i] = nxt

    v = [0.0] * big
    v[0] = 120.0
    # forward (acceleration) pass
    for i in range(1, big):
        vp = v[i - 1]
        if hold[i]:
            vn = vp
        else:
            ms = vp / 3.6
            vn = math.sqrt(ms * ms + 2 * accel(vp) * dx) * 3.6
        v[i] = min(vn, vlim[i])
    # backward (braking) pass
    for i in range(big - 2, -1, -1):
        dec = COAST_DECEL if coast[i] else (driver[zone[i]]["decel"] if zone[i] is not None else BRAKE_DECEL)
        ms = v[i + 1] / 3.6
        vb = math.sqrt(ms * ms + 2 * dec * dx) * 3.6
        if vb < v[i]:
            v[i] = vb

    gx, gz, gk = _geom()
    out = []
    for i in range(n, 2 * n):
        vi = v[i]
        vn = v[i + 1] if i + 1 < big else v[i]
        x = (i - n) * dx
        dv = (vn * vn - vi * vi) / 3.6 / 3.6 / (2 * dx)  # m/s^2
        k = zone[i]
        d = driver[k] if k is not None else None
        if dv < -1.0 and not coast[i]:
            brake = min(1.0, -dv / 13.0)
            gas = 0.0
            # most drivers taper the pedal off as they turn in (trail braking)
            if d is not None and d["taper_m"] > 0:
                left_m = 0.0
                j = i
                while j < big - 1 and left_m < d["taper_m"] and not coast[j] and \
                        (v[j + 1] - v[j]) < -1e-6:
                    j += 1
                    left_m += dx
                if left_m < d["taper_m"]:
                    brake *= 0.25 + 0.75 * left_m / d["taper_m"]
        elif coast[i] and dv < 0:
            brake, gas = 0.0, 0.0
        elif hold[i] or (vi >= vlim[i] - 0.01 and vi < V_MAX - 1):
            brake, gas = 0.0, 0.3
        else:
            brake, gas = 0.0, 1.0
        gear = min(6, 1 + int(vi / 45.0))
        lock = spin = False
        if d is not None:
            ck = corner_of[i]
            if d["gear_add"] and ck == k:
                gear = min(6, gear + d["gear_add"])
            if d["lock"] and brake > 0.5:
                lock = True
            if d["spin"] and ck == k and hold[i] is False and gas >= 1.0 and vi < CORNERS[k][1] + 25:
                spin = True
        m = (i - n) % len(gx)
        kap = gk[m]
        steer = math.degrees(math.atan(2.7 * kap)) * 13.0
        latg = (vi / 3.6) ** 2 * kap / 9.81
        out.append((x, vi, gas, brake, gear, lock, spin, gx[m], gz[m], steer, latg))
    return out


def lap_samples(driver, hz=60.0, line_offset=0.0, noise=0.0, seed=1):
    """Sample a lap in time like the game would.

    Returns (samples, lap_time). Each sample is a dict with spline pos (0..1,
    wrapped, shifted by line_offset), lap time in ms, speed, gas, brake, gear,
    lock, spin.
    """
    prof = build_profile(driver)
    # cumulative time per metre
    ts = [0.0]
    for i in range(1, len(prof)):
        vavg = 0.5 * (prof[i][1] + prof[i - 1][1]) / 3.6
        ts.append(ts[-1] + (prof[i][0] - prof[i - 1][0]) / vavg)
    vlast = 0.5 * (prof[-1][1] + prof[0][1]) / 3.6
    lap_time = ts[-1] + (TRACK_LEN - prof[-1][0]) / vlast
    rnd = _Rand(seed)
    samples = []
    dt = 1.0 / hz
    t = rnd.uniform(0, dt)
    j = 0
    while t < lap_time:
        while j < len(ts) - 2 and ts[j + 1] < t:
            j += 1
        w = (t - ts[j]) / max(1e-9, ts[j + 1] - ts[j])
        w = max(0.0, min(1.0, w))
        a, b = prof[j], prof[j + 1]
        x = a[0] + (b[0] - a[0]) * w
        pos = (x / TRACK_LEN + line_offset) % 1.0
        sp = a[1] + (b[1] - a[1]) * w + (rnd.gauss() * noise if noise else 0.0)
        samples.append(dict(pos=pos, t_ms=int(t * 1000), speed=sp,
                            gas=a[2], brake=a[3], gear=a[4],
                            lock=a[5], spin=a[6], x=x,
                            wx=a[7] + (b[7] - a[7]) * w, wz=a[8] + (b[8] - a[8]) * w,
                            steer=a[9] + (b[9] - a[9]) * w,
                            latg=a[10] + (b[10] - a[10]) * w))
        t += dt
    return samples, lap_time


class _Rand(object):
    """Tiny deterministic RNG (keeps tests reproducible on any Python)."""

    def __init__(self, seed):
        self.s = seed * 2654435761 % 4294967296 or 1

    def next(self):
        self.s = (1103515245 * self.s + 12345) % 2147483648
        return self.s / 2147483648.0

    def uniform(self, a, b):
        return a + (b - a) * self.next()

    def gauss(self):
        return sum(self.next() for _ in range(12)) - 6.0
