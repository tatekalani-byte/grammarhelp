"""
End-to-end test of DriveCoach.py running against a fake `ac` module.

Feeds simulated frames exactly the way Assetto Corsa would call acUpdate():
an out lap, then flying laps, with the lap counter, lap timer and LastLap
behaving like the game (including a stale timer frame and a late LastLap).
"""

import importlib.util
import os
import shutil
import sys
import tempfile
import time as _time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP_SRC = os.path.join(ROOT, "apps", "python", "DriveCoach")
sys.path.insert(0, os.path.join(ROOT, "tools", "fake_ac"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import ac  # noqa: E402  (the fake)
import simulate as S  # noqa: E402

HZ = 60.0
RADIUS = 0.32


class FakeClock(object):
    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def strftime(self, fmt, *a):
        return _time.strftime(fmt, *a)


def load_app(app_dir):
    spec = importlib.util.spec_from_file_location("DriveCoach_under_test",
                                                  os.path.join(app_dir, "DriveCoach.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.APP_DIR = app_dir
    clock = FakeClock()
    mod.time = clock
    return mod, clock


class Recorder(object):
    """Keeps every text ever shown on each label."""

    def __init__(self):
        self.history = {}
        self._orig = ac.setText

        def set_text(c, text):
            self._orig(c, text)
            self.history.setdefault(c, []).append(text)
        ac.setText = set_text

    def close(self):
        ac.setText = self._orig


def run_laps(mod, clock, drivers, offset=0.01, out_lap=True):
    st = ac.STATE
    st.update(dict(Steer=0.0, LapInvalidated=0, TyreRadius=(RADIUS,) * 4,
                   BestLap=0, RPM=5000))
    lap_count = 0
    last_lap_ms = 0
    shown_last = 0
    pending_last = None
    stale_ms = None
    for i, driver in enumerate(drivers):
        samples, T = S.lap_samples(driver, line_offset=offset, hz=HZ, seed=i + 1)
        if i == 0 and out_lap:
            samples = [s for s in samples if s["x"] > 1800.0]
        for k, s in enumerate(samples):
            if pending_last is not None and k >= 3:
                shown_last, pending_last = pending_last, None
            v = s["speed"] / 3.6
            w = [v / RADIUS] * 4
            if s["lock"]:
                w[0] = 0.05 * v / RADIUS
            if s["spin"]:
                w[2] = w[3] = 1.5 * v / RADIUS
            st.update(dict(
                LapCount=lap_count,
                NormalizedSplinePosition=s["pos"],
                LapTime=stale_ms if (k == 0 and stale_ms is not None) else s["t_ms"],
                LastLap=shown_last,
                SpeedKMH=s["speed"], Gas=s["gas"], Brake=s["brake"],
                Gear=s["gear"] + 1, WheelAngularSpeed=tuple(w)))
            clock.now += 1.0 / HZ
            mod.acUpdate(1.0 / HZ)
        # cross the line: counter now, LastLap a few frames later,
        # and the lap timer lags by one frame
        lap_count += 1
        last_lap_ms = int(round(T * 1000)) if not (i == 0 and out_lap) else 99999
        pending_last = last_lap_ms
        stale_ms = samples[-1]["t_ms"]
    # a few frames into the next lap so the last lap gets finalised
    for j in range(20):
        st["LapCount"] = lap_count
        st["LapTime"] = stale_ms if j == 0 else int(j * 1000 / HZ)
        st["NormalizedSplinePosition"] = (offset + 0.0001 * j) % 1.0
        st["LastLap"] = pending_last if j >= 3 else shown_last
        clock.now += 1.0 / HZ
        mod.acUpdate(1.0 / HZ)


class AppLoopTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.app_dir = os.path.join(self.tmp, "apps", "python", "DriveCoach")
        shutil.copytree(APP_SRC, self.app_dir,
                        ignore=shutil.ignore_patterns("data", "reports", "__pycache__"))
        ac.reset()
        self.rec = Recorder()

    def tearDown(self):
        self.rec.close()
        shutil.rmtree(self.tmp)

    def label_lines(self, mod):
        return [ac.TEXT[lb] for lb in mod.S.lines if ac.TEXT[lb]]

    def test_full_session(self):
        mod, clock = load_app(self.app_dir)
        self.assertEqual(mod.acMain("1.16"), "DriveCoach")
        self.assertIn("No reference yet", " ".join(self.label_lines(mod)))

        base = S.default_driver()
        mistakes = S.default_driver()
        mistakes[2]["early_m"] = 30.0
        mistakes[4]["thr_delay_m"] = 35.0
        messy = S.default_driver()
        messy[5]["lock"] = True
        messy[2]["early_m"] = 30.0
        run_laps(mod, clock, [base, base, mistakes, messy])

        errors = [m for m in ac.LOG if "error" in m]
        self.assertEqual(errors, [])
        coach = mod.S.coach
        self.assertIsNotNone(coach.pb)
        self.assertEqual(len(coach.corners), len(S.CORNERS))

        # debrief on screen after lap 3 ("messy")
        shown = "\n".join(self.label_lines(mod))
        self.assertIn("Lap 4", shown)  # out lap counts as lap 1, like in AC
        self.assertIn("C3", shown)
        self.assertIn("Wheel lockups in C6", shown)

        # live cue for C3 appeared during the lap after the mistake lap
        live = self.rec.history[mod.S.labels["live"]]
        self.assertTrue(any(t.startswith("C3: brake") for t in live), set(live))
        self.assertTrue(any(t.startswith("C5: full throttle") for t in live), set(live))
        self.assertTrue(any(t == "LOCKUP - front-left" for t in live), set(live))

        # delta label showed real numbers, not just "no ref"
        deltas = self.rec.history[mod.S.labels["delta"]]
        self.assertTrue(any(d.startswith("+") for d in deltas))
        self.assertEqual(deltas[0], "out lap")

        # PB saved, report written
        data = os.listdir(os.path.join(self.app_dir, "data"))
        self.assertEqual(data, ["test_car__test_track.json"])
        reports = os.listdir(os.path.join(self.app_dir, "reports"))
        self.assertEqual(len(reports), 1)
        with open(os.path.join(self.app_dir, "reports", reports[0])) as f:
            report = f.read()
        self.assertIn("Lap 1", report)       # out lap noted, not analysed
        self.assertIn("Not analysed", report)
        self.assertIn("reference set", report)
        self.assertIn("1. C3", report)

        # buttons
        ac.LISTENERS[mod.S.buttons["view"]](0, 0)
        self.assertEqual(ac.TEXT[mod.S.labels["head"]], "SESSION")
        self.assertIn("Session:", self.label_lines(mod)[0])
        ac.LISTENERS[mod.S.buttons["view"]](0, 0)
        self.assertEqual(ac.TEXT[mod.S.labels["head"]], "LAST LAP")
        ac.LISTENERS[mod.S.buttons["compact"]](0, 0)
        self.assertEqual(ac.SIZES[mod.S.window], (mod.WIDTH, mod.COMPACT_H))
        ac.LISTENERS[mod.S.buttons["compact"]](0, 0)
        self.assertEqual(ac.SIZES[mod.S.window], (mod.WIDTH, mod.FULL_H))

        mod.acShutdown()
        with open(os.path.join(self.app_dir, "reports", reports[0])) as f:
            self.assertIn("Your biggest habits", f.read())

        # next time the game starts, the PB is loaded and used straight away
        ac.reset()
        mod2, clock2 = load_app(self.app_dir)
        mod2.acMain("1.16")
        self.assertIn("Loaded your PB", " ".join(self.label_lines(mod2)))
        run_laps(mod2, clock2, [base, mistakes])
        self.assertIn(3, mod2.S.coach.last_tips)

        # reset needs two clicks
        reset = ac.LISTENERS[mod2.S.buttons["reset"]]
        reset(0, 0)
        self.assertIsNotNone(mod2.S.coach.pb)
        self.assertEqual(ac.TEXT[mod2.S.buttons["reset"]], "Sure?")
        reset(0, 0)
        self.assertIsNone(mod2.S.coach.pb)
        self.assertEqual(os.listdir(os.path.join(self.app_dir, "data")), [])

    def test_restart_session_mid_lap_discards_partial_lap(self):
        mod, clock = load_app(self.app_dir)
        mod.acMain("1.16")
        run_laps(mod, clock, [S.default_driver(), S.default_driver()])
        before = mod.S.coach.laps_done
        # session restart: lap counter back to 0
        ac.STATE["LapCount"] = 0
        ac.STATE["LapTime"] = 0
        clock.now += 1
        mod.acUpdate(1.0 / HZ)
        self.assertEqual(mod.S.coach.laps_done, before)
        self.assertEqual([m for m in ac.LOG if "error" in m], [])

    def test_missing_wheel_data_does_not_crash(self):
        mod, clock = load_app(self.app_dir)
        mod.acMain("1.16")
        ac.STATE.clear()  # every getCarState call now fails
        for _ in range(10):
            clock.now += 0.2
            mod.acUpdate(0.016)
        self.assertEqual([m for m in ac.LOG if "error" in m], [])


if __name__ == "__main__":
    unittest.main()
