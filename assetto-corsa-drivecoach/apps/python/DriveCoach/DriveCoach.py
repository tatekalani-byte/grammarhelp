# -*- coding: utf-8 -*-
"""
DriveCoach - a driving coach app for Assetto Corsa.

Shows a live delta to your personal best, a short tip as you approach each
corner (based on what you did there last lap), lockup / wheelspin alerts, and
a plain-English debrief after every lap telling you where you lost time and
what to try next.

This file is the in-game glue: it reads telemetry and draws the window. All
analysis lives in drivecoach_engine.py.
"""

import os
import sys
import time

APP_NAME = "DriveCoach"
try:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
except NameError:
    APP_DIR = os.path.join(os.getcwd(), "apps", "python", APP_NAME)
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import ac
import acsys

import drivecoach_engine as engine

# --- layout ----------------------------------------------------------------
WIDTH = 500
LINE_H = 17
MAX_LINES = 16
WRAP = 64
TOP_H = 112
FULL_H = TOP_H + MAX_LINES * LINE_H + 12
COMPACT_H = 100
UI_INTERVAL = 0.1        # seconds between label refreshes
ALERT_TIME = 1.3
FINALIZE_FRAMES = 8      # wait a few frames after the line for LastLap to settle

WHITE = (1.0, 1.0, 1.0, 1.0)
GREY = (0.7, 0.7, 0.7, 1.0)
GREEN = (0.35, 1.0, 0.45, 1.0)
RED = (1.0, 0.35, 0.3, 1.0)
YELLOW = (1.0, 0.85, 0.25, 1.0)
ORANGE = (1.0, 0.6, 0.2, 1.0)
CYAN = (0.45, 0.85, 1.0, 1.0)


def _cs(name):
    return getattr(acsys.CS, name, None)


CS_LAPCOUNT = _cs("LapCount")
CS_POS = _cs("NormalizedSplinePosition")
CS_LAPTIME = _cs("LapTime")
CS_LASTLAP = _cs("LastLap")
CS_SPEED = _cs("SpeedKMH")
CS_GAS = _cs("Gas")
CS_BRAKE = _cs("Brake")
CS_GEAR = _cs("Gear")
CS_STEER = _cs("Steer")
CS_INVALID = _cs("LapInvalidated")
CS_WHEEL_W = _cs("WheelAngularSpeed")
CS_TYRE_R = _cs("TyreRadius")
CS_WORLD = _cs("WorldPosition")
CS_ACCG = _cs("AccG")


def car_state(cs, default=0.0):
    if cs is None:
        return default
    try:
        return ac.getCarState(0, cs)
    except Exception:
        return default


def car_state4(cs):
    """Per-wheel values come back as a 4-tuple (FL, FR, RL, RR)."""
    if cs is None:
        return None
    try:
        v = ac.getCarState(0, cs)
        if isinstance(v, (tuple, list)) and len(v) >= 4:
            return [float(x) for x in v[:4]]
    except Exception:
        pass
    try:
        return [float(ac.getCarState(0, cs, w)) for w in range(4)]
    except Exception:
        return None


def safe_name(s):
    out = []
    for ch in str(s):
        out.append(ch if (ch.isalnum() or ch in "-_.") else "_")
    return "".join(out)[:60] or "unknown"


# --- lockup / wheelspin detection --------------------------------------------

class SlipWatch(object):
    """Compares each wheel's rotation speed with the car's speed.

    Effective rolling radius is learned while cruising, so it works for any
    car without needing tyre data.
    """

    def __init__(self):
        self.radius = [0.0, 0.0, 0.0, 0.0]
        self.samples = [0, 0, 0, 0]
        self.lock_frames = 0
        self.spin_frames = 0
        self.disabled = CS_WHEEL_W is None
        self.fallback = None

    def _fallback_radius(self):
        if self.fallback is None:
            r = car_state4(CS_TYRE_R)
            self.fallback = r if r and min(r) > 0.1 else False
        return self.fallback

    def update(self, v_kmh, gas, brake, steer):
        """Returns (locked_wheel_index or None, wheelspin bool)."""
        if self.disabled:
            return None, False
        w = car_state4(CS_WHEEL_W)
        if w is None:
            self.disabled = True
            return None, False
        v = v_kmh / 3.6
        if v > 11.0 and gas < 0.4 and brake < 0.02 and abs(steer) < 30:
            for i in range(4):
                om = abs(w[i])
                if om > 1.0:
                    r = v / om
                    if 0.15 < r < 0.7:
                        if self.samples[i] == 0:
                            self.radius[i] = r
                        else:
                            self.radius[i] += (r - self.radius[i]) * 0.02
                        self.samples[i] += 1
        if min(self.samples) >= 30:
            radius = self.radius
        else:
            radius = self._fallback_radius()
            if not radius:
                return None, False
        if v < 4.0:
            self.lock_frames = self.spin_frames = 0
            return None, False
        ratios = [(abs(w[i]) * radius[i] - v) / v for i in range(4)]
        locked = None
        if brake > 0.2 and v_kmh > 30.0:
            worst = min(range(4), key=lambda i: ratios[i])
            if ratios[worst] < engine.LOCK_LIMIT:
                self.lock_frames += 1
                if self.lock_frames >= 3:
                    locked = worst
            else:
                self.lock_frames = 0
        else:
            self.lock_frames = 0
        spin = False
        if gas > 0.3 and v_kmh > 15.0 and max(ratios) > engine.SPIN_LIMIT:
            self.spin_frames += 1
            spin = self.spin_frames >= 3
        else:
            self.spin_frames = 0
        return locked, spin


