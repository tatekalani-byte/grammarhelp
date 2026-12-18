# -*- coding: utf-8 -*-
"""
DriveCoach analysis engine.

Turns raw per-frame telemetry into laps, finds the corners of the track, and
compares each lap against your own best runs through every corner to produce
plain-English coaching tips.

This module has NO Assetto Corsa imports so it can be tested outside the game.
It must stay compatible with the Python 3.3 that ships with Assetto Corsa:
no f-strings, no min()/max() default=, no enum/statistics/pathlib.
"""

import math
import os
import time

try:
    import json
except Exception:  # very old/stripped Python: coach still works, just no saving
    json = None

VERSION = "1.1"
DATA_VERSION = 1

# --- tunables --------------------------------------------------------------
GRID_STEP_M = 2.5          # spacing of the resampled lap grid
MIN_POINTS = 400
MAX_POINTS = 4000

CORNER_MIN_DROP_KMH = 8.0  # speed drop needed for something to count as a corner
CORNER_MIN_DROP_FRAC = 0.07
CORNER_LOOKBACK_M = 400.0
APEX_SEARCH_M = 40.0       # half-width of the local-minimum test
APPROACH_M = 200.0         # how far before the ref braking point we look

MIN_LOSS_S = 0.05          # don't coach a corner unless it cost at least this
MAX_TIPS = 3
REBUILD_MAP_GAIN = 0.02    # rebuild the corner map if a new PB is 2% faster

LOCK_LIMIT = -0.30         # slip ratio that counts as a locked wheel
SPIN_LIMIT = 0.25          # slip ratio that counts as wheelspin

WHEEL_NAMES = ("front-left", "front-right", "rear-left", "rear-right")


# --- small helpers ---------------------------------------------------------

