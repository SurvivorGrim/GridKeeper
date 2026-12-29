'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const W = w => w == null ? '?' : Math.abs(w) >= 1000 ? (w / 1000).toFixed(2) + 'kw' : Math.round(w) + 'w';
const ago = s => s < 90 ? Math.max(0, Math.round(s)) + ' s ago' : s < 5400 ? Math.round(s / 60) + ' min ago' : s < 172800 ? Math.round(s / 3600) + ' h ago' : Math.round(s / 86400) + ' days ago';
const dur = m => m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : m + ' min';
const cut = (s, n) => s.length > n ? s.slice(0, n - 1) + '…' : s;
const color = id => `var(--s${(id - 1) % 5 + 1})`;
const CH = { 0: 'Standard', 1: 'Silent', 2: 'Turbo', 4: 'Custom' };
const SRC = { 0: 'Running on grid', 1: 'Running on battery', 2: 'Running on generator', 3: 'Emergency stop', 4: 'No power' };
const MODE = { 1: 'Customized UPS', 2: 'PV Priority UPS', 3: 'Standard UPS', 4: 'Time Control UPS' };
const makerName = (u, m) => u.model.startsWith('Apex') ? { 1: 'Custom', 2: 'Self consumption' }[m] || 'Another mode' : MODE[m] || 'Another mode';   // as the Bluetti app calls it. The Apex uses other names; its other modes' numbers aren't known yet
const modeName = (u, m) => ({ 1: 'Prioritize Grid', 2: 'Prioritize Solar' })[m] || makerName(u, m);
const PRO = 'Delta Pro Ultra';   // the model; sizes and limits go by it
let DPU = PRO;   // the name to show, see Rename
// Rated battery size in kWh, by unit name (the Apex 300 includes its B300K). A name not listed here shows only the percentage.
const MAXW = { [PRO]: 7200, 'Elite 200 V2': 2600, 'Elite 100 V2': 1800, 'Apex 300': 3840, 'Elite 10': 200 };   // rated AC output, watts
const SIZE = { [PRO]: 12.288, 'Elite 200 V2': 2.0736, 'Elite 100 V2': 1.024, 'Apex 300': 5.5296, 'Elite 10': 0.128 };
const SUNMAX = { [PRO]: 5600, 'Elite 200 V2': 1000, 'Elite 100 V2': 1000, 'Apex 300': 2400 };   // the most solar each takes, watts (maker's figures). The Elite 10 isn't used with solar
const GRIDMAX = { 'Elite 10': 350 };   // charging and pass-through, watts; for units whose own limit can't be read
let MAIN = 100, LOW = 25;   // amps from the grid, and the battery level that counts as low. Both are chosen on the Settings page
const kwh = (name, soc) => { const k = SIZE[name] * soc / 100; return soc == null || !(k >= 0) ? '' : k.toFixed(k < 1 ? 2 : 1) + 'kwh'; };
const plus = (a, b) => a && b ? a + ' · ' + b : a || b;

// Changes only what differs, so animations, focus and scrolling survive each refresh
function patch(a, b) {
  if (a.nodeType !== b.nodeType || a.nodeName !== b.nodeName) return a.replaceWith(b);
  if (a.nodeType === 3) { if (a.data !== b.data) a.data = b.data; return; }
  if (a.nodeType !== 1 || a.hasAttribute('data-keep')) return;
  for (const t of [...a.attributes]) if (!b.hasAttribute(t.name)) a.removeAttribute(t.name);
  for (const t of b.attributes) if (a.getAttribute(t.name) !== t.value) a.setAttribute(t.name, t.value);
  const x = [...a.childNodes], y = [...b.childNodes];
  y.forEach((n, i) => x[i] ? patch(x[i], n) : a.append(n));
  x.slice(y.length).forEach(n => n.remove());
}
const put = (el, html) => { const t = el.cloneNode(false); t.innerHTML = html; patch(el, t); };

// ---- What we know, worked out from the latest readings ----
let S = null, offline = false, now = 0, mode = 'power', sel = null, day = {}, dayAt = 0, G = {};
function derive() {
  now = S.now; DPU = S.labels?.dpu || PRO; MAIN = S.settings?.main || 100; LOW = S.settings?.low || 25;
  // While an update is being sent, boards wait their turn, so gaps of a minute or two are normal
  const limit = S.update ? 150 : 60;
  const units = S.units.map(u => {
    const d = u.data, gap = u.seen == null ? null : now - u.seen, have = d.soc !== undefined, lost = gap == null || gap > limit;
    const o = { ...u, model: u.name, name: S.labels?.[u.id] || u.name, d, gap, have, lost, old: offline || lost || !have || (d.age || 0) + gap > limit };
    o.updating = S.update?.node === u.id ? `Updating its board, ${S.update.percent}%` : '';
    o.problem = o.updating && (lost || !have) ? o.updating : gap == null ? 'Never heard from' : lost ? `No signal, last reading ${ago((d.age || 0) + gap)}` : !have ? 'Bluetooth: ' + (d.st || 'no data') : o.old && !offline ? `Bluetooth link lost, last reading ${ago(d.age + gap)}` : '';
    if (have && !d.panel) {
      o.soc = d.soc; o.inn = d.ai + d.di; o.out = d.ao + d.do;
      o.st = o.soc >= 100 ? 'Full' : o.inn > o.out + 20 ? 'Charging' : o.inn >= o.out - 20 && o.inn > 20 ? 'Holding' : o.out > 0 ? 'On battery' : 'Idle';
      o.left = !o.old && o.st === 'On battery' && d.left > 0 && d.left < 10000 ? dur(d.left) + ' left' : '';
    }
    return o;
  });
  const p = units.find(u => u.d.panel), L = S.layout, feeds = {};
  for (const [n, c] of Object.entries(L.feeds)) feeds[n] = +c;
  G = { units, p, batts: units.filter(u => u !== p), solar: L.solar, feeds, circuits: [], alerts: [] };
  if (p) {
    const d = p.d, src = d.src.filter(s => s.flags & 2);
    G.pv = src.reduce((a, s) => a + s.pvl + s.pvh, 0); G.dout = src.reduce((a, s) => a + s.out, 0);
    G.din = src.reduce((a, s) => a + s.in, 0); G.src = src; G.noGrid = d.gv < 90 && d.gsta !== -1;
    G.dst = d.soc >= 100 ? 'Full' : Math.max(G.pv, G.din) > G.dout + 20 ? 'Charging' : G.dout > 10 ? 'On battery' : 'Standing by';
    // A 240 V load uses two linked circuits and shows as one
    G.circuits = d.c.filter(c => !(c.link && c.link < c.n)).map(c => {
      const two = c.link ? d.c[c.link - 1] : null, on = two && two.on !== c.on ? -2 : c.on;
      return { ...c, two, on, w: c.w + (two ? two.w : 0), no: two ? `${c.n}+${two.n}` : '' + c.n, max: c.amps * 120 * (two ? 2 : 1), title: c.name || 'Circuit ' + c.n,
        word: { 0: 'Off', 1: 'On', 2: 'Emergency stop', '-2': 'Half on' }[on] || 'Unknown', feeds: units.filter(u => feeds[u.id] && (feeds[u.id] === c.n || two && feeds[u.id] === two.n)) };
    });
  }
  alerts();
}
function alerts() {
  const A = G.alerts, add = (bad, title, text, open) => A.push({ bad, title, text, open });
  if (offline) return add(1, 'Hub not responding', 'These readings may be old. Switching is paused.');
  const p = G.p;
  if (p && !p.old) {
    if (p.d.psta === 3 || p.d.c.some(c => c.on === 2)) add(1, 'Emergency stop', 'The Smart Panel reports an emergency stop.');
    if (p.d.psta === 4) add(1, 'No power', 'The Smart Panel has no power source.');
    if (G.noGrid) add(1, 'Grid is down', p.d.psta === 1 ? 'The house is running on battery.' : p.d.psta === 2 ? 'The house is running on the generator.' : '');
    if (p.d.soc != null && p.d.soc < LOW) add(1, DPU + ' is low', p.d.soc + '%', 'dpu');
    for (const c of G.circuits) if (c.max && c.w > c.max * .8) add(0, c.title + ' is near its limit', `${W(c.w)} on a ${c.amps}a breaker`);
  }
  for (const [, title, text] of S.over || []) add(1, title, text);
  for (const u of G.batts) {   // these protect themselves, so only a text
    const most = MAXW[u.model], w = u.old || !u.have ? 0 : u.d.ao;
    if (most && w >= most * .8) add(0, u.name, w >= most ? `Too much for it to carry: using ${W(w)} of ${W(most)}. Turn something off.` : `Getting close: using ${W(w)} of ${W(most)}.`, 'u:' + u.id);
  }
  for (const u of G.units) {
    if (u.problem) add(0, u.name, u.problem, 'u:' + u.id);
    else if (u.soc != null && u.soc < LOW) add(1, u.name + ' is low', u.soc + '%' + (u.left ? ', about ' + u.left : ''), 'u:' + u.id);
  }
  if (S.backup) add(0, S.backup[1], S.backup[2]);
  for (const w of S.still || []) add(0, w[1], w[2]);
  A.sort((a, b) => b.bad - a.bad);
}
const busy = () => S.commands.find(c => c.circuit !== -13 && (c.status === 'new' || c.status === 'sending') && now - c.ts < 40);
const inputBusy = () => S.commands.find(c => c.circuit === -13 && (c.status === 'new' || c.status === 'sending') && now - c.ts < 110);
const did = c => c.circuit < 0 ? c.name : c.name + (c.want ? ' on' : ' off');
const circ = n => G.circuits.find(c => c.n === n || c.two && c.two.n === n);
const di = u => u.have && !u.old ? u.d.di : 0;
// A solar changeover switch has no sensor. It sends one set of panels to one of two units ("to" in layout.json), so the first one decides:
// DC arriving there means it's on the first, and none there while the second gets some means it's on the second.
const sunAt = u => di(u) > 30 ? now : S.sun?.[u.id] || 0;
function cam(s) {
  const [e, a] = s.to.map(t => G.batts.find(u => u.id === t));
  if (s.to.length === 1 || !e || !a) return s.to[0];
  if (di(e) > 0) return e.id;
  const recent = sunAt(e) && sunAt(e) > sunAt(a) - 3600;   // the last of the sun fades at slightly different times
  if (di(a) > 30 && !e.old && !(e.soc >= 99 && recent)) return a.id;   // a full unit takes no DC, so that alone proves nothing
  return recent ? e.id : sunAt(a) ? a.id : 0;
}
// 'Solar switch A → Apex 300'
const sunName = s => { const u = s.to.length > 1 && G.batts.find(u => u.id === cam(s)); return s.name + (u ? ' → ' + u.name : ''); };
function sunText(s) {
  const u = G.batts.find(u => u.id === cam(s));
  if (!u) return s.to.length > 1 ? 'Position not known yet' : 'No reading';
  if (di(u) <= 10) return sunAt(u) ? 'No power, last sun ' + ago(now - sunAt(u)) : 'No power now';
  return G.solar.some(o => o !== s && cam(o) === u.id) ? `Up to ${W(di(u))}, shared` : W(di(u));
}