# --- voice coach -------------------------------------------------------------

class Voice(object):
    """Speaks cues through Windows' built-in speech engine.

    One hidden PowerShell process is started and kept open; each line written
    to it is spoken straight away (cutting off whatever it was saying), so a
    cue costs nothing but a short pipe write. If anything about it fails the
    voice just switches itself off.
    """

    SCRIPT = ("$ErrorActionPreference='SilentlyContinue';"
              "Add-Type -AssemblyName System.Speech;"
              "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
              "$s.Rate=1;"
              "while($true){$l=[Console]::In.ReadLine();"
              "if($l -eq $null){break};"
              "if($l.Length -gt 0){$s.SpeakAsyncCancelAll();[void]$s.SpeakAsync($l)}}")
    popen = None   # tests swap in a fake

    def __init__(self):
        self.proc = None
        self.failed = False

    def _exe(self):
        root = os.environ.get("SystemRoot", "C:\\Windows")
        full = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        return full if os.path.isfile(full) else "powershell"

    def _start(self):
        import base64
        import subprocess
        popen = Voice.popen or subprocess.Popen
        enc = base64.b64encode(self.SCRIPT.encode("utf-16-le")).decode("ascii")
        kw = {}
        if os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= 1          # STARTF_USESHOWWINDOW
            si.wShowWindow = 0       # SW_HIDE
            kw = {"startupinfo": si, "creationflags": 0x08000000}  # CREATE_NO_WINDOW
        self.proc = popen([self._exe(), "-NoProfile", "-NonInteractive",
                           "-WindowStyle", "Hidden", "-EncodedCommand", enc],
                          stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, **kw)

    def say(self, text):
        if self.failed or not text:
            return False
        try:
            if self.proc is None:
                self._start()
            line = text.replace("\n", " ").replace("\r", " ")
            self.proc.stdin.write((line + "\r\n").encode("ascii", "replace"))
            self.proc.stdin.flush()
            return True
        except Exception as e:
            self.failed = True
            self.proc = None
            log("voice disabled: %r" % (e,))
            return False

    def close(self):
        if self.proc is not None:
            try:
                self.proc.stdin.close()
            except Exception:
                pass
            self.proc = None


# --- app state ---------------------------------------------------------------

class App(object):
    def __init__(self):
        self.window = None
        self.labels = {}
        self.lines = []
        self.buttons = {}
        self.view = "lap"          # "lap" or "session"
        self.compact = False
        self.reset_armed_until = 0.0

        self.coach = None
        self.raw = engine.RawLap()
        self.pending = None        # (raw, frames_left, lap_number)
        self.lap_count = None
        self.last_ui = 0.0
        self.alert_text = ""
        self.alert_color = RED
        self.alert_until = 0.0
        self.slip = SlipWatch()
        self.report_path = None
        self.error_logged = False
        self.car = ""
        self.track = ""
        self.writer = None
        self.voice = Voice()
        self.voice_on = True
        self.spoken = set()        # corners already called out this lap
        self.settings_path = os.path.join(APP_DIR, "settings.json")


S = App()


def log(msg):
    try:
        ac.log("[%s] %s" % (APP_NAME, msg))
    except Exception:
        pass


def _label(text, x, y, size, color, align="left"):
    lb = ac.addLabel(S.window, text)
    ac.setPosition(lb, x, y)
    ac.setFontSize(lb, size)
    ac.setFontColor(lb, color[0], color[1], color[2], color[3])
    try:
        ac.setFontAlignment(lb, align)
    except Exception:
        pass
    return lb


