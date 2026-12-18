"""Draws the sidebar icons (content/gui/icons/DriveCoach_ON.png / _OFF.png)."""
import math
import os
import sys

from PIL import Image, ImageDraw


def wheel(alpha, size=64, scale=4):
    S = size * scale
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = S / 2.0
    col = (255, 255, 255, alpha)
    r_out, ring = S * 0.44, S * 0.075
    d.ellipse([c - r_out, c - r_out, c + r_out, c + r_out], outline=col, width=int(ring))
    hub = S * 0.12
    d.ellipse([c - hub, c - hub, c + hub, c + hub], fill=col)
    for ang in (180, 0, 90):  # left, right, bottom spokes
        a = math.radians(ang)
        x2 = c + math.cos(a) * (r_out - ring / 2)
        y2 = c + math.sin(a) * (r_out - ring / 2)
        d.line([c, c, x2, y2], fill=col, width=int(S * 0.07))
    return img.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    wheel(255).save(os.path.join(out, "DriveCoach_ON.png"))
    wheel(150).save(os.path.join(out, "DriveCoach_OFF.png"))