// ---- Blackout ----
const clock = t => new Date(t * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
const lasted = s => s < 90 ? Math.max(0, Math.round(s)) + ' s' : dur(Math.round(s / 60));
let sound = null, beeped = 0, wasOut = null;
const quiet = id => { try { return localStorage.quiet === '' + id; } catch { return false; } };
function beep(notes) {   // browsers only allow sound after the page has been touched once
  try {
    sound = sound || new AudioContext(); sound.resume(); let t = sound.currentTime + .05;
    for (const f of notes) { const o = sound.createOscillator(), g = sound.createGain(); o.type = 'square'; o.frequency.value = f; g.gain.setValueAtTime(.15, t); g.gain.linearRampToValueAtTime(0, t + .28); o.connect(g).connect(sound.destination); o.start(t); o.stop(t + .3); t += .33; }
  } catch { }
}
function blackout() {
  const o = S.outage, p = G.p, d = p?.d;
  if (S.over?.length && !(o && !o.end) && Date.now() - beeped > 14000) { beeped = Date.now(); beep([880, 620, 880, 620]); }   // the Delta Pro Ultra is close to its limit
  if (!o || !p?.have) { wasOut = null; return put($('blackout'), ''); }
  const review = `<button data-open="o:${o.id}">Review</button>`;
  if (o.end) {
    if (wasOut === o.id && !quiet(o.id)) beep([660, 880]);
    wasOut = null;
    return put($('blackout'), `<div class="black over"><div class="row"><h2 class="grow">Grid is back</h2>${review}</div><p>The power was out for ${lasted(o.end - o.start)}, until ${clock(o.end)}. The ${DPU} is at ${d.soc}%.</p></div>`);
  }
  wasOut = o.id;
  if (!quiet(o.id) && Date.now() - beeped > 14000) { beeped = Date.now(); beep([880, 620, 880, 620]); }
  const big = G.circuits.filter(c => c.on === 1 && c.w > 20).sort((a, b) => b.w - a.w).slice(0, 5), n = (a, b) => `<div><small>${a}</small><strong>${b}</strong></div>`;
  put($('blackout'), `<div class="black" role="alert"><div class="row"><h2 class="grow">⚠ Blackout for ${lasted(now - o.start)}</h2>${quiet(o.id) ? '' : `<button data-quiet="${o.id}">Silence</button>`}${review}</div>`
    + (p.old ? `<p>No fresh readings from the Smart Panel. These are the last known values.</p>` : '')
    + `<div class="nums">${n(DPU, d.soc == null ? '?' : d.soc + '%')}${n('Time left at this use', d.left > 0 && d.left < 10000 ? dur(d.left) : '?')}${n('House use', W(d.uw))}${n('DC in', W(G.pv))}${n('House runs on', (SRC[d.psta] || 'Unknown').replace('Running on ', ''))}</div>`
    + (d.uw > S.dpu.safe ? `<div class="note bad">The house uses ${W(d.uw)}. The ${DPU} can give ${W(S.dpu.max)} at most, so turn something off.</div>` : '')
    + `<h3>Biggest loads</h3>${big.map(c => `<div class="ckt"><span class="no">${c.no}</span><button class="nm" data-open="c:${c.n}">${esc(c.title)}</button><span class="w">${W(c.w)}</span>${toggle(c)}</div>`).join('') || '<p class="muted">Nothing over 20w.</p>'}`
    + `<h3>On their own batteries</h3><div class="nums">${G.batts.map(u => n(esc(u.name), u.soc == null ? '?' : u.soc + '%' + (u.left ? ` <small>${u.left}</small>` : ''))).join('')}</div></div>`);
}
const reviews = {};
async function loadReview(id) { try { reviews[id] = await get('/api/outage?id=' + id); detail(); } catch { } }
function reviewHtml(id) {
  const r = reviews[id]; if (!r) return ['Power outage', '<p class="muted">Loading.</p>'];
  const end = (r.end || r.now) + (r.end ? Math.min(600, r.now - r.end) : 0), secs = end - r.start + 300, w = Math.min(400, innerWidth) - 38, pid = G.p?.id, who = i => +i === pid ? DPU : G.units.find(u => u.id === +i)?.name || 'Board ' + i;
  const socs = Object.entries(r.series).map(([i, v]) => ({ name: who(i), color: color(+i), pts: v.map(x => [x[0], x[1]]) })), use = (r.series[pid] || []).map(x => [x[0], x[2]]);
  return ['Power outage', `<div class="big">${lasted((r.end || r.now) - r.start)}</div><p>${new Date(r.start * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })} to ${r.end ? clock(r.end) : 'now'}</p>`
    + list([['House used', r.used.toFixed(2) + 'kwh'], ['Highest house use', W(r.peak)], ['DC into the ' + DPU, r.dc.toFixed(2) + 'kwh'], ...Object.entries(r.low).map(([i, v]) => ['Lowest, ' + who(i), v + '%'])])
    + '<h3>Battery levels</h3>' + plot('osoc', socs, secs, w, 170, 100, fmtPct, 'Battery levels during the outage', end)
    + (use.length ? '<h3>House use</h3>' + plot('ouse', [{ name: 'House use', color: 'var(--s1)', pts: use }], secs, w, 150, nice(Math.max(...use.map(x => x[1]))), W, 'House use during the outage', end) : '')
    + `<h3>What happened</h3><ul class="tl">${r.events.map(([t, x]) => `<li><time>${new Date(t * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', second: '2-digit' })}</time><span>${esc(x)}</span></li>`).join('')}</ul><a class="btn" href="/api/outage.csv?id=${r.id}" download>Download all ${r.readings} readings</a>`];
}

// ---- Overview ----
const meter = (v, cls = v < LOW ? 'low' : v < 50 ? 'mid' : '') => `<div class="meter"><i class="${cls}" style="width:${Math.max(0, Math.min(100, v || 0))}%"></i></div>`;   // battery: red under LOW, yellow under 50%
// How much of the unit's rated AC output is in use: yellow from 60%, red from 80%
const load = (name, w) => { const m = MAXW[name]; if (!m || w == null) return ''; const v = Math.round(w / m * 100); return `<div class="load"><small><b>Inverter ${v}%</b> ${W(w)} of ${W(m)}</small>${meter(v, v >= 80 ? 'low' : v >= 60 ? 'mid' : '')}</div>`; };
const charge = (name, soc) => `<div class="load"><small><b>Battery ${soc == null ? '?' : soc + '%'}</b> ${soc == null || !SIZE[name] ? '' : `${kwh(name, soc)} of ${kwh(name, 100)}`}</small>${meter(soc)}</div>`;
// Shown while a LoRa board gets new software over the air
const updCard = () => { const x = S.update; if (!x) return ''; const n = G.units.find(u => u.id === x.node)?.name || 'Board ' + x.node, t = x.text || ''; return `<div class="updating"><div class="row"><span class="grow"><strong>Updating LoRa board: ${esc(n)}</strong><small>${esc(t[0]?.toUpperCase() + t.slice(1))}. Its readings may pause for a bit.</small></span><b>${x.percent}%</b></div>${meter(x.percent, 'info')}</div>`; };
// One unit on Overview: four bars, always in the same order. Each is measured against that unit's own maximum.
// Normal is a calm green, so yellow and red stand out. Solar never warns: night and clouds are normal.
// The four bars of a unit, and what is wrong with it. Used on Overview and in the unit's own details.
function fourBars(o) {
  const row = (label, share, cls, text) => `<span class="ub"><span>${label}</span>${meter(share, o.old ? 'gone' : cls || 'calm')}<span class="uv">${text}</span></span>`;
  const of = (w, m) => (m && w != null ? Math.round(w / m * 100) + '% · ' : '') + W(w) + (m ? ' / ' + W(m) : ''), pct = (w, m) => m && w != null ? w / m * 100 : 0;
  const inv = pct(o.out, MAXW[o.model]), grid = o.noGrid ? 0 : pct(o.grid, o.gridMax), short = grid >= 95 && o.out > o.grid + 20;   // at its limit, and the battery makes up the rest
  const flag = o.problem || o.old ? '' : o.soc != null && o.soc < LOW ? 'Battery low' : inv >= 80 ? 'Inverter high' : short ? 'Grid input at its limit' : '';
  const bars = !o.have ? '' : row('Battery', o.soc, o.soc < LOW ? 'low' : o.soc < 50 ? 'mid' : '', o.soc == null ? '?' : plus(o.soc + '%', SIZE[o.model] ? `${kwh(o.model, o.soc)} / ${kwh(o.model, 100)}` : ''))
    + row('Inverter', inv, inv >= 80 ? 'low' : inv >= 60 ? 'mid' : '', of(o.out, MAXW[o.model]))
    + row('Grid', grid, short ? 'low' : o.gridWarn && grid >= 80 ? 'mid' : '', o.noGrid ? 'No power' : of(o.grid, o.gridMax))
    + (o.sunMax || o.sun > 10 ? row(o.sunLabel || 'Solar', pct(o.sun, o.sunMax), '', of(o.sun, o.sunMax)) : '');
  return { flag, bars };
}
function unitBars(o) {
  const { flag, bars } = fourBars(o);
  return `<button class="unit ${o.old ? 'old' : ''} ${flag ? 'bad' : o.problem ? 'warn' : ''}" data-open="${o.open}"><span class="uh"><strong>${esc(o.name)}</strong>${o.name === o.model ? '' : `<small>${esc(o.model)}</small>`}<span class="us">${flag || o.problem ? '<b>⚠</b> ' : ''}${esc(flag || o.problem || (o.old ? 'Last known: ' : '') + o.st)}${o.left ? ', ' + o.left : ''}</span></span>`
    + bars + '</button>';
}
function topBars(what) {   // the same bars at the top of a unit's details
  const o = unitList().find(o => o.open === what); if (!o?.have) return '';
  const { flag, bars } = fourBars(o);
  return `<p class="st">${flag ? `<strong><b>⚠</b> ${flag}</strong>, ` : ''}${o.old ? 'Last known: ' : ''}${esc(o.st)}${o.left ? ', ' + o.left : ''}</p><div class="four">${bars}</div>`;
}
// Its limit is in amps, so the watts it allows depend on the voltage it measures (in tenths). 120 when there is no sensible reading.
const unitVolts = v => v >= 1000 && v <= 1400 ? v / 10 : 120;
function unitList() {
  const p = G.p, d = p?.d, gas = S.dcin && !S.dcin.source, all = G.batts.map(u => ({ open: 'u:' + u.id, name: u.name, model: u.model, have: u.have, old: u.old, problem: u.problem, st: u.st, left: u.left, soc: u.soc,
    out: u.d.ao, grid: u.d.ai, gridMax: (u.amps || u.ampMax) * unitVolts(u.d.v) || GRIDMAX[u.model], gridWarn: true, noGrid: u.d.v === 0, sun: u.d.di, sunMax: SUNMAX[u.model] }));
  // The panel's own setting is how hard the DPU charges, so reaching it is normal and gets no color. The generator comes in on its solar ports.
  if (p?.have) all.push({ open: 'dpu', name: DPU, model: PRO, have: true, old: p.old, problem: p.problem, st: G.dst, left: !p.old && G.dst === 'On battery' && d.left > 0 && d.left < 10000 ? dur(d.left) + ' left' : '', soc: d.soc,
    out: G.dout, grid: G.din, gridMax: d.cw || 7200, noGrid: G.noGrid, sun: G.pv, sunMax: gas ? S.dcin.w : SUNMAX[PRO], sunLabel: gas ? 'Generator' : 'Solar' });
  return all.sort((a, b) => (SIZE[b.model] || 0) - (SIZE[a.model] || 0) || a.name.localeCompare(b.name));   // biggest battery first
}
// How close a breaker is to its limit: yellow from 80%, the most it should carry for hours, red from 100%. Amps are worked out from watts at 120 v.
const near100 = v => v >= 100 ? 'low' : v >= 80 ? 'mid' : 'calm';
const ampText = (w, max, amps) => `${Math.round(w / max * 100)}% · ${(w / max * amps).toFixed(1)}a / ${amps}a`;
const breaker = c => { if (!c.max) return ''; const w = c.on === 0 ? 0 : c.w, v = w / c.max * 100; return `<span class="cb">${meter(v, G.p.old ? 'gone' : near100(v))}<span class="uv">${ampText(w, c.max, c.amps)}</span></span>`; };
// Everything used at home right now, and where it comes from. In = out: grid + batteries + solar = running devices + charging.
// The panel's own figure (uw) leaves out what a unit runs from its battery, and counts what a unit takes from the wall, so that isn't added twice.
// What the units lose as heat ends up in charging. A unit without fresh readings is left out; what it takes from the wall still counts as running.
// Units say what comes in, not where it goes: with both grid and solar coming in, solar is taken to charge first. Only that split is a guess.
function energy() {
  const p = G.p, d = p?.d, ok = p?.have, live = G.batts.filter(u => u.have && !u.old), sum = f => live.reduce((a, u) => a + f(u.d), 0), pos = v => Math.max(0, v);
  const net = live.map(u => [u, u.d.ai + u.d.di - u.d.ao - u.d.do]), grid = ok ? pos(d.gw) : sum(d => d.ai), use = ok ? pos(d.uw) : grid, pv = ok ? pos(G.pv) : 0;
  // The Delta Pro Ultra: what the house doesn't take of grid and solar goes into it, what's missing comes out of it
  const big = grid - use + pv, bigSun = Math.min(pos(big), pv), bigGrid = pos(big) - bigSun; if (ok) net.unshift([null, big]);
  const from = use ? [(grid - bigGrid) / use, pos(-big) / use, (pv - bigSun) / use] : [0, 0, 0];   // what the wall power is made of: grid, battery, solar
  let wall = 0, own = 0, sunRun = 0, sunCharge = 0;   // the other units: charging from the wall, running from their battery, running and charging from their solar
  for (const [u, n] of net) if (u) { const c = pos(n), s = Math.min(c, u.d.di); wall += c - s; own += pos(-n); sunCharge += s; sunRun += u.d.di - s; }
  const scale = wall > use ? use / wall : 1; wall = Math.min(wall, use); const rest = use - wall;
  const w = [rest * from[0], rest * from[1] + own, rest * from[2] + sunRun, wall * from[0] + bigGrid, wall * from[1], wall * from[2] + bigSun + sunCharge], all = w.reduce((a, x) => a + x, 0);
  const raw = w.map(x => all ? x / all * 100 : 0), pct = raw.map(x => Math.floor(x + 1e-9));   // whole numbers that add up to 100
  for (let k = (all ? 100 : 0) - pct.reduce((a, x) => a + x, 0); k > 0; k--) { const n = raw.map((x, i) => x - pct[i]), m = n.indexOf(Math.max(...n)); pct[m]++; }
  return { w, pct, all, grid, bat: pos(-big) * !!ok + own, sun: pv + sum(d => d.di), net, ok, use, pv, from, scale, rest, bigGrid, bigSun, missing: G.batts.filter(u => !live.includes(u)) };
}
const ORDER = [0, 3, 2, 5, 1, 4];   // grouped by source: running on it, then charging from it
function totals() {
  const p = G.p, d = p?.d, ok = p?.have, e = energy(), old = ok ? p.old : offline; if (!ok && !e.net.length) return '';
  const sun = sunWord(e), load = ok ? near100(d.gw / MAIN / 2.4) : '';
  const src = ['grid', 'battery', sun], cls = k => old ? 'gone' : 'src' + k % 3 + (k > 2 ? ' chg' : ''), part = k => e.w[k] >= 1 ? `<i class="${cls(k)}" style="flex:${e.w[k]} 1 0"></i>` : '';
  const row = k => `<button class="ub" data-open="h:${k}"><span>${k > 2 ? 'Charging from' : 'Running on'} ${src[k % 3]}</span><span class="meter"><i class="${cls(k)}" style="width:${e.all ? e.w[k] / e.all * 100 : 0}%${e.w[k] >= 1 ? ';min-width:3px' : ''}"></i></span><span class="uv"><span>${e.pct[k]}%</span><span>${W(e.w[k])}</span></span></button>`;
  return `<div class="card totals ${old ? 'old' : ''}"><button class="home" data-open="h:all"><span class="uh"><span class="hl">Home use</span><strong>${W(e.all)}</strong><span class="us">${old ? 'Last known: ' : ''}${!ok ? '' : G.noGrid ? '<b class="down">Grid is down</b>' : `Grid <b class="${old ? '' : load === 'low' ? 'down' : load === 'mid' ? 'high' : ''}">${(e.grid / 240).toFixed(1)}a / ${MAIN}a</b>`}</span></span><span class="meter two">${ORDER.map(part).join('')}</span></button>`
    + ORDER.filter(k => k !== 4 || e.w[4] >= 1).map(row).join('')
    + (e.missing.length ? `<p class="muted small">No fresh readings, so not fully counted: ${esc(e.missing.map(u => u.name).join(', '))}.</p>` : '') + '</div>';
}
const sunWord = e => !(e.ok && S.dcin && !S.dcin.source && G.pv > 10) ? 'solar' : e.sun - G.pv > 10 ? 'solar/generator' : 'generator';
// ---- How a Home use bar is worked out ---- The lines behind energy().w[k]: [what it opens, name, watts, where that number comes from]. They always add up to the bar.
const wt = x => Math.round(x).toLocaleString() + 'w';
function lines(e, k) {
  const out = [], add = (...x) => Math.abs(x[2]) > 1e-9 && out.push(x), f = e.from, src = k % 3, part = src === 0 ? 'grid' : src === 1 ? 'battery' : 'solar or generator';
  const units = e.net.filter(([u]) => u).map(([u, n]) => { const c = Math.max(0, n), s = Math.min(c, u.d.di); return { u, n, s, wall: (c - s) * e.scale, inn: u.d.ai + u.d.di, out: u.d.ao + u.d.do }; });
  const flow = x => `Takes in ${wt(x.inn)}, gives out ${wt(x.out)}` + (x.s < .5 ? '' : k === 5 ? (x.wall < .5 ? '' : `. ${wt(x.s)} is its own solar`) : `. The other ${wt(x.s)} is solar`), share = f[src] > .005 && f[src] < .995 ? `. ${Math.round(f[src] * 100)}% of the wall power is ${part}` : '';
  if (k === 0) {
    add(e.ok ? 'grid' : '', 'Grid coming in', e.grid, e.ok ? 'Measured by the Smart Panel' : 'Measured by the units');
    add('dpu', `Charging the ${DPU}`, -e.bigGrid, 'Not used by devices');
    for (const x of units) add('u:' + x.u.id, `Charging the ${x.u.name}`, -x.wall * f[0], flow(x));
  } else if (k < 3) {
    add('dpu', DPU, e.rest * f[k], k === 1 ? "What the grid and its solar input don't cover" : `${wt(e.pv)} coming in, this part goes to the house`);
    for (const x of units) if (k === 1) add('u:' + x.u.id, x.u.name, Math.max(0, -x.n), `Gives out ${wt(x.out)}, takes in ${wt(x.inn)}`); else add('u:' + x.u.id, x.u.name, x.u.d.di - x.s, `${wt(x.u.d.di)} solar in` + (x.s >= .5 ? `, ${wt(x.s)} of it charges the battery` : ''));
  } else {
    if (k !== 4) add('dpu', DPU, k === 3 ? e.bigGrid : e.bigSun, k === 3 ? `${wt(e.grid)} from the grid, the house uses ${wt(e.use)}` : `${wt(e.pv)} coming in, this part goes into the battery`);
    for (const x of units) add('u:' + x.u.id, x.u.name, x.wall * f[src] + (k === 5 ? x.s : 0), (k === 5 && x.wall * f[2] < .5 ? `${wt(x.u.d.di)} solar in` + (x.u.d.di - x.s >= .5 ? `, ${wt(x.u.d.di - x.s)} of it runs devices` : '') : flow(x)) + (x.wall * f[src] >= .5 ? share : ''));
  }
  return out;
}
const WHY = ["What your devices use straight from the grid. That's all the grid power coming in, minus what goes into charging.",
  'What your devices use from batteries. For each unit, that is what it gives out minus what it takes in.',
  'Power used by your devices the moment it comes in, instead of going into a battery.',
  'Grid power going into batteries. For each unit, that is what it takes in minus what it gives out.',
  'One battery charging another. This happens when a battery powers the house and other units are plugged into it.',
  'Power that comes in and goes into a battery.'];
const line = (open, name, w, sub, cls = '') => { const t = open ? 'button' : 'div'; return `<${t} class="link sum ${cls}"${open ? ` data-open="${open}"` : ''}><span>${esc(name)}${sub ? `<small>${esc(sub)}</small>` : ''}</span><b>${w < -.5 ? '−' + wt(-w) : wt(w)}</b></${t}>`; };
const left = e => e.missing.length ? `<p class="muted small">No fresh readings, so not counted: ${esc(e.missing.map(u => u.name).join(', '))}.</p>` : '';
function explain(k) {
  const e = energy(), rows = lines(e, k).filter(x => Math.abs(x[2]) >= .5);
  return `<div class="big">${W(e.w[k])}</div><p>${e.pct[k]}% of Home use, ${wt(e.w[k])} of ${wt(e.all)}.</p><p class="muted">${WHY[k]}</p><h3>Right now</h3>` + (rows.length ? rows.map(x => line(...x)).join('') + line('', 'Total', e.w[k], '', 'end') : '<p>Nothing at the moment.</p>')
    + (k > 2 ? '<p class="muted small">The little that units lose as heat counts as charging.</p>' : '')
    + (k !== 1 && k !== 4 && e.net.some(([u]) => u && u.d.ai > 5 && u.d.di > 5) ? "<p class=\"muted small\">Estimate: when a unit takes in grid and solar together, solar is counted as charging first. The units don't report which goes where.</p>" : '') + left(e);
}
function explainAll() {
  const e = energy(), sun = sunWord(e), src = ['grid', 'battery', sun];
  return `<div class="big">${W(e.all)}</div><p class="muted">All the power used at home right now: what your devices run on, plus what goes into charging batteries.</p><h3>Where it goes</h3>`
    + ORDER.filter(k => k !== 4 || e.w[4] >= 1).map(k => line('h:' + k, `${k > 2 ? 'Charging from' : 'Running on'} ${src[k % 3]}`, e.w[k], `${e.pct[k]}%`)).join('') + line('', 'Total', e.all, '', 'end')
    + '<h3>Where it comes from</h3>' + line('', 'Grid', e.grid, e.ok ? `${(e.grid / 240).toFixed(1)}a of ${MAIN}a, which is watts divided by 240 volts` : '') + line('', sun[0].toUpperCase() + sun.slice(1), e.sun, 'Everything the units take in') + line('', 'Batteries', e.bat, 'What they give out beyond what they take in') + line('', 'Total', e.grid + e.sun + e.bat, '', 'end')
    + '<p class="muted small">Both totals should be the same. Lines are rounded, so they can be off by a watt or two.</p>' + left(e);
}
function toggle(c) {
  if (![0, 1, -2].includes(c.on)) return '<span></span>';
  const b = busy(), mine = b && b.circuit === c.n;
  return `<button class="tog ${c.on === -2 ? 'half' : ''} ${mine ? 'busy' : ''}" role="switch" aria-checked="${c.on === 1}" aria-label="${esc(c.title)}" title="${c.on ? 'Turn off' : 'Turn on'}" data-c="${c.n}" data-want="${c.on ? 0 : 1}" ${G.p.old || b ? 'disabled' : ''}></button>`;
}
// Sun forecast, from Open-Meteo: how much of a cloudless day's sun is expected. Only shown, nothing is controlled by it.
const sunWords = d => (d.pct >= 75 ? 'Sunny' : d.pct >= 45 ? 'Partly sunny' : d.pct >= 20 ? 'Mostly cloudy' : 'Very little sun') + (d.sky ? `, ${d.sky}` : ''), hour = h => new Date(2000, 0, 1, h).toLocaleTimeString([], { hour: 'numeric' });
const KWH1 = x => x.toFixed(1), howLong = m => m >= 60 ? `${Math.round(m / 60)}h` : `${m} min`;
// Solar of a day on the same scale as the Sun bar above it (the whole bar = a clear day): pale = forecast, solid = made so far, tick = expected by now.
function solarBar(d, got) {
  const all = d.pct > 0 && d.kwh > 0 ? d.kwh / d.pct * 100 : Math.max(got || 0, .1), at = x => Math.max(0, Math.min(100, x / all * 100)).toFixed(1);
  return `<div class="ub"><span>Solar</span><div class="meter plan"><i class="src2 pale" style="width:${at(d.kwh)}%"></i>${got == null ? '' : `<i class="src2" style="width:${at(got)}%"></i>`}${d.by > 0 ? `<b style="left:${at(d.by)}%"></b>` : ''}</div><span class="uv">${got == null ? `about ${KWH1(d.kwh)}kwh` : `${KWH1(got)} of ${KWH1(d.kwh)}kwh`}</span></div>`;
}
function sunCard() {
  const w = S.weather; if (!w) return ''; if (!w.days.length) return '<div class="card sun"><p class="muted">Sun forecast: no answer from the weather service yet.</p></div>';
  const today = new Date().toLocaleDateString('en-CA'), size = (S.panels || []).length, t = S.sunToday;
  return `<div class="card sun">${w.days.map(d => {
    const now = d.day === today, solar = d.kwh != null && size, got = now && t ? t.kwh : null;
    const notes = [solar && d.by > 0 ? `${KWH1(d.by)}kwh expected by now` : '', solar && got != null && t.full >= 30 ? `a full battery took less for ${howLong(t.full)}` : '', solar && d.watts ? `peak ${W(d.watts)}` : '', d.from == null || d.pct < 20 ? '' : `best ${hour(d.from)} to ${hour(d.to)}`].filter(Boolean).join(' · ');
    return `<div><small>${now ? 'Today' : 'Tomorrow'}</small><strong>${sunWords(d)}</strong><div class="ub"><span>Sun</span>${meter(d.pct, 'src2')}<span class="uv">${d.pct}% of a clear day</span></div>${solar ? solarBar(d, got) : ''}${notes ? `<small>${notes.replace(/^b/, 'B')}</small>` : ''}</div>`;
  }).join('')}</div>`;
}
function overview() {
  const p = G.p, d = p?.d, ok = p?.have, o = !p || p.old ? 'old' : '';
  put($('stats'), sunCard() + totals() + updCard());
  put($('batts'), unitList().map(unitBars).join(''));
  const last = S.commands.find(c => c.done);
  put($('circuits'), !ok ? `<p class="muted">${p ? esc(p.problem) : 'No panel yet.'}</p>` : G.circuits.map(c => `<div class="ckt ${o} ${c.on === 0 ? 'off' : ''}"><span class="no">${c.no}</span><button class="nm" data-open="c:${c.n}">${esc(c.title)}<small>${c.on === 1 || c.on === 0 ? '' : c.word + (c.feeds.length ? ' · ' : '')}${c.feeds.length ? 'Feeds ' + esc(c.feeds.map(u => u.name).join(', ')) : ''}</small></button><span class="w">${c.on === 0 ? 'Off' : W(c.w)}</span>${toggle(c)}${breaker(c)}</div>`).join('')
    + (last ? `<div class="note ${last.status === 'done' ? '' : 'bad'}">Last switch, ${ago(now - last.done)}: ${esc(did(last))}. ${esc(last.text)}</div>` : ''));
}

// ---- Map ----
const bars = (n, x = 0, y = 0) => [0, 1, 2, 3].map(i => `<rect class="bar ${i < n ? 'y' : ''}" x="${x + i * 5}" y="${y + 9 - i * 3}" width="3.5" height="${3 + i * 3}" rx="1"/>`).join('');
const lora = r => r == null ? 0 : r > -70 ? 4 : r > -90 ? 3 : r > -105 ? 2 : 1, blue = r => r == null ? 0 : r > -60 ? 4 : r > -75 ? 3 : r > -88 ? 2 : 1;
const sig = n => `<svg class="sig" width="20" height="12" aria-hidden="true">${bars(n)}</svg>`;
function box(x, y, w, h, o) {
  const fit = Math.floor((w - 20 - (o.val ? o.val.length * 7.6 + 8 : 0)) / (o.cw || 7)), fit2 = Math.floor((w - 20 - (o.bars != null ? 26 : 0)) / 6.1);
  return `<g class="nd ${o.cls || ''}" ${o.open ? `data-open="${o.open}" tabindex="0" role="button"` : ''} aria-label="${esc([o.title, o.val, o.sub].filter(Boolean).join(', '))}"><title>${esc(o.title)}</title><rect class="b" x="${x}" y="${y}" width="${w}" height="${h}" rx="8"/><text class="t" x="${x + 10}" y="${y + 18}">${esc(cut(o.title, fit))}</text><text class="sub" x="${x + 10}" y="${y + h - 9}">${esc(cut(o.sub || '', fit2))}</text><text class="v" text-anchor="end" x="${x + w - 10}" y="${y + 18}">${esc(o.val || '')}</text>${o.bars != null ? bars(o.bars, x + w - 28, y + h - 20) : ''}</g>`;
}
// A line, with moving dots along it when power flows
const wire = (d, watts, cls = '') => `<path class="w ${cls}" d="${d}"/><path class="fl ${watts > 10 ? 'go' : ''}" d="${d}"/>`;
const elbow = (x1, y1, x2, y2, m = (x1 + x2) / 2) => `M${x1} ${y1}H${m}V${y2}H${x2}`;
function powerParts() {
  const p = G.p, d = p?.d, ok = p?.have, old = !p || p.old ? 'old ' : '';
  const charge = ok && G.din > G.pv + 10 && G.dout < 10;
  return { charge,
    grid: { open: 'grid', title: 'Grid', val: ok ? (G.noGrid ? 'Down' : W(d.gw)) : '?', sub: ok ? (G.noGrid ? 'No voltage' : d.gv + 'v') : 'No reading', cls: old + (ok && G.noGrid ? 'bad' : 'src') },
    gen: { open: 'gen', title: 'Solar/generator', val: ok ? W(G.pv) : '?', sub: 'EcoFlow rectifier', cls: old + (G.pv > 10 ? 'src' : '') },
    dpu: { open: 'dpu', title: DPU, val: ok && d.soc != null ? d.soc + '%' : '?', sub: ok ? plus(kwh(PRO, d.soc), G.dout > 10 ? W(G.dout) + ' out' : charge && d.soc < 100 ? 'Charging' : G.dst) : 'No reading', cls: old + (ok && d.soc != null && d.soc < LOW ? 'bad' : 'on') },
    panel: { open: 'panel', title: 'Smart Panel', val: ok ? W(d.uw) : '?', sub: ok ? SRC[d.psta] || 'Unknown' : p ? p.problem : 'Not set up', cls: old + (ok && d.psta > 2 ? 'bad' : 'on') } };
}
const cBox = c => ({ open: 'c:' + c.n, title: c.title, val: c.on === 0 ? '' : W(c.w), sub: `Circuit ${c.no} · ${c.amps ? c.amps + 'a · ' : ''}${c.word}`, cls: (G.p.old ? 'old ' : '') + (c.on === 1 ? c.max && c.w > c.max * .8 ? 'warn' : 'on' : c.on === 0 ? 'off' : c.on === 2 ? 'bad' : 'warn') });
const uBox = u => ({ open: 'u:' + u.id, title: u.name, val: u.soc == null ? '?' : u.soc + '%', sub: u.problem || plus(kwh(u.model, u.soc), u.left && SIZE[u.model] ? u.left : u.st + (u.left ? ', ' + u.left : u.out > 10 ? ', ' + W(u.out) + ' out' : '')), cls: u.old ? 'old warn' : u.soc < 20 ? 'bad' : 'on' });
const sBox = (s, i) => ({ open: 's:' + i, title: sunName(s), sub: sunText(s), cls: cam(s) && G.batts.some(u => u.id === cam(s) && di(u) > 10) ? 'src' : '' });
const cWire = c => c.on === 0 ? 'off' : c.on === 2 ? 'bad' : '';
function powerWide() {
  const P = 52, H = 42, C = G.circuits, row = {}, used = {}, live = !!G.p && !G.p.old; let n = Math.max(C.length, 6), w = '', b = '';
  C.forEach((c, i) => c.feeds.forEach((u, k) => { const r = k ? n++ : i; row[u.id] = r; used[r] = 1; }));
  G.batts.forEach(u => { if (row[u.id] == null) { row[u.id] = n; used[n++] = 1; } });
  const spot = G.solar.map(s => { let r = Math.min(...s.to.map(t => row[t] ?? 99)) - 1; if (r < 0 || r > 90 || used[r]) r = n++; used[r] = 1; return r; });
  const y = r => 6 + r * P, m = r => y(r) + H / 2, my = m((C.length || 6) / 2 - .5), Q = powerParts(), gy = my - 130, dy = my + 40, sy = my + 140;
  w += wire(elbow(200, gy + 21, 250, my - 12, 225), live && !G.noGrid ? G.p.d.gw : 0, Q.grid.cls.includes('bad') ? 'bad' : '');
  w += wire(Q.charge ? elbow(250, my + 12, 200, dy + 21, 225) : elbow(200, dy + 21, 250, my + 12, 225), live ? (Q.charge ? G.din : G.dout) : 0) + wire(`M95 ${sy}V${dy + H}`, live ? G.pv : 0);
  C.forEach((c, i) => { w += wire(elbow(410, my, 455, m(i), 432), live && c.on !== 0 ? c.w : 0, cWire(c)); b += box(455, y(i), 278, H, cBox(c));
    c.feeds.forEach(u => { w += wire(elbow(733, m(i), 780, m(row[u.id])), u.old ? 0 : u.d.ai, cWire(c)); }); });
  G.batts.forEach(u => { const r = row[u.id]; b += box(780, y(r), 210, H, uBox(u)); { w += wire(`M990 ${m(r)}H1050`, u.old ? 0 : u.out); b += box(1050, y(r), 144, H, { title: 'Output', sub: u.have ? W(u.out) : '?', cls: u.old ? 'old' : '' }); } });
  G.solar.forEach((s, i) => { const r = spot[i], at = cam(s); b += box(780, y(r), 210, H, sBox(s, i));
    s.to.forEach(t => { if (row[t] == null) return; const near = row[t] === r + 1, u = G.batts.find(u => u.id === t);
      w += wire(near ? `M885 ${y(r) + H}V${y(row[t])}` : `M990 ${m(r)}H${1012 + i * 8}V${m(row[t]) + 11}H990`, at === t ? di(u) : 0, at === t ? '' : at ? 'off' : 'maybe'); }); });
  b += box(4, gy, 196, H, Q.grid) + box(4, dy, 196, H, Q.dpu) + box(4, sy, 196, H, Q.gen) + box(250, my - 32, 160, 64, Q.panel);
  return `<svg viewBox="0 0 1200 ${6 + n * P}"><g>${w}</g><g>${b}</g></svg>`;
}
function powerNarrow() {
  const P = 50, H = 42, Q = powerParts(), live = !!G.p && !G.p.old; let y = 202, w = '', b = '', done = {};
  b += box(2, 2, 146, H, Q.grid) + box(156, 2, 222, H, Q.gen) + box(156, 66, 222, H, Q.dpu) + box(2, 130, 376, 52, Q.panel);
  w += wire('M75 44V130', live && !G.noGrid ? G.p.d.gw : 0, Q.grid.cls.includes('bad') ? 'bad' : '') + wire('M267 44V66', live ? G.pv : 0) + wire(Q.charge ? 'M267 130V108' : 'M267 108V130', live ? (Q.charge ? G.din : G.dout) : 0);
  const unit = (u, from, watts, cls) => { done[u.id] = 1; const y0 = y; w += wire(`M52 ${from}V${y + 21}H72`, watts, cls); b += box(72, y, 306, H, uBox(u)); y += P;
    G.solar.forEach((s, i) => { const at = cam(s); if (u.id !== (at || s.to[0])) return; w += wire(`M106 ${y + 21}H90V${y0 + H}`, at === u.id ? di(u) : 0, at === u.id ? '' : at ? 'off' : 'maybe'); b += box(106, y, 272, H, sBox(s, i)); y += P; }); };
  for (const c of G.circuits) { w += wire(`M14 182V${y + 21}H32`, live && c.on !== 0 ? c.w : 0, cWire(c)); b += box(32, y, 346, H, cBox(c)); const f = y + H; y += P; c.feeds.forEach(u => unit(u, f, u.old ? 0 : u.d.ai, cWire(c))); }
  G.batts.forEach(u => { if (!done[u.id]) unit(u, y + 21, 0, ''); });
  return `<svg viewBox="0 0 380 ${y}"><g>${w}</g><g>${b}</g></svg>`;
}
// Phone on its side: drawn at the real width V, so text keeps its normal size
function powerMid(V) {
  const P = 50, H = 42, C = G.circuits, Q = powerParts(), live = !!G.p && !G.p.old, row = {}, used = {}; let n = Math.max(C.length, 6), w = '', b = '';
  const L = Math.max(164, Math.round(V * .23)), cx = L + 36, rest = V - cx - 24 - 28, cw = Math.round(rest * .52), ce = cx + cw, ux = ce + 24, uw = rest - cw, ue = ux + uw, mid = L / 2, my = 98;
  C.forEach((c, i) => c.feeds.forEach((u, k) => { const r = k ? n++ : i; row[u.id] = r; used[r] = 1; }));
  G.batts.forEach(u => { if (row[u.id] == null) { row[u.id] = n; used[n++] = 1; } });
  const spot = G.solar.map(s => { let r = Math.min(...s.to.map(t => row[t] ?? 99)) - 1; if (r < 0 || r > 90 || used[r]) r = n++; used[r] = 1; return r; });
  const y = r => 6 + r * P, m = r => y(r) + H / 2;
  w += wire(`M${mid} 48V66`, live && !G.noGrid ? G.p.d.gw : 0, Q.grid.cls.includes('bad') ? 'bad' : '') + wire(Q.charge ? `M${mid} 130V150` : `M${mid} 150V130`, live ? (Q.charge ? G.din : G.dout) : 0) + wire(`M${mid} 212V192`, live ? G.pv : 0);
  C.forEach((c, i) => { w += wire(elbow(L, my, cx, m(i)), live && c.on !== 0 ? c.w : 0, cWire(c)); b += box(cx, y(i), cw, H, { ...cBox(c), cw: 7.7 });
    c.feeds.forEach(u => { w += wire(elbow(ce, m(i), ux, m(row[u.id])), u.old ? 0 : u.d.ai, cWire(c)); }); });
  G.batts.forEach(u => { b += box(ux, y(row[u.id]), uw, H, { ...uBox(u), cw: 7.7 }); });
  G.solar.forEach((s, i) => { const r = spot[i], at = cam(s); b += box(ux, y(r), uw, H, sBox(s, i));
    s.to.forEach(t => { if (row[t] == null) return; const near = row[t] === r + 1, u = G.batts.find(u => u.id === t);
      w += wire(near ? `M${ux + uw / 2} ${y(r) + H}V${y(row[t])}` : `M${ue} ${m(r)}H${ue + 10 + i * 8}V${m(row[t]) + 11}H${ue}`, at === t ? di(u) : 0, at === t ? '' : at ? 'off' : 'maybe'); }); });
  b += box(2, 6, L - 2, H, Q.grid) + box(2, 66, L - 2, 64, Q.panel) + box(2, 150, L - 2, H, Q.dpu) + box(2, 212, L - 2, H, Q.gen);
  return `<svg viewBox="0 0 ${V} ${6 + n * P}"><g>${w}</g><g>${b}</g></svg>`;
}
function radio(wide, V = 1200) {   // V under 1200: phone on its side
  const mid = V < 1200, bw = mid ? Math.floor((V - 266) / 2) : 260, hx = mid ? 2 : 20, he = mid ? 192 : 230, bx = mid ? 228 : 470, dx = mid ? V - bw - 2 : 900;
  const P = mid ? 52 : wide ? 64 : 104, H = 42, U = G.units, top = wide ? 6 : 66, h = top + U.length * P, hy = wide ? h / 2 - 24 : 2; let w = '', b = '';
  const hub = { open: 'hub', title: 'Grid Keeper hub', sub: 'Raspberry Pi 5 with LoRa', cls: offline ? 'bad' : 'src' };
  U.forEach((u, i) => {
    const y = top + i * P, heard = !u.lost && !offline, link = heard && u.have && !u.old;
    const board = { open: 'u:' + u.id, title: 'LoRa board ' + u.id, val: u.gap == null ? '' : ago(u.gap), sub: u.lost ? u.problem : `LoRa ${Math.round(u.rssi)} dBm`, bars: heard ? lora(u.rssi) : 0, cls: heard ? 'on' : 'warn' };
    const dev = { open: 'u:' + u.id, title: u.name, sub: link ? `Bluetooth ${u.d.bt} dBm` : u.lost ? 'Unknown' : 'Bluetooth link lost', bars: link ? blue(u.d.bt) : 0, cls: link ? 'on' : 'old warn' };
    w += wide ? wire(elbow(bx, y + 21, he, hy + 24), heard ? 99 : 0, heard ? '' : 'bad') + wire(`M${dx} ${y + 21}H${bx + bw}`, link ? 99 : 0, link ? '' : 'bad') : wire(`M32 ${y + 21}H14V50`, heard ? 99 : 0, heard ? '' : 'bad') + wire(`M72 ${y + 71}H52V${y + H}`, link ? 99 : 0, link ? '' : 'bad');
    b += wide ? box(bx, y, bw, H, board) + box(dx, y, bw, H, dev) : box(32, y, 346, H, board) + box(72, y + 50, 306, H, dev);
  });
  return `<svg viewBox="0 0 ${wide ? V : 380} ${h}"><g>${w}</g><g>${b + (wide ? box(hx, hy, he - hx, 48, hub) : box(2, hy, 376, 48, hub))}</g></svg>`;
}
function map() {
  const V = $('map').clientWidth, mid = V >= 540 && V < 1000, wide = V >= 540;
  put($('map'), mode === 'radio' ? radio(wide, mid ? V : 1200) : mid ? powerMid(V) : wide ? powerWide() : powerNarrow());
  document.querySelectorAll('[data-mode]').forEach(b => b.setAttribute('aria-pressed', b.dataset.mode === mode));
  $('mapnote').textContent = mode === 'radio' ? 'Moving dots show readings arriving. Select a device for its details.' : 'Moving dots show power flowing. Select anything for its details.' + (G.solar.some(s => s.to.length > 1 && !cam(s)) ? ' The cam switch position shows once its solar has produced.' : '');
}

// ---- Charts ----
const plots = {}, fmtPct = v => Math.round(v) + '%';
const stamp = (t, secs) => new Date(t * 1000).toLocaleString([], secs > 86400 ? { month: 'short', day: 'numeric', hour: 'numeric' } : { hour: 'numeric', minute: '2-digit' });
// series: [{name, color, pts: [[time, value]]}]
function plot(id, series, secs, w, h, top, fmt, label, end = Date.now() / 1000) {
  const L = 52, R = w - 10, T = 10, B = h - 26, gap = Math.max(300, secs / 100), Y = v => B - v / top * (B - T), X = t => R - (end - t) / secs * (R - L);
  plots[id] = { series, secs, end, w, L, R, fmt };
  let g = [0, .25, .5, .75, 1].map(f => `<line x1="${L}" x2="${R}" y1="${Y(f * top)}" y2="${Y(f * top)}" stroke="#2a303a"/><text class="sub" x="${L - 8}" y="${Y(f * top) + 4}" text-anchor="end">${fmt(f * top)}</text>`).join('');
  g += [0, .5, 1].map(f => `<text class="sub" x="${L + f * (R - L)}" y="${h - 6}" text-anchor="${['start', 'middle', 'end'][f * 2]}">${stamp(end - secs * (1 - f), secs)}</text>`).join('');
  for (const s of series) { let p = '', last = 0; for (const [t, v] of s.pts) { if (t < end - secs) continue; p += `${t - last > gap ? 'M' : 'L'}${X(t).toFixed(1)} ${Y(v).toFixed(1)}`; last = t; } g += `<path d="${p}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>`; }
  return `<div class="plot" data-plot="${id}"><svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" role="img" aria-label="${esc(label)}">${g}<line class="cross" data-keep y1="${T}" y2="${B}" stroke="#8f98a4" visibility="hidden"/></svg><div class="tip" data-keep hidden></div></div>`
    + (series.length > 1 ? `<div class="legend">${series.map(s => `<span><i style="background:${s.color}"></i>${esc(s.name)}</span>`).join('')}</div>` : '');
}
document.addEventListener('pointermove', e => {
  const el = e.target.closest?.('[data-plot]');
  document.querySelectorAll('.tip').forEach(t => { if (t.parentNode !== el) { t.hidden = true; t.parentNode.querySelector('.cross').setAttribute('visibility', 'hidden'); } });
  if (!el) return;
  const c = plots[el.dataset.plot], x = Math.min(c.R, Math.max(c.L, e.clientX - el.getBoundingClientRect().left)), t = c.end - (c.R - x) / (c.R - c.L) * c.secs, tip = el.querySelector('.tip'), cross = el.querySelector('.cross');
  const rows = c.series.map(s => { if (!s.pts.length) return ''; const p = s.pts.reduce((a, q) => Math.abs(q[0] - t) < Math.abs(a[0] - t) ? q : a); return Math.abs(p[0] - t) < Math.max(120, c.secs / 60) ? `<div><i style="background:${s.color}"></i>${esc(s.name)} ${c.fmt(p[1])}</div>` : ''; }).join('');
  tip.hidden = !rows; tip.innerHTML = `<b>${stamp(t, c.secs)}</b>${rows}`; tip.style.left = x > c.w / 2 ? '' : x + 12 + 'px'; tip.style.right = x > c.w / 2 ? c.w - x + 12 + 'px' : '';
  cross.setAttribute('x1', x); cross.setAttribute('x2', x); cross.setAttribute('visibility', 'visible');
});
const names = u => u.d.panel ? DPU : u.name;
const nice = v => { const s = 10 ** Math.floor(Math.log10(Math.max(v, 100))); return [1, 2, 4, 6, 8, 10].find(k => k * s >= v) * s; };
// Kwh per day. Devices = the three "running" parts. Charging is kept apart: a battery's power counts again when it's used, so adding both would count it twice.
const KW = x => x.toFixed(x < 10 ? 2 : 1);
// ---- Settings ---- Filled in once when the page is opened, so typing isn't overwritten by the next refresh
let filled = false;
function fillSettings() {
  if (filled || !S?.settings) return; filled = true;
  $('setPrice').value = S.settings.prices.at(-1)?.[1] ?? ''; $('setLow').value = S.settings.low; $('setMain').value = S.settings.main; $('setNote').textContent = '';
  document.querySelectorAll('[data-alert]').forEach(b => b.checked = !S.settings.quiet.includes(b.dataset.alert));
  $('place').value = S.weather?.place || ''; $('grps').innerHTML = (S.panels || []).map(groupRow).join(''); $('solNote').textContent = ''; groupSum(); solWas();
  get('/api/status').then(r => { sys = r; sysBox(); versionBox(); }).catch(() => { });
}
let sys = null;
function sysBox() {
  const days = s => s < 5400 ? Math.round(s / 60) + ' min' : s < 172800 ? Math.round(s / 3600) + ' h' : Math.round(s / 86400) + ' days';
  put($('sys'), `<dl>${[['Last backup', !sys ? '?' : sys.backup ? ago(now - sys.backup) : 'None yet'], ['Hub running for', sys?.up ? days(sys.up) : '?'], ['Storage free', sys ? `${(sys.free / 1e9).toFixed(0)} of ${(sys.size / 1e9).toFixed(0)} GB` : '?']].map(([a, b]) => `<dt>${a}</dt><dd>${esc(b)}</dd>`).join('')}</dl>`);
}
function versionBox() {   // versions, and one line for each board: signal, last heard, version
  const v = sys?.versions, ua = navigator.userAgent, app = /GridKeeper\/([\d.]+)/.exec(ua)?.[1], inApp = app || /; wv\)/.test(ua), bad = x => `<b class="high">⚠</b> ${esc(x)}`;
  const word = u => u.lost ? 'Not heard' : ['Very weak', 'Weak', 'Fair', 'Good', 'Good'][lora(u.rssi)] || '?', row = (a, b, warn) => `<dt>${esc(a)}</dt><dd>${warn ? bad(b) : esc(b)}</dd>`;
  const ver = u => { if (!v) return ''; const id = sys.boards[u.id], b = v.boards[id], fine = b === v.board || (v.enough[u.model] || []).includes(b); return !id ? 'Asking' : fine ? esc(b) : bad(b ? `${b}, ${v.board} is available` : `Unknown (${id})`); };
  put($('vers'), (v ? `<dl>${row('Grid Keeper', v.version)}${inApp ? row('This app', app ? app + (app === v.app ? '' : `, ${v.app} is available`) : `Older than ${v.app}`, app !== v.app) : row('Newest phone app', v.app)}</dl>${app && app !== v.app && +app.split('.')[1] >= 7 ? '<p><a class="btn" href="/app/update">Update this app</a></p>' : ''}` : '')
    + `<div class="bd"><h3>LoRa board</h3><h3>Signal</h3><h3>Version</h3>${G.units.map(u => `<span>${esc(u.name)}</span><span>${u.rssi == null ? 'Never heard' : `${sig(u.lost ? 0 : lora(u.rssi))}${word(u)}, ${ago(u.gap)}`}</span><span>${ver(u)}</span>`).join('')}</div>`
    + (v ? `<details${$('vers').querySelector('details')?.open ? ' open' : ''}><summary>What changed</summary>${v.list.map(x => `<h3>${esc(x.version)}, ${new Date(x.date + 'T12:00').toLocaleDateString([], { month: 'long', day: 'numeric', year: 'numeric' })}</h3><ul>${x.notes.map(n => `<li>${esc(n)}</li>`).join('')}</ul>`).join('')}</details>` : ''));
}
// Solar panel groups: name, how many, watts of one
const groupRow = g => `<div class="grp"><input class="gn" maxlength="40" aria-label="Name" placeholder="Name" value="${esc(g.name)}"><input class="gc" inputmode="numeric" aria-label="Number of panels" value="${g.count}"><span>×</span><input class="gw" inputmode="numeric" aria-label="Watts of one panel" value="${g.watts}"><span>w</span><button type="button" class="gx" aria-label="Remove ${esc(g.name)}">✕</button></div>`;
const groupSum = () => { const n = [...document.querySelectorAll('.grp')].reduce((a, r) => a + (+r.querySelector('.gc').value * +r.querySelector('.gw').value || 0), 0); $('grpSum').textContent = n ? `${n.toLocaleString()}w of panels` : ''; };
$('grpAdd').onclick = () => { if (document.querySelectorAll('.grp').length < 8) $('grps').insertAdjacentHTML('beforeend', groupRow({ name: '', count: '', watts: '' })); groupSum(); };
$('grps').onclick = e => { if (e.target.closest('.gx')) { e.target.closest('.grp').remove(); groupSum(); } };
$('grps').oninput = groupSum;
// One Save for the location and the panels: sends only what was changed here, so an old page doesn't undo what another device saved
const plain = l => JSON.stringify(l.map(g => [g.name, g.count, g.watts])), was = { place: '', groups: '[]' }, solWas = () => { was.place = S.weather?.place || ''; was.groups = plain(S.panels || []); };
$('solForm').onsubmit = async e => {
  e.preventDefault(); const say = x => $('solNote').textContent = x, num = x => /^\d+$/.test(x.trim()) ? +x : null, place = $('place').value.trim();
  const groups = [...document.querySelectorAll('.grp')].map(r => ({ name: r.querySelector('.gn').value.trim(), count: num(r.querySelector('.gc').value), watts: num(r.querySelector('.gw').value) }));
  const send = async (path, body) => { const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }), a = await r.json(); if (!r.ok) throw Error(a.error); return a; };
  const moved = place !== was.place; let step = '';
  say('Saving…');
  try {
    if (plain(groups) !== was.groups) { const a = await send('/api/panels', { groups }); S.panels = a.panels; S.weather = a.weather; $('grps').innerHTML = a.panels.map(groupRow).join(''); groupSum(); was.groups = plain(a.panels); step = 'The panels are saved. '; }
    if (moved) { S.weather = (await send('/api/place', { place })).weather; $('place').value = was.place = S.weather?.place || ''; }
    say(''); toast(moved && S.weather ? `Saved. Forecast for ${S.weather.place}. Wrong place? Add the state after a comma, or use the ZIP code.` : S.weather ? 'Saved.' : 'Saved. The forecast is off until you enter a location.');
  } catch (x) { say(step + (x instanceof TypeError || x instanceof SyntaxError ? 'No answer from the hub. Try again.' : x.message)); }
  render();
};
$('pwForm').onsubmit = async e => {
  e.preventDefault(); const f = $('pwForm'), say = x => $('pwNote').textContent = x, [old, a, b] = ['pwOld', 'pwNew', 'pwAgain'].map(i => $(i).value);
  if (a.length < 10) return say('Use at least 10 characters for the new password.');
  if (a !== b) return say("The new passwords don't match.");
  try {
    const r = await fetch('/api/password', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ old, new: a }) }), j = await r.json();
    if (!r.ok) return say(j.error); f.reset(); say(''); toast('Password changed. Sign in again on your other devices.');
  } catch { say("No answer from the hub. If the old password doesn't work anymore, use the new one."); }
};
$('setForm').onsubmit = async e => {
  e.preventDefault(); const t = $('setPrice').value.trim().replace(',', '.'), price = t === '' ? null : +t, say = x => $('setNote').textContent = x;
  if (price !== null && !(price >= 1 && price <= 200)) return say('Enter the price in cents, from 1 to 200. For example 14.5');
  try {
    const r = await fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ price, low: +$('setLow').value, main: +$('setMain').value, quiet: [...document.querySelectorAll('[data-alert]')].filter(b => !b.checked).map(b => b.dataset.alert) }) }), a = await r.json();
    if (!r.ok) return say(a.error === 'bad request' ? 'Not saved. Reload the page and try again.' : a.error);
    S.settings = a; daysAt = 0; say(''); derive(); render(); toast('Saved.');
  } catch { say('No answer from the hub, so this may not be saved. Try again.'); }
};
let daysAt = 0, days = null;
const bought = d => d.kwh[0] + d.kwh[3], sunny = d => Math.max(0, d.kwh[2] + d.kwh[5] - (d.gen || 0));   // a generator's power isn't free, so it's kept out of the savings
const usd = x => '$' + x.toFixed(2), cost = (d, k, word = '') => d.price ? ` (${usd(k * d.price / 100)}${word})` : '';
const used = d => d.kwh[0] + d.kwh[1] + d.kwh[2], dayName = d => new Date(d.day * 1000).toDateString() === new Date().toDateString() ? 'Today' : new Date(d.day * 1000).toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric' });
// Adds up days, or parts of them. Each keeps its own price, so the money is right when the price changed in between.
function total(list) {
  const t = { kwh: [0, 0, 0, 0, 0, 0], minutes: 0, counted: 0, gen: 0, circuits: {}, paid: {}, grid: 0, saved: 0, price: list.every(d => d.price) };
  for (const d of list) { const p = (d.price || 0) / 100; d.kwh.forEach((x, k) => t.kwh[k] += x); t.minutes += d.minutes; t.counted += d.counted; t.gen += d.gen; t.grid += bought(d) * p; t.saved += sunny(d) * p; for (const [n, x] of Object.entries(d.circuits)) { t.circuits[n] = (t.circuits[n] || 0) + x; t.paid[n] = (t.paid[n] || 0) + x * p; } }
  return t;
}
// Which time the History page shows. A week and 30 days start at midnight, so the days listed add up to the total.
function span() {
  const v = $('range').value, d = new Date(); d.setHours(0, 0, 0, 0);
  if (v === 'today' || v.endsWith('d')) { d.setDate(d.getDate() - (parseInt(v) || 1) + 1); const since = d / 1000; return { since, secs: Math.max(600, Date.now() / 1000 - since), days: true }; }
  return { since: Date.now() / 1000 - v, secs: +v, days: false };
}
const partly = (min, secs) => min >= secs / 60 * .95 - 5 ? '' : `Only ${min < 90 ? min + ' min' : min < 2880 ? Math.round(min / 60) + ' h' : (min / 1440).toFixed(1) + ' days'} of it recorded.`;
const autoText = d => { if (!d.auto) return 'not recorded'; const on = Object.entries(d.auto).filter(([, h]) => h > 0).map(([n, h]) => `${G.units.find(u => u.id === +n)?.name || 'Board ' + n} ${h}h`).join(', '); return (on || 'off') + (d.autoFrom ? ` (recorded since ${clock(d.autoFrom)})` : ''); };
const shares = d => used(d) > .005 ? [['Grid', 0], ['Solar', 2], ['Battery', 1]].map(([x, k]) => `${x} ${Math.round(d.kwh[k] / used(d) * 100)}%`).join(' · ') : '';
const srcBar = (d, top) => `<span class="meter two"><span style="width:${top ? used(d) / top * 100 : 0}%">${[0, 2, 1].map(k => d.kwh[k] > .005 ? `<i class="src${k}" style="flex:${d.kwh[k]} 1 0"></i>` : '').join('')}</span></span>`;
const dayKey = d => new Date(d.day * 1000).toLocaleDateString('en-CA'), couldOf = d => d.minutes >= 1300 ? S.weather?.could?.[dayKey(d)] : null;   // what the panels could have made, whole days only
function couldLine(list) {
  const l = list.filter(d => couldOf(d) != null); if (!l.length) return ''; const c = l.reduce((a, d) => a + couldOf(d), 0), g = l.reduce((a, d) => a + sunny(d), 0);
  return `<p class="muted small">On ${l.length === 1 ? 'the 1 full day' : `the ${l.length} full days`} here, your panels could have made about ${KW(c)}kwh and ${KW(g)}kwh came in. Full batteries take less solar.</p>`;
}
function dayCard(list, at) {
  if (!list.length) { put($('h-daynums'), ''); return put($('h-days'), '<p class="muted">Nothing recorded in this time.</p>'); }
  const t = total(list), tile = (name, big, sub) => `<div><small>${name}</small><strong>${big}</strong><small>${sub}</small></div>`, many = at.days && list.length > 1, top = Math.max(.01, ...list.map(used));
  put($('h-days'), `<div class="tiles">${tile('Your devices used', KW(used(t)) + 'kwh', shares(t))}${t.price ? tile('Grid cost', usd(t.grid), KW(bought(t)) + 'kwh bought') + tile('Solar saved', usd(t.saved), KW(sunny(t)) + 'kwh from solar') : tile('Grid', KW(bought(t)) + 'kwh', 'bought') + tile('Solar', KW(sunny(t)) + 'kwh', 'came in')}${t.gen > .005 ? tile('Generator', KW(t.gen) + 'kwh', 'came in') : ''}</div>`
    + `<div class="key"><span><i class="src0"></i>Grid</span><span><i class="src2"></i>Solar</span><span><i class="src1"></i>Battery</span></div><div class="sumbar">${srcBar(t, used(t))}</div>`
    + (partly(t.minutes, at.secs) ? `<p class="muted small">${partly(t.minutes, at.secs)}</p>` : '') + (t.price ? '' : '<p class="muted small">Enter your electricity price on the Settings page to see costs.</p>')
    + (at.days ? couldLine(list) : '') + (many ? '<h3>Each day</h3>' + list.map(d => `<div class="day"><span class="dn"><strong>${dayName(d)}</strong>${d.minutes >= 1400 || dayName(d) === 'Today' ? '' : `<small>${Math.round(d.minutes / 60)}h of data</small>`}</span>${srcBar(d, top)}<span class="uv">${KW(used(d))}kwh</span><small class="dt">${shares(d)}<br>Grid bought ${KW(bought(d))}kwh${cost(d, bought(d))} · solar in ${KW(sunny(d))}kwh${cost(d, sunny(d), ' saved')}${couldOf(d) == null ? '' : ` of about ${KW(couldOf(d))}kwh possible`}${d.gen > .005 ? ` · generator in ${KW(d.gen)}kwh` : ''} · Automatic: ${esc(autoText(d))}</small></div>`).join('')
      : at.days ? `<p class="muted small">Automatic: ${esc(autoText(list[0]))}</p>` : ''));
  const row = (name, d, cls = '') => `<tr class="${cls}"><td style="white-space:nowrap">${name}</td>${ORDER.map(k => `<td class="n">${d.kwh[k].toFixed(2)}</td>`).join('')}</tr>`;
  put($('h-daynums'), `<div class="scroll"><table><tr><th>Kwh</th>${['Running on grid', 'Charging from grid', 'Running on solar', 'Charging from solar', 'Running on battery', 'Charging from battery'].map(x => `<th class="n">${x}</th>`).join('')}</tr>${many ? list.map(d => row(dayName(d), d)).join('') : ''}${row('Total', t, 'end')}</table></div>`);
}
function circuitCard(list, at) {   // kwh per circuit, the biggest first; the halves of a 240 V pair are added up
  const t = total(list); if (!t.counted || !G.p) return put($('h-ckt'), '<p class="muted">Nothing recorded in this time.</p>');
  const both = (o, c) => (o[c.n] || 0) + (c.two ? o[c.two.n] || 0 : 0), rows = G.circuits.map(c => [c, both(t.circuits, c), both(t.paid, c)]).sort((a, b) => b[1] - a[1]), all = rows.reduce((a, r) => a + r[1], 0), paid = rows.reduce((a, r) => a + r[2], 0), top = Math.max(.001, rows[0]?.[1]), $$ = x => t.price ? ` (${usd(x)})` : '';
  put($('h-ckt'), (partly(t.counted, at.secs) ? `<p class="muted small">${partly(t.counted, at.secs)} Anything that ran outside that isn't in this list.</p>` : '') + rows.map(([c, k, m]) => `<button class="ub ck" data-open="c:${c.n}"><span>${esc(c.title)}</span><span class="meter"><i class="info" style="width:${k / top * 100}%"></i></span><span class="uv">${all ? Math.round(k / all * 100) : 0}% · ${KW(k)}kwh${$$(m)}</span></button>`).join('')
    + `<div class="ub ck end"><span>Total</span><span></span><span class="uv">${KW(all)}kwh${$$(paid)}</span></div><p class="muted small">A circuit that feeds a battery counts what the battery takes in.</p>`);
}
async function history() {
  if (page() !== 'history' || !S) return;
  const at = span(), { secs, since } = at, shown = $('range').value; let H, log, outs, list;
  try { [H, log, outs] = await Promise.all([get('/api/history?s=' + Math.round(secs)), get('/api/log'), get('/api/outages')]); } catch { return; }
  try { if (at.days) { if (Date.now() - daysAt > 60000) { days = await get('/api/days'); daysAt = Date.now(); } list = days.filter(d => d.day >= since - 1); } else list = await get('/api/days?s=' + secs); } catch { list = []; }
  if (page() !== 'history' || shown !== $('range').value) return;   // another time was chosen meanwhile
  dayCard(list, at); circuitCard(list, at);
  const w = $('h-soc').clientWidth, live = G.units.filter(u => H[u.id]), panel = G.p && H[G.p.id];
  put($('h-soc'), live.length ? plot('soc', live.map(u => ({ name: names(u), color: color(u.id), pts: H[u.id] })), secs, w, 240, 100, fmtPct, 'Battery level over time') : '<p class="muted">Collecting data.</p>');
  put($('h-nums'), `<div class="scroll"><table><tr><th>Battery</th><th class="n">Lowest</th><th class="n">Highest</th><th class="n">Latest</th></tr>${live.map(u => { const v = H[u.id].map(p => p[1]); return `<tr><td>${esc(names(u))}</td><td class="n">${Math.min(...v)}%</td><td class="n">${Math.max(...v)}%</td><td class="n">${v.at(-1)}%</td></tr>`; }).join('')}</table></div>`);
  put($('h-use'), panel ? plot('use', [{ name: 'House use', color: 'var(--s1)', pts: panel.map(p => [p[0], p[3]]) }], secs, w, 200, nice(Math.max(...panel.map(p => p[3]))), W, 'House use over time') : '<p class="muted">Collecting data.</p>');
  const inside = outs.filter(o => (o.end || Infinity) >= since), older = outs.filter(o => !inside.includes(o)), out = l => l.map(o => link('o:' + o.id, new Date(o.start * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }), o.end ? `${lasted(o.end - o.start)}, ${o.soc0}% to ${o.soc1}%` : 'Going on now')).join('');
  put($('outs'), (inside.length ? out(inside) + `<p>Total: ${inside.length} outage${inside.length > 1 ? 's' : ''}, ${lasted(inside.reduce((a, o) => a + (o.end || now) - o.start, 0))}.</p>` : `<p class="muted">${outs.length ? 'None in this time.' : 'None recorded yet.'}</p>`) + (older.length ? `<details><summary>Older outages (${older.length})</summary>${out(older)}</details>` : ''));
  log = log.filter(c => c.ts >= since);
  put($('log'), log.length ? `<div class="scroll"><table><tr><th>When</th><th>Switch</th><th>Result</th></tr>${log.map(c => `<tr><td>${new Date(c.ts * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}</td><td>${esc(did(c))}</td><td>${esc(c.text || 'In progress')}</td></tr>`).join('')}</table></div>` : '<p class="muted">Nothing was switched in this time.</p>');
}

