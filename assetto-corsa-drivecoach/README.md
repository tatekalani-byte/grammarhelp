# DriveCoach: a driving coach app for Assetto Corsa

DriveCoach watches your telemetry while you drive and tells you, in plain
English, **where you're losing time and what to try next lap**. It compares
every corner against *your own* best run through that corner, so the advice
is always something you've already proven you can do.

It has three parts:

1. **On track:** a small window with a live delta, a short cue before each
   corner, and lockup and wheelspin alerts.
2. **Voice coach:** it says the cue out loud as you approach the corner, plus
   your lap time at the line, so you don't have to read anything mid-lap.
3. **In the pits:** a full analysis page with an interactive track map,
   telemetry, corner-by-corner advice, a replay against your best lap, and a
   spoken walkthrough of the lap.

![The pit-side analysis: click a corner to see where you braked versus your best lap, where you lost time, and what to change](docs/viewer.png)

## On track

![The in-game window](docs/preview.png)

- **Live delta** to your personal best (green = up, red = down).
- **Corner cues** for corners where you lost time last lap, e.g.
  `C3: brake ~20 m later`, `C1: trail the brake in` or `C5: full throttle earlier`.
- **Alerts** for wheel lockups (and which wheel) and wheelspin.
- **After every lap**, a debrief: lap time vs PB, your ideal lap (your best
  corners stitched together), and the 3 corners that cost the most, each with
  what happened and one thing to change.
- **Voice** (button `Voice on/off`): speaks each corner cue as you approach
  it, e.g. *"Turn 3. Brake about 20 metres later."*, and your lap time at the
  line, e.g. *"1 42.4. Four tenths down."* It uses the speech engine built
  into Windows, with no extra install.

## In the pits: the analysis page

Click **Analyse** in the DriveCoach window. Your laps open in your web browser.
Leave the tab open and press **Refresh** after more laps, or turn on
**Follow new laps** if it's on a second screen.

- **Lap list:** every lap with its time and gap to your best. Out laps, pit
  laps and invalid laps are marked.
- **Track map:** coloured by where you gained or lost time against the lap
  you're comparing with. Switch to **Speed** or **Pedals** to see braking,
  trail braking, coasting and throttle around the lap.
- **Click any corner** (on the map, or in the time-per-corner bars) and you get:
  - what went wrong there and what to try
  - **where to brake:** your braking point vs your best lap's, in metres before
    the apex, plus how far your best lap trailed the brake past turn-in. The
    map zooms in and marks *You brake*, *Best brakes*, *Turn in* and *Full throttle*.
  - a side-by-side of brake point, peak brake, trail distance, apex speed,
    gear, full-throttle point, exit speed and coasting time
  - **technique notes** for that kind of corner (exit corner, entry corner,
    hairpin, fast corner), and checks on how you used the brake: too soft,
    too slow a squeeze, released before turn-in, snapped off, plus throttle
    hesitation and wheelspin. Each note links to where you can read more.
- **Telemetry:** delta, speed, throttle, brake, gear and steering for your lap
  (white) against the comparison lap (blue dashes). Hover to read values,
  scroll to zoom and drag to pan. It's linked to the map.
- **Replay:** watch the lap play out on the map at 1x, 2x or 4x, with a
  ghost of the comparison lap, a speed and pedal readout, and the gap to the
  ghost in metres. It's not video: for real video, save the replay in AC.
- **Talk me through:** goes round the lap corner by corner and *says* what
  happened and what to change, with big captions. Choose "where I lost time"
  or "every corner".
- **Session summary:** lap times, consistency and your recurring habits, such
  as "C3: braking too early (4 of 6 laps)".

Keyboard: left and right arrows step through corners, Esc goes back to the
whole lap, and Space plays or pauses the replay.

**Try it without the game:** `docs/demo/index.html` is the same page with a
simulated session.

**Mirror map:** the map is drawn from the car's world position. If it ever
looks like a mirror image of the real track, click **Mirror map** (it's
remembered per track). The left- and right-hander names flip with it.

## Install

### With Content Manager
1. Download `dist/DriveCoach-v1.1.zip`.
2. Drag the zip onto the Content Manager window and click **Install**.
   Or unzip it into your Assetto Corsa folder: `apps/` and `content/` merge
   into the folders there.
3. Turn the app on. In Content Manager it's under **Settings → Assetto Corsa**,
   in the Python apps list (the exact menu name differs between CM versions).
   In the original AC launcher it's **Options → General → UI Modules**.
