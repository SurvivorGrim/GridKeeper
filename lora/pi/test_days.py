"""Daily totals: the same sums as the page, whole days add up, gaps and unknown readings aren't guessed."""
import json, os, pathlib, random, re, shutil, sqlite3, subprocess, tempfile, time
d = tempfile.mkdtemp(); os.environ["POWERHUB_DATA"] = d
import lora_hub as h, dash
random.seed(3)
js = (pathlib.Path(__file__).parent / "web/app.js").read_text(); fn = js[js.index("function energy() {"):js.index("function totals() {")]
cases = [[random.choice((0, random.randrange(4000))), random.choice((0, random.randrange(1, 4000))), random.choice((0, random.randrange(3000))), [[random.choice((0, random.randrange(1500))) for _ in range(3)] for _ in range(random.randrange(4))]] for _ in range(4000)]
if shutil.which("node"):
    prog = "let G;" + fn + "const c=JSON.parse(require('fs').readFileSync(0));console.log(JSON.stringify(c.map(([gw,uw,pv,u])=>{G={p:{have:true,d:{gw,uw}},pv,batts:u.map(([ai,di,ao])=>({have:true,d:{ai,di,ao,do:0}}))};return energy().w})))"
    for c, w in zip(cases, json.loads(subprocess.run(["node", "-e", prog], input=json.dumps(cases), capture_output=True, text=True, check=True).stdout)): assert all(abs(x - y) < 1e-6 for x, y in zip(dash.split(*c), w)), (c, w, dash.split(*c))
for g, u, pv, units in cases:
    if u: assert abs(sum(dash.split(g, u, pv, units)) - (g + pv + sum(s for _, s, _ in units) + sum(max(0, o - i - s) for i, s, o in units) + max(0, u - g - pv))) < 1e-6
h.save("nodes.json", {"1": {"name": "Elite 200 V2", "key": "00" * 16}, "2": {"name": "Panel", "key": "11" * 16, "setup": "x"}}); db = h.database()
now = time.mktime((2026, 12, 28, 12, 0, 0, 0, 0, -1)); mid = now - 43200
src = [{"pvl": 0, "pvh": 0}, {"pvl": 0, "pvh": 0}, {"pvl": 0, "pvh": 0}]; panel = {"panel": 1, "soc": 90, "age": 1, "gw": 1200, "uw": 1200, "src": src}
db.execute("insert into latest values(2,'Panel',?,0,0,?)", (now, json.dumps(panel))); unit = {"soc": 80, "age": 1, "ai": 0, "di": 60, "ao": 300, "do": 0}
for k in range(1440):   # yesterday, whole: 1.2 kW from the grid, a unit running on 60 W of sun and 240 W of its battery
    if k % 7: h.remember(db, 2, panel, mid - 86400 + k * 60)   # every 7th reading missed
    h.remember(db, 1, unit, mid - 86400 + k * 60)