// ---- Details ----
const list = rows => `<dl>${rows.filter(Boolean).map(([a, b]) => `<dt>${esc(a)}</dt><dd>${esc(b)}</dd>`).join('')}</dl>`;
const link = (open, a, b) => `<button class="link" data-open="${open}"><span>${esc(a)}</span><span class="muted">${esc(b)}</span></button>`;
const soon = t => `<h3>Settings</h3><div class="soon">Not available yet. Planned: ${t}.</div>`;
const board = u => `<h3>LoRa board ${u.id}</h3><dl><dt>Last heard</dt><dd>${u.gap == null ? 'Never' : ago(u.gap)}</dd><dt>LoRa signal</dt><dd>${u.rssi == null ? '?' : sig(lora(u.rssi)) + Math.round(u.rssi) + ' dBm'}</dd><dt>Bluetooth signal</dt><dd>${u.d.bt == null ? '?' : sig(blue(u.d.bt)) + esc(u.d.bt) + ' dBm'}</dd></dl>`;
const trend = (id, name) => { const pts = day[id]; return `<h3>Last 24 hours</h3>${pts?.length ? plot('day', [{ name, color: color(id), pts }], 86400, Math.min(400, innerWidth) - 38, 150, 100, fmtPct, 'Battery level, last 24 hours') : '<p class="muted">Collecting data.</p>'}`; };
const on = v => v < 0 ? '' : v ? ' (on)' : ' (off)';  // -1: this model doesn't say
function detailHtml() {
  const [k, id] = sel.split(':'), p = G.p, d = p?.d, ok = p?.have, warn = u => u && (u.problem || offline) ? `<div class="note bad">${esc(u.problem || 'Hub not responding. This may be old.')}</div>` : '';
  if (k === 'u' && G.p && +id === p.id || k === 'panel') return !p ? ['Smart Panel', ''] : [p.name, warn(p) + (ok ? `<div class="big">${W(d.uw)}</div><div class="muted">${SRC[d.psta] || 'Unknown'}</div>${list([['From grid', W(d.gw)], ['Grid voltage', d.gv + 'v'], ['From ' + DPU, W(G.dout)], ['Circuits on', `${G.circuits.filter(c => c.on === 1).length} of ${G.circuits.length}`]])}${prioBox()}` : '') + board(p) + soon('panel settings you use in the EcoFlow app')];
  if (k === 'u') {
    const u = G.batts.find(u => u.id === +id); if (!u) return null;
    const e = u.d, c = circ(G.feeds[u.id]);
    return [u.name, (u.name === u.model ? '' : `<p class="muted small">${esc(u.model)}</p>`) + warn(u) + (u.have ? `${topBars('u:' + u.id)}${list([['DC out' + on(e.dc), W(e.do)], ['Wall voltage', e.v < 0 ? '-' : (e.v / 10).toFixed(1) + 'v'], !u.modes && ['Charging speed', CH[e.ch] || '-']])}` : '')
      + outBox(u) + modeBox(u) + rangeBox(u) + speedBox(u) + ampsBox(u) + ecoBox(u) + `<h3>Connections</h3>${c ? link('c:' + c.n, 'Fed by ' + c.title, c.word) : '<p class="muted">Circuit not known.</p>'}${G.solar.map((s, i) => s.to.includes(u.id) ? link('s:' + i, sunName(s), sunText(s)) : '').join('')}` + trend(u.id, u.name) + board(u)];
  }
  if (k === 'c') {
    const c = circ(+id); if (!c) return null;
    return [c.title, warn(p) + `<div class="big">${W(c.w)}</div><div class="row"><span class="grow">${c.word}</span>${toggle(c)}</div>${list([['Circuit', c.no], c.amps && ['Breaker', c.amps + 'a' + (c.two ? ', 240v' : '')], c.max && ['Load', Math.round(c.w / c.max * 100) + '% of the breaker']])}` + prioPick(c) + (c.feeds.length ? `<h3>Feeds</h3>${c.feeds.map(u => link('u:' + u.id, u.name, u.soc == null ? '?' : u.soc + '%')).join('')}` : '')];
  }
  if (k === 'dpu') return [DPU, (DPU === PRO ? '' : `<p class="muted small">${PRO}</p>`) + warn(p) + (ok ? `${topBars('dpu')}${panelBox()}${chargeBox()}${sourceBox()}${d.gen && (d.gen.w != null || d.gen.max != null) ? '<h3>Generator</h3>' + link('gen', 'Generator settings', W(G.pv) + ' in') : ''}${trend(p.id, DPU)}` : '') + '<p class="muted small">Read through the Smart Panel.</p>'];
  if (k === 'o') return reviewHtml(id);
  if (k === 'grid') return ['Grid', warn(p) + (ok ? `<div class="big">${G.noGrid ? 'Down' : W(d.gw)}</div>${list([['Voltage', d.gv + 'v'], ['House is', (SRC[d.psta] || 'Unknown').toLowerCase()]])}` : '')];
  if (k === 'h') return [id === 'all' ? 'Home use' : `${+id > 2 ? 'Charging from' : 'Running on'} ${['grid', 'battery', sunWord(energy())][id % 3]}`, warn(p) + (id === 'all' ? explainAll() : explain(+id))];
  if (k === 'gen') return ['Solar or generator', G.batts.map(u => u.have && (SUNMAX[u.model] || u.d.di > 10) ? link('u:' + u.id, u.name, W(u.d.di) + ' solar in') : '').join('') + warn(p) + `<h3>Into the ${DPU}</h3><div class="big">${ok ? W(G.pv) : '?'}</div><p class="muted">Both come in through the EcoFlow rectifier, one at a time, so the ${DPU} can't say which one it is.</p>${sourceBox()}${ok ? genBox() : ''}`];
  if (k === 's') { const s = G.solar[+id]; return s && [sunName(s), `<p>${esc(sunText(s))}</p><h3>Can feed</h3>${s.to.map(t => { const u = G.batts.find(u => u.id === t); return u ? link('u:' + t, u.name, W(u.have ? u.d.di : null) + ' solar in') : ''; }).join('')}${s.to.length > 1 ? '<p class="muted small">The cam switch is turned by hand and has no sensor. Its position is worked out from where solar power arrives.</p>' : ''}`]; }
  if (k === 'hub') return ['Grid Keeper hub', `<p class="muted">Raspberry Pi 5. Collects readings from every LoRa board and serves this page.</p>${list([['Boards heard', `${G.units.filter(u => !u.lost).length} of ${G.units.length}`]])}`];
}
// ---- Rename ----
// A circuit's name is kept in the Smart Panel itself. A unit's name is kept on the hub, since the units have no place for one.
const PANELNAMES = true;
function renames() {   // what the open details are about: [who, name now, model name]; who is a circuit's number, or a unit for /api/name
  const [k, id] = (sel || '').split(':'), p = G.p;
  if (k === 'dpu' && p) return ['dpu', DPU, PRO];
  if (k === 'panel' && p || k === 'u') { const u = k === 'panel' ? p : G.units.find(u => u.id === +id); return u && ['' + u.id, u.name, u.model]; }
  if (k === 'c' && PANELNAMES && p?.d.ver >= 6) { const c = circ(+id); return c?.name ? [c.n, c.name] : null; }
}
const pencil = () => renames() ? `<button class="pencil" data-rename aria-label="Rename" title="Rename" ${offline ? 'disabled' : ''}>✎</button>` : '';
function askName() {
  const r = renames(); if (!r) return; const [who, was, model] = r, inPanel = typeof who === 'number';
  $('nameTitle').textContent = `Rename ${was}`; $('nameText').value = was; $('nameReset').hidden = inPanel || was === model;
  $('nameNote').textContent = inPanel ? "Saved in the Smart Panel itself. The circuit's breaker size and everything else stay the same." : `Saved in Grid Keeper only, so the maker's app keeps its own name.${was === model ? '' : ` This is the ${model}.`}`;
  const save = async text => {
    if (text === was) return $('name').close();
    if (text && !/^[ -~]{1,30}$/.test(text)) return $('nameNote').textContent = 'Use 1 to 30 plain letters, numbers and signs.';
    $('name').close();
    try {
      const r = await fetch(inPanel ? '/api/switch' : '/api/name', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(inPanel ? { node: G.p.id, circuit: -16, want: who, text } : { who, text }) }), a = await r.json();
      toast(!r.ok ? a.error : inPanel ? 'Sent. The new name shows here once the panel confirms it, in about 10 seconds.' : 'Saved.');
      if (r.ok && !inPanel) { S.labels = { ...S.labels, [who]: text }; derive(); render(); }
    } catch { toast('No answer from the hub. Check the name before trying again.'); }
  };
  $('nameForm').onsubmit = e => { e.preventDefault(); save($('nameText').value.trim()); };
  $('nameReset').onclick = () => save(''); $('nameNo').onclick = () => $('name').close();
  $('name').showModal(); $('nameText').select();
}
function detail() {
  if (!sel || !S) return;
  const h = detailHtml(); if (!h) return $('detail').close();
  put($('detailBody'), `<div class="row"><h2 class="grow">${esc(h[0])}${pencil()}</h2><button data-close>Close</button></div>${h[1]}`); settle();
}
async function open(what) {
  sel = what; if (what.startsWith('o:')) loadReview(what.slice(2)); detail(); if (!$('detail').open) $('detail').showModal(); $('detail').scrollTop = 0;
  if (Date.now() - dayAt > 60000) try { day = await get('/api/history?s=86400'); dayAt = Date.now(); detail(); } catch { }
}
$('detail').onclose = () => { sel = null; };

