"""Tests for the DriveCoach analysis engine using simulated laps."""

import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "apps", "python", "DriveCoach"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import drivecoach_engine as E  # noqa: E402
import simulate as S  # noqa: E402


def raw_from(samples, invalid=False, pit=False):
    r = E.RawLap()
    for s in samples:
        r.add(s["pos"], s["t_ms"] / 1000.0, s["speed"], s["gas"], s["brake"],
              s["gear"], s["lock"], s["spin"], s["wx"], s["wz"], s["steer"],
              s["latg"])
    r.invalid = invalid
    r.in_pit = pit
    return r


def drive(coach, driver, number, offset=0.01, seed=1, **kw):
    samples, T = S.lap_samples(driver, line_offset=offset, seed=seed)
    return coach.lap_completed(raw_from(samples, **kw), T, number), T


def with_reference(offset=0.01):
    coach = E.Coach(S.TRACK_LEN)
    drive(coach, S.default_driver(), 1, offset=offset)
    return coach


class ReferenceTests(unittest.TestCase):
    def test_first_lap_sets_reference_and_finds_all_corners(self):
        coach = E.Coach(S.TRACK_LEN)
        lines, T = drive(coach, S.default_driver(), 1)
        self.assertIn("reference set", lines[0])
        self.assertEqual(len(coach.corners), len(S.CORNERS))
        self.assertAlmostEqual(coach.pb.lap_time, T, places=3)
        # each detected apex sits within 15 m of a real one (spline offset 1%)
        for c, real in zip(coach.corners, S.CORNERS):
            apex_m = (c["a"] * coach.step - 0.01 * S.TRACK_LEN) % S.TRACK_LEN
            self.assertLess(abs(apex_m - real[0]), 15.0, (c, real))

    def test_identical_lap_gets_no_tips(self):
        coach = with_reference()
        lines, _ = drive(coach, S.default_driver(), 2, seed=7)
        self.assertEqual(coach.last_tips, {})
        self.assertFalse(any(l.startswith("1.") for l in lines), lines)

    def test_corners_stable_for_any_timing_line_offset(self):
        for off in (0.0, 0.003, 0.02, 0.98, 0.997):
            coach = with_reference(offset=off)
            self.assertEqual(len(coach.corners), len(S.CORNERS), off)
            # grid time across the lap matches the lap time
            span = coach.pb.t[-1] - coach.pb.t[0]
            self.assertLess(abs(span - coach.pb.lap_time), 0.05, off)

    def test_speed_noise_does_not_create_fake_corners(self):
        coach = E.Coach(S.TRACK_LEN)
        samples, T = S.lap_samples(S.default_driver(), line_offset=0.01, noise=1.0)
        coach.lap_completed(raw_from(samples), T, 1)
        self.assertEqual(len(coach.corners), len(S.CORNERS))


class MistakeTests(unittest.TestCase):
    def check(self, corner, kinds, **change):
        coach = with_reference()
        d = S.default_driver()
        d[corner - 1].update(change)
        lines, _ = drive(coach, d, 2, seed=5)
        self.assertIn(corner, coach.last_tips, lines)
        self.assertIn(coach.last_tips[corner].kind, kinds, lines)
        # the mistake corner should be the one we lose the most time in
        self.assertTrue(lines[1].startswith("1. C%d " % corner) or
                        lines[2].startswith("1. C%d " % corner), lines)
        return coach, lines

    def test_brake_too_early(self):
        coach, lines = self.check(3, ("brake_early",), early_m=30.0)
        self.assertIn("brake ~", coach.last_tips[3].short)

    def test_coasting(self):
        self.check(1, ("coasting", "brake_early", "no_trail"), coast_m=45.0)

    def test_slow_apex(self):
        self.check(2, ("apex_slow",), v_apex=S.CORNERS[1][1] - 10.0)

    def test_late_throttle(self):
        self.check(5, ("throttle_late",), thr_delay_m=40.0)

    def test_soft_braking(self):
        coach, _ = self.check(6, ("brake_early", "soft_brake"), decel=7.0)
        kinds = [coach.last_tips[6].kind]
        self.assertTrue(kinds)

    def test_lockup_reported(self):
        coach = with_reference()
        d = S.default_driver()
        d[5]["lock"] = True
        lines, _ = drive(coach, d, 2, seed=3)
        self.assertTrue(any("lockups in C6" in l for l in lines), lines)

    def test_multiple_mistakes_ranked_by_time_lost(self):
        coach = with_reference()
        d = S.default_driver()
        d[0]["coast_m"] = 40.0
        d[2]["early_m"] = 25.0
        d[4]["thr_delay_m"] = 30.0
        lines, _ = drive(coach, d, 2, seed=3)
        tips = [l for l in lines if l[:2] in ("1.", "2.", "3.")]
        self.assertEqual(len(tips), 3, lines)
        losses = [float(l.split("(+")[1].split("s)")[0]) for l in tips]
        self.assertEqual(losses, sorted(losses, reverse=True))
        self.assertEqual(set(coach.last_tips), set([1, 3, 5]))