for k in range(60): h.remember(db, 1, unit, mid + k * 60)   # today: an hour without the panel can't be counted
for k in range(60, 180): h.remember(db, 2, {**panel, "gw": 0, "src": [{"pvl": 1000, "pvh": 500}, *src[1:]]}, mid + k * 60); h.remember(db, 1, unit, mid + k * 60)
assert db.execute("select pin, pout, din from history where node=2 order by ts desc limit 1").fetchone() == (0, 1200, 1500), "the generator is kept"
db.execute("insert into history(node,ts,soc,pin,pout) values(1,?,50,500,100)", (mid - 3 * 86400,)); db.commit()   # from before solar was kept apart
near = lambda a, b: all(abs(x - y) < .02 for x, y in zip(a, b))
t, y = dash.days(30, now); assert y["minutes"] >= 1439 and near(y["kwh"], [28.8, 5.76, 1.44, 0, 0, 0]), y
assert t["minutes"] == 120 and near(t["kwh"], [0, .48, 2.52, 0, 0, .6]) and t["auto"] is None, t
db.execute("create table if not exists auto_log(ts real, node integer, enabled integer)"); db.executemany("insert into auto_log values(?,?,?)", [(mid - 86400 + 6 * 3600, 1, 1), (mid - 3 * 3600, 1, 0), (mid + 11 * 3600, 1, 1)]); db.commit()
t, y = dash.days(30, now); assert y["auto"] == {1: 15.0} and y["autoFrom"] and t["auto"] == {1: 1.0} and not t["autoFrom"], (y, t)
# kwh per circuit: watts times time, gaps and old readings left out, a generator kept apart
r = lambda w, on=1, age=1, pv=0: {"age": age, "c": [{"n": n, "on": on, "w": w if n == 1 else 60} for n in range(1, 13)], "src": [{"pvl": pv, "pvh": 0}]}
h.save("dpu.json", {"w": 1500, "source": 0}); last = None
for k in range(361): last = h.count_day(db, r(1000, pv=500), last, mid + k * 10)   # an hour today
last = h.count_day(db, r(9000), last, mid + 3600 + 181)   # over 3 minutes: not guessed
assert h.count_day(db, r(9000, age=61), last, last + 10) == last; last = h.count_day(db, r(9000, on=0), last, last + 60)   # off: time counts, power doesn't
h.save("dpu.json", {"w": 1500, "source": 1}); h.count_day(db, r(0, pv=500), last, last + 60)   # solar isn't a generator
t, y = dash.days(30, now); assert abs(t["circuits"][1] - 1) < .002 and abs(t["circuits"][2] - .061) < .002 and abs(t["gen"] - .5) < .002 and t["counted"] == 62 and t["price"] is None, t
assert y["circuits"] == {} and y["counted"] == 0
# only part of the time, split at midnight; the parts add up to the whole
near2 = lambda x, y: abs(x - y) < .02
h1, = dash.days(now=mid + 3600, since=mid); assert near2(h1["circuits"][1], 1) and h1["day"] == mid
half, = dash.days(now=mid + 3600, since=mid + 1800); assert abs(half["circuits"][1] - .5) < .09, half
two = dash.days(now=now, since=now - 86400); assert len(two) == 2 and two[1]["day"] == now - 86400 and two[1]["minutes"] == 720 and near2(two[1]["kwh"][0], 14.4) and near2(two[0]["kwh"][0] + two[0]["kwh"][2], t["kwh"][0] + t["kwh"][2])
assert dash.days(30, now)[1]["minutes"] >= 1439, "a part isn't kept as the whole day"; assert dash.days(now=mid + 1000, since=mid + 400)[0]["day"] == mid + 400
# settings: checked, and a new price leaves past days alone
good = {"price": 14.5, "low": 20, "main": 100}; assert dash.settings() == {"prices": [], "low": 25, "main": 100, "quiet": []}
for bad in ({}, None, [], {**good, "price": 0.145}, {**good, "price": "14"}, {**good, "price": True}, {**good, "price": 201}, {**good, "price": float("nan")}, {**good, "low": 21}, {**good, "low": True}, {**good, "main": 200}, {**good, "main": "100"}): assert dash.set_settings(bad)[0] == 400, bad
assert not (pathlib.Path(d) / "settings.json").exists()
clock = time.time; time.time = lambda: mid - 86400 + 5
assert dash.set_settings(good)[1]["prices"] == [[mid - 86400, 14.5]] and len(dash.set_settings(good)[1]["prices"]) == 1
time.time = lambda: now; dash.set_settings({**good, "price": 99}); assert dash.set_settings({**good, "price": 20, "low": 30})[1] == {"prices": [[mid - 86400, 14.5], [mid, 20]], "low": 30, "main": 100, "quiet": []}
t, y = dash.days(30, now); assert (t["price"], y["price"]) == (20, 14.5); assert dash.set_settings({**good, "price": None})[1]["prices"] == []
time.time = clock
print("daily totals tests pass")
