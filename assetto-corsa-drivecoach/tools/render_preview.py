"""Renders docs/preview.png: what the in-game window shows, using real output
from a simulated session (same harness as tests/test_app_loop.py)."""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tests"))
import test_app_loop as T  # noqa: E402
import simulate as S  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def main(out):
    tmp = tempfile.mkdtemp()
    try:
        app_dir = os.path.join(tmp, "DriveCoach")
        shutil.copytree(T.APP_SRC, app_dir, ignore=shutil.ignore_patterns("data", "reports"))
        T.ac.reset()
        mod, clock = T.load_app(app_dir)
        mod.Voice.popen = staticmethod(lambda args, **kw: T.FakeProc(args, **kw))
        mod.acMain("1.16")
        base = S.default_driver()
        mistakes = S.default_driver()
        mistakes[2]["early_m"] = 30.0
        mistakes[4]["thr_delay_m"] = 35.0
        mistakes[0]["coast_m"] = 30.0
        T.run_laps(mod, clock, [base, base, mistakes])
        # freeze the live part mid-lap, approaching C3
        c3 = mod.S.coach.corners[2]
        pos = (c3["s"] - 30) / float(mod.S.coach.n - 1)
        t = mod.S.coach.pb.time_at(pos) + 0.412
        mod.refresh_live(pos, t, clock.now)
        texts, colors = T.ac.TEXT, T.ac.COLOR
        S_ = mod.S
        W, H = mod.WIDTH, mod.FULL_H
        sc = 2
        img = Image.new("RGBA", (W * sc, H * sc), (20, 22, 26, 255))
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, W * sc, H * sc], fill=(0, 0, 0, 160))

        def draw(lb, x, y, size):
            col = tuple(int(255 * c) for c in colors.get(lb, (1, 1, 1, 1)))
            f = ImageFont.truetype(FONT, int(size * sc * 0.85))
            d.text((x * sc, y * sc), texts[lb], fill=col, font=f)

        draw(S_.labels["title"], 10, 4, 12)
        draw(S_.labels["delta"], 10, 22, 30)
        draw(S_.labels["lap"], 160, 30, 15)
        draw(S_.labels["live"], 10, 64, 18)
        draw(S_.labels["head"], 10, 92, 13)
        for i, lb in enumerate(S_.lines):
            draw(lb, 10, mod.TOP_H + i * mod.LINE_H, 13)
        bf = ImageFont.truetype(FONT, 11 * sc)
        bx = W - 5 * 72
        for i, key in enumerate(("analyse", "voice", "view", "compact", "reset")):
            x, w = bx + 72 * i, 68
            d.rectangle([x * sc, 6 * sc, (x + w) * sc, 28 * sc], fill=(70, 74, 82, 255))
            d.text(((x + 6) * sc, 10 * sc), texts[S_.buttons[key]], fill=(230, 230, 230, 255), font=bf)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        img.save(out)
    finally:
        shutil.rmtree(tmp)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "docs", "preview.png"))