class SessionTests(unittest.TestCase):
    def test_new_pb_and_ideal_lap(self):
        coach = with_reference()
        pb1 = coach.pb.lap_time
        # lap 2: faster in C2 (carry more speed), slower in C3
        d = S.default_driver()
        d[1]["v_apex"] += 6.0
        d[2]["early_m"] = 25.0
        drive(coach, d, 2, seed=2)
        self.assertEqual(coach.pb.lap_time, pb1)  # overall slower lap
        # ideal lap combines lap 1's C3 with lap 2's C2
        self.assertLess(coach._ideal_time(), pb1 - 0.05)
        # lap 3 is faster everywhere -> new PB
        d = S.default_driver()
        d[1]["v_apex"] += 6.0
        lines, T = drive(coach, d, 3, seed=4)
        self.assertIn("NEW PB", lines[0])
        self.assertAlmostEqual(coach.pb.lap_time, T, places=3)
        # laps 2 and 3 drove C2 the same way, so either is the C2 reference,
        # and lap 2's early braking for C3 is charged to C3, not C2
        refs = coach._best_refs()
        c2 = coach.corners[1]
        self.assertAlmostEqual(refs[2][0].seg(c2), coach.pb.seg(c2), places=2)

    def test_invalid_lap_never_becomes_reference(self):
        coach = with_reference()
        pb = coach.pb.lap_time
        d = S.default_driver()
        for c in d:
            c["v_apex"] += 8.0
        lines, _ = drive(coach, d, 2, invalid=True)
        self.assertTrue(any("invalid" in l for l in lines))
        self.assertEqual(coach.pb.lap_time, pb)

    def test_invalid_first_lap_does_not_set_reference(self):
        coach = E.Coach(S.TRACK_LEN)
        drive(coach, S.default_driver(), 1, invalid=True)
        self.assertIsNone(coach.pb)

    def test_pit_lap_ignored(self):
        coach = with_reference()
        lines, _ = drive(coach, S.default_driver(), 2, pit=True)
        self.assertIn("Pit lap", lines[1])

    def test_out_lap_is_not_analysed(self):
        coach = E.Coach(S.TRACK_LEN)
        samples, T = S.lap_samples(S.default_driver(), line_offset=0.01)
        half = [s for s in samples if s["x"] > 1500]
        lines = coach.lap_completed(raw_from(half), T / 2, 1)
        self.assertIn("incomplete", lines[1])
        self.assertIsNone(coach.pb)

    def test_stale_timer_at_line_is_dropped(self):
        coach = E.Coach(S.TRACK_LEN)
        samples, T = S.lap_samples(S.default_driver(), line_offset=0.01)
        r = E.RawLap()
        r.add(0.0101, 71.2, 200, 1, 0, 5)  # previous lap's timer value
        for s in samples:
            r.add(s["pos"], s["t_ms"] / 1000.0, s["speed"], s["gas"],
                  s["brake"], s["gear"])
        coach.lap_completed(r, T, 1)
        self.assertIsNotNone(coach.pb)
        self.assertLess(abs(coach.pb.t[-1] - coach.pb.t[0] - T), 0.05)

    def test_live_delta(self):
        for off in (0.01, 0.997):
            coach = with_reference(offset=off)
            # replaying the reference lap itself: delta stays ~0 everywhere,
            # including right after the line and right before it
            samples, T = S.lap_samples(S.default_driver(), line_offset=off, seed=21)
            worst = max(abs(coach.live_delta(s["pos"], s["t_ms"] / 1000.0))
                        for s in samples)
            self.assertLess(worst, 0.05, off)
            # a slower lap: delta grows to the lap time difference by the end
            d = S.default_driver()
            d[2]["early_m"] = 30.0
            d[4]["thr_delay_m"] = 30.0
            samples, T2 = S.lap_samples(d, line_offset=off, seed=22)
            first = coach.live_delta(samples[1]["pos"], samples[1]["t_ms"] / 1000.0)
            last = coach.live_delta(samples[-1]["pos"], samples[-1]["t_ms"] / 1000.0)
            self.assertLess(abs(first), 0.05, off)
            self.assertAlmostEqual(last, T2 - T, delta=0.05)
            self.assertGreater(last, 0.3)

    def test_live_cue_shows_tip_before_corner(self):
        coach = with_reference()
        d = S.default_driver()
        d[2]["early_m"] = 30.0
        drive(coach, d, 2, seed=5)
        c3 = coach.corners[2]
        before = (c3["s"] - 20) / float(coach.n - 1)
        after = (c3["e"] - 5) / float(coach.n - 1)
        self.assertIn("C3", coach.live_cue(before))
        self.assertIsNone(coach.live_cue(after))

    def test_save_and_load(self):
        tmp = tempfile.mkdtemp()
        try:
            path = os.path.join(tmp, "data", "car__track.json")
            coach = E.Coach(S.TRACK_LEN, path)
            drive(coach, S.default_driver(), 1)
            self.assertTrue(coach.save())
            other = E.Coach(S.TRACK_LEN, path)
            self.assertTrue(other.load())
            self.assertEqual(len(other.corners), len(coach.corners))
            self.assertAlmostEqual(other.pb.lap_time, coach.pb.lap_time, places=3)
            # loaded reference is immediately usable for coaching
            d = S.default_driver()
            d[2]["early_m"] = 30.0
            drive(other, d, 1, seed=9)
            self.assertIn(3, other.last_tips)
            # different track length -> refuse stale data
            self.assertFalse(E.Coach(S.TRACK_LEN + 50, path).load())
            other.reset_reference()
            self.assertFalse(os.path.exists(path))
        finally:
            shutil.rmtree(tmp)

    def test_summary_tracks_habits(self):
        coach = with_reference()
        for i in range(4):
            d = S.default_driver()
            d[2]["early_m"] = 25.0 + i
            drive(coach, d, i + 2, seed=i + 10)
        text = "\n".join(coach.summary_lines())
        self.assertIn("C3: braking too early (4 of 4 laps)", text)

    def test_unknown_track_length_is_estimated(self):
        coach = E.Coach(0)
        drive(coach, S.default_driver(), 1)
        self.assertLess(abs(coach.track_len - S.TRACK_LEN), 30.0)
        self.assertEqual(len(coach.corners), len(S.CORNERS))


