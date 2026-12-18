// Drives the pit-side viewer in headless Chromium, opened straight from disk
// the way the in-game "Analyse" button opens it. Prints a JSON report.
// usage: node viewer_check.js <viewer_dir> <python> <make_demo_data.py>
const { chromium } = require('playwright');
const { execFileSync } = require('child_process');
const [,, dir, py, maker, emptyDir] = process.argv;
const url = 'file://' + dir + '/index.html';
const R = { errors: [], checks: {} };
const ok = (name, cond, info) => { R.checks[name] = cond ? true : (info === undefined ? false : String(info)); };
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1400, height: 900 } });
  p.on('pageerror', e => R.errors.push(e.message));
  p.on('console', m => { if (m.type() === 'error') R.errors.push(m.text()); });
  await p.goto(url);
  await p.waitForSelector('.cm');
  const nMarks = await p.locator('.cm').count();
  ok('six corner markers', nMarks === 6, nMarks);
  ok('latest lap selected', (await p.inputValue('#selpick')) === '8');
  ok('compares with best lap', (await p.inputValue('#refpick')) === '5');
  const lapPanel = await p.innerText('#coach');
  ok('lap panel shows loss per corner', /C3[\s\S]*\+1\.\d\ds/.test(lapPanel), lapPanel.slice(0, 200));
  // click the hairpin
  await p.click('.cm[data-k="2"]');
  let coach = await p.innerText('#coach');
  ok('corner panel title', coach.startsWith('C3'), coach.slice(0, 60));
  ok('corner says what went wrong', coach.includes('What went wrong') && coach.includes('before turning into C3'));
  ok('corner says where to brake', /your best braked \d+ m before the apex/.test(coach));
  ok('technique notes with sources', coach.includes('Technique') && (await p.locator('#coach .src a').count()) > 0);
  ok('map zoomed to corner', await p.isVisible('#mapwhole'));
  // keyboard: next corner, then escape back to the lap
  await p.keyboard.press('ArrowRight');
  ok('arrow key moves to C4', (await p.innerText('#coach')).startsWith('C4'));
  await p.keyboard.press('Escape');
  ok('escape returns to lap view', (await p.innerText('#coach')).startsWith('Lap 8'));
  // colour modes
  await p.click('[data-mode="pedals"]');
  ok('pedals legend', (await p.innerText('#legend')).includes('trail brake'));
  // pick another lap
  await p.selectOption('#selpick', '4');
  coach = await p.innerText('#coach');
  ok('switching laps updates panel', coach.startsWith('Lap 4'), coach.slice(0, 40));
  // replay shows the HUD and moves the car
  await p.click('#play');
  await p.waitForTimeout(1500);
  const hud = await p.innerText('#hud');
  ok('replay HUD', /km\/h/.test(hud) && hud.includes('Ghost'), hud);
  await p.click('#play');
  // talk me through: caption appears and advances
  await p.click('#talk');
  await p.waitForTimeout(400);
  const cap1 = await p.innerText('#caption');
  ok('talk intro caption', cap1.startsWith('Lap 4, 1 oh '), cap1);
  await p.waitForTimeout(7000);
  const cap2 = await p.innerText('#caption');
  ok('talk moves to a corner', /^Turn \d/.test(cap2), cap2);
  await p.click('#talk');
  // session summary
  await p.click('#sessbtn');
  coach = await p.innerText('#coach');
  ok('session summary', coach.includes('Lap times') && coach.includes('Your biggest habits'), coach.slice(0, 300));
  // a new lap arrives while the page is open: Refresh picks it up
  execFileSync(py, [maker, dir, '--extra-lap']);
  await p.click('#refresh');
  await p.waitForTimeout(800);
  const laps = await p.locator('#laps button').count();
  ok('refresh finds new lap', laps === 9, laps);
  // phone width: no sideways scroll
  await p.setViewportSize({ width: 390, height: 844 });
  await p.waitForTimeout(300);
  const sw = await p.evaluate(() => document.documentElement.scrollWidth);
  ok('no sideways scroll on phone', sw <= 390, sw);
  // empty state when there is no data yet
  const p2 = await b.newPage();
  p2.on('pageerror', e => R.errors.push('empty page: ' + e.message));
  await p2.goto('file://' + emptyDir + '/index.html');
  await p2.waitForTimeout(500);
  ok('empty state explains what to do', (await p2.isVisible('#empty')) && (await p2.innerText('#empty')).includes('No laps yet'));
  await b.close();
  console.log(JSON.stringify(R));
})().catch(e => { console.log(JSON.stringify({ fatal: String(e), ...R })); process.exit(1); });