def _button(text, x, y, w, h, handler):
    b = ac.addButton(S.window, text)
    ac.setPosition(b, x, y)
    ac.setSize(b, w, h)
    ac.setFontSize(b, 12)
    ac.addOnClickedListener(b, handler)
    return b


def set_text(lb, text, color=None):
    ac.setText(lb, text)
    if color is not None:
        ac.setFontColor(lb, color[0], color[1], color[2], color[3])


# --- AC entry points ---------------------------------------------------------

def acMain(ac_version):
    S.window = ac.newApp(APP_NAME)
    ac.setTitle(S.window, "")
    ac.setSize(S.window, WIDTH, FULL_H)
    ac.setBackgroundOpacity(S.window, 0.6)
    ac.drawBorder(S.window, 0)
    try:
        ac.setIconPosition(S.window, 0, -10000)
    except Exception:
        pass

    S.labels["title"] = _label("DriveCoach v" + engine.VERSION, 10, 4, 12, GREY)
    S.labels["delta"] = _label("--", 10, 22, 30, WHITE)
    S.labels["lap"] = _label("", 160, 30, 15, WHITE)
    S.labels["live"] = _label("", 10, 64, 18, YELLOW)
    S.labels["head"] = _label("", 10, 92, 13, CYAN)
    for i in range(MAX_LINES):
        S.lines.append(_label("", 10, TOP_H + i * LINE_H, 13, WHITE))

    load_settings()
    bx = WIDTH - 5 * 72
    S.buttons["analyse"] = _button("Analyse", bx, 6, 68, 22, on_analyse)
    S.buttons["voice"] = _button("Voice on" if S.voice_on else "Voice off",
                                 bx + 72, 6, 68, 22, on_voice)
    S.buttons["view"] = _button("Session", bx + 144, 6, 68, 22, on_view)
    S.buttons["compact"] = _button("Compact", bx + 216, 6, 68, 22, on_compact)
    S.buttons["reset"] = _button("Reset PB", bx + 288, 6, 68, 22, on_reset)

    try:
        S.car = ac.getCarName(0)
        track = ac.getTrackName(0)
        layout = ""
        try:
            layout = ac.getTrackConfiguration(0)
        except Exception:
            pass
        S.track = track + ("-" + layout if layout else "")
        try:
            track_len = float(ac.getTrackLength(0))
        except Exception:
            track_len = 0.0
        data_dir = os.path.join(APP_DIR, "data")
        save = os.path.join(data_dir, "%s__%s.json" % (safe_name(S.car), safe_name(S.track)))
        S.coach = engine.Coach(track_len, save)
        S.writer = engine.ViewerWriter(os.path.join(APP_DIR, "viewer"), S.car,
                                       S.track, track_len)
        if S.coach.load():
            show_lines(["Loaded your PB %s for this car/track (%d corners)." % (
                engine.fmt_time(S.coach.pb.lap_time), len(S.coach.corners)),
                "Drive - I'll coach you corner by corner."])
        else:
            show_lines(["No reference yet for this car/track.",
                        "Drive a clean lap and it becomes your reference.",
                        "After that you get tips every lap."])
        reports = os.path.join(APP_DIR, "reports")
        if not os.path.isdir(reports):
            os.makedirs(reports)
        S.report_path = os.path.join(reports, "%s_%s_%s.txt" % (
            time.strftime("%Y-%m-%d_%H%M"), safe_name(S.car), safe_name(S.track)))
    except Exception as e:
        log("init error: %r" % (e,))
        if S.coach is None:
            S.coach = engine.Coach(0.0, None)
    if S.compact:
        S.compact = False
        on_compact()
    return APP_NAME


def acUpdate(deltaT):
    try:
        _update(deltaT)
    except Exception:
        if not S.error_logged:
            S.error_logged = True
            try:
                import traceback
                log("update error:\n" + traceback.format_exc())
            except Exception:
                log("update error")


def acShutdown():
    try:
        if S.coach and S.coach.dirty:
            S.coach.save()
        if S.coach and S.coach.laps_done:
            write_report(["", "=" * 40] + S.coach.summary_lines())
            if S.writer:
                S.writer.write_session(S.coach)
    except Exception as e:
        log("shutdown error: %r" % (e,))
    S.voice.close()


# --- per-frame logic ---------------------------------------------------------