// ---- Pages and refresh ----
const page = () => ['map', 'history', 'settings'].find(p => location.hash === '#' + p) || 'overview';
async function get(p) { const r = await fetch(p, { signal: AbortSignal.timeout(10000) }); if (r.status === 401) { location.reload(); throw 0; } if (!r.ok) throw new Error('No data yet'); return r.json(); }
function render() {
  const n = page();
  for (const v of ['overview', 'map', 'history', 'settings']) { $('v-' + v).hidden = v !== n; const a = document.querySelector(`nav a[href="#${v}"]`); v === n ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'); }
  const bad = !S || G.alerts.some(a => a.bad), k = S ? G.alerts.length : 1;
  $('pill').className = 'pill ' + (!k ? 'good' : bad ? 'bad' : 'warn');
  put($('pill'), offline ? '<b>⚠</b>Hub not responding' : k ? `<b>⚠</b>${k} warning${k > 1 ? 's' : ''}` : '<b>✓</b>All good');
  document.title = (S && k ? `(${k}) ` : '') + 'Grid Keeper';
  if (!S) return;
  put($('alerts'), G.alerts.map(a => { const t = a.open ? 'button' : 'div'; return `<${t} class="alert ${a.bad ? 'bad' : ''}"${a.open ? ` data-open="${a.open}"` : ''}><b>⚠</b><span><strong>${esc(a.title)}</strong> ${esc(a.text)}</span></${t}>`; }).join(''));
  blackout();
  if (n === 'overview') overview(); if (n === 'map') map(); if (n === 'settings') { fillSettings(); sysBox(); versionBox(); } else filled = false;
  detail();
}
async function tick() {
  try { S = await get('/api/state'); offline = false; $('fresh').textContent = 'Updated ' + new Date().toLocaleTimeString(); } catch { offline = true; }
  try { if (S) derive(); render(); } catch (e) { console.error(e); $('pill').className = 'pill bad'; $('pill').textContent = '⚠ Page error, reload'; }
  setTimeout(tick, 3000);
}
const toast = t => { $('toast').textContent = t; $('toast').hidden = false; clearTimeout(toast.t); toast.t = setTimeout(() => $('toast').hidden = true, 6000); };
// Charging the Delta Pro Ultra from the grid goes through the same request as a circuit switch, as number 0
function chargeBox() {
  const p = G.p, f = p.d.src[0]?.force, b = busy() || upd(p.id);
  if (f == null) return '<h3>Charge from the grid</h3><p class="muted">Not available: the panel hasn\'t reported this setting.</p>';
  if (!f && p.d.mode === 0 && b?.circuit !== 0) return '';
  return `<h3>Charge from the grid now</h3><div class="row"><span class="grow">${b?.circuit === 0 ? 'Waiting for the panel…' : f ? 'Charging on request' : 'Not charging on request'}</span><button class="${f ? '' : 'primary'}" data-c="0" data-want="${f ? 0 : 1}" ${p.old || b || !f && (G.noGrid || p.d.soc >= 100) ? 'disabled' : ''}>${f ? 'Stop charging' : 'Charge now'}</button></div>`;
}
// A Bluetti's mode, as request number -1. The same names on every unit, with the maker's own name in small text.
function modeBox(u) {
  const m = u.d.md, b = busy() || upd(u.id), auto = !!u.auto?.on; if (!u.modes || !(m > 0)) return '';
  return `<h3>Operation mode</h3>${updNote(u.id)}<div class="${auto ? 'dim' : ''}">${opts(-1, [[2, 'Prioritize Solar'], [1, 'Prioritize Grid']], auto ? null : m, u.old || b || auto, b, u.id)}</div>`
    + (m > 2 ? hint(`${makerName(u, m) === 'Another mode' ? "It's in another mode, set" : makerName(u, m) + ' was set'} in the Bluetti app. Grid Keeper doesn't use this mode. Choose Solar or Grid to replace it.`) : '')
    + hint(`<strong>Prioritize Solar:</strong> runs on solar and battery first. Uses the least grid, but saves less for an outage. Called ${makerName(u, 2)} in the Bluetti app.`)
    + hint(`<strong>Prioritize Grid:</strong> runs on the grid and keeps the battery as full as possible for an outage. Called ${makerName(u, 1)} in the Bluetti app.`)
    + `<div class="row gap"><span class="grow"><strong>Automatic</strong><br><small class="muted">Uses as much solar and as little grid as possible, while keeping your battery charged for outages. Refills it for the night.</small></span><button class="tog" role="switch" aria-checked="${auto}" aria-label="Automatic mode" data-auto="${u.id}" data-want="${auto ? 0 : 1}" ${offline ? 'disabled' : ''}></button></div>`
    + (auto ? `<p class="now"><strong>Now: ${modeName(u, m)} (automatic).</strong> ${esc(u.auto.text || 'Starting')}.</p>` + hint('Turn off Automatic to choose a mode.') : '');
}
async function setAuto(b) {
  b.disabled = true;
  try { const r = await fetch('/api/auto', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ node: +b.dataset.auto, on: +b.dataset.want }) }), a = await r.json(); toast(r.ok ? `Automatic mode is ${a.on ? 'on' : 'off'}.` : a.error); }
  catch { toast('No answer from the hub.'); }
}
const PMODE = { 0: 'Backup', 1: 'Time of use', 2: 'Self-powered', 3: 'Scheduled' };
const hint = t => t ? `<p class="muted small">${t}</p>` : '';
const setRow = (text, buttons) => `<div class="row"><span class="grow">${text}</span>${buttons}</div>`;
const upd = id => S.update?.node === id;   // its board can't take requests while it's being updated
const updNote = id => upd(id) ? `<p class="muted small">Its board is being updated (${S.update.percent}%). Changes are possible again in a few minutes.</p>` : '';
// A setting with a few fixed choices: all of them side by side, the current one lit. list: [value, label, not possible now]
const opts = (n, list, now, off, b, node = '') => { const w = b && b.circuit === n && (!node || b.node === node) ? b.want : null; return `<div class="opts" role="group">${list.map(([v, l, no]) => v === now ? `<button class="on" aria-pressed="true">${l}</button>` : `<button class="${v === w ? 'wait' : ''}" aria-pressed="false" data-c="${n}" data-want="${v}" data-node="${node}" ${off || no ? 'disabled' : ''}>${l}</button>`).join('')}</div>${w == null ? '' : `<p class="muted small">Waiting for the ${node ? 'unit' : 'panel'} to confirm.</p>`}`; };
// A setting with many values: a dropdown that shows the current one. Choosing another only asks; nothing is sent before the warning is confirmed.
// list: [value, label, not possible now]. part tells two dropdowns of one setting apart.
const drop = (n, list, now, off, label, node = '', part = '', dim = '') => `<label class="pick ${dim}"><select data-d="${n}" data-node="${node}" data-part="${part}" aria-label="${label}" ${off ? 'disabled' : ''}>${list.map(([v, l, no]) => `<option value="${v}" ${v === now ? 'selected' : ''} ${no ? 'disabled' : ''}>${l}</option>`).join('')}</select><span>${label}</span></label>`;
const values = (now, list) => [...new Set([now, ...list])].sort((a, b) => a - b), steps = (from, to, by = 1) => Array.from({ length: Math.floor((to - from) / by) + 1 }, (_, i) => from + i * by);
const watts = (now, list) => values(now, list).map(x => [x, W(x * 100)]), percent = (now, from, to) => values(now, steps(from, to, 5)).map(x => [x, x + '%']);
const waiting = (yes, who) => yes ? `<p class="muted small">Waiting for the ${who} to confirm.</p>` : '';
// Puts every dropdown back on the confirmed value, except one being used or asked about right now
const settle = all => (all || !$('ask').open) && document.querySelectorAll('#detail select[data-d]').forEach(e => { const i = [...e.options].findIndex(o => o.defaultSelected); if ((all || e !== document.activeElement) && i >= 0 && e.selectedIndex !== i) e.selectedIndex = i; });
// The Delta Pro Ultra's operating mode (-3) and battery floor (-4), both kept by the panel
function panelBox() {
  const p = G.p, d = p.d, b = busy() || upd(p.id), off = p.old || b || G.noGrid, used = Math.max(d.uw, S.dpu.peak10), much = used > S.dpu.safe;
  if (d.mode == null || d.eps == null) return '<h3>Mode</h3><p class="muted">Not available: the panel hasn\'t reported it.</p>';
  const backup = d.mode === 0 && d.eps === 1, name = (PMODE[d.mode] || 'Unknown') + (d.mode === 0 ? d.eps ? ', EPS on' : ', EPS off' : '');
  return '<h3>Operation modes</h3>' + opts(-3, [[0, 'Backup'], [2, 'Self-powered', much || d.src[0].force]], backup ? 0 : d.mode === 2 ? 2 : null, off, b) + (backup || d.mode === 2 ? '' : `<p class="muted small">Now: ${name}.</p>`)
    + (much && d.mode !== 2 ? `<p class="muted small">Self-powered isn't available: the house used up to ${W(used)} in the last 10 minutes. The limit for switching is ${W(S.dpu.safe)}, because the ${DPU} can give ${W(S.dpu.max)}.</p>` : '') + updNote(p.id)
    + hint('<strong>Backup:</strong> your house runs on the grid. The battery stays charged and takes over if the power goes out.') + hint(`<strong>Self-powered:</strong> your house runs on solar and battery first, and uses the grid when the battery reaches your floor. Less is saved for an outage. Using more than ${W(S.dpu.max)} could cut power to the house.`)
    + `<div class="${d.mode === 2 ? '' : 'dim'}">` + drop(-4, percent(d.reserve, 10, 50), d.reserve, p.old || b || d.mode !== 2, 'Battery floor') + waiting(b?.circuit === -4, 'panel') + hint(d.mode === 2 ? 'The house goes back to the grid at this level.' : 'Only used in Self-powered.') + '</div>'
    + `<div class="dim"><h3>Managed by Grid Keeper</h3><div class="opts" role="group"><button disabled>Prioritize Solar</button><button disabled>Automatic</button></div><label class="pick"><select disabled><option>90%</option></select><span>Use grid at</span></label><label class="pick"><select disabled><option>${d.cmax || 100}%</option></select><span>Charge from grid up to</span></label></div>` + hint('<strong>Future feature.</strong> Lets you keep more than 50% in the battery, and can switch between solar and grid for you. Needs solar and more safety testing.')
    + (d.ver >= 4 && d.cw && d.cmax ? drop(-8, watts(d.cw / 100, [5, 10, 15, 20, 25, 30, 36, 40, 45, 50, 55, 60, 66, 72]), d.cw / 100, p.old || b, 'AC charging power from the grid') + waiting(b?.circuit === -8, 'panel') + hint(`The most it takes from the grid to charge its batteries, on top of what the house uses. It doesn't limit what it can power.`) + drop(-9, percent(d.cmax, 80, 100), d.cmax, p.old || b, 'Charge from grid up to') + waiting(b?.circuit === -9, 'panel') + hint('The battery level where grid charging stops.') : '');
}
// The panel's outage list, named as in the EcoFlow app. The place says which group a circuit is in:
// 1-12 must have, 13-24 nice to have, 25 and up non-priority. A 240 V pair shows as one circuit.
const PRIO = ['Non-priority', 'Nice to have', 'Must have'], prioOf = c => { const p = G.p.d.prio?.[c.n - 1]; return !p || !p[1] ? null : !p[0] ? 0 : p[1] <= 12 ? 2 : 1; };
function prioBox() {
  const d = G.p.d, head = '<h3>Backup power priorities</h3>';
  if (!d.prio) return head + '<p class="muted">Not available: the panel hasn\'t reported them.</p>';
  return head + [2, 1, 0].map(g => { const l = G.circuits.filter(c => prioOf(c) === g).sort((a, b) => d.prio[a.n - 1][1] - d.prio[b.n - 1][1]); return `<p class="muted small">${PRIO[g]}${g === 1 ? `, off once the battery is down to ${d.mid}%` : ''}:</p>` + (l.length ? l.map(c => link('c:' + c.n, c.title, W(c.w))).join('') : '<p class="muted">None.</p>'); }).join('') + '<p class="muted small">Select a circuit to change its priority.</p>';
}
function prioPick(c) {
  const g = prioOf(c), p = G.p, b = busy() || upd(p.id); if (g == null) return '';
  if (p.d.ver < 5 || p.d.odd) return '<h3>Backup priority</h3>' + setRow(PRIO[g], '');
  return '<h3>Backup priority</h3>' + opts(-10, [2, 1, 0].map(x => [c.n << 2 | x, PRIO[x]]), c.n << 2 | g, p.old || b || G.noGrid, b);
}
function askPrio(v) {
  const c = circ(v >> 2), g = v & 3; if (!c) return;
  $('askTitle').textContent = `Make ${c.title} ${PRIO[g].toLowerCase()}?`;
  $('askText').textContent = ['In an outage the panel turns this circuit off to save the battery.', `In an outage the panel keeps it on until the battery is down to ${G.p.d.mid}%.`, 'In an outage the panel keeps it on as long as it can.'][g] + (c.two ? ` Circuits ${c.n} and ${c.two.n} change together.` : '');
  $('askYes').textContent = 'Save'; send(-10, v);
}
// The Delta Pro Ultra's own limit for its solar ports, request -13: want = solar? << 8 | hundreds of watts. The hub sends it over its own Bluetooth.
// Solar starts at the high voltage port's 4.00kw and goes up to both ports together. The unit lowers what it doesn't accept.
const GASMAX = 15, GASDEF = 14, SOLARMAX = 56, SOLARDEF = 40;
function sourceBox() {
  const s = S.dcin, b = inputBusy(), solar = b ? b.want >> 8 : s?.source || 0;
  return '<h3>Input mode</h3><div class="opts" role="group">' + ['Gas generator', 'Solar'].map((l, i) => !b && s && i === solar ? `<button class="on" aria-pressed="true">${l}</button>` : `<button class="${b && i === solar ? 'wait' : ''}" aria-pressed="false" data-c="-13" data-want="${i << 8 | (i ? SOLARDEF : GASDEF)}" ${b || offline ? 'disabled' : ''}>${l}</button>`).join('') + '</div>'
    + (s ? drop(-13, watts(s.w / 100, steps(10, s.source ? SOLARMAX : GASMAX)).map(([v, l]) => [s.source << 8 | v, l]), s.source << 8 | s.w / 100, b || offline, 'Takes in up to') : '<p class="muted">Not read yet.</p>') + (b ? `<p class="muted small">Waiting for the ${DPU} to confirm, up to 2 minutes.</p>` : '')
    + hint((solar ? 'Solar: before starting the gas generator, go back to Gas generator. This limit can stall it. The high voltage port alone takes up to 4.00kw, both ports together 5.60kw.' : `Gas generator: never more than ${W(GASMAX * 100)}, to keep it from stalling.`) + ` The rectifier's own switch has to match, and this page can't see it.${s ? ' Limit read ' + ago(now - s.ts) + '.' : ''}`);
}
function askInput(want) {
  const s = S.dcin, solar = want >> 8, w = W((want & 255) * 100);
  $('askTitle').textContent = s && s.source === solar ? `Change the ${solar ? 'solar' : 'generator'} limit from ${W(s.w)} to ${w}?` : `Switch to ${solar ? 'Solar' : 'Gas generator'}, up to ${w}?`;
  $('askText').textContent = solar ? `${G.pv > 10 ? `STOP: ${W(G.pv)} is coming in now. If that's the gas generator, a higher limit can stall it. ` : ''}Set the rectifier's switch to solar first. The high voltage port takes up to 4.00kw, both ports together 5.60kw. The ${DPU} may accept less, and then this page shows what it kept.` : `The most it takes from the generator. Yours ran steadily at up to ${W(S.genSafe)}. Do this before starting the generator, and set the rectifier's switch to generator.`;
  $('askYes').textContent = 'Save'; send(-13, want);
}
function genBox() {
  const p = G.p, g = p?.d.gen, b = p && (busy() || upd(p.id)); if (!g || g.w == null && g.max == null) return '';
  return `<h3>Generator on the Smart Panel</h3><p class="muted small">These two are for a generator wired to the panel. Yours comes in through the rectifier, so the ${DPU}'s own generator limit applies instead. Your generator ran steadily at up to ${W(S.genSafe)}.</p>` + (g.w == null ? '<p class="muted">Not reported.</p>' : drop(-11, watts(g.w / 100, [5, 8, 10, 12, 13, 14, 15, 18, 20, 25, 30, 35, 40, 45, 50]), g.w / 100, p.old || b, 'Generator battery charging power')) + waiting(b?.circuit === -11, 'panel')
    + (g.max == null ? '<p class="muted">Not reported.</p>' : drop(-12, watts(g.max / 100, [30, 35, 40, 45, 50, 60, 70, 80, 90, 100, 110, 120]), g.max / 100, p.old || b, 'Generator maximum power')) + waiting(b?.circuit === -12, 'panel');
}
function askGen(n, v) {
  const g = G.p.d.gen;
  $('askTitle').textContent = n === -11 ? `Change the generator's battery charging power from ${W(g.w)} to ${W(v * 100)}?` : `Change the generator's maximum power from ${W(g.max)} to ${W(v * 100)}?`;
  $('askText').textContent = n === -11 ? `How hard a generator wired to the Smart Panel charges the ${DPU}. Yours ran steadily at up to ${W(S.genSafe)}.` : 'The most the panel may take from the generator. Use what is on its label.';
  $('askYes').textContent = 'Save'; send(n, v);
}
// A Bluetti's outputs, ECO and screen timeout, request -14: want = which << 8 | value. Only boards that report "x" know it.
const SWITCH = [['ac', 'AC output'], ['dc', 'DC output'], ['ea', 'Turn off AC when idle'], ['ed', 'Turn off DC when idle'], ['sc', 'Screen turns off after']], SCREENS = [[2, '30 sec'], [3, '1 min'], [4, '5 min'], [5, 'Never']];
function switchRow(u, i) {
  const [key, label] = SWITCH[i], now = u.d[key], b = busy(); if (u.d.x === undefined || !(now >= 0)) return '';
  if (i < 4 && i & 1 && u.model === 'Apex 300' && u.d.dc !== 1) return '';   // no DC output of its own: only with the Hub D1 box, and then once it's on
  return `<h3>${label}</h3>` + opts(-14, (i === 4 ? SCREENS : [[1, 'On'], [0, 'Off']]).map(([v, l]) => [i << 8 | v, l]), i << 8 | now, u.old || b || upd(u.id), b?.circuit === -14 && b.want >> 8 === i ? b : null, u.id);
}
const outBox = u => switchRow(u, 0) + switchRow(u, 1);
function ecoBox(u) { const e = switchRow(u, 2) + switchRow(u, 3); return (e && e + hint('Turns that output off by itself when little or nothing is using it. Called ECO mode in the Bluetti app.')) + switchRow(u, 4); }
function askSwitch(node, want) {
  const u = G.batts.find(u => u.id === node), i = want >> 8, v = want & 255; if (!u) return;
  const [, label] = SWITCH[i], out = i === 0 ? u.d.ao : u.d.do, word = v ? 'on' : 'off';
  $('askTitle').textContent = i === 4 ? `Set the ${u.name}'s screen timeout?` : i > 1 ? `${label} on the ${u.name}: turn this ${word.toUpperCase()}?` : `Turn ${word.toUpperCase()} ${label} on the ${u.name}?`;
  $('askText').textContent = i === 4 ? (v === 5 ? 'The screen stays on all the time and uses a little power.' : `The screen turns off after ${SCREENS.find(x => x[0] === v)[1]}.`)
    : i < 2 ? (v ? `Turns the ${label} on.` : `Turns the ${label} off. It gives ${W(out)} now.`)
    : v ? 'The unit turns this output off by itself when little or nothing is using it.' : 'The output stays on, however little is used.';
  $('askYes').textContent = i < 4 ? 'Turn ' + word : 'Save'; send(-14, want, node);
}
function speedBox(u) {
  const c = u.d.ch, b = busy() || upd(u.id); if (!u.modes || !(c >= 0)) return '';
  return '<h3>Charging speed</h3>' + opts(-5, (u.d.am !== undefined ? [1, 0, 2] : [0, 2]).map(x => [x, CH[x]]), c, u.old || b, b, u.id) + (c > 2 ? `<p class="muted small">Now: ${CH[c] || 'another setting'}.</p>` : '');
}
function askSpeed(node, want) {
  const u = G.batts.find(u => u.id === node); if (!u) return;
  $('askTitle').textContent = `Set ${u.name} to ${CH[want]} charging?`;
  $('askText').textContent = want === 1 ? 'It charges from the grid at low power, with less fan noise.' : want ? 'It charges from the grid as fast as it can, with more heat and fan noise.' : 'It charges from the grid more slowly, which is easier on the battery and the circuit.';
  $('askYes').textContent = 'Use ' + CH[want]; send(-5, want, node);
}
// Both ends of the battery range, request -2. u.range is what was chosen here; the hub works out the unit's own limits from it.
function rangeBox(u) {
  const d = u.d, b = busy() || upd(u.id), auto = !!u.auto?.on, grid = d.md === 1 && !auto; if (!u.modes || !(d.hi > 0) || !u.range) return '';
  const [lo, hi] = u.range;
  return '<h3>Battery range</h3>' + drop(-2, percent(lo, 10, 95).map(([v, l]) => [v, l, v !== lo && v > hi - 5]), lo, u.old || b || grid, 'Use grid at', u.id, 'lo', grid ? 'dim' : '') + drop(-2, percent(hi, 15, 100).map(([v, l]) => [v, l, v !== hi && v < (grid ? 15 : lo + 5)]), hi, u.old || b, 'Charge from grid up to', u.id, 'hi') + waiting(b?.circuit === -2 && b.node === u.id, 'unit')
    + hint(grid ? "Use grid at isn't used in Prioritize Grid." : 'When the battery drops to the first level, the grid takes over. The grid stops charging at the second.')
    + (d.md === 2 && !auto && d.lo !== lo && b?.circuit !== -2 ? `<p class="note">The unit itself is set to ${d.lo}%. Choose the level again to correct it.</p>` : '') + (hi <= 95 ? hint('Easier on the battery, slightly less backup.') : '');
}
function ampsBox(u) {
  const b = busy() || upd(u.id); if (!u.modes || !u.amps) return '';
  return drop(-6, values(u.amps, steps(1, u.ampMax)).map(x => [x, `${x}a (${W(x * 120)})`]), u.amps, u.old || b, 'Grid input limit', u.id) + (u.ampCharge > 0 && u.ampCharge !== u.amps ? `<p class="muted small">Its charging limit is ${u.ampCharge}a.</p>` : '') + waiting([-6, -7].includes(b?.circuit) && b.node === u.id, 'unit');
}
function askAmps(node, v) {
  const u = G.batts.find(u => u.id === node); if (!u) return;
  $('askTitle').textContent = `Change the ${u.name}'s grid input limit from ${u.amps}a to ${v}a?`;
  $('askText').textContent = `The most it takes from the wall, for charging and for what it powers. It powers ${W(u.d.ao)} now${v * 120 < u.d.ao ? `, which is MORE than ${v}a gives, so its battery will drain` : ''}.${u.ampCharge > 0 ? ' This sets its charging limit to the same value.' : ''}`;
  $('askYes').textContent = 'Save'; send(-6, v, node);
}
function askPanelMode(want) {
  const d = G.p.d;
  $('askTitle').textContent = `Set the ${DPU} to ${PMODE[want]}?`;
  $('askText').textContent = want ? `Your house runs on solar and battery first, and goes back to the grid at your ${d.reserve}% floor. ${G.pv > 10 ? '' : 'No solar is coming in now, so this drains the battery. '}WARNING: the ${DPU} can give ${W(S.dpu.max)}. Using more than that could cut power to the house.${S.dpu.peakDay > S.dpu.max ? ` The house peaked at ${W(S.dpu.peakDay)} in the last day.` : ''} Grid Keeper goes back to Backup above about 6.5kw, but a sudden jump can be faster than that.` : 'Your house runs on the grid. The battery stays charged and takes over if the power goes out.';
  $('askYes').textContent = 'Use ' + PMODE[want]; send(-3, want);
}
function askReserve(v) {
  const now = G.p.d.reserve;
  $('askTitle').textContent = `Change the battery floor from ${now}% to ${v}%?`;
  $('askText').textContent = 'In Self-powered the house goes back to the grid at this level, and the rest is kept for an outage.' + (v < now ? ' A lower floor leaves less for an outage.' : '');
  $('askYes').textContent = 'Save'; send(-4, v);
}
function askPower(v) {
  const d = G.p.d;
  $('askTitle').textContent = `Change the AC charging power from ${W(d.cw)} to ${W(v * 100)}?`;
  $('askText').textContent = `The most it takes from the grid to charge. It comes on top of what the house uses, ${W(d.uw)} now.`;
  $('askYes').textContent = 'Save'; send(-8, v);
}
function askLimit(v) {
  $('askTitle').textContent = `Stop charging from the grid at ${v}% instead of ${G.p.d.cmax}%?`;
  $('askText').textContent = 'Charging from the grid stops at this level. A lower limit is easier on the battery but leaves less for an outage.';
  $('askYes').textContent = 'Save'; send(-9, v);
}
function askRange(node, part, v) {
  const u = G.batts.find(u => u.id === node); if (!u?.range) return;
  let [lo, hi] = u.range; const was = `${lo}-${hi}%`; if (part === 'lo') lo = v; else { hi = v; if (u.d.md === 1 && !u.auto?.on) lo = Math.max(10, Math.min(lo, hi - 5)); } if (hi - lo < 5) return settle(true);
  $('askTitle').textContent = `Change the ${u.name}'s battery range from ${was} to ${lo}-${hi}%?`;
  $('askText').textContent = `On solar it uses the grid once the battery is down to ${lo}%. The grid charges it up to ${hi}%. Lower levels leave less for an outage.`;
  $('askYes').textContent = 'Save'; send(-2, lo << 8 | hi, node);
}
function askMode(node, want) {
  const u = G.batts.find(u => u.id === node); if (!u) return;
  const [lo, hi] = u.range || [90, 100];
  $('askTitle').textContent = `Set the ${u.name} to ${modeName(u, want)}?`;
  $('askText').textContent = want === 2 ? `It's at ${u.soc}%. It runs on solar and its battery, and uses the grid once the battery is down to ${lo}%.` : `It runs on the grid and keeps the battery close to ${hi}%.`;
  $('askYes').textContent = 'Use ' + modeName(u, want); send(-1, want, node);
}
function askCharge(want) {
  $('askTitle').textContent = want ? `Charge the ${DPU} from the grid?` : 'Stop charging from the grid?';
  $('askText').textContent = want ? `It's at ${G.p.d.soc}% and charges at up to ${W(G.p.d.cw)}, on top of the ${W(G.p.d.uw)} the house uses now. This also turns off self-powered and schedule modes, if one is on.` : 'The panel goes back to charging it when it decides to.';
  $('askYes').textContent = want ? 'Charge now' : 'Stop charging'; send(0, want);
}
function ask(n, want) {
  if (n === 0) return askCharge(want);
  const c = circ(n); if (!c) return;
  const fed = c.feeds.map(u => want ? `${u.name} gets wall power again.` : `${u.name} is on this circuit and will run on its battery (${u.old || u.soc == null ? 'level unknown' : u.soc + '%'}).`).join(' ');
  $('askTitle').textContent = `Turn ${want ? 'ON' : 'OFF'} ${c.title}?`;
  $('askText').textContent = [want ? 'Power goes back on for everything on this circuit.' : `Everything on this circuit loses power. It's using ${W(c.w)} now.`, fed, c.two ? `Circuits ${c.n} and ${c.two.n} switch together.` : ''].filter(Boolean).join(' ');
  $('askYes').textContent = want ? 'Turn on' : 'Turn off';
  send(c.n, want);
}
function send(circuit, want, node = G.p.id) {
  $('askYes').onclick = async () => {
    $('ask').close();
    try {
      const r = await fetch('/api/switch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ node, circuit, want }) }), a = await r.json();
      toast(r.ok ? `Sent. Waiting for the ${[-1, -2, -5, -6, -14].includes(circuit) ? 'unit' : circuit === -13 ? DPU : 'panel'} to confirm.` : a.error); document.querySelectorAll(circuit === -13 ? '[data-c="-13"],[data-d="-13"]' : '[data-c]:not([data-c="-13"]),[data-d]:not([data-d="-13"])').forEach(b => b.disabled = true);
    } catch { toast('No answer from the hub. Check what happened before trying again.'); }
  };
  $('ask').showModal();
}
document.addEventListener('click', e => {
  const t = e.target.closest?.('[data-rename],[data-quiet],[data-c],[data-auto],[data-open],[data-mode],[data-close]');
  if (e.target === $('detail')) { const r = $('detail').getBoundingClientRect(); if (e.clientX < r.left || e.clientY < r.top) $('detail').close(); return; }
  if (!t) return;
  if (t.dataset.rename !== undefined) return askName();
  if (t.dataset.quiet) { try { localStorage.quiet = t.dataset.quiet; } catch { } return blackout(); }
  if (t.dataset.auto) return setAuto(t);
  const n = +t.dataset.c, node = +t.dataset.node;
  if (n === -1) askMode(node, +t.dataset.want);
  else if (n === -5) askSpeed(node, +t.dataset.want);
  else if (n === -3) askPanelMode(+t.dataset.want);
  else if (n === -10) askPrio(+t.dataset.want);
  else if (n === -14) askSwitch(node, +t.dataset.want);
  else if (n === -13) askInput(+t.dataset.want);
  else if (t.dataset.c) ask(+t.dataset.c, +t.dataset.want);
  else if (t.dataset.open) open(t.dataset.open);
  else if (t.dataset.mode) { mode = t.dataset.mode; map(); }
  else $('detail').close();
});
document.addEventListener('change', e => {
  const t = e.target.closest?.('select[data-d]'); if (!t) return;
  const n = +t.dataset.d, v = +t.value, node = +t.dataset.node;
  ({ [-2]: () => askRange(node, t.dataset.part, v), [-4]: () => askReserve(v), [-6]: () => askAmps(node, v), [-8]: () => askPower(v), [-9]: () => askLimit(v), [-11]: () => askGen(n, v), [-12]: () => askGen(n, v), [-13]: () => askInput(v) })[n]?.();
});
document.addEventListener('keydown', e => { if ((e.key === 'Enter' || e.key === ' ') && e.target.matches?.('g[data-open]')) { e.preventDefault(); open(e.target.dataset.open); } });
$('askNo').onclick = () => $('ask').close();
$('ask').addEventListener('close', () => { if (document.activeElement?.matches('select')) document.activeElement.blur(); settle(true); });
$('range').onchange = history;
addEventListener('hashchange', () => { render(); scrollTo(0, 0); history(); });
addEventListener('resize', () => { if (S) render(); history(); });
tick().then(history); setInterval(history, 60000);
