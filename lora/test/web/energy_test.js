// What comes in must equal what goes out, whatever the units are doing. Used like drop_test.js.
(async () => {
  const out = [], ok = (n, t) => out.push((t ? 'ok    ' : 'FAIL  ') + n), unit = (ai, di, ao, dc = 0, old = false) => ({ have: true, old, name: 'U', model: 'U', d: { ai, di, ao, do: dc } });
  const at = (gw, uw, pv, batts) => { G = { p: gw == null ? undefined : { have: true, d: { gw, uw } }, pv, batts }; return energy(); };
  const is = (name, e, want) => ok(`${name}: ${e.w.map(Math.round)}`, e.w.map(Math.round).join() === want.join() && Math.abs(e.grid + e.bat + e.sun - e.all) < 1e-6);
  // running on grid, battery, solar; charging from grid, battery, solar
  is('this morning', at(3610, 3610, 0, [unit(1106, 11, 417), unit(795, 0, 438), unit(204, 12, 160), unit(0, 0, 0)]), [2520, 0, 0, 1090, 0, 23]);
  is('a unit on its own battery', at(2000, 2000, 0, [unit(0, 0, 400)]), [2000, 400, 0, 0, 0, 0]);
  is('passing the grid through counts once', at(1000, 1000, 0, [unit(400, 0, 400)]), [1000, 0, 0, 0, 0, 0]);
  is('a unit on solar, with some left to charge', at(1000, 1000, 0, [unit(0, 500, 300)]), [1000, 0, 300, 0, 0, 200]);
  is('a unit on solar and its battery', at(1000, 1000, 0, [unit(0, 200, 300)]), [1000, 100, 200, 0, 0, 0]);
  is('the big one charging from the grid', at(5600, 2000, 0, []), [2000, 0, 0, 3600, 0, 0]);
  is('blackout on battery', at(0, 2600, 0, [unit(0, 0, 100, 20)]), [0, 2720, 0, 0, 0, 0]);
  is('blackout, the big one charges a small one', at(0, 1000, 0, [unit(600, 0, 200)]), [0, 600, 0, 0, 400, 0]);
  is('blackout with the generator', at(0, 1000, 1400, []), [0, 0, 1000, 0, 0, 400]);
  is('one charges, one gives', at(500, 500, 0, [unit(300, 0, 0), unit(0, 0, 250)]), [200, 250, 0, 300, 0, 0]);
  is('a silent unit is left out', at(900, 900, 0, [unit(0, 0, 400, 0, true)]), [900, 0, 0, 0, 0, 0]);
  is('no panel', at(null, 0, 0, [unit(300, 50, 200)]), [200, 0, 0, 100, 0, 50]); is('nothing on', at(0, 0, 0, []), [0, 0, 0, 0, 0, 0]);
  let bad = 0; for (let i = 0; i < 5000; i++) { const r = () => Math.random() < .2 ? 0 : Math.floor(Math.random() * 2000), e = at(r(), r(), r(), [unit(r(), r(), r(), r()), unit(r(), r(), r())]); if (Math.abs(e.grid + e.bat + e.sun - e.all) > 1e-6 && G.p.d.uw || e.w.some(x => !(x >= -1e-9)) || e.all && e.pct.reduce((a, x) => a + x) !== 100) bad++; } ok('5000 random cases balance, percents make 100: ' + bad, !bad);
  let off = 0; for (let i = 0; i < 5000; i++) { const r = () => Math.random() < .25 ? 0 : Math.floor(Math.random() * 2000), e = at(i % 9 ? r() : null, r(), r(), [unit(r(), r(), r(), r()), unit(r(), r(), r())]); G.batts.forEach((u, n) => u.id = n + 1); for (let k = 0; k < 6; k++) if (Math.abs(lines(e, k).reduce((a, x) => a + x[2], 0) - e.w[k]) > 1e-6) off++; }
  ok('the lines in each window add up to its bar, 5000 random cases: ' + off, !off);
  document.body.innerHTML = `<pre style="font-size:13px;white-space:pre-wrap">${out.some(x => x.startsWith('FAIL')) ? 'FAILED' : 'ALL ' + out.length + ' PASS'}\n${out.join('\n')}</pre>`; G = null;
})();
