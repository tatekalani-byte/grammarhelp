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

VERSION = "1.0"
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
        self.in_pit = False
        self.invalid = False
        self.broken = False

    def _clear(self):
        for lst in (self.pos, self.t, self.speed, self.gas, self.brake,
                    self.gear, self.lock, self.spin):
            del lst[:]

    def add(self, pos, t, speed, gas, brake, gear, lock=False, spin=False):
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
        peaks.append(_argmax(v, minima[k], minima[k + 1]))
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
    def __init__(self, corner, kind, score, what, fix, short):
        self.corner = corner
        self.kind = kind
        self.score = score
        self.what = what
        self.fix = fix
        self.short = short
        self.loss = 0.0


KIND_LABELS = {
    "lockup": "locking wheels under braking",
    "brake_early": "braking too early",
    "overcooked": "braking too late / overshooting",
    "soft_brake": "not braking hard enough at first",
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
    tips = []

    def add(kind, score, what, fix, short):
        tips.append(Tip(num, kind, score, what, fix, short))

    if cur["locks"] > ref["locks"]:
        add("lockup", 2.5,
            "Locked a wheel braking for %s." % C,
            "Hit the brake hard at the start, then ease off as you slow - "
            "don't keep full pressure all the way in.",
            "%s: ease off the brake, lockup" % C)

    cb, rb = cur["brake_start"], ref["brake_start"]
    dv = cur["vmin"] - ref["vmin"]
    if cb is not None and rb is not None:
        d = (cb - rb) * step  # negative = braked earlier
        if d <= -8.0:
            move = round5(-d * 0.7)
            add("brake_early", -d / 10.0,
                "Braked %d m earlier than your best into %s." % (int(-d), C),
                "Move your braking point about %d m later." % move,
                "%s: brake ~%d m later" % (C, move))
        elif d >= 8.0 and dv <= -2.0:
            add("overcooked", d / 10.0 + 0.5,
                "Braked %d m later than your best into %s but were %d km/h "
                "slower at the apex - you overdid the entry." % (int(d), C, int(-dv)),
                "Go back to your old braking marker and focus on a clean, "
                "fast exit.",
                "%s: brake earlier, nail the exit" % C)
        if (cur["peak_brake"] < ref["peak_brake"] - 0.15 and
                cur["peak_brake"] < 0.85):
            add("soft_brake", (ref["peak_brake"] - cur["peak_brake"]) * 4.0,
                "Only %d%% brake into %s vs %d%% on your best." % (
                    int(cur["peak_brake"] * 100), C, int(ref["peak_brake"] * 100)),
                "Brake harder right at the start of the zone, then bleed it "
                "off as you turn in.",
                "%s: hit the brakes harder" % C)
    elif cb is not None and rb is None:
        add("brake_early", 1.5,
            "You braked for %s, but on your best lap you didn't need to." % C,
            "Try just a lift (or a lighter dab) - the car can carry more speed.",
            "%s: just lift, no brake" % C)
    elif cur["lift_start"] is not None and ref["lift_start"] is not None:
        d = (cur["lift_start"] - ref["lift_start"]) * step
        if d <= -10.0:
            add("lift_early", -d / 12.0,
                "Lifted %d m earlier than your best for %s." % (int(-d), C),
                "Stay flat a little longer before lifting.",
                "%s: lift later" % C)

    if dv <= -3.0:
        add("apex_slow", -dv / 3.0,
            "%d km/h slower through the apex of %s (%d vs %d)." % (
                int(round(-dv)), C, int(cur["vmin"]), int(ref["vmin"])),
            "Release the brake a bit earlier and let the car roll into "
            "the corner - trust the grip.",
            "%s: carry +%d km/h to apex" % (C, int(round(-dv))))

    ct, rt = cur["thr"], ref["thr"]
    if ct is not None and rt is not None:
        d = (ct - rt) * step
        if d >= 12.0:
            add("throttle_late", d / 15.0,
                "Got to full throttle %d m later than your best out of %s." % (int(d), C),
                "Start squeezing the power on earlier, as soon as the car "
                "is pointed at the exit.",
                "%s: full throttle earlier" % C)
    elif ct is None and rt is not None:
        add("no_full_throttle", 1.5,
            "Never got to full throttle on the exit of %s." % C,
            "Commit to the exit - get the wheel straighter so you can "
            "go flat sooner.",
            "%s: commit to full throttle" % C)

    apex_shift = (cur["min_i"] - ref["min_i"]) * step
    dexit = cur["v_exit"] - ref["v_exit"]
    if apex_shift <= -15.0 and dexit <= -2.0:
        add("early_apex", 1.2,
            "Your slowest point in %s came %d m earlier than on your best "
            "lap - usually a sign of turning in too early." % (C, int(-apex_shift)),
            "Turn in a touch later so you can straighten the wheel and get "
            "on the power sooner.",
            "%s: turn in later" % C)

    extra = cur["coast"] - ref["coast"]
    if extra >= 0.25:
        add("coasting", extra / 0.25,
            "Coasted %.1f s with no pedals through %s." % (cur["coast"], C),
            "Either stay on the brake a little longer into the corner "
            "(trail braking) or get back on the gas sooner.",
            "%s: less coasting" % C)

    if cur["spins"] > ref["spins"]:
        add("wheelspin", 1.5,
            "Wheelspin on the exit of %s." % C,
            "Squeeze the throttle instead of stabbing it, and wait until "
            "the wheel is a little straighter.",
            "%s: smooth throttle, wheelspin" % C)

    if cur["gear"] > ref["gear"] and (dexit <= -2.0 or dv <= -2.0):
        add("gear_high", 1.3,
            "Took %s in gear %d vs gear %d on your best lap." % (
                C, cur["gear"], ref["gear"]),
            "Try one more downshift for better drive out of the corner.",
            "%s: one gear lower (%d)" % (C, ref["gear"]))

    if dexit <= -4.0:
        add("exit_slow", -dexit / 5.0,
            "Exit speed %d km/h down on %s - that costs time all the way "
            "down the next straight." % (int(round(-dexit)), C),
            "Prioritise the exit over the entry here.",
            "%s: focus on exit speed" % C)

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
            "%s: check your line" % C)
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
                return tip.short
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
        """Analyse a finished lap. Returns a list of debrief lines."""
        self.laps_done += 1
        if not self.track_len:
            est = estimate_track_length(raw)
            if est < 300:
                return self._set_debrief(["Lap %d: couldn't work out the track "
                                          "length yet." % lap_number])
            self.track_len = est
            self.n = grid_points(est)
            self.step = est / (self.n - 1)

        head = "Lap %d  %s" % (lap_number, fmt_time(lap_time))
        if raw.in_pit:
            return self._set_debrief([head, "Pit lap - not analysed."])
        lap, why = build_lap(raw, lap_time, self.track_len, self.n)
        if lap is None:
            return self._set_debrief([head, "Not analysed: %s." % why])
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
                     "to set your reference."] + self._standalone(lap))
            self._adopt_reference(lap)
            lines.append(head + "  - reference set")
            lines.append("Found %d corners (C1-C%d). From next lap I'll "
                         "compare every corner to your best." % (
                             len(self.corners), len(self.corners)))
            lines.extend(self._standalone(lap))
            self.last_tips = {}
            self.dirty = True
            return self._set_debrief(lines)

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
        return self._set_debrief(lines)

    def _set_debrief(self, lines):
        self.last_debrief = lines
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