4. In game, open the app bar on the right edge of the screen and click the
   **steering wheel** icon.

Updating from 1.0: install over the top. Your saved PBs are kept.

## How to use it
1. **Drive one clean lap.** It becomes your reference, and DriveCoach finds
   the corners automatically.
2. Keep lapping. Listen for the cues and glance at the debrief on the straights.
3. **Pit, click Analyse,** and go through the corners it flags. Press
   *Talk me through* to hear the whole lap explained.
4. Beat your PB and it becomes the new reference automatically. Invalid
   (track limits) and pit laps are never used as a reference.

**Buttons in game:**
- `Analyse` opens the pit-side page.
- `Voice on/off` toggles the voice coach.
- `Session` shows the session summary (your habits).
- `Compact` shows just the delta and the cue.
- `Reset PB` (two clicks) clears the saved reference for this car and track.

Voice and compact settings are remembered.

**Corner numbers:** C1, C2, … are counted from the start/finish line in the
order you drive them. They're found from your speed trace, so they may not
match a track's official turn numbers (fast kinks you take flat aren't counted).

## Where the advice comes from
The diagnosis is measured: your brake point, pressure, release, trail
distance, apex speed and position, throttle point, exit speed, coasting,
gear, lockups and wheelspin. It's compared against your fastest run through
the same corner, and the causes are ranked by how much time they cost.

The technique notes apply widely taught race-craft to what your data shows:
- threshold braking: hit peak pressure fast, then ease off
- trail braking: carry brake past turn-in and bleed it off towards the apex,
  so the front tyres stay loaded
- prioritising corners that lead onto long straights: late apex, early throttle
- winning time on the brakes into corners at the end of a straight
- minimum speed in fast corners
- squeezing rather than stabbing the throttle
- never coasting

These sources cover the same ideas and are linked from the page:
- Driver61 on [trail braking](https://driver61.com/uni/trail-braking/),
  [corner types and technique](https://driver61.com/uni/different-corner-technique/),
  [prioritising corners](https://driver61.com/uni/prioritising-corners/) and
  [common sim racing mistakes](https://driver61.com/sim-racing/biggest-sim-racing-mistakes/)
- Allen Berg Racing Schools on [the three corner types](https://www.allenbergracingschools.com/expert-advice/race-tracks-three-corners-types/)
- Blayze on [entry vs exit speed corners](https://blayze.io/blog/car-racing/entry-vs-exit-speed-corners-which-one-is-it)
- Wikipedia on [trail braking](https://en.wikipedia.org/wiki/Trail_braking)

## Status and limitations
- Tested against simulated telemetry and a stand-in for the game (see
  `tests/`), **not yet in a live Assetto Corsa session.** If something looks
  off, check `Documents/Assetto Corsa/logs/py_log.txt` for lines starting
  `[DriveCoach]`.
- **Voice** starts a hidden Windows PowerShell process to speak. If that
  fails on your PC, the voice switches itself off and logs why.
- **Map:** if the map is mirrored, use *Mirror map*. If the car's position
  isn't available, there's no map, but the traces still work.
- It coaches you against **your own** laps, not against faster drivers.
- It can't see your racing line directly. If no input difference explains a
  time loss, it tells you to check your line.
- The analysis page opens from disk in your browser, so it works offline.
  It doesn't open on a phone.

## Development
```bash
python3 -m unittest discover -s tests -v   # engine, in-game app and the analysis page in headless Chromium
python3 tools/build_zip.py                 # rebuilds dist/DriveCoach-v1.1.zip
python3 tools/make_demo_data.py docs/demo  # regenerates the demo session
python3 tools/render_preview.py            # rebuilds docs/preview.png
```
- `apps/python/DriveCoach/drivecoach_engine.py` holds all the analysis and the
  data export for the page. No game imports, and Python 3.3 compatible,
  because that's what AC ships.
- `apps/python/DriveCoach/DriveCoach.py` is the in-game glue: telemetry, window and voice.
- `apps/python/DriveCoach/viewer/index.html` is the pit-side page: one file,
  plain JavaScript, no libraries. Lap data is saved next to it in `viewer/data/`.
- `tools/simulate.py` generates laps on a made-up track with injected
  mistakes. `tools/fake_ac/` stands in for the game's `ac`/`acsys` modules.