class TrailBrakingTests(unittest.TestCase):
    def test_trail_braking_measured_on_base_lap(self):
        coach = with_reference()
        for c in coach.corners:
            m = coach.pb.metrics(c, coach.step)
            self.assertIsNotNone(m["turn_in"], c)
            self.assertGreater(m["trail_m"], 10.0, (c["n"], m))
            self.assertGreater(m["release_m"], 10.0, (c["n"], m))

    def test_releasing_before_turn_in_is_flagged(self):
        coach = with_reference()
        d = S.default_driver()
        d[2]["coast_m"] = 60.0   # brake, let go, coast into the turn
        lines, _ = drive(coach, d, 2, seed=5)
        cur = None
        c3 = coach.corners[2]
        self.assertIn(3, coach.last_tips, lines)
        # the diagnosis mentions trail braking either as the main or 2nd cause
        text = " ".join(lines)
        self.assertIn("before turning into C3", text)

    def test_abrupt_release_candidate(self):
        coach = with_reference()
        d = S.default_driver()
        d[5]["taper_m"] = 0.0
        samples, T = S.lap_samples(d, line_offset=0.01, seed=8)
        lap, _ = E.build_lap(raw_from(samples), T, coach.track_len, coach.n)
        c6 = coach.corners[5]
        cur = lap.metrics(c6, coach.step)
        ref = coach.pb.metrics(c6, coach.step)
        self.assertLess(cur["release_m"], 6.0)
        kinds = [t.kind for t in E.compare_corner(6, cur, ref, coach.step)]
        self.assertIn("abrupt_release", kinds)

    def test_every_tip_has_speech(self):
        coach = with_reference()
        d = S.default_driver()
        d[2]["early_m"] = 30.0
        drive(coach, d, 2, seed=5)
        tip = coach.last_tips[3]
        self.assertTrue(tip.say.startswith("Turn 3."), tip.say)
        self.assertNotIn("~", tip.say)


