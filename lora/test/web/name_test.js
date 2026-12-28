// The pencil: what it offers, what it sends, and that a unit's new name shows everywhere while its limits stay. Used like drop_test.js.
(async () => {
  const sent = [], out = [], real = fetch; window.fetch = (u, o) => o?.method === 'POST' ? (sent.push([u, JSON.parse(o.body)]), Promise.resolve(new Response('{"id":1}'))) : real(u, o);
  const wait = ms => new Promise(r => setTimeout(r, ms)), ok = (name, t) => out.push((t ? 'ok    ' : 'FAIL  ') + name), pen = () => document.querySelector('#detail [data-rename]');
  const type = async t => { pen().click(); $('nameText').value = t; $('nameForm').requestSubmit(); await wait(60); };
  const bar = () => [...document.querySelectorAll('.unit')].find(x => x.dataset.open === 'u:1').querySelectorAll('.uv')[1].textContent, before = bar();
  await open('u:1'); ok('unit has a pencil', pen()); pen().click(); ok('dialog opens with the name now', $('name').open && $('nameText').value === 'Elite 200 V2' && $('nameReset').hidden); $('nameNo').click(); ok('cancel sends nothing', !$('name').open && !sent.length);
  await type('Elite 200 V2'); ok('same name sends nothing', !sent.length); await type('Büro'); ok('odd letters are refused', $('name').open && !sent.length); $('name').close();
  await type('  Living <b>Room  '); ok('unit name goes to the hub: ' + JSON.stringify(sent[0]), JSON.stringify(sent[0]) === '["/api/name",{"who":"1","text":"Living <b>Room"}]');
  ok('new name on the details', document.querySelector('#detail h2').textContent.startsWith('Living <b>Room')); ok('new name and model on Overview', [...document.querySelectorAll('.unit')].some(x => x.textContent.startsWith('Living <b>RoomElite 200 V2')));
  ok('its limits stay: ' + bar(), bar() === before); pen().click(); ok('original name offered', !$('nameReset').hidden); $('nameReset').click(); await wait(60); ok('reset sends an empty name', sent[1][1].text === '' && document.querySelector('#detail h2').textContent.startsWith('Elite 200 V2'));
  $('detail').close(); await open('dpu'); await type('Big Battery'); ok('Delta Pro Ultra', sent[2][1].who === 'dpu' && document.querySelector('.unit strong').textContent === 'Big Battery' && document.querySelector('.unit .uv').textContent.includes('12.3kwh'));
  $('detail').close(); await open('c:11'); ok('circuit pencil only when switched on: ' + PANELNAMES, !!pen() === PANELNAMES);
  if (PANELNAMES) { await type('Water Softener'); ok('circuit name goes to the panel: ' + JSON.stringify(sent[3]), JSON.stringify(sent[3]) === '["/api/switch",{"node":2,"circuit":-16,"want":11,"text":"Water Softener"}]'); $('detail').close(); await open('c:3'); ok('second half of a pair renames the one shown', (pen().click(), $('nameTitle').textContent === 'Rename Air Conditioner')); $('name').close(); }
  const bad = out.filter(x => x.startsWith('FAIL')); $('detail').close(); document.body.innerHTML = `<pre style="font-size:13px;white-space:pre-wrap">${bad.length ? bad.length + ' FAILED' : 'ALL ' + out.length + ' PASS'}\n${out.join('\n').replace(/</g, '&lt;')}</pre>`;
})();
