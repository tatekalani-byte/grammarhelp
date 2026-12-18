# DriveCoach — a driving coach app for Assetto Corsa

DriveCoach watches your telemetry while you drive and tells you, in plain
English, **where you're losing time and what to try next lap**. It compares
every corner against *your own* best run through that corner, so the advice
is always something you've already proven you can do.

![What the in-game window looks like](docs/preview.png)

## What you get

**While driving**
- **Live delta** to your personal best (green = up, red = down).
- **Corner cues**: as you approach a corner where you lost time last lap,
  a short reminder pops up, e.g. `C3: brake ~20 m later` or `C5: full throttle earlier`.
- **Alerts** for wheel lockups (and which wheel) and wheelspin.

**After every lap**
- Lap time vs your PB, and your **ideal lap** (your best corners stitched together).
- The **top 3 corners where you lost the most time**, each with what happened
  and one concrete thing to change:
  - braking too early / too late / not hard enough
  - too slow at the apex
  - late to full throttle, or never reaching it
  - coasting with no pedals
  - turning in too early (early apex)
  - lockups, wheelspin, being a gear too high
- Which corners you just drove **better than ever**.

**Per session**
- Click **Session** to see your **habits**, such as "C3: braking too early
  (5 of 8 laps)", your consistency, and average time lost per corner.
- A text report of every lap is saved to `apps/python/DriveCoach/reports/`.

Your PB lap for each car and track combo is saved, so you're coached against
it next time too. **Reset PB** (click twice) clears it.

## Install

### With Content Manager
1. Download `dist/DriveCoach-v1.0.zip`.
2. Drag the zip onto the Content Manager window and click **Install**.
   Or unzip it into your Assetto Corsa folder: it contains `apps/` and
   `content/`, which merge into the same folders there.
3. Turn the app on. In Content Manager it's under **Settings → Assetto Corsa**,
   in the Python apps list (the exact menu name differs between CM versions).
   In the original AC launcher it's **Options → General → UI Modules**.
   Python apps must be enabled in general for any of them to show up.
4. In game, move your mouse to the right edge of the screen, open the app bar
   and click the **steering wheel** icon. Drag the window wherever you like.

### Manually
Copy the `apps` and `content` folders from this directory into your Assetto
Corsa install folder (usually
`C:\Program Files (x86)\Steam\steamapps\common\assettocorsa`).

## How to use it
1. Head out and **drive one clean lap**. That lap becomes your reference and
   DriveCoach finds the corners automatically.
2. Keep lapping. After each lap you get the debrief, and on the next lap the
   cues remind you of each fix as you arrive at the corner.
3. When you beat your PB it becomes the new reference automatically.
   Invalid laps (track limits) and pit laps are never used as a reference.

**Buttons:** `Session` / `Last lap` switches views · `Compact` hides the
debrief and leaves just the delta and cues · `Reset PB` (two clicks) clears
the saved reference for this car and track.

**Corner numbers:** C1, C2, … are counted from the start/finish line in the
order you drive them. They're found from your speed trace, so they may not
match a track's official turn numbers (fast kinks you take flat aren't counted).

## How it works
- Every frame it records track position, speed, throttle, brake, gear, and
  wheel speeds.
- At the line, the lap is resampled onto a fixed grid every 2.5 m so laps can
  be compared point by point.
- Corners are significant dips in your speed trace. Each corner "owns" its
  braking zone, apex, exit, and the straight after it, because exit speed
  decides how fast that straight goes.
- For every corner it measures brake point, peak brake pressure, apex speed
  and position, full-throttle point, exit speed, coasting time, gear, lockups,
  and wheelspin. It then compares them with the lap that was fastest through
  that corner and ranks the reasons by how much time they cost.
- Lockups and wheelspin come from comparing each wheel's rotation with the
  car's speed. It learns each car's tyre size by itself while you cruise.

## Status and limitations
- Version 1.0 has been tested against simulated telemetry (see `tests/`), not
  yet in a live Assetto Corsa session. If something looks off in game, check
  `Documents/Assetto Corsa/logs/py_log.txt` for lines starting `[DriveCoach]`.
- It coaches you against **your own** laps, not against faster drivers.
- Tips are based on inputs and speeds. It can't see your exact racing line,
  so if no input difference explains the time loss it tells you to check your line.

## Development
```bash
python3 -m unittest discover -s tests -v   # 27 tests, no game needed
python3 tools/build_zip.py                 # rebuilds dist/DriveCoach-v1.0.zip
python3 tools/render_preview.py            # rebuilds docs/preview.png
```
- `apps/python/DriveCoach/drivecoach_engine.py` holds all of the analysis.
  It has no game imports and must stay Python 3.3 compatible, because that's
  the version AC ships.
- `apps/python/DriveCoach/DriveCoach.py` holds the in-game glue: it reads
  telemetry and draws the window.
- `tools/simulate.py` generates realistic laps with injected mistakes.
  `tools/fake_ac/` stands in for the game's `ac`/`acsys` modules.
