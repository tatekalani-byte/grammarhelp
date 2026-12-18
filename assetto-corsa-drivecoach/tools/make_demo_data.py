"""Writes a realistic sample session (simulated laps with typical mistakes)
into a viewer data folder, so the viewer can be tried without the game.

    python3 tools/make_demo_data.py <viewer_dir>
"""
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "apps", "python", "DriveCoach"))
sys.path.insert(0, HERE)
import drivecoach_engine as E  # noqa: E402
import simulate as S  # noqa: E402


def raw_from(samples, invalid=False):
    r = E.RawLap()
    for s in samples:
        r.add(s["pos"], s["t_ms"] / 1000.0, s["speed"], s["gas"], s["brake"],
              s["gear"], s["lock"], s["spin"], s["wx"], s["wz"], s["steer"], s["latg"])
    r.invalid = invalid
    return r


# (changes per corner index, invalid?)
PLAN = [
    ({}, False),                                                     # reference
    ({2: dict(early_m=28.0), 4: dict(thr_delay_m=30.0)}, False),
    ({0: dict(coast_m=55.0), 5: dict(lock=True)}, False),
    ({1: dict(v_apex=+5.0), 3: dict(v_apex=+4.0)}, False),           # new PB
    ({2: dict(early_m=15.0), 1: dict(v_apex=-6.0)}, True),
    ({4: dict(taper_m=0.0, early_m=12.0), 2: dict(early_m=10.0)}, False),
    ({1: dict(v_apex=+5.0), 3: dict(v_apex=+4.0), 2: dict(coast_m=60.0)}, False),
]


def driver_for(changes, rnd):
    d = S.default_driver()
    for k, c in enumerate(d):
        c["v_apex"] += rnd.uniform(-1.5, 1.5)
    for k, ch in changes.items():
        for key, val in ch.items():
            if key == "v_apex":
                d[k]["v_apex"] += val
            else:
                d[k][key] = val
    return d


EXTRA = ({2: dict(early_m=6.0), 4: dict(thr_delay_m=12.0)}, False)


def main(viewer_dir, sid="20261218-142200_demo_car_sample_circuit", extra=False):
    rnd = random.Random(7)
    coach = E.Coach(S.TRACK_LEN)
    w = E.ViewerWriter(viewer_dir, "Demo car (simulated laps)", "Sample circuit", S.TRACK_LEN,
                       started="2026-12-18 14:22", sid=sid)
    samples, T = S.lap_samples(S.default_driver(), line_offset=0.01, seed=99)
    coach.lap_completed(raw_from([s for s in samples if s["x"] > 1700]), T * 0.45, 1)
    w.lap_done(coach)
    for i, (changes, invalid) in enumerate(PLAN + ([EXTRA] if extra else [])):
        d = driver_for(changes, rnd)
        samples, T = S.lap_samples(d, line_offset=0.01, seed=i + 2, noise=0.4)
        coach.lap_completed(raw_from(samples, invalid), T, i + 2)
        w.lap_done(coach)
    return w.sid


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    target = args[0] if args else os.path.join(ROOT, "apps", "python", "DriveCoach", "viewer")
    print(main(target, extra="--extra-lap" in sys.argv))
