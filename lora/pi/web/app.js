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
const modeName = (u, m) => u.name.startsWith('Apex') ? { 1: 'Custom', 2: 'Self consumption' }[m] || 'Another mode' : MODE[m];   // the Apex's app uses other names; its other modes' numbers aren't known yet
const DPU = 'Delta Pro Ultra';
// Rated battery size in kWh, by unit name (the Apex 300 includes its B300K). A name not listed here shows only the percentage.
const MAXW = { [DPU]: 7200, 'Elite 200 V2': 2600, 'Elite 100 V2': 1800, 'Apex 300': 3840, 'Elite 10': 200 };   // rated AC output, watts
const SIZE = { [DPU]: 12.288, 'Elite 200 V2': 2.0736, 'Elite 100 V2': 1.024, 'Apex 300': 5.5296, 'Elite 10': 0.128 };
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
  now = S.now;
  // While an update is being sent, boards wait their turn, so gaps of a minute or two are normal
  const limit = S.update ? 150 : 60;
  const units = S.units.map(u => {
    const d = u.data, gap = u.seen == null ? null : now - u.seen, have = d.soc !== undefined, lost = gap == null || gap > limit;
    const o = { ...u, d, gap, have, lost, old: offline || lost || !have || (d.age || 0) + gap > limit };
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
  G = { units, p, batts: units.filter(u => u !== p), solar: L.solar, powers: L.powers, feeds, circuits: [], alerts: [] };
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
  const A = G.alerts, add = (bad, title, text) => A.push({ bad, title, text });
  if (offline) return add(1, 'Hub not responding', 'These readings may be old. Switching is paused.');
  const p = G.p;
  if (p && !p.old) {
    if (p.d.psta === 3 || p.d.c.some(c => c.on === 2)) add(1, 'Emergency stop', 'The Smart Panel reports an emergency stop.');
    if (p.d.psta === 4) add(1, 'No power', 'The Smart Panel has no power source.');
    if (G.noGrid) add(1, 'Grid is down', p.d.psta === 1 ? 'The house is running on battery.' : p.d.psta === 2 ? 'The house is running on the generator.' : '');
    if (p.d.soc != null && p.d.soc < 20) add(1, DPU + ' is low', p.d.soc + '%');
    for (const c of G.circuits) if (c.max && c.w > c.max * .8) add(0, c.title + ' is near its limit', `${W(c.w)} on a ${c.amps}a breaker`);
  }
  for (const u of G.units) {
    if (u.problem) add(0, u.name, u.problem);
    else if (u.soc != null && u.soc < 20) add(1, u.name + ' is low', u.soc + '%' + (u.left ? ', about ' + u.left : ''));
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
const meter = (v, cls = v < 20 ? 'low' : v < 50 ? 'mid' : '') => `<div class="meter"><i class="${cls}" style="width:${Math.max(0, Math.min(100, v || 0))}%"></i></div>`;   // battery: red under 20%, yellow under 50%
// How much of the unit's rated AC output is in use: yellow from 60%, red from 80%
const load = (name, w) => { const m = MAXW[name]; if (!m || w == null) return ''; const v = Math.round(w / m * 100); return `<div class="load"><small><b>Inverter ${v}%</b> ${W(w)} of ${W(m)}</small>${meter(v, v >= 80 ? 'low' : v >= 60 ? 'mid' : '')}</div>`; };
const charge = (name, soc) => `<div class="load"><small><b>Battery ${soc == null ? '?' : soc + '%'}</b> ${soc == null || !SIZE[name] ? '' : `${kwh(name, soc)} of ${kwh(name, 100)}`}</small>${meter(soc)}</div>`;
const twoBars = (name, soc, w) => `<div class="two">${charge(name, soc)}${load(name, w)}</div>`;
// Shown while a LoRa board gets new software over the air
const updCard = () => { const x = S.update; if (!x) return ''; const n = G.units.find(u => u.id === x.node)?.name || 'Board ' + x.node, t = x.text || ''; return `<div class="updating"><div class="row"><span class="grow"><strong>Updating LoRa board: ${esc(n)}</strong><small>${esc(t[0]?.toUpperCase() + t.slice(1))}. Its readings may pause for a bit.</small></span><b>${x.percent}%</b></div>${meter(x.percent, 'info')}</div>`; };
const batt = (open, name, soc, st, inn, out, where, old, ac) => `<button class="batt ${old ? 'old' : ''}" data-open="${open}"><strong>${esc(name)}${where ? ` <small>${esc(where)}</small>` : ''}</strong><span>${esc(inn)}</span><span class="pc">${soc == null ? '?' : soc + '%'}</span><span>${esc(st)}</span><span>${esc(out)}</span>${twoBars(name, soc, ac)}</button>`;
function toggle(c) {
  if (![0, 1, -2].includes(c.on)) return '<span></span>';
  const b = busy(), mine = b && b.circuit === c.n;
  return `<button class="tog ${c.on === -2 ? 'half' : ''} ${mine ? 'busy' : ''}" role="switch" aria-checked="${c.on === 1}" aria-label="${esc(c.title)}" title="${c.on ? 'Turn off' : 'Turn on'}" data-c="${c.n}" data-want="${c.on ? 0 : 1}" ${G.p.old || b ? 'disabled' : ''}></button>`;
}
function overview() {
  const p = G.p, d = p?.d, ok = p?.have, v = x => ok ? x : '?', o = !p || p.old ? 'old' : '';
  const stat = (open, a, b, c, cls = '') => `<button class="stat ${o} ${cls}" data-open="${open}"><small>${a}</small><strong>${b}</strong><small>${c}</small></button>`;
  put($('stats'), stat('grid', 'Grid', v(G.noGrid ? 'Down' : W(d?.gw)), v(G.noGrid ? 'No voltage' : d?.gv + 'v'), G.noGrid && !o ? 'bad' : '') + stat('panel', 'House use', v(W(d?.uw)), v(SRC[d?.psta] || 'Unknown'))
    + stat('dpu', DPU, v(d?.soc == null ? '?' : d.soc + '%'), v(plus(kwh(DPU, d?.soc), G.dout > 10 ? W(G.dout) + ' out' : G.dst))) + stat('gen', 'DC in', v(W(G.pv)), 'Into the ' + DPU) + updCard());
  put($('batts'), (ok ? batt('dpu', DPU, d.soc, G.dst, `In: ${W(G.din)} AC, ${W(G.pv)} DC`, `Out: ${W(G.dout)} AC`, 'House', p.old, G.dout) : '')
    + G.batts.map(u => batt('u:' + u.id, u.name, u.soc, !u.have ? u.problem : (u.old ? 'Last known: ' : '') + u.st + (u.left ? ', ' + u.left : ''), u.have ? `In: ${W(u.d.ai)} AC, ${W(u.d.di)} DC` : '', u.have ? `Out: ${W(u.d.ao)} AC, ${W(u.d.do)} DC` : '', G.powers[u.id] || '', u.old, u.have ? u.d.ao : null)).join(''));
  const last = S.commands.find(c => c.done);
  put($('circuits'), !ok ? `<p class="muted">${p ? esc(p.problem) : 'No panel yet.'}</p>` : G.circuits.map(c => `<div class="ckt ${o} ${c.on === 0 ? 'off' : ''}"><span class="no">${c.no}</span><button class="nm" data-open="c:${c.n}">${esc(c.title)}<small>${c.on === 1 || c.on === 0 ? '' : c.word + (c.feeds.length ? ' · ' : '')}${c.feeds.length ? 'Feeds ' + esc(c.feeds.map(u => u.name).join(', ')) : ''}</small></button><span class="w">${c.on === 0 ? 'Off' : W(c.w)}</span>${toggle(c)}</div>`).join('')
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
    dpu: { open: 'dpu', title: DPU, val: ok && d.soc != null ? d.soc + '%' : '?', sub: ok ? plus(kwh(DPU, d.soc), G.dout > 10 ? W(G.dout) + ' out' : charge && d.soc < 100 ? 'Charging' : G.dst) : 'No reading', cls: old + (ok && d.soc != null && d.soc < 20 ? 'bad' : 'on') },
    panel: { open: 'panel', title: 'Smart Panel', val: ok ? W(d.uw) : '?', sub: ok ? SRC[d.psta] || 'Unknown' : p ? p.problem : 'Not set up', cls: old + (ok && d.psta > 2 ? 'bad' : 'on') } };
}
const cBox = c => ({ open: 'c:' + c.n, title: c.title, val: c.on === 0 ? '' : W(c.w), sub: `Circuit ${c.no} · ${c.amps ? c.amps + 'a · ' : ''}${c.word}`, cls: (G.p.old ? 'old ' : '') + (c.on === 1 ? c.max && c.w > c.max * .8 ? 'warn' : 'on' : c.on === 0 ? 'off' : c.on === 2 ? 'bad' : 'warn') });
const uBox = u => ({ open: 'u:' + u.id, title: u.name, val: u.soc == null ? '?' : u.soc + '%', sub: u.problem || plus(kwh(u.name, u.soc), u.left && SIZE[u.name] ? u.left : u.st + (u.left ? ', ' + u.left : u.out > 10 ? ', ' + W(u.out) + ' out' : '')), cls: u.old ? 'old warn' : u.soc < 20 ? 'bad' : 'on' });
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
  G.batts.forEach(u => { const r = row[u.id]; b += box(780, y(r), 210, H, uBox(u)); if (G.powers[u.id]) { w += wire(`M990 ${m(r)}H1050`, u.old ? 0 : u.out); b += box(1050, y(r), 144, H, { title: G.powers[u.id], sub: u.have ? W(u.out) : '?', cls: u.old ? 'old' : '' }); } });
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
  const unit = (u, from, watts, cls) => { done[u.id] = 1; const y0 = y; w += wire(`M52 ${from}V${y + 21}H72`, watts, cls); b += box(72, y, 306, H, { ...uBox(u), title: u.name + (G.powers[u.id] ? ' → ' + G.powers[u.id] : '') }); y += P;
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
  G.batts.forEach(u => { b += box(ux, y(row[u.id]), uw, H, { ...uBox(u), cw: 7.7, title: u.name + (G.powers[u.id] ? ' → ' + G.powers[u.id] : '') }); });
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
async function history() {
  if (page() !== 'history' || !S) return;
  const secs = +$('range').value; let H, log, outs;
  try { [H, log, outs] = await Promise.all([get('/api/history?s=' + secs), get('/api/log'), get('/api/outages')]); } catch { return; }
  if (page() !== 'history') return;
  const w = $('h-soc').clientWidth, live = G.units.filter(u => H[u.id]), panel = G.p && H[G.p.id];
  put($('h-soc'), live.length ? plot('soc', live.map(u => ({ name: names(u), color: color(u.id), pts: H[u.id] })), secs, w, 240, 100, fmtPct, 'Battery level over time') : '<p class="muted">Collecting data.</p>');
  put($('h-nums'), `<div class="scroll"><table><tr><th>Battery</th><th class="n">Lowest</th><th class="n">Highest</th><th class="n">Latest</th></tr>${live.map(u => { const v = H[u.id].map(p => p[1]); return `<tr><td>${esc(names(u))}</td><td class="n">${Math.min(...v)}%</td><td class="n">${Math.max(...v)}%</td><td class="n">${v.at(-1)}%</td></tr>`; }).join('')}</table></div>`);
  put($('h-use'), panel ? plot('use', [{ name: 'House use', color: 'var(--s1)', pts: panel.map(p => [p[0], p[3]]) }], secs, w, 200, nice(Math.max(...panel.map(p => p[3]))), W, 'House use over time') : '<p class="muted">Collecting data.</p>');
  put($('outs'), outs.length ? outs.map(o => link('o:' + o.id, new Date(o.start * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }), o.end ? `${lasted(o.end - o.start)}, ${o.soc0}% to ${o.soc1}%` : 'Going on now')).join('') : '<p class="muted">None recorded yet.</p>');
  put($('log'), log.length ? `<div class="scroll"><table><tr><th>When</th><th>Switch</th><th>Result</th></tr>${log.map(c => `<tr><td>${new Date(c.ts * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}</td><td>${esc(did(c))}</td><td>${esc(c.text || 'In progress')}</td></tr>`).join('')}</table></div>` : '<p class="muted">Nothing has been switched yet.</p>');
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
    return [u.name, warn(u) + (u.have ? `<div class="big">${u.soc}%</div>${twoBars(u.name, u.soc, u.d.ao)}<p>${u.old ? 'Last known: ' : ''}${u.st}${u.left ? ', about ' + u.left : ''}</p>${list([['AC in', W(e.ai)], ['Solar in (DC)', W(e.di)], ['AC out' + on(e.ac), W(e.ao)], ['DC out' + on(e.dc), W(e.do)], ['Wall voltage', e.v < 0 ? '-' : (e.v / 10).toFixed(1) + 'v'], !u.modes && ['Charging speed', CH[e.ch] || '-']])}` : '')
      + outBox(u) + modeBox(u) + rangeBox(u) + speedBox(u) + ampsBox(u) + ecoBox(u) + `<h3>Connections</h3>${c ? link('c:' + c.n, 'Fed by ' + c.title, c.word) : '<p class="muted">Circuit not known.</p>'}${G.solar.map((s, i) => s.to.includes(u.id) ? link('s:' + i, sunName(s), sunText(s)) : '').join('')}${G.powers[u.id] ? list([['Powers', G.powers[u.id]]]) : ''}` + trend(u.id, u.name) + board(u)];
  }
  if (k === 'c') {
    const c = circ(+id); if (!c) return null;
    return [c.title, warn(p) + `<div class="big">${W(c.w)}</div><div class="row"><span class="grow">${c.word}</span>${toggle(c)}</div>${list([['Circuit', c.no], c.amps && ['Breaker', c.amps + 'a' + (c.two ? ', 240v' : '')], c.max && ['Load', Math.round(c.w / c.max * 100) + '% of the breaker']])}` + prioPick(c) + (c.feeds.length ? `<h3>Feeds</h3>${c.feeds.map(u => link('u:' + u.id, u.name, u.soc == null ? '?' : u.soc + '%')).join('')}` : '')];
  }
  if (k === 'dpu') return [DPU, warn(p) + (ok ? `<div class="big">${d.soc == null ? '?' : d.soc + '%'}</div>${twoBars(DPU, d.soc, G.dout)}<p>${p.old ? 'Last known: ' : ''}${G.dst}</p>${list([['Output', W(G.dout)], ...G.src.flatMap((s, i) => [['Solar / generator, high voltage', W(s.pvh)], ['Solar / generator, low voltage', W(s.pvl)]].map(([a, b]) => [G.src.length > 1 ? `Unit ${i + 1}: ${a}` : a, b]))])}${panelBox()}${chargeBox()}${sourceBox()}${trend(p.id, DPU)}` : '') + '<p class="muted small">Read through the Smart Panel.</p>'];
  if (k === 'o') return reviewHtml(id);
  if (k === 'grid') return ['Grid', warn(p) + (ok ? `<div class="big">${G.noGrid ? 'Down' : W(d.gw)}</div>${list([['Voltage', d.gv + 'v'], ['House is', (SRC[d.psta] || 'Unknown').toLowerCase()]])}` : '')];
  if (k === 'gen') return ['Solar or generator', warn(p) + `<div class="big">${ok ? W(G.pv) : '?'}</div><p class="muted">Both come in through the EcoFlow rectifier, one at a time, so the ${DPU} can't say which one it is.</p>${sourceBox()}${ok ? genBox() : ''}`];
  if (k === 's') { const s = G.solar[+id]; return s && [sunName(s), `<p>${esc(sunText(s))}</p><h3>Can feed</h3>${s.to.map(t => { const u = G.batts.find(u => u.id === t); return u ? link('u:' + t, u.name, W(u.have ? u.d.di : null) + ' solar in') : ''; }).join('')}${s.to.length > 1 ? '<p class="muted small">The cam switch is turned by hand and has no sensor. Its position is worked out from where solar power arrives.</p>' : ''}`]; }
  if (k === 'hub') return ['Grid Keeper hub', `<p class="muted">Raspberry Pi 5. Collects readings from every LoRa board and serves this page.</p>${list([['Boards heard', `${G.units.filter(u => !u.lost).length} of ${G.units.length}`]])}`];
}
function detail() {
  if (!sel || !S) return;
  const h = detailHtml(); if (!h) return $('detail').close();
  put($('detailBody'), `<div class="row"><h2 class="grow">${esc(h[0])}</h2><button data-close>Close</button></div>${h[1]}`); settle();
}
async function open(what) {
  sel = what; if (what.startsWith('o:')) loadReview(what.slice(2)); detail(); if (!$('detail').open) $('detail').showModal(); $('detail').scrollTop = 0;
  if (Date.now() - dayAt > 60000) try { day = await get('/api/history?s=86400'); dayAt = Date.now(); detail(); } catch { }
}
$('detail').onclose = () => { sel = null; };

// ---- Pages and refresh ----
const page = () => ['map', 'history'].find(p => location.hash === '#' + p) || 'overview';
async function get(p) { const r = await fetch(p, { signal: AbortSignal.timeout(10000) }); if (r.status === 401) { location.reload(); throw 0; } if (!r.ok) throw new Error('No data yet'); return r.json(); }
function render() {
  const n = page();
  for (const v of ['overview', 'map', 'history']) { $('v-' + v).hidden = v !== n; const a = document.querySelector(`nav a[href="#${v}"]`); v === n ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'); }
  const bad = !S || G.alerts.some(a => a.bad), k = S ? G.alerts.length : 1;
  $('pill').className = 'pill ' + (!k ? 'good' : bad ? 'bad' : 'warn');
  put($('pill'), offline ? '<b>⚠</b>Hub not responding' : k ? `<b>⚠</b>${k} warning${k > 1 ? 's' : ''}` : '<b>✓</b>All good');
  document.title = (S && k ? `(${k}) ` : '') + 'Grid Keeper';
  if (!S) return;
  put($('alerts'), G.alerts.map(a => `<div class="alert ${a.bad ? 'bad' : ''}"><b>⚠</b><span><strong>${esc(a.title)}</strong> ${esc(a.text)}</span></div>`).join(''));
  blackout();
  if (n === 'overview') overview(); if (n === 'map') map();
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
// A Bluetti's working mode, as request number -1
function modeBox(u) {
  const m = u.d.md, b = busy() || upd(u.id); if (!u.modes || !(m > 0)) return '';
  return `<h3>Working mode</h3>${updNote(u.id)}${opts(-1, [1, 2].map(x => [x, modeName(u, x).replace(' UPS', '')]), m, u.old || b, b, u.id)}${m > 2 ? `<p class="muted small">Now in ${modeName(u, m) || 'a mode this page does not know'}, set in the Bluetti app.</p>` : ''}
    <div class="row"><span class="grow">Automatic<br><small class="muted">${u.auto?.on ? esc(u.auto.text || 'Starting') : `Off. When on: uses ${modeName(u, 2).replace(' UPS', '')} when solar input is higher than device usage, and ${modeName(u, 1).replace(' UPS', '')} when it isn't.`}</small></span><button class="tog" role="switch" aria-checked="${!!u.auto?.on}" aria-label="Automatic mode" data-auto="${u.id}" data-want="${u.auto?.on ? 0 : 1}" ${offline ? 'disabled' : ''}></button></div>`;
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
const drop = (n, list, now, off, label, node = '', part = '') => `<select data-d="${n}" data-node="${node}" data-part="${part}" aria-label="${label}" ${off ? 'disabled' : ''}>${list.map(([v, l, no]) => `<option value="${v}" ${v === now ? 'selected' : ''} ${no ? 'disabled' : ''}>${l}</option>`).join('')}</select>`;
const values = (now, list) => [...new Set([now, ...list])].sort((a, b) => a - b), steps = (from, to, by = 1) => Array.from({ length: Math.floor((to - from) / by) + 1 }, (_, i) => from + i * by);
const watts = (now, list) => values(now, list).map(x => [x, W(x * 100)]), percent = (now, from, to) => values(now, steps(from, to, 5)).map(x => [x, x + '%']);
const waiting = (yes, who) => yes ? `<p class="muted small">Waiting for the ${who} to confirm.</p>` : '';
// Puts every dropdown back on the confirmed value, except one being used or asked about right now
const settle = all => (all || !$('ask').open) && document.querySelectorAll('#detail select[data-d]').forEach(e => { const i = [...e.options].findIndex(o => o.defaultSelected); if ((all || e !== document.activeElement) && i >= 0 && e.selectedIndex !== i) e.selectedIndex = i; });
// The Delta Pro Ultra's operating mode (-3) and backup reserve (-4), both kept by the panel
function panelBox() {
  const p = G.p, d = p.d, b = busy() || upd(p.id), off = p.old || b || G.noGrid, used = Math.max(d.uw, S.dpu.peak10), much = used > S.dpu.safe;
  if (d.mode == null || d.eps == null) return '<h3>Mode</h3><p class="muted">Not available: the panel hasn\'t reported it.</p>';
  const backup = d.mode === 0 && d.eps === 1, name = (PMODE[d.mode] || 'Unknown') + (d.mode === 0 ? d.eps ? ', EPS on' : ', EPS off' : '');
  return '<h3>Operating mode</h3>' + opts(-3, [[0, 'Backup'], [2, 'Self-powered', much || d.src[0].force]], backup ? 0 : d.mode === 2 ? 2 : null, off, b) + (backup || d.mode === 2 ? '' : `<p class="muted small">Now: ${name}.</p>`)
    + (much && d.mode !== 2 ? `<p class="muted small">Self-powered isn't available: the house used up to ${W(used)} in the last 10 minutes. The limit for switching is ${W(S.dpu.safe)}, because the ${DPU} can give ${W(S.dpu.max)}.</p>` : '') + updNote(p.id)
    + hint(backup ? 'Backup: the house runs on the grid, and the battery is kept for outages.' : d.mode === 2 ? `Self-powered: the house runs on solar and battery first, down to the ${d.reserve}% reserve, then on the grid.` : '') + '<h3>Automatic mode switching</h3><div class="opts" role="group"><button class="on" aria-pressed="true">Off</button><button disabled>On</button></div>' + hint('Will switch between Backup and Self-powered by itself, like the Bluettis. Available once solar panels are connected.') + '<h3>Battery kept for outages (backup reserve)</h3>' + drop(-4, percent(d.reserve, 10, 50), d.reserve, p.old || b, 'Backup reserve') + waiting(b?.circuit === -4, 'panel') + hint('Only matters in Self-powered: it stops using the battery at this level.')
    + (d.ver >= 4 && d.cw && d.cmax ? '<h3>AC charging power from the grid</h3>' + drop(-8, watts(d.cw / 100, [5, 10, 15, 20, 25, 30, 36, 40, 45, 50, 55, 60, 66, 72]), d.cw / 100, p.old || b, 'AC charging power') + waiting(b?.circuit === -8, 'panel') + hint(`The most it takes from the grid to charge its batteries, on top of what the house uses. It doesn't limit what it can power.`) + '<h3>Stop charging from the grid at</h3>' + drop(-9, percent(d.cmax, 80, 100), d.cmax, p.old || b, 'Charge limit') + waiting(b?.circuit === -9, 'panel') + hint('The battery level where grid charging stops.') : '');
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
    + '<h3>Takes in up to</h3>' + (s ? drop(-13, watts(s.w / 100, steps(10, s.source ? SOLARMAX : GASMAX)).map(([v, l]) => [s.source << 8 | v, l + (s.source && v === 40 ? ' (high voltage port)' : s.source && v === 56 ? ' (both ports)' : '')]), s.source << 8 | s.w / 100, b || offline, 'Input limit') : '<p class="muted">Not read yet.</p>') + (b ? `<p class="muted small">Waiting for the ${DPU} to confirm, up to 2 minutes.</p>` : '')
    + hint((solar ? 'Solar: before starting the gas generator, go back to Gas generator. This limit can stall it.' : `Gas generator: never more than ${W(GASMAX * 100)}, to keep it from stalling.`) + ` The rectifier's own switch has to match, and this page can't see it.${s ? ' Limit read ' + ago(now - s.ts) + '.' : ''}`);
}
function askInput(want) {
  const s = S.dcin, solar = want >> 8, w = W((want & 255) * 100);
  $('askTitle').textContent = s && s.source === solar ? `Change the ${solar ? 'solar' : 'generator'} limit from ${W(s.w)} to ${w}?` : `Switch to ${solar ? 'Solar' : 'Gas generator'}, up to ${w}?`;
  $('askText').textContent = solar ? `${G.pv > 10 ? `STOP: ${W(G.pv)} is coming in now. If that's the gas generator, a higher limit can stall it. ` : ''}Set the rectifier's switch to solar first. The high voltage port takes up to 4.00kw, both ports together 5.60kw. The ${DPU} may accept less, and then this page shows what it kept.` : `The most it takes from the generator. Yours ran steadily at up to ${W(S.genSafe)}. Do this before starting the generator, and set the rectifier's switch to generator.`;
  $('askYes').textContent = 'Save'; send(-13, want);
}
function genBox() {
  const p = G.p, g = p?.d.gen, b = p && (busy() || upd(p.id)); if (!g || g.w == null && g.max == null) return '';
  return `<h3>Generator on the Smart Panel</h3><p class="muted small">These two are for a generator wired to the panel. Yours comes in through the rectifier, so the ${DPU}'s own generator limit applies instead. Your generator ran steadily at up to ${W(S.genSafe)}.</p>` + '<h3>Battery charging power</h3>' + (g.w == null ? '<p class="muted">Not reported.</p>' : drop(-11, watts(g.w / 100, [5, 8, 10, 12, 13, 14, 15, 18, 20, 25, 30, 35, 40, 45, 50]), g.w / 100, p.old || b, 'Generator battery charging power')) + waiting(b?.circuit === -11, 'panel')
    + '<h3>Generator maximum power</h3>' + (g.max == null ? '<p class="muted">Not reported.</p>' : drop(-12, watts(g.max / 100, [30, 35, 40, 45, 50, 60, 70, 80, 90, 100, 110, 120]), g.max / 100, p.old || b, 'Generator maximum power')) + waiting(b?.circuit === -12, 'panel');
}
function askGen(n, v) {
  const g = G.p.d.gen;
  $('askTitle').textContent = n === -11 ? `Change the generator's battery charging power from ${W(g.w)} to ${W(v * 100)}?` : `Change the generator's maximum power from ${W(g.max)} to ${W(v * 100)}?`;
  $('askText').textContent = n === -11 ? `How hard a generator wired to the Smart Panel charges the ${DPU}. Yours ran steadily at up to ${W(S.genSafe)}.` : 'The most the panel may take from the generator. Use what is on its label.';
  $('askYes').textContent = 'Save'; send(n, v);
}
// A Bluetti's outputs, ECO and screen timeout, request -14: want = which << 8 | value. Only boards that report "x" know it.
const SWITCH = [['ac', 'AC output'], ['dc', 'DC output'], ['ea', 'ECO mode for AC'], ['ed', 'ECO mode for DC'], ['sc', 'Screen turns off after']], SCREENS = [[2, '30 sec'], [3, '1 min'], [4, '5 min'], [5, 'Never']];
function switchRow(u, i) {
  const [key, label] = SWITCH[i], now = u.d[key], b = busy(), own = i < 4 && (S.layout.board[u.id] || []).includes(i & 1 ? 'dc' : 'ac'); if (u.d.x === undefined || !(now >= 0)) return '';
  if (i < 4 && i & 1 && u.name === 'Apex 300' && u.d.dc !== 1) return '';   // no DC output of its own: only with the Hub D1 box, and then once it's on
  return `<h3>${label}</h3>` + opts(-14, (i === 4 ? SCREENS : [[1, 'On', own && i > 1], [0, 'Off', own && i < 2]]).map(([v, l, no]) => [i << 8 | v, l, no]), i << 8 | now, u.old || b || upd(u.id), b?.circuit === -14 && b.want >> 8 === i ? b : null, u.id) + (own && i < 2 ? hint('Off is locked: this output powers part of Grid Keeper (a LoRa board, the hub or the router), so it could only be turned back on at the unit.') : '');
}
const outBox = u => switchRow(u, 0) + switchRow(u, 1);
function ecoBox(u) { const e = switchRow(u, 2) + switchRow(u, 3); return (e && e + hint('ECO turns that output off by itself after hours of little use. Keep it off for anything that must stay on.')) + switchRow(u, 4); }
function askSwitch(node, want) {
  const u = G.batts.find(u => u.id === node), i = want >> 8, v = want & 255; if (!u) return;
  const [, label] = SWITCH[i], out = i === 0 ? u.d.ao : u.d.do, word = v ? 'on' : 'off';
  $('askTitle').textContent = i === 4 ? `Set the ${u.name}'s screen timeout?` : `Turn ${word.toUpperCase()} ${label} on the ${u.name}?`;
  $('askText').textContent = i === 4 ? (v === 5 ? 'The screen stays on all the time and uses a little power.' : `The screen turns off after ${SCREENS.find(x => x[0] === v)[1]}.`)
    : i < 2 ? (v ? 'Power goes on for everything plugged into this output.' : `Everything on this output loses power, even with the grid up. It gives ${W(out)} now.${G.powers[u.id] ? ` This unit powers: ${G.powers[u.id]}.` : ''}`)
    : v ? `The unit may turn this output off by itself when little is used.${G.powers[u.id] ? ` This unit powers: ${G.powers[u.id]}.` : ''}` : 'The output stays on, however little is used.';
  $('askYes').textContent = i < 4 ? 'Turn ' + word : 'Save'; send(-14, want, node);
}
function speedBox(u) {
  const c = u.d.ch, b = busy() || upd(u.id); if (!u.modes || !(c >= 0)) return '';
  return '<h3>Charging speed</h3>' + opts(-5, (u.d.am !== undefined ? [1, 0, 2] : [0, 2]).map(x => [x, CH[x]]), c, u.old || b, b, u.id) + (c > 2 ? `<p class="muted small">Now: ${CH[c] || 'another setting'}.</p>` : '');
}
function askSpeed(node, want) {
  const u = G.batts.find(u => u.id === node); if (!u) return;
  $('askTitle').textContent = `Set ${u.name} to ${CH[want]} charging?`;
  $('askText').textContent = want === 1 ? 'It charges from the grid at low power, with less fan noise. Useful when the Delta Pro Ultra is running the house.' : want ? 'It charges from the grid as fast as it can, with more heat and fan noise.' : 'It charges from the grid more slowly, which is easier on the battery and the circuit.';
  $('askYes').textContent = 'Use ' + CH[want]; send(-5, want, node);
}
function rangeBox(u) {
  const d = u.d, b = busy() || upd(u.id); if (!u.modes || !(d.hi > 0)) return '';
  return '<h3>Charge range</h3>' + `<div class="row"><label>From ${drop(-2, percent(d.lo, 10, 95).map(([v, l]) => [v, l, v !== d.lo && v > d.hi - 5]), d.lo, u.old || b, 'Charge from', u.id, 'lo')}</label><label>to ${drop(-2, percent(d.hi, 15, 100).map(([v, l]) => [v, l, v !== d.hi && v < d.lo + 5]), d.hi, u.old || b, 'Charge to', u.id, 'hi')}</label></div>` + waiting(b?.circuit === -2 && b.node === u.id, 'unit');
}
function ampsBox(u) {
  const b = busy() || upd(u.id); if (!u.modes || !u.amps) return '';
  return '<h3>Grid input limit</h3>' + drop(-6, values(u.amps, steps(1, u.ampMax)).map(x => [x, `${x}a (${W(x * 120)})`]), u.amps, u.old || b, 'Grid input limit', u.id) + (u.ampCharge > 0 && u.ampCharge !== u.amps ? `<p class="muted small">Its charging limit is ${u.ampCharge}a.</p>` : '') + waiting([-6, -7].includes(b?.circuit) && b.node === u.id, 'unit');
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
  $('askText').textContent = want ? `The house will run from the battery first, down to the ${d.reserve}% reserve, and from the grid after that. ${G.pv > 10 ? '' : 'No DC power is coming in now, so this drains the battery. '}This also turns EPS off.${S.dpu.peakDay > S.dpu.max ? ` The house peaked at ${W(S.dpu.peakDay)} in the last day, more than the ${W(S.dpu.max)} the ${DPU} can give, so avoid big loads meanwhile.` : ''} It goes back to Backup by itself if the house uses more than about 6.5kw.` : 'The house runs from the grid and the battery is kept full for an outage. This also turns EPS on.';
  $('askYes').textContent = 'Use ' + PMODE[want]; send(-3, want);
}
function askReserve(v) {
  const now = G.p.d.reserve;
  $('askTitle').textContent = `Change the backup reserve from ${now}% to ${v}%?`;
  $('askText').textContent = 'In Self-powered mode the battery stops powering the house at this level and keeps the rest for an outage.' + (v < now ? ' A lower reserve leaves less for an outage.' : '');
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
  const u = G.batts.find(u => u.id === node); if (!u) return;
  const lo = part === 'lo' ? v : u.d.lo, hi = part === 'hi' ? v : u.d.hi; if (hi - lo < 5) return settle(true);
  $('askTitle').textContent = `Change the ${u.name}'s charge range from ${u.d.lo}-${u.d.hi}% to ${lo}-${hi}%?`;
  $('askText').textContent = 'It charges from the grid at the low level and stops at the high one. Lower levels leave less for an outage. Changing the mode sets the low level again.';
  $('askYes').textContent = 'Save'; send(-2, lo << 8 | hi, node);
}
function askMode(node, want) {
  const u = G.batts.find(u => u.id === node); if (!u) return;
  $('askTitle').textContent = `Set ${u.name} to ${modeName(u, want)}?`;
  $('askText').textContent = u.d.am !== undefined ? want === 2 ? `It's at ${u.soc}%. It runs on solar and its battery, and uses the grid only once the battery is down to 80%.` : 'It keeps the battery between 95% and 100%, from the grid when needed.' : want === 2 ? `It's at ${u.soc}%. It will favor solar over the grid, so the battery may run lower than it does now.` : 'It goes back to the charge range set in the Bluetti app.';
  $('askYes').textContent = 'Use ' + modeName(u, want).replace(' UPS', ''); if (u.auto?.on) $('askText').textContent += ' This turns automatic mode off.'; send(-1, want, node);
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
  const t = e.target.closest?.('[data-quiet],[data-c],[data-auto],[data-open],[data-mode],[data-close]');
  if (e.target === $('detail')) { const r = $('detail').getBoundingClientRect(); if (e.clientX < r.left || e.clientY < r.top) $('detail').close(); return; }
  if (!t) return;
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
