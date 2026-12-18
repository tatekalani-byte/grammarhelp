"""Runs the pit-side viewer in headless Chromium against a simulated session.

Skipped when node + playwright aren't available.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VIEWER = os.path.join(ROOT, "apps", "python", "DriveCoach", "viewer", "index.html")
MAKER = os.path.join(ROOT, "tools", "make_demo_data.py")


def have_playwright():
    try:
        out = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True,
                             cwd=HERE, timeout=30)
        return out.returncode == 0
    except Exception:
        return False


@unittest.skipUnless(have_playwright(), "node + playwright not installed")
class ViewerTest(unittest.TestCase):
    def test_viewer_end_to_end(self):
        tmp = tempfile.mkdtemp()
        try:
            vdir = os.path.join(tmp, "viewer")
            edir = os.path.join(tmp, "empty")
            os.makedirs(vdir)
            os.makedirs(edir)
            shutil.copy(VIEWER, vdir)
            shutil.copy(VIEWER, edir)
            subprocess.check_call([sys.executable, MAKER, vdir], stdout=subprocess.DEVNULL)
            out = subprocess.run(["node", os.path.join(HERE, "viewer_check.js"), vdir,
                                  sys.executable, MAKER, edir],
                                 capture_output=True, text=True, timeout=120)
            self.assertTrue(out.stdout.strip(), out.stderr)
            report = json.loads(out.stdout.strip().splitlines()[-1])
            self.assertNotIn("fatal", report, report)
            self.assertEqual(report["errors"], [])
            failed = dict((k, v) for k, v in report["checks"].items() if v is not True)
            self.assertEqual(failed, {})
            self.assertGreaterEqual(len(report["checks"]), 18)
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