def fmt_time(seconds):
    """1:42.381 style lap time."""
    if seconds is None or seconds <= 0:
        return "--:--.---"
    ms = int(round(seconds * 1000.0))
    return "%d:%02d.%03d" % (ms // 60000, (ms // 1000) % 60, ms % 1000)


def fmt_delta(seconds):
    if seconds is None:
        return "--"
    return "%+.3f" % seconds


def wrap(text, width):
    """Word-wrap without importing textwrap (keeps AC's stdlib needs small)."""
    out = []
    for para in text.split("\n"):
        line = ""
        for word in para.split(" "):
            if not line:
                line = word
            elif len(line) + 1 + len(word) <= width:
                line += " " + word
            else:
                out.append(line)
                line = word
        out.append(line)
    return out


def round5(x):
    return int(max(5, 5 * round(x / 5.0)))


def _argmax(seq, lo, hi):
    best_i = lo
    best = seq[lo]
    for i in range(lo + 1, hi + 1):
        if seq[i] > best:
            best = seq[i]
            best_i = i
    return best_i


def _argmin(seq, lo, hi):
    best_i = lo
    best = seq[lo]
    for i in range(lo + 1, hi + 1):
        if seq[i] < best:
            best = seq[i]
            best_i = i
    return best_i


def _smooth(seq, half):
    if half < 1:
        return list(seq)
    n = len(seq)
    out = [0.0] * n
    acc = 0.0
    # prefix sums for a fast moving average
    pre = [0.0] * (n + 1)
    for i in range(n):
        acc += seq[i]
        pre[i + 1] = acc
    for i in range(n):
        lo = max(0, i - half)
        hi = min(n, i + half + 1)
        out[i] = (pre[hi] - pre[lo]) / float(hi - lo)
    return out


def lap_speech(lap_time, delta=None, is_pb=False, reference=False):
    """What the voice coach says at the line, e.g. '1 42.3. Four tenths down.'"""
    if not lap_time or lap_time <= 0:
        return ""
    lt = round(lap_time, 1)
    m = int(lt // 60)
    sec = round(lt - 60 * m, 1)
    if m and sec < 10:
        t = "%d oh %.1f" % (m, sec)
    elif m:
        t = "%d %.1f" % (m, sec)
    else:
        t = "%.1f" % sec
    if reference:
        return "%s. Reference lap set." % t
    if is_pb:
        return "New personal best. %s." % t
    if delta is None:
        return "%s." % t
    a = abs(delta)
    word = "down" if delta > 0 else "up"
    if a < 0.05:
        return "%s. Matched your best." % t
    if a < 0.95:
        tenths = int(round(a * 10))
        return "%s. %s tenth%s %s." % (t, _NUM_WORDS[tenths].capitalize(),
                                       "" if tenths == 1 else "s", word)
    return "%s. %.1f seconds %s." % (t, a, word)


_NUM_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven",
              "eight", "nine", "ten"]


# --- raw recording ---------------------------------------------------------

class RawLap(object):
    """Telemetry samples for one lap, exactly as they arrived each frame."""

    def __init__(self):
        self.pos = []
        self.t = []
        self.speed = []
        self.gas = []
        self.brake = []
        self.gear = []
        self.lock = []
        self.spin = []
        self.x = []
        self.z = []
        self.steer = []
        self.latg = []
        self.in_pit = False
        self.invalid = False
        self.broken = False

    def _clear(self):
        for lst in (self.pos, self.t, self.speed, self.gas, self.brake,
                    self.gear, self.lock, self.spin, self.x, self.z,
                    self.steer, self.latg):
            del lst[:]

    def add(self, pos, t, speed, gas, brake, gear, lock=False, spin=False,
            x=0.0, z=0.0, steer=0.0, latg=0.0):
        if self.pos and pos == self.pos[-1] and t == self.t[-1]:
            return  # paused / duplicate frame
        if self.t and t < self.t[-1] - 0.001:
            # lap timer went backwards: either it reset a frame after the lap
            # counter did (drop the stale first samples) or something odd
            # happened mid-lap (don't trust this lap)
            if len(self.t) <= 10:
                self._clear()
            else:
                self.broken = True
        self.pos.append(float(pos))
        self.t.append(float(t))
        self.speed.append(float(speed))
        self.gas.append(float(gas))
        self.brake.append(float(brake))
        self.gear.append(int(gear))
        self.lock.append(bool(lock))
        self.spin.append(bool(spin))
        self.x.append(float(x))
        self.z.append(float(z))
        self.steer.append(float(steer))
        self.latg.append(float(latg))

    def __len__(self):
        return len(self.pos)


class Lap(object):
    """One lap resampled onto a fixed grid of track positions."""

    def __init__(self, n):
        self.n = n
        self.t = [0.0] * n
        self.speed = [0.0] * n
        self.gas = [0.0] * n
        self.brake = [0.0] * n
        self.gear = [0] * n
        self.x = [0.0] * n
        self.z = [0.0] * n
        self.steer = [0.0] * n
        self.latg = [0.0] * n
        self.lock = set()
        self.spin = set()
        self.lap_time = 0.0
        self.number = 0
        self.valid = True
        self.when = ""
        self.from_file = False
        self._mcache = {}

    def metrics(self, c, step):
        key = (c["s"], c["a"], c["e"], c["app"])
        m = self._mcache.get(key)
        if m is None:
            m = corner_metrics(self, c, step)
            self._mcache[key] = m
        return m

    def seg(self, c):
        return self.t[c["e"]] - self.t[c["s"]]

    def to_dict(self):
        return {
            "lap_time": round(self.lap_time, 4),
            "number": self.number,
            "when": self.when,
            "t": [round(x, 4) for x in self.t],
            "speed": [round(x, 1) for x in self.speed],
            "gas": [round(x, 2) for x in self.gas],
            "brake": [round(x, 2) for x in self.brake],
            "gear": list(self.gear),
            "x": [round(v, 1) for v in self.x],
            "z": [round(v, 1) for v in self.z],
            "steer": [round(v, 1) for v in self.steer],
            "latg": [round(v, 2) for v in self.latg],
            "lock": sorted(self.lock),
            "spin": sorted(self.spin),
        }

    @classmethod
    def from_dict(cls, d):
        n = len(d["t"])
        lap = cls(n)
        lap.t = [float(x) for x in d["t"]]
        lap.speed = [float(x) for x in d["speed"]]
        lap.gas = [float(x) for x in d["gas"]]
        lap.brake = [float(x) for x in d["brake"]]
        lap.gear = [int(x) for x in d["gear"]]
        for key in ("x", "z", "steer", "latg"):
            vals = d.get(key)
            if vals and len(vals) == n:
                setattr(lap, key, [float(v) for v in vals])
        lap.lock = set(int(x) for x in d.get("lock", []))
        lap.spin = set(int(x) for x in d.get("spin", []))
        lap.lap_time = float(d["lap_time"])
        lap.number = int(d.get("number", 0))
        lap.when = d.get("when", "")
        lap.from_file = True
        return lap

    def time_at(self, x):
        """Lap time (s) at normalised position x, extrapolating past the ends."""
        n = self.n
        f = x * (n - 1)
        if f <= 0:
            slope = (self.t[1] - self.t[0])
            return self.t[0] + f * slope
        if f >= n - 1:
            slope = (self.t[n - 1] - self.t[n - 2])
            return self.t[n - 1] + (f - (n - 1)) * slope
        i = int(f)
        w = f - i
        return self.t[i] * (1.0 - w) + self.t[i + 1] * w


def grid_points(track_len):
    n = int(track_len / GRID_STEP_M) + 1
    return max(MIN_POINTS, min(MAX_POINTS, n))


def estimate_track_length(raw):
    """Integrate speed over time; used only if the game can't tell us."""
    dist = 0.0
    for i in range(1, len(raw)):
        dt = raw.t[i] - raw.t[i - 1]
        if 0 < dt < 1.0:
            dist += 0.5 * (raw.speed[i] + raw.speed[i - 1]) / 3.6 * dt
    return dist


def build_lap(raw, lap_time, track_len, n):
    """Resample a RawLap onto n evenly spaced track positions.

    Returns (lap, reason). lap is None when the lap can't be used (out lap,
    teleport, missing data) and reason says why.
    """
    if len(raw) < 50:
        return None, "not enough data"
    if raw.broken:
        return None, "lap timer reset mid-lap"
    if lap_time is None or lap_time <= 0:
        return None, "no lap time"

    # 1. unwrap the 0..1 spline position so it increases smoothly through the line
    p = []
    off = -1.0 if raw.pos[0] > 0.5 else 0.0
    prev = raw.pos[0]
    for x in raw.pos:
        if x - prev < -0.5:
            off += 1.0
        elif x - prev > 0.5:
            off -= 1.0
        p.append(x + off)
        prev = x

    # 2. keep only forward progress (drops spins / reversing)
    keep = []
    best = -1e9
    for i in range(len(p)):
        if p[i] > best:
            keep.append(i)
            best = p[i]
    if len(keep) < 50:
        return None, "not enough forward progress"
    lo = p[keep[0]]
    hi = p[keep[-1]]
    if hi - lo < 0.97:
        return None, "incomplete lap (out lap or joined mid-lap)"
    for j in range(1, len(keep)):
        if p[keep[j]] - p[keep[j - 1]] > 0.04:
            return None, "position jumped (teleport/reset)"

    # 3. fold the bits past either end of the 0..1 range so the lap covers it
    pts = []  # (x, t, raw index)
    for i in keep:
        x = p[i]
        if 0.0 <= x <= 1.0:
            pts.append((x, raw.t[i], i))
        elif x > 1.0 and lo > 0.0 and x - 1.0 < lo:
            pts.append((x - 1.0, raw.t[i] - lap_time, i))
        elif x < 0.0 and hi < 1.0 and x + 1.0 > hi:
            pts.append((x + 1.0, raw.t[i] + lap_time, i))
    pts.sort(key=lambda q: q[0])
    clean = []
    for q in pts:
        if not clean or q[0] > clean[-1][0]:
            clean.append(q)
    if len(clean) < 50:
        return None, "not enough data"

    # 4. linear resample
    lap = Lap(n)
    lap.lap_time = float(lap_time)
    m = len(clean)
    j = 0
    for k in range(n):
        x = k / float(n - 1)
        while j < m - 2 and clean[j + 1][0] < x:
            j += 1
        x0, t0, i0 = clean[j]
        x1, t1, i1 = clean[j + 1]
        if x <= x0:
            w = 0.0
        elif x >= x1:
            w = 1.0
        else:
            w = (x - x0) / (x1 - x0)
        sp = raw.speed[i0] * (1 - w) + raw.speed[i1] * w
        lap.speed[k] = sp
        lap.gas[k] = raw.gas[i0] * (1 - w) + raw.gas[i1] * w
        lap.brake[k] = raw.brake[i0] * (1 - w) + raw.brake[i1] * w
        lap.gear[k] = raw.gear[i0] if w < 0.5 else raw.gear[i1]
        lap.x[k] = raw.x[i0] * (1 - w) + raw.x[i1] * w
        lap.z[k] = raw.z[i0] * (1 - w) + raw.z[i1] * w
        lap.steer[k] = raw.steer[i0] * (1 - w) + raw.steer[i1] * w
        lap.latg[k] = raw.latg[i0] * (1 - w) + raw.latg[i1] * w
        if x < x0 or x > x1:
            # outside the data: extrapolate time at the edge speed
            ms = max(sp, 5.0) / 3.6
            edge_x, edge_t = (x0, t0) if x < x0 else (x1, t1)
            lap.t[k] = edge_t + (x - edge_x) * track_len / ms
        else:
            lap.t[k] = t0 * (1 - w) + t1 * w

    # 5. events onto the nearest grid point
    for x, _t, i in clean:
        k = int(round(x * (n - 1)))
        if raw.lock[i]:
            lap.lock.add(k)
        if raw.spin[i]:
            lap.spin.add(k)
    return lap, ""


# --- corner map ------------------------------------------------------------

def detect_corners(lap, step):
    """Find corners as significant local minima of speed.

    Each corner gets a segment [s, e] running from the speed peak before it to
    the speed peak after it, so a corner "owns" its braking zone, apex, exit
    and the straight that follows (exit speed decides that straight).
    """
    n = lap.n
    v = _smooth(lap.speed, max(1, int(15.0 / step)))
    w = max(2, int(APEX_SEARCH_M / step))
    back = max(2, int(CORNER_LOOKBACK_M / step))
    minima = []
    for i in range(n):
        lo = max(0, i - w)
        hi = min(n - 1, i + w)
        if v[i] > min(v[lo:hi + 1]):
            continue
        if minima and i - minima[-1] <= w:
            continue
        vmax_before = max(v[max(0, i - back):i + 1])
        drop = vmax_before - v[i]
        if drop < max(CORNER_MIN_DROP_KMH, CORNER_MIN_DROP_FRAC * vmax_before):
            continue
        rise = max(v[i:min(n, i + back)]) - v[i]
        if rise < 3.0 and i < n - 1 - w:
            continue
        minima.append(i)

    corners = []
    if not minima:
        return corners
    peaks = []
    for k in range(len(minima) - 1):
        pk = _argmax(v, minima[k], minima[k + 1])
        # put the boundary a bit before the braking point, so braking early
        # for the next corner is charged to that corner, not this one
        margin = min(int(80.0 / step), int(0.3 * (pk - minima[k])))
        peaks.append(pk - margin)
    bounds = [0] + peaks + [n - 1]
    for k, a in enumerate(minima):
        s = bounds[k]
        e = bounds[k + 1]
        prev_apex = minima[k - 1] if k > 0 else None
        app = max(0, s - int(APPROACH_M / step))
        if prev_apex is not None:
            app = max(app, prev_apex + int(20.0 / step))
        app = min(app, s)
        corners.append({"n": k + 1, "s": s, "a": a, "e": e, "app": app})
    return corners


# --- per-corner metrics ----------------------------------------------------

def _turn_in(lap, lo, a, hi):
    """First point where the driver is clearly turning (steering, else lateral G)."""
    for chan, floor in ((lap.steer, 3.0), (lap.latg, 0.15)):
        peak = 0.0
        for i in range(lo, hi + 1):
            v = abs(chan[i])
            if v > peak:
                peak = v
        if peak < 2.0 * floor:
            continue  # no usable signal on this channel
        limit = max(floor, 0.3 * peak)
        for i in range(lo, a + 1):
            if abs(chan[i]) >= limit:
                return i
        return None
    return None


def corner_metrics(lap, c, step):
    s, a, e, app = c["s"], c["a"], c["e"], c["app"]
    m = {}
    m["seg"] = lap.t[e] - lap.t[s]

    hi = min(a, e)
    pk_i = _argmax(lap.brake, app, hi)
    pk = lap.brake[pk_i]
    m["peak_brake"] = pk
    m["brake_start"] = None
    m["lift_start"] = None
    maxgap = int(6.0 / step) + 1
    if pk >= 0.10:
        i = pk_i
        j = pk_i
        miss = 0
        while j - 1 >= app:
            j -= 1
            if lap.brake[j] > 0.05:
                i = j
                miss = 0
            else:
                miss += 1
                if miss > maxgap:
                    break
        m["brake_start"] = i
    elif lap.gas[hi] < 0.95:
        i = hi
        j = hi
        miss = 0
        while j - 1 >= app:
            j -= 1
            if lap.gas[j] < 0.95:
                i = j
                miss = 0
            else:
                miss += 1
                if miss > maxgap:
                    break
        m["lift_start"] = i

    w = int(60.0 / step)
    lo = max(app, a - w)
    hi2 = min(e, a + w)
    mn = _argmin(lap.speed, lo, hi2)
    m["min_i"] = mn
    m["vmin"] = lap.speed[mn]
    m["gear"] = lap.gear[mn]

    # brake application, release and trail into the turn
    m["turn_in"] = None
    m["brake_end"] = None
    m["trail_m"] = None
    m["release_m"] = None
    m["ramp_m"] = None
    if m["brake_start"] is not None:
        bs = m["brake_start"]
        lim = min(e, a + w)
        end = pk_i
        j = pk_i
        miss = 0
        while j + 1 <= lim:
            j += 1
            if lap.brake[j] > 0.05:
                end = j
                miss = 0
            else:
                miss += 1
                if miss > maxgap:
                    break
        m["brake_end"] = end
        target = 0.8 * pk
        k = bs
        while k < pk_i and lap.brake[k] < target:
            k += 1
        m["ramp_m"] = (k - bs) * step
        last_hi = pk_i
        for q in range(pk_i, end + 1):
            if lap.brake[q] >= target:
                last_hi = q
        m["release_m"] = (end - last_hi) * step
        ti = _turn_in(lap, bs, a, lim)
        m["turn_in"] = ti
        if ti is not None:
            m["trail_m"] = (end - ti) * step

    thr = None
    for i in range(mn, e + 1):
        if lap.gas[i] >= 0.9:
            thr = i
            break
    m["thr"] = thr

    xi = min(e, a + int(120.0 / step))
    m["v_exit"] = lap.speed[xi]

    coast = 0.0
    for i in range(s, e):
        if lap.gas[i] < 0.1 and lap.brake[i] < 0.05 and lap.speed[i] > 30.0:
            coast += lap.t[i + 1] - lap.t[i]
    m["coast"] = coast

    locks = 0
    for i in lap.lock:
        if app <= i <= min(e, a + w):
            locks += 1
    spins = 0
    for i in lap.spin:
        if max(s, a - w) <= i <= e:
            spins += 1
    m["locks"] = locks
    m["spins"] = spins
    return m


class Tip(object):
    def __init__(self, corner, kind, score, what, fix, short, say=""):
        self.corner = corner
        self.kind = kind
        self.score = score
        self.what = what
        self.fix = fix
        self.short = short
        self.say = say or short
        self.loss = 0.0
        self.apex = 0

    def to_dict(self):
        return {"corner": self.corner, "apex": self.apex, "kind": self.kind,
                "what": self.what, "fix": self.fix, "short": self.short,
                "say": self.say, "loss": round(self.loss, 3)}


KIND_LABELS = {
    "lockup": "locking wheels under braking",
    "brake_early": "braking too early",
    "overcooked": "braking too late / overshooting",
    "soft_brake": "not braking hard enough at first",
    "slow_application": "building brake pressure too slowly",
    "no_trail": "releasing the brake before turning in",
    "abrupt_release": "snapping off the brake",
    "apex_slow": "too slow at the apex",
    "throttle_late": "late to full throttle",
    "no_full_throttle": "never reaching full throttle",
    "early_apex": "turning in too early",
    "coasting": "coasting with no pedals",
    "wheelspin": "wheelspin on exit",
    "exit_slow": "slow exit speed",
    "gear_high": "a gear too high",
    "lift_early": "lifting too early",
    "line": "line / unclear",
}


def compare_corner(num, cur, ref, step):
    """Return candidate Tips explaining why `cur` was slower than `ref`."""
    C = "C%d" % num
    T = "Turn %d." % num
    tips = []

    def add(kind, score, what, fix, short, say):
        tips.append(Tip(num, kind, score, what, fix, short, say))

    if cur["locks"] > ref["locks"]:
        add("lockup", 2.5,
            "Locked a wheel braking for %s." % C,
            "Hit the brake hard at the start, then ease off as you slow - "
            "don't keep full pressure all the way in.",
            "%s: ease off the brake, lockup" % C,
            "%s Lockup last lap. Squeeze off the brake as you slow." % T)

    cb, rb = cur["brake_start"], ref["brake_start"]
    dv = cur["vmin"] - ref["vmin"]
    if cb is not None and rb is not None:
        d = (cb - rb) * step  # negative = braked earlier
        if d <= -8.0:
            move = round5(-d * 0.7)
            add("brake_early", -d / 10.0,
                "Braked %d m earlier than your best into %s." % (int(-d), C),
                "Move your braking point about %d m later." % move,
                "%s: brake ~%d m later" % (C, move),
                "%s Brake about %d metres later." % (T, move))
        elif d >= 8.0 and dv <= -2.0:
            add("overcooked", d / 10.0 + 0.5,
                "Braked %d m later than your best into %s but were %d km/h "
                "slower at the apex - you overdid the entry." % (int(d), C, int(-dv)),
                "Go back to your old braking marker and focus on a clean, "
                "fast exit.",
                "%s: brake earlier, nail the exit" % C,
                "%s You overdid the entry. Brake a bit earlier, focus on the exit." % T)
        if (cur["peak_brake"] < ref["peak_brake"] - 0.15 and
                cur["peak_brake"] < 0.85):
            add("soft_brake", (ref["peak_brake"] - cur["peak_brake"]) * 4.0,
                "Only %d%% brake into %s vs %d%% on your best." % (
                    int(cur["peak_brake"] * 100), C, int(ref["peak_brake"] * 100)),
                "Brake harder right at the start of the zone, then bleed it "
                "off as you turn in.",
                "%s: hit the brakes harder" % C,
                "%s Hit the brakes harder at the start." % T)
        cr, rr = cur.get("ramp_m"), ref.get("ramp_m")
        if cr is not None and rr is not None and cr - rr >= 10.0:
            add("slow_application", (cr - rr) / 12.0,
                "Took %d m to build brake pressure into %s (best lap: %d m)." % (
                    int(cr), C, int(rr)),
                "Get to peak pressure quickly - a firm, fast first squeeze - "
                "then ease off from there.",
                "%s: firmer first squeeze" % C,
                "%s Squeeze the brake harder, sooner." % T)
        ct_, rt_ = cur.get("trail_m"), ref.get("trail_m")
        if ct_ is not None and rt_ is not None and ct_ < 0 and rt_ >= 8.0:
            add("no_trail", 1.4 + min(1.0, rt_ / 30.0),
                "Released the brake %d m before turning into %s; on your best "
                "lap you kept a little brake on %d m into the turn." % (
                    int(-ct_), C, int(rt_)),
                "Trail the brake: keep some pressure as you turn in and bleed "
                "it off towards the apex. It keeps weight on the front tyres "
                "so the car turns.",
                "%s: trail the brake in" % C,
                "%s Trail the brake into the turn." % T)
        cl, rl = cur.get("release_m"), ref.get("release_m")
        if (cl is not None and rl is not None and cur["peak_brake"] > 0.4 and
                cl < 6.0 and rl >= 12.0):
            add("abrupt_release", 1.1,
                "Came off the brake abruptly into %s (in %d m vs %d m on "
                "your best)." % (C, int(cl), int(rl)),
                "Release the pedal smoothly. Snapping off unloads the front "
                "tyres just as you need them to turn.",
                "%s: smooth brake release" % C,
                "%s Ease off the brake smoothly." % T)
    elif cb is not None and rb is None:
        add("brake_early", 1.5,
            "You braked for %s, but on your best lap you didn't need to." % C,
            "Try just a lift (or a lighter dab) - the car can carry more speed.",
            "%s: just lift, no brake" % C,
            "%s No brake needed. Just a lift." % T)
    elif cur["lift_start"] is not None and ref["lift_start"] is not None:
        d = (cur["lift_start"] - ref["lift_start"]) * step
        if d <= -10.0:
            add("lift_early", -d / 12.0,
                "Lifted %d m earlier than your best for %s." % (int(-d), C),
                "Stay flat a little longer before lifting.",
                "%s: lift later" % C,
                "%s Stay flat longer before you lift." % T)

    if dv <= -2.0:
        add("apex_slow", -dv / 3.0,
            "%d km/h slower through the apex of %s (%d vs %d)." % (
                int(round(-dv)), C, int(cur["vmin"]), int(ref["vmin"])),
            "Release the brake a bit earlier and let the car roll into "
            "the corner - trust the grip.",
            "%s: carry +%d km/h to apex" % (C, int(round(-dv))),
            "%s Carry more speed to the apex." % T)

    ct, rt = cur["thr"], ref["thr"]
    if ct is not None and rt is not None:
        d = (ct - rt) * step
        if d >= 12.0:
            add("throttle_late", d / 15.0,
                "Got to full throttle %d m later than your best out of %s." % (int(d), C),
                "Start squeezing the power on earlier, as soon as the car "
                "is pointed at the exit.",
                "%s: full throttle earlier" % C,
                "%s Get to full throttle earlier." % T)
    elif ct is None and rt is not None:
        add("no_full_throttle", 1.5,
            "Never got to full throttle on the exit of %s." % C,
            "Commit to the exit - get the wheel straighter so you can "
            "go flat sooner.",
            "%s: commit to full throttle" % C,
            "%s Commit to full throttle on exit." % T)

    apex_shift = (cur["min_i"] - ref["min_i"]) * step
    dexit = cur["v_exit"] - ref["v_exit"]
    if apex_shift <= -15.0 and dexit <= -2.0:
        add("early_apex", 1.2,
            "Your slowest point in %s came %d m earlier than on your best "
            "lap - usually a sign of turning in too early." % (C, int(-apex_shift)),
            "Turn in a touch later so you can straighten the wheel and get "
            "on the power sooner.",
            "%s: turn in later" % C,
            "%s Turn in a little later." % T)

    extra = cur["coast"] - ref["coast"]
    if extra >= 0.25:
        add("coasting", extra / 0.25,
            "Coasted %.1f s with no pedals through %s." % (cur["coast"], C),
            "Either stay on the brake a little longer into the corner "
            "(trail braking) or get back on the gas sooner.",
            "%s: less coasting" % C,
            "%s No coasting. Brake into it, then straight to the throttle." % T)

    if cur["spins"] > ref["spins"]:
        add("wheelspin", 1.5,
            "Wheelspin on the exit of %s." % C,
            "Squeeze the throttle instead of stabbing it, and wait until "
            "the wheel is a little straighter.",
            "%s: smooth throttle, wheelspin" % C,
            "%s Wheelspin last lap. Squeeze the throttle." % T)

    if cur["gear"] > ref["gear"] and (dexit <= -2.0 or dv <= -2.0):
        add("gear_high", 1.3,
            "Took %s in gear %d vs gear %d on your best lap." % (
                C, cur["gear"], ref["gear"]),
            "Try one more downshift for better drive out of the corner.",
            "%s: one gear lower (%d)" % (C, ref["gear"]),
            "%s Use gear %d." % (T, ref["gear"]))

    if dexit <= -4.0:
        add("exit_slow", -dexit / 5.0,
            "Exit speed %d km/h down on %s - that costs time all the way "
            "down the next straight." % (int(round(-dexit)), C),
            "Prioritise the exit over the entry here.",
            "%s: focus on exit speed" % C,
            "%s Focus on exit speed." % T)

    # coasting into the turn after letting go of the brake is the same mistake
    # as not trail braking: one tip, with the trail-braking fix
    kinds = [t.kind for t in tips]
    if "no_trail" in kinds and "coasting" in kinds:
        nt = tips[kinds.index("no_trail")]
        co = tips[kinds.index("coasting")]
        nt.what = "%s Then coasted %.1f s with no pedals." % (nt.what, cur["coast"])
        nt.score = max(nt.score, co.score + 0.1)
        tips = [t for t in tips if t.kind != "coasting"]

    # slow exit is usually a consequence; only keep it if nothing explains it
    causes = set(t.kind for t in tips)
    if "exit_slow" in causes and causes & set(["throttle_late", "no_full_throttle",
                                                 "apex_slow", "early_apex", "gear_high",
                                                 "wheelspin", "overcooked"]):
        tips = [t for t in tips if t.kind != "exit_slow"]

    if not tips:
        add("line", 0.1,
            "Inputs look similar to your best in %s, but the time is "
            "still slower." % C,
            "Check your line: turn-in point, apex, and use all the "
            "track on exit.",
            "%s: check your line" % C,
            "%s Check your line here." % T)
    tips.sort(key=lambda t: -t.score)
    return tips


# --- session coach ---------------------------------------------------------

class Coach(object):
    def __init__(self, track_len=0.0, save_path=None):
        self.track_len = float(track_len) if track_len and track_len > 100 else 0.0
        self.n = grid_points(self.track_len) if self.track_len else 0
        self.step = self.track_len / (self.n - 1) if self.n else 0.0
        self.save_path = save_path
        self.corners = []
        self.map_lap_time = 0.0
        self.pb = None
        self.kept = []           # laps that hold a best corner (plus the PB)
        self.last_tips = {}      # corner number -> Tip for live cues
        self.last_debrief = []
        self.habits = {}         # (corner, kind) -> count
        self.loss_sum = {}       # corner -> total seconds lost
        self.compared_laps = 0
        self.lap_times = []      # valid lap times this session
        self.session_best = None
        self.laps_done = 0
        self.dirty = False
        self.last_record = None

    # ----- persistence -----
    def load(self):
        if json is None or not self.save_path or not os.path.isfile(self.save_path):
            return False
        try:
            with open(self.save_path, "r") as f:
                d = json.load(f)
        except Exception:
            return False
        if d.get("version") != DATA_VERSION:
            return False
        if self.track_len and abs(d.get("track_len", 0) - self.track_len) > 1.0:
            return False
        lap = Lap.from_dict(d["pb"])
        if not self.track_len:
            self.track_len = float(d["track_len"])
        self.n = lap.n
        self.step = self.track_len / (self.n - 1)
        self.pb = lap
        self.kept = [lap]
        self.corners = d.get("corners", [])
        self.map_lap_time = d.get("map_lap_time", lap.lap_time)
        if not self.corners:
            self.corners = detect_corners(lap, self.step)
            self.map_lap_time = lap.lap_time
        return True

    def save(self):
        if json is None or not self.save_path or not self.pb:
            return False
        d = {
            "version": DATA_VERSION,
            "track_len": self.track_len,
            "corners": self.corners,
            "map_lap_time": self.map_lap_time,
            "pb": self.pb.to_dict(),
        }
        folder = os.path.dirname(self.save_path)
        if folder and not os.path.isdir(folder):
            os.makedirs(folder)
        tmp = self.save_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        if os.path.exists(self.save_path):
            os.remove(self.save_path)
        os.rename(tmp, self.save_path)
        self.dirty = False
        return True

    def reset_reference(self):
        self.pb = None
        self.kept = []
        self.corners = []
        self.map_lap_time = 0.0
        self.last_tips = {}
        self.habits = {}
        self.loss_sum = {}
        self.compared_laps = 0
        if self.save_path and os.path.isfile(self.save_path):
            try:
                os.remove(self.save_path)
            except Exception:
                pass

    # ----- live helpers -----
    def live_delta(self, pos, t_s):
        """Seconds up (+) or down (-) on your PB at this point of the lap."""
        if not self.pb:
            return None
        T = self.pb.lap_time
        x = pos
        if x > 0.9 and t_s < 0.25 * T:
            x -= 1.0
        elif x < 0.1 and t_s > 0.75 * T:
            x += 1.0
        return t_s - self.pb.time_at(x)

    def live_cue(self, pos):
        """Short tip for the corner you're approaching, from last lap."""
        tip = self.live_tip(pos)
        return tip.short if tip is not None else None

    def live_tip(self, pos):
        """The Tip for the corner you're approaching (from last lap), or None."""
        if not self.corners or not self.last_tips:
            return None
        n1 = self.n - 1
        idx = pos * n1
        lead = int(APPROACH_M / self.step)
        for c in self.corners:
            tip = self.last_tips.get(c["n"])
            if tip is None:
                continue
            lo = c["s"] - lead
            hi = c["a"]
            if lo <= idx <= hi or (lo < 0 and idx >= lo + n1):
                return tip
        return None

    def corner_at(self, pos):
        if not self.corners:
            return None
        idx = pos * (self.n - 1)
        for c in self.corners:
            if c["s"] <= idx <= c["e"]:
                return c["n"]
        return None

    def corner_km(self, c):
        return c["a"] * self.step / 1000.0

    # ----- lap processing -----
    def lap_completed(self, raw, lap_time, lap_number):
        """Analyse a finished lap. Returns a list of debrief lines.

        Everything about the lap (for the pit-side viewer) is left in
        self.last_record.
        """
        self.laps_done += 1
        self.last_record = {"number": lap_number, "time": lap_time,
                            "valid": not raw.invalid, "pit": raw.in_pit,
                            "status": "", "lap": None, "tips": [], "pb": False,
                            "debrief": []}
        if not self.track_len:
            est = estimate_track_length(raw)
            if est < 300:
                return self._set_debrief(["Lap %d: couldn't work out the track "
                                          "length yet." % lap_number], "unknown")
            self.track_len = est
            self.n = grid_points(est)
            self.step = est / (self.n - 1)

        head = "Lap %d  %s" % (lap_number, fmt_time(lap_time))
        if raw.in_pit:
            return self._set_debrief([head, "Pit lap - not analysed."], "pit")
        lap, why = build_lap(raw, lap_time, self.track_len, self.n)
        if lap is None:
            return self._set_debrief([head, "Not analysed: %s." % why], "incomplete")
        self.last_record["lap"] = lap
        lap.number = lap_number
        lap.when = time.strftime("%Y-%m-%d %H:%M")
        lap.valid = not raw.invalid
        if lap.valid:
            self.lap_times.append(lap_time)
            if self.session_best is None or lap_time < self.session_best:
                self.session_best = lap_time

        lines = []
        if not self.corners or not self.pb:
            if not lap.valid:
                return self._set_debrief(
                    [head, "Lap invalid (track limits) - drive a clean lap "
                     "to set your reference."] + self._standalone(lap), "invalid")
            self._adopt_reference(lap)
            lines.append(head + "  - reference set")
            lines.append("Found %d corners (C1-C%d). From next lap I'll "
                         "compare every corner to your best." % (
                             len(self.corners), len(self.corners)))
            lines.extend(self._standalone(lap))
            self.last_tips = {}
            self.dirty = True
            self.last_record["pb"] = True
            return self._set_debrief(lines, "reference")

        # compare corner by corner against whichever lap was fastest there
        cur_m = [lap.metrics(c, self.step) for c in self.corners]
        refs = self._best_refs()
        tips = []
        best_ever = []
        for c, cm in zip(self.corners, cur_m):
            ref_lap, rm = refs[c["n"]]
            loss = cm["seg"] - rm["seg"]
            if loss < 0:
                best_ever.append(c["n"])
                continue
            self.loss_sum[c["n"]] = self.loss_sum.get(c["n"], 0.0) + loss
            if loss < MIN_LOSS_S:
                continue
            cands = compare_corner(c["n"], cm, rm, self.step)
            top = cands[0]
            top.loss = loss
            top.apex = c["a"]
            if len(cands) > 1 and cands[1].kind != "line" and cands[1].score >= 1.0:
                second = cands[1]
                top.what = top.what + " " + second.what
            tips.append(top)
        self.compared_laps += 1
        tips.sort(key=lambda t: -t.loss)

        # header lines
        pb_before = self.pb.lap_time
        d = lap_time - pb_before
        if lap.valid and d < 0:
            lines.append("%s  NEW PB! %s" % (head, fmt_delta(d)))
        else:
            lines.append("%s  %s vs PB %s" % (head, fmt_delta(d), fmt_time(pb_before)))
        if not lap.valid:
            lines.append("Lap invalid (track limits) - not used as a reference.")

        # keep the lap if it's useful as a reference
        map_changed = False
        if lap.valid:
            self.kept.append(lap)
            if lap_time < pb_before:
                self.pb = lap
                self.dirty = True
                self.last_record["pb"] = True
                if lap_time < self.map_lap_time * (1.0 - REBUILD_MAP_GAIN):
                    map_changed = self._rebuild_map(lap)
            self._prune()
        ideal = self._ideal_time()
        if ideal is not None and ideal < self.pb.lap_time - 0.05:
            lines.append("Ideal lap (your best corners): %s  (%.2fs to find)" % (
                fmt_time(ideal), self.pb.lap_time - ideal))

        shown = tips[:MAX_TIPS]
        self.last_tips = {}
        if not map_changed:
            for t in tips:
                self.last_tips[t.corner] = t
                if t.kind != "line":
                    key = (t.corner, t.kind)
                    self.habits[key] = self.habits.get(key, 0) + 1
        else:
            lines.append("Corner map updated from your new PB - now %d corners." %
                         len(self.corners))

        if shown:
            for i, t in enumerate(shown):
                lines.append("%d. C%d (+%.2fs): %s" % (i + 1, t.corner, t.loss, t.what))
                lines.append("   -> %s" % t.fix)
        elif not best_ever:
            lines.append("Matched your best everywhere - nice and consistent.")
        if best_ever:
            names = ", ".join("C%d" % k for k in best_ever)
            lines.append("Best ever through: %s" % names)
        lines.extend(self._standalone(lap, brief=True))
        self.last_record["tips"] = [t.to_dict() for t in tips]
        return self._set_debrief(lines, "compared" if lap.valid else "invalid")

    def _set_debrief(self, lines, status=""):
        self.last_debrief = lines
        rec = getattr(self, "last_record", None)
        if rec is not None:
            rec["debrief"] = lines
            rec["status"] = status
        return lines

    def _adopt_reference(self, lap):
        self.pb = lap
        self.kept = [lap]
        self._rebuild_map(lap)

    def _rebuild_map(self, lap):
        old = len(self.corners)
        self.corners = detect_corners(lap, self.step)
        self.map_lap_time = lap.lap_time
        if old and old != len(self.corners):
            # numbering may have shifted; old habits/cues no longer line up
            self.habits = {}
            self.loss_sum = {}
            self.compared_laps = 0
            self.last_tips = {}
            return True
        return False

    def _best_refs(self):
        out = {}
        for c in self.corners:
            best = None
            for lap in self.kept:
                if best is None or lap.seg(c) < best.seg(c):
                    best = lap
            out[c["n"]] = (best, best.metrics(c, self.step))
        return out

    def _ideal_time(self):
        if not self.pb or not self.corners:
            return None
        gain = 0.0
        for c in self.corners:
            best = min(lap.seg(c) for lap in self.kept)
            gain += self.pb.seg(c) - best
        return self.pb.lap_time - gain

    def _prune(self):
        holders = set()
        for c in self.corners:
            best = None
            for idx, lap in enumerate(self.kept):
                seg = lap.seg(c)
                if best is None or seg < best[1]:
                    best = (idx, seg)
            if best is not None:
                holders.add(best[0])
        self.kept = [lap for i, lap in enumerate(self.kept)
                     if i in holders or lap is self.pb]

    def _standalone(self, lap, brief=False):
        """Lap-level observations that don't need a reference."""
        out = []
        coast = 0.0
        for i in range(lap.n - 1):
            if lap.gas[i] < 0.1 and lap.brake[i] < 0.05 and lap.speed[i] > 30.0:
                coast += lap.t[i + 1] - lap.t[i]
        if not brief:
            flat = 0.0
            for i in range(lap.n - 1):
                if lap.gas[i] >= 0.95:
                    flat += lap.t[i + 1] - lap.t[i]
            if lap.lap_time > 0:
                out.append("Full throttle %d%% of the lap." % int(100 * flat / lap.lap_time))
        if coast > 1.0 and not brief:
            out.append("Coasting %.1f s this lap (no throttle or brake) - "
                       "that's free time to find." % coast)
        if lap.lock:
            where = self._corner_names(lap.lock)
            out.append("Wheel lockups%s - ease off the brake as you slow." % where)
        if lap.spin:
            where = self._corner_names(lap.spin)
            out.append("Wheelspin%s - smoother on the throttle." % where)
        return out

    def _corner_names(self, idxs):
        if not self.corners:
            return ""
        found = []
        for i in sorted(idxs):
            for c in self.corners:
                if c["app"] <= i <= c["e"]:
                    if c["n"] not in found:
                        found.append(c["n"])
                    break
        if not found:
            return ""
        return " in " + ", ".join("C%d" % k for k in found)

    # ----- session summary -----
    def summary_lines(self):
        out = []
        n_valid = len(self.lap_times)
        head = "Session: %d laps" % self.laps_done
        if self.session_best:
            head += ", best %s" % fmt_time(self.session_best)
        if self.pb:
            head += ", PB %s" % fmt_time(self.pb.lap_time)
        out.append(head)
        ideal = self._ideal_time()
        if ideal is not None and self.pb and ideal < self.pb.lap_time - 0.05:
            out.append("Ideal lap from your best corners: %s" % fmt_time(ideal))
        if n_valid >= 3:
            best = min(self.lap_times)
            near = [x for x in self.lap_times if x < best * 1.07]
            if len(near) >= 3:
                mean = sum(near) / len(near)
                sd = math.sqrt(sum((x - mean) ** 2 for x in near) / len(near))
                out.append("Consistency: laps vary by +/-%.2fs" % sd)
        if self.habits and self.compared_laps:
            out.append("Your biggest habits:")
            items = sorted(self.habits.items(), key=lambda kv: -kv[1])[:4]
            for (corner, kind), count in items:
                out.append(" - C%d: %s (%d of %d laps)" % (
                    corner, KIND_LABELS.get(kind, kind), count, self.compared_laps))
        if self.loss_sum and self.compared_laps:
            worst = sorted(self.loss_sum.items(), key=lambda kv: -kv[1])[:3]
            parts = ["C%d %.2fs" % (k, v / self.compared_laps) for k, v in worst if v > 0]
            if parts:
                out.append("Avg time lost per lap: " + ", ".join(parts))
        if len(out) == 1 and not self.pb:
            out.append("Drive a clean lap to set your reference.")
        return out


# --- pit-side viewer export ------------------------------------------------
#
# The viewer (viewer/index.html) is a plain web page opened from disk, so it
# can't read JSON files directly. Each data file is a tiny script instead:
#   dcLoad("lap", "<session id>", {...});
# which the page loads with <script> tags. Layout:
#   viewer/data/sessions.js          list of all sessions
#   viewer/data/<sid>/session.js     corners, lap list, summary
#   viewer/data/<sid>/lap_007.js     one lap's telemetry + coaching
#   viewer/data/<sid>/pb.js          your all-time PB (if loaded from disk)

def safe_name(s):
    out = []
    for ch in str(s):
        out.append(ch if (ch.isalnum() or ch in "-_.") else "_")
    return "".join(out)[:60] or "unknown"


def _r(vals, nd):
    if nd == 0:
        return [int(round(v)) for v in vals]
    return [round(v, nd) for v in vals]


def lap_payload(lap, number, lap_time, valid, status, label="", debrief=None,
                tips=None, pb=False):
    d = {"n": number, "time": round(lap_time, 3) if lap_time else 0,
         "valid": bool(valid), "status": status, "label": label, "pb": bool(pb),
         "debrief": list(debrief or []), "tips": list(tips or [])}
    if lap is not None:
        d["when"] = lap.when
        d["ch"] = {
            "t": _r(lap.t, 3), "v": _r(lap.speed, 1), "thr": _r(lap.gas, 2),
            "brk": _r(lap.brake, 2), "gear": list(lap.gear),
            "steer": _r(lap.steer, 1), "latg": _r(lap.latg, 2),
            "x": _r(lap.x, 1), "z": _r(lap.z, 1),
        }
        d["lock"] = sorted(lap.lock)
        d["spin"] = sorted(lap.spin)
    return d


class ViewerWriter(object):
    def __init__(self, viewer_dir, car, track, track_len=0.0, started=None, sid=None):
        self.root = os.path.join(viewer_dir, "data")
        self.car = car
        self.track = track
        self.started = started or time.strftime("%Y-%m-%d %H:%M")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.sid = sid or "%s_%s_%s" % (stamp, safe_name(car), safe_name(track))
        self.dir = os.path.join(self.root, self.sid)
        self.laps = []          # summaries for session.js
        self.pb_written = None  # lap time of the PB copy in pb.js

    def _write(self, path, kind, payload):
        if json is None:
            return
        if not os.path.isdir(os.path.dirname(path)):
            os.makedirs(os.path.dirname(path))
        body = json.dumps(payload, separators=(",", ":"))
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            f.write('dcLoad("%s",%s,%s);\n' % (kind, json.dumps(self.sid), body))
        if os.path.exists(path):
            os.remove(path)
        os.rename(tmp, path)

    def lap_done(self, coach):
        """Call after Coach.lap_completed(): writes the lap and the session."""
        rec = coach.last_record
        if rec is None:
            return
        fname = "lap_%03d.js" % rec["number"]
        payload = lap_payload(rec["lap"], rec["number"], rec["time"], rec["valid"],
                              rec["status"], debrief=rec["debrief"], tips=rec["tips"],
                              pb=rec["pb"])
        self._write(os.path.join(self.dir, fname), "lap", payload)
        self.laps.append({"n": rec["number"], "time": payload["time"],
                          "valid": payload["valid"], "status": rec["status"],
                          "file": fname, "data": rec["lap"] is not None,
                          "pb": rec["pb"]})
        self.write_session(coach)

    def write_session(self, coach):
        pb = None
        if coach.pb is not None:
            if coach.pb.from_file:
                if self.pb_written != coach.pb.lap_time:
                    label = "All-time PB" + (" (%s)" % coach.pb.when if coach.pb.when else "")
                    self._write(os.path.join(self.dir, "pb.js"), "lap",
                                lap_payload(coach.pb, 0, coach.pb.lap_time, True,
                                            "pb", label=label, pb=True))
                    self.pb_written = coach.pb.lap_time
                pb = {"file": "pb.js", "n": 0, "time": round(coach.pb.lap_time, 3)}
            else:
                pb = {"file": "lap_%03d.js" % coach.pb.number, "n": coach.pb.number,
                      "time": round(coach.pb.lap_time, 3)}
        ideal = coach._ideal_time()
        valid_times = [l["time"] for l in self.laps if l["valid"] and l["data"]]
        meta = {"id": self.sid, "car": self.car, "track": self.track,
                "started": self.started, "laps": len(self.laps),
                "best": min(valid_times) if valid_times else None}
        session = {"meta": meta, "version": VERSION,
                   "track_len": round(coach.track_len, 1), "n": coach.n,
                   "step": coach.step, "corners": coach.corners,
                   "laps": self.laps, "pb": pb,
                   "ideal": round(ideal, 3) if ideal else None,
                   "summary": coach.summary_lines()}
        self._write(os.path.join(self.dir, "session.js"), "session", session)
        try:
            with open(os.path.join(self.dir, "meta.json"), "w") as f:
                json.dump(meta, f)
        except Exception:
            pass
        self.write_index()

    def write_index(self):
        if json is None or not os.path.isdir(self.root):
            return
        metas = []
        for name in os.listdir(self.root):
            mp = os.path.join(self.root, name, "meta.json")
            if os.path.isfile(mp):
                try:
                    with open(mp) as f:
                        metas.append(json.load(f))
                except Exception:
                    pass
        metas.sort(key=lambda m: m.get("id", ""), reverse=True)
        path = os.path.join(self.root, "sessions.js")
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            f.write("dcLoad(\"sessions\",null,%s);\n" % json.dumps(metas[:200], separators=(",", ":")))
        if os.path.exists(path):
            os.remove(path)
        os.rename(tmp, path)