def _update(dt):
    now = time.time()
    lap_count = int(car_state(CS_LAPCOUNT, 0))
    pos = float(car_state(CS_POS, 0.0))
    lap_ms = float(car_state(CS_LAPTIME, 0.0))
    speed = float(car_state(CS_SPEED, 0.0))
    gas = float(car_state(CS_GAS, 0.0))
    brake = float(car_state(CS_BRAKE, 0.0))
    gear = int(car_state(CS_GEAR, 1)) - 1   # AC: 0 = reverse, 1 = neutral, 2 = 1st
    steer = float(car_state(CS_STEER, 0.0))
    wx = wz = latg = 0.0
    wp = car_state(CS_WORLD, None)
    if isinstance(wp, (tuple, list)) and len(wp) >= 3:
        wx, wz = float(wp[0]), float(wp[2])
    g = car_state(CS_ACCG, None)
    if isinstance(g, (tuple, list)) and len(g) >= 1:
        latg = float(g[0])

    # lap boundaries
    if S.lap_count is None:
        S.lap_count = lap_count
    elif lap_count != S.lap_count:
        if lap_count == S.lap_count + 1:
            S.pending = (S.raw, FINALIZE_FRAMES, lap_count)
        S.raw = engine.RawLap()
        S.lap_count = lap_count
        S.spoken = set()

    if S.pending is not None:
        raw, left, num = S.pending
        if left <= 0:
            S.pending = None
            finish_lap(raw, num)
        else:
            S.pending = (raw, left - 1, num)

    locked, spin = S.slip.update(speed, gas, brake, steer)
    if locked is not None:
        alert("LOCKUP - %s" % engine.WHEEL_NAMES[locked], RED)
    elif spin:
        alert("WHEELSPIN", ORANGE)

    S.raw.add(pos, lap_ms / 1000.0, speed, gas, brake, gear,
              locked is not None, spin, wx, wz, steer, latg)
    if S.voice_on and S.coach is not None:
        tip = S.coach.live_tip(pos)
        if tip is not None and tip.corner not in S.spoken:
            S.spoken.add(tip.corner)
            S.voice.say(tip.say)
    try:
        if ac.isCarInPitline(0) or ac.isCarInPit(0):
            S.raw.in_pit = True
    except Exception:
        pass
    if int(car_state(CS_INVALID, 0)):
        S.raw.invalid = True

    if now - S.last_ui >= UI_INTERVAL:
        S.last_ui = now
        refresh_live(pos, lap_ms / 1000.0, now)


def finish_lap(raw, lap_number):
    last_ms = float(car_state(CS_LASTLAP, 0.0))
    est = raw.t[-1] if len(raw) else 0.0
    lap_time = last_ms / 1000.0
    if lap_time <= 0 or (est > 0 and abs(lap_time - est) > 2.0):
        lap_time = est
    pb_before = S.coach.pb.lap_time if S.coach.pb else None
    lines = S.coach.lap_completed(raw, lap_time, lap_number)
    rec = S.coach.last_record or {}
    if S.voice_on and rec.get("lap") is not None:
        status = rec.get("status")
        if status == "reference":
            S.voice.say(engine.lap_speech(lap_time, reference=True))
        elif status in ("compared", "invalid"):
            delta = lap_time - pb_before if pb_before else None
            S.voice.say(engine.lap_speech(lap_time, delta,
                                          is_pb=rec.get("pb") and status == "compared"))
    if S.writer:
        try:
            S.writer.lap_done(S.coach)
        except Exception as e:
            log("viewer export error: %r" % (e,))
    if S.coach.dirty:
        try:
            S.coach.save()
        except Exception as e:
            log("save error: %r" % (e,))
    write_report([""] + lines)
    if S.view == "lap":
        show_lines(lines)
    else:
        show_lines(S.coach.summary_lines())


def alert(text, color):
    S.alert_text = text
    S.alert_color = color
    S.alert_until = time.time() + ALERT_TIME


def refresh_live(pos, t_s, now):
    coach = S.coach
    d = coach.live_delta(pos, t_s) if coach else None
    r = S.raw
    if r.in_pit:
        set_text(S.labels["delta"], "pit", GREY)
    elif len(r) and 0.05 < r.pos[0] < 0.95:
        set_text(S.labels["delta"], "out lap", GREY)   # joined mid-lap
    elif d is None:
        set_text(S.labels["delta"], "no ref", GREY)
    else:
        set_text(S.labels["delta"], engine.fmt_delta(d), GREEN if d <= 0 else RED)
    lap_txt = "Lap %d   %s" % (S.lap_count + 1 if S.lap_count is not None else 1,
                               engine.fmt_time(t_s))
    if coach and coach.pb:
        lap_txt += "   PB %s" % engine.fmt_time(coach.pb.lap_time)
    set_text(S.labels["lap"], lap_txt)

    if S.reset_armed_until and now > S.reset_armed_until:
        S.reset_armed_until = 0.0
        ac.setText(S.buttons["reset"], "Reset PB")

    if now < S.alert_until:
        set_text(S.labels["live"], S.alert_text, S.alert_color)
    else:
        cue = coach.live_cue(pos) if coach else None
        set_text(S.labels["live"], cue or "", YELLOW)


