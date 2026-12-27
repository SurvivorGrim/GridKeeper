// Every dropdown: picking a value only asks, Cancel puts the old one back, confirming sends exactly one request. Shown on the page.
// Used through gk.py: shots.sh gives it as the script to run after loading.
(async () => {
  const sent = [], out = [], real = fetch; window.fetch = (u, o) => o?.method === 'POST' ? (sent.push(JSON.parse(o.body)), Promise.resolve(new Response('{"id":1}'))) : real(u, o);
  const wait = ms => new Promise(r => setTimeout(r, ms)), ok = (name, t) => out.push((t ? 'ok    ' : 'FAIL  ') + name);
  for (const where of ['dpu', 'gen', 'u:1', 'u:3', 'u:4']) {
    await open(where); const all = [...document.querySelectorAll('#detail select[data-d]')]; ok(where + ' has dropdowns: ' + all.length, all.length);
    for (let i = 0; i < all.length; i++) {
      const e = document.querySelectorAll('#detail select[data-d]')[i], was = e.selectedIndex, to = [...e.options].findIndex((o, k) => k !== was && !o.disabled), name = where + ' ' + e.getAttribute('aria-label'), n = sent.length;
      if (to < 0) { ok(name + ': no other value possible now', !e.disabled); continue; } if (e.disabled) { ok(name + ' usable', false); continue; }
      const pick = () => { e.focus(); e.selectedIndex = to; e.dispatchEvent(new Event('change', { bubbles: true })); };
      pick(); ok(name + ': asks first', $('ask').open && sent.length === n && $('askTitle').textContent.endsWith('?')); detail(); ok(name + ': kept while asking', e.selectedIndex === to);
      $('askNo').click(); await wait(30); ok(name + ': cancel restores', !$('ask').open && e.selectedIndex === was && sent.length === n);
      pick(); $('askYes').click(); await wait(30); const r = sent[n]; ok(name + ': sends once ' + JSON.stringify(r), sent.length === n + 1 && r.circuit === +e.dataset.d && Number.isInteger(r.want) && Number.isInteger(r.node) && e.selectedIndex === was);
      detail(); document.querySelectorAll('#detail [disabled][data-d]').forEach(x => x.disabled = false);
    }
    $('detail').close();
  }
  const bad = out.filter(x => x.startsWith('FAIL')); document.body.innerHTML = `<pre style="font-size:13px;white-space:pre-wrap">${bad.length ? bad.length + ' FAILED' : 'ALL ' + out.length + ' PASS'}\n${(bad.length ? bad : out).join('\n').replace(/</g, '&lt;')}</pre>`;
})();
