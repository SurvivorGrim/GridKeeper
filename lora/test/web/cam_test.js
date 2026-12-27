// Where the solar switches are taken to point. node cam_test.js
const fs = require('fs'), src = fs.readFileSync(__dirname + '/../../pi/web/app.js', 'utf8');
const part = src.slice(src.indexOf('const di = u'), src.indexOf("// 'Solar switch A → Apex 300'"));
const now = 1e6, c1 = { to: [1, 4] }, c2 = { to: [3, 4] };
function at(units, sun = {}) { // units: id -> [battery %, DC in, old]
  const G = { batts: Object.entries(units).map(([id, [soc, d, old]]) => ({ id: +id, soc, have: true, old: !!old, d: { di: d } })) };
  return new Function('G', 'S', 'now', 'c1', 'c2', part + 'return [cam(c1), cam(c2)].join()')(G, { sun }, now, c1, c2);
}
const is = (got, want, why) => { if (got !== want) { console.error('FAIL', why, got, 'expected', want); process.exit(1); } };
is(at({ 1: [98, 35], 3: [98, 0], 4: [93, 38] }), '1,4', 'this morning');
is(at({ 1: [100, 0], 3: [98, 0], 4: [93, 38] }, { 1: now - 200 }), '1,4', 'the Elite 200 is full');
is(at({ 1: [97, 0], 3: [98, 0], 4: [93, 400] }, { 1: now - 200 }), '4,4', 'just moved to the Apex');
is(at({ 1: [98, 300], 3: [98, 200], 4: [93, 0] }), '1,3', 'both on the Elites');
is(at({ 1: [98, 0], 3: [98, 0], 4: [93, 0] }, { 1: now - 9000, 4: now - 8000 }), '1,4', 'night');
is(at({ 1: [98, 0], 3: [98, 0], 4: [93, 12] }, { 1: now - 50000, 4: now - 49000 }), '1,4', 'first light');
is(at({ 1: [97, 0, 1], 3: [98, 0], 4: [93, 400] }, { 1: now - 300 }), '1,4', 'the Elite 200 is not being heard');
is(at({ 1: [98, 0], 3: [98, 0], 4: [93, 0] }), '0,0', 'nothing known');
console.log('cam tests pass');