class ViewerExportTests(unittest.TestCase):
    def read_js(self, path):
        import json
        with open(path) as f:
            body = f.read()
        self.assertTrue(body.startswith("dcLoad("), body[:40])
        kind, rest = body[len("dcLoad("):].split(",", 1)
        sid, payload = rest.split(",", 1) if not rest.startswith("null") else ("null", rest[5:])
        return json.loads(kind), json.loads(sid), json.loads(payload.rstrip().rstrip(";").rstrip(")"))

    def test_writer_produces_loadable_files(self):
        tmp = tempfile.mkdtemp()
        try:
            coach = E.Coach(S.TRACK_LEN)
            w = E.ViewerWriter(tmp, "my car", "my/track", S.TRACK_LEN)
            # out lap first
            samples, T = S.lap_samples(S.default_driver(), line_offset=0.01)
            coach.lap_completed(raw_from([s for s in samples if s["x"] > 1500]), T / 2, 1)
            w.lap_done(coach)
            drive(coach, S.default_driver(), 2)
            w.lap_done(coach)
            d = S.default_driver()
            d[2]["early_m"] = 30.0
            drive(coach, d, 3, seed=5)
            w.lap_done(coach)

            sdir = os.path.join(tmp, "data", w.sid)
            self.assertIn("my_car_my_track", w.sid)
            files = sorted(os.listdir(sdir))
            self.assertEqual(files, ["lap_001.js", "lap_002.js", "lap_003.js",
                                     "meta.json", "session.js"])
            kind, sid, sess = self.read_js(os.path.join(sdir, "session.js"))
            self.assertEqual((kind, sid), ("session", w.sid))
            self.assertEqual(len(sess["corners"]), len(S.CORNERS))
            self.assertEqual([l["status"] for l in sess["laps"]],
                             ["incomplete", "reference", "compared"])
            self.assertEqual(sess["pb"]["file"], "lap_002.js")
            kind, sid, lap3 = self.read_js(os.path.join(sdir, "lap_003.js"))
            self.assertEqual(lap3["n"], 3)
            self.assertEqual(len(lap3["ch"]["x"]), coach.n)
            self.assertEqual(lap3["tips"][0]["corner"], 3)
            self.assertEqual(lap3["tips"][0]["apex"], coach.corners[2]["a"])
            kind, sid, lap1 = self.read_js(os.path.join(sdir, "lap_001.js"))
            self.assertNotIn("ch", lap1)
            kind, sid, idx = self.read_js(os.path.join(tmp, "data", "sessions.js"))
            self.assertEqual(kind, "sessions")
            self.assertEqual(idx[0]["id"], w.sid)
            self.assertEqual(idx[0]["laps"], 3)
        finally:
            shutil.rmtree(tmp)

    def test_all_time_pb_written_once(self):
        tmp = tempfile.mkdtemp()
        try:
            path = os.path.join(tmp, "pb.json")
            c1 = E.Coach(S.TRACK_LEN, path)
            drive(c1, S.default_driver(), 1)
            c1.save()
            c2 = E.Coach(S.TRACK_LEN, path)
            c2.load()
            w = E.ViewerWriter(tmp, "car", "track", S.TRACK_LEN)
            w.write_session(c2)
            kind, sid, pb = self.read_js(os.path.join(tmp, "data", w.sid, "pb.js"))
            self.assertEqual(pb["status"], "pb")
            self.assertTrue(pb["label"].startswith("All-time PB"))
            self.assertEqual(len(pb["ch"]["x"]), c2.n)
            self.assertNotEqual(max(pb["ch"]["x"]), min(pb["ch"]["x"]))
        finally:
            shutil.rmtree(tmp)


class HelperTests(unittest.TestCase):
    def test_fmt_time(self):
        self.assertEqual(E.fmt_time(102.381), "1:42.381")
        self.assertEqual(E.fmt_time(59.9999), "1:00.000")
        self.assertEqual(E.fmt_time(None), "--:--.---")

    def test_wrap(self):
        out = E.wrap("one two three four five six", 9)
        self.assertTrue(all(len(l) <= 9 for l in out), out)
        self.assertEqual(" ".join(out), "one two three four five six")


if __name__ == "__main__":
    unittest.main()