def show_lines(lines):
    if S.view == "lap":
        set_text(S.labels["head"], "LAST LAP")
    else:
        set_text(S.labels["head"], "SESSION")
    out = []
    for line in lines:
        indent = "   " if line.startswith("   ") else ""
        wrapped = engine.wrap(line.strip(), WRAP - len(indent))
        for k, w in enumerate(wrapped):
            if k == 0:
                out.append((indent + w, line))
            else:
                out.append(("   " + indent + w, line))
    for i, lb in enumerate(S.lines):
        if i < len(out):
            text, src = out[i]
            if i == MAX_LINES - 1 and len(out) > MAX_LINES:
                text = "   ... (full debrief in the reports folder)"
            set_text(lb, text, _line_color(src))
        else:
            set_text(lb, "")


def _line_color(src):
    s = src.strip()
    if "NEW PB" in s or s.startswith("Best ever") or s.startswith("Matched"):
        return GREEN
    if s.startswith("->"):
        return YELLOW
    if s.startswith("Lap ") or s.startswith("Session"):
        return WHITE
    if "lockup" in s.lower() or "invalid" in s.lower():
        return ORANGE
    return (0.92, 0.92, 0.92, 1.0)


def write_report(lines):
    if not S.report_path:
        return
    try:
        new = not os.path.exists(S.report_path)
        with open(S.report_path, "a") as f:
            if new:
                f.write("DriveCoach report - %s @ %s - %s\n" % (
                    S.car, S.track, time.strftime("%Y-%m-%d %H:%M")))
            for line in lines:
                f.write(line + "\n")
    except Exception as e:
        log("report error: %r" % (e,))


# --- buttons -----------------------------------------------------------------

def on_view(*args):
    if S.view == "lap":
        S.view = "session"
        ac.setText(S.buttons["view"], "Last lap")
        show_lines(S.coach.summary_lines())
    else:
        S.view = "lap"
        ac.setText(S.buttons["view"], "Session")
        show_lines(S.coach.last_debrief or ["No laps analysed yet."])


def load_settings():
    try:
        import json
        with open(S.settings_path) as f:
            d = json.load(f)
        S.voice_on = bool(d.get("voice", True))
        S.compact = bool(d.get("compact", False))
    except Exception:
        pass


def save_settings():
    try:
        import json
        with open(S.settings_path, "w") as f:
            json.dump({"voice": S.voice_on, "compact": S.compact}, f)
    except Exception as e:
        log("settings error: %r" % (e,))


def viewer_path():
    return os.path.join(APP_DIR, "viewer", "index.html")


def on_analyse(*args):
    path = viewer_path()
    try:
        if S.writer and S.coach and S.coach.laps_done:
            S.writer.write_session(S.coach)
        os.startfile(path)
        show_lines(["Opened your laps in the browser (DriveCoach analysis).",
                    "Click a corner on the map for advice, or press",
                    "'Talk me through' to hear the lap.",
                    "Refresh the page after more laps."])
    except Exception as e:
        log("open viewer: %r" % (e,))
        show_lines(["Couldn't open the browser automatically. Open this file:",
                    path])


def on_voice(*args):
    S.voice_on = not S.voice_on
    if S.voice_on:
        S.voice.failed = False
        ok = S.voice.say("Voice coach on.")
        ac.setText(S.buttons["voice"], "Voice on" if ok else "No voice")
        if not ok:
            S.voice_on = False
    else:
        ac.setText(S.buttons["voice"], "Voice off")
    save_settings()


def on_compact(*args):
    S.compact = not S.compact
    save_settings()
    ac.setSize(S.window, WIDTH, COMPACT_H if S.compact else FULL_H)
    ac.setText(S.buttons["compact"], "Full" if S.compact else "Compact")
    vis = 0 if S.compact else 1
    ac.setVisible(S.labels["head"], vis)
    for lb in S.lines:
        ac.setVisible(lb, vis)


def on_reset(*args):
    now = time.time()
    if now < S.reset_armed_until:
        S.reset_armed_until = 0.0
        S.coach.reset_reference()
        ac.setText(S.buttons["reset"], "Reset PB")
        show_lines(["Reference cleared for this car/track.",
                    "Your next clean lap becomes the new reference."])
    else:
        S.reset_armed_until = now + 3.0
        ac.setText(S.buttons["reset"], "Sure?")
