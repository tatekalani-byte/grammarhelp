"""Builds dist/DriveCoach-v<version>.zip, laid out like the AC install folder
so Content Manager (or a plain unzip into the AC folder) installs it."""
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "apps", "python", "DriveCoach"))
import drivecoach_engine  # noqa: E402

FILES = [
    "apps/python/DriveCoach/DriveCoach.py",
    "apps/python/DriveCoach/drivecoach_engine.py",
    "apps/python/DriveCoach/viewer/index.html",
    "content/gui/icons/DriveCoach_ON.png",
    "content/gui/icons/DriveCoach_OFF.png",
]


def main():
    out_dir = os.path.join(ROOT, "dist")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, "DriveCoach-v%s.zip" % drivecoach_engine.VERSION)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in FILES:
            z.write(os.path.join(ROOT, rel), rel)
        z.write(os.path.join(ROOT, "README.md"), "apps/python/DriveCoach/README.md")
    print(out)


if __name__ == "__main__":
    main()
