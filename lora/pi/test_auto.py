"""Automatic mode: simulated days, and that it does nothing unless it's on and the readings are fresh."""
import json, os, random, tempfile, time
os.environ["POWERHUB_DATA"] = tempfile.mkdtemp()
import lora_hub as h
A = h.Auto
def day(sun, load=300, soc=97.0, start=1, size=2074, lo=90, tops=98.4, wall=False):
    """One simulated day, minute by minute. Returns the mode changes, the lowest battery level, the last mode and level, and kWh from the grid."""
    md, last, rows, changes, low, full, filling, bought = start, -9999, [], [], 100, False, False, 0
    for m in range(1440):
        dc = max(0, sun(m)); use = load(m) if callable(load) else load
        # As recorded on the real Elite 200: no DC at 100% until it's back at 99%, and Customized charges from the grid at 98%
        full = soc >= 99.9 or full and soc > 99.4
        if full: dc = min(dc, use) if wall else 0   # a full Apex keeps using solar for its load, an Elite 200 takes none
        grid = 1240 if md == 1 and (soc < tops or filling and soc < 99.9) else 0
        filling = grid > 0
        if wall and md == 1 and not full: grid += use   # the Apex on the grid: the wall carries the load and solar goes into the battery, until it's full
        soc = min(100, soc + (dc + grid - use) / 60 / size * 100); low = min(low, soc); bought += grid / 60000
        rows = (rows + [(round(soc), use, dc, grid)])[-15:]
        want, _ = A.decide(rows, md, (m - last) * 60, lo)
        if want: changes.append((m, want)); md, last = want, m
    return changes, low, md, soc, bought
random.seed(2)
arch = lambda peak: lambda m: peak * max(0, 1 - ((m - 750) / 330) ** 2)
ch, low, md, soc, kwh = day(arch(1000)); print("sunny", ch, round(low), round(kwh, 1)); assert [w for _, w in ch] == [2, 1] and low >= 89.4 and md == 1 and soc > 97
grid_only = day(lambda m: 0); print("no sun", grid_only[0], round(grid_only[4], 1)); assert grid_only[0] == [] and grid_only[1] > 94 and kwh < grid_only[4] * .8, "less grid than without solar"
ch, low, md, soc, _ = day(arch(200)); print("winter", ch, round(low)); assert ch == [] and low > 94
cloudy = lambda m: arch(1000)(m) * (.15 if (m // 7) % 3 == 0 else 1)
ch, low, md, soc, _ = day(cloudy); print("passing clouds", ch, round(low)); assert len(ch) <= 4 and low >= 89.4 and md == 1
wild = [random.random() for _ in range(300)]
ch, low, md, soc, _ = day(lambda m: arch(900)(m) * wild[m // 5]); print("wild", ch, round(low)); assert len(ch) <= 14 and low >= 88 and md == 1
starts = [m for m, w in ch if w == 2]; assert all(b - a >= 30 for a, b in zip(starts, starts[1:]))
ch, low, md, soc, _ = day(arch(1000), load=lambda m: 1500 if 700 < m < 760 else 300); print("big load at noon", ch, round(low)); assert low >= 88 and md == 1
spike = day(arch(1000), load=lambda m: 1500 if m == 740 else 300)[0]; print("one minute spike", spike); assert len(spike) == 2, "a spike changes nothing"
for lo in (95, 80, 50, 20):
    ch, low, md, soc, k = day(arch(600), lo=lo, load=250); print("level", lo, ch, round(low), round(k, 1)); assert low >= lo - 1.2 and md == 1
assert A.decide([(90, 300, 900, 900)], 2, 0)[0] == 1 and A.decide([(91, 300, 0, 0)], 2, 0)[0] is None, "at the chosen level, at once"
assert A.decide([(97, 300, 900, 0)] * 15, 3, 9e9)[0] is None and A.decide([(97, 300, 900, 0)] * 5, 1, 9e9)[0] is None and A.decide([], 1, 0)[0] is None
assert A.decide([(91, 300, 900, 0)] * 15, 1, 9e9)[0] is None and A.decide([(92, 300, 900, 0)] * 15, 1, 9e9)[0] == 2, "2% above the level"
assert A.decide([(92, 300, 900, 0)] * 15, 1, 60)[0] is None, "rests between starts"
assert A.decide([(100, 300, 290, 0)] * 15, 1, 9e9)[0] == 2 and A.decide([(100, 300, 0, 0)] * 15, 2, 0)[0] is None, "a full battery hides the sun"
assert A.decide([(96, 300, 100, 0)] * 15, 2, 0)[0] is None, "falls short: the battery fills the gap"
assert A.decide([(96, 300, 5, 0)] * 15, 2, 0)[0] == 1, "sun gone: refill for the night"
# the Apex 300: it can sit a little under its low limit on the grid without charging. Where it starts isn't known, so all of these must work
for tops in (92.5, 91.5, 90.5, 0):
    for peak in (400, 1100, 1800):
        for load in (165, 970):
            wild = [random.random() for _ in range(300)]
            for sun in (arch(peak), lambda m: arch(peak)(m) * wild[m // 5]):
                ch, low, md, soc, k = day(sun, load=load, size=5530, tops=tops, wall=True); assert low >= 89 and md == 1 and soc >= 89 and len(ch) <= 16, (tops, peak, load, ch, low, soc)
                if sun(750) > load * 1.5 and peak == 1800: assert ch, ("never used its solar", tops, load)
    print("apex, starts charging below", tops, "| sunny day, 970 W load:", (r := day(arch(1800), load=970, size=5530, tops=tops, wall=True))[0], "lowest", round(r[1]), "at midnight", round(r[3]), "| grid kWh", round(r[4], 1), "without sun", round(day(lambda m: 0, load=970, size=5530, tops=tops, wall=True)[4], 1))
    assert r[0]
real = [(99, 444, 38, 0), (99, 441, 39, 0), (99, 483, 39, 0), (98, 441, 38, 1198), (98, 420, 40, 1199), (98, 412, 40, 1229), (100, 454, 0, 0), (100, 486, 0, 0), (100, 522, 0, 0), (99, 446, 37, 0), (99, 433, 38, 0), (98, 415, 39, 1225), (98, 417, 37, 1211), (98, 411, 41, 1216)]
assert A.decide(real, 1, 9e9)[0] is None, 'this morning, recorded: weak sun'
# against the database
db = h.database(); t = time.time(); n = lambda: db.execute("select count(*) from commands").fetchone()[0]
def fill(age=1, dc=900, md=1):
    with db:
        db.execute("replace into latest values(1,'Elite 200 V2',?,-50,9,?)", (time.time(), json.dumps({"soc": 98, "age": age, "md": md})))
        for i in range(15): db.execute("replace into history values(1,?,98,?,300,?,0)", (int((t - i * 60) // 60 * 60), dc, dc))
fill(); A(db).check(0); assert n() == 0, "off by default"
with db: db.execute("replace into auto values(1,0,'')")
A(db).check(0); assert n() == 0, "off"
with db: db.execute("replace into auto values(1,1,'')")
fill(age=600); A(db).check(0); assert n() == 0, "old readings"
fill(); A(db).check(0, busy_node=1); assert n() == 0, "board being updated"
a = A(db); a.check(0); assert db.execute("select node,circuit,want,status,name from commands").fetchall() == [(1, -1, 2, "new", "Elite 200 V2 to Prioritize Solar (automatic)")]
a.check(30); a.check(100); assert n() == 1, "asks once"
most = 0
for size, load in ((2074, 450), (1024, 500), (2074, 100), (5530, 900)):   # other batteries and loads
    for peak in (150, 400, 700, 1100):
        for k in range(6):
            wild = [random.random() for _ in range(300)]; ch, low, md, soc, _ = day(lambda m: arch(peak)(m) * (1 if k == 0 else wild[m // 5]), load=load, size=size)
            most = max(most, len(ch)); assert low >= 87 and md == 1 and soc > 94 and len(ch) <= 16, (size, load, peak, k, ch, low)
print("most changes in a day:", most)
# outages, as the Smart Panel sees them
def fresh(md=1, **k):
    with db: db.execute("delete from commands"); db.execute("delete from outages"); db.execute("delete from history"); db.execute("delete from latest")
    fill(md=md)
    with db: db.execute("replace into latest values(9,'Panel',?,-50,9,?)", (time.time(), json.dumps({"panel": 1, "soc": 100, "age": 1, "gv": 120, "gsta": 0, "mode": 0, "uw": 500, **k})))
says = lambda: db.execute("select text from auto where node=1").fetchone()[0]
fresh(); A(db).check(0); assert n() == 1, "grid up"
fresh(gv=0); A(db).check(0); assert n() == 0 and "grid is down" in says()
fresh(md=2, gv=0)
with db: db.execute("update history set soc=70, din=0")
A(db).check(0); assert n() == 0, "nothing changes in an outage, not even a low battery"
fresh(age=500); A(db).check(0); assert n() == 0 and "can't say" in says(), "panel silent: no start on solar"
fresh(md=2, age=500)
with db: db.execute("update history set soc=80")
A(db).check(0); assert n() == 1, "but back to the grid still works"
fresh()
with db: db.execute("insert into outages(start,end,soc0,soc1) values(?,null,90,null)", (t - 500,))
A(db).check(0); assert n() == 0, "outage still open"
with db: db.execute("update outages set end=?", (t - 300,)); db.execute("update history set soc=95")
A(db).check(0); assert n() == 0 and "Refilling" in says()
with db: db.execute("update history set soc=98")
A(db).check(0); assert n() == 1, "full again"
# a unit that doesn't go to 100% on the grid: ready once it has stopped charging, not before, and not right after the outage
for ago, extra, went in ((3000, 0, 1), (3000, 500, 0), (300, 0, 0)):
    fresh()
    with db: db.execute("insert into outages(start,end,soc0,soc1) values(?,?,95,92)", (t - ago - 600, t - ago)); db.execute("update history set soc=93, pin=din+pout+?", (extra,))
    A(db).check(0); assert n() == went, (ago, extra)
# refills take turns while the Delta Pro Ultra runs the house
for pm, went in ((2, 0), (0, 1)):
    fresh(md=2, mode=pm)
    with db: db.execute("update history set din=0, pin=0, soc=95"); db.execute("replace into latest values(2,'Elite 100 V2',?,-50,9,?)", (time.time(), json.dumps({"soc": 93, "age": 1, "md": 1, "ai": 1200, "ao": 100}))); db.execute("replace into auto values(2,1,'')")
    A(db).check(0); assert n() == went, pm
fresh(md=2, mode=2)
with db: db.execute("update history set soc=90"); db.execute("replace into latest values(1,'Elite 200 V2',?,-50,9,?)", (time.time(), json.dumps({"soc": 90, "age": 1, "md": 2}))); db.execute("replace into latest values(2,'Elite 100 V2',?,-50,9,?)", (time.time(), json.dumps({"soc": 93, "age": 1, "md": 1, "ai": 1200, "ao": 100})))
A(db).check(0); assert n() == 1, "at the chosen level it never waits"
# the unit's own low limit
assert [h.own_low(*x) for x in ((1, 0, 90, 100), (1, 1, 90, 95), (2, 1, 90, 100), (2, 0, 90, 100), (2, 1, 10, 100), (2, 0, 95, 95))] == [95, 90, 85, 90, 10, 90]
with db: db.execute("delete from ranges"); db.execute("delete from auto")
C = lambda **d: h.chosen(db, 1, d)
assert C(md=1, lo=95, hi=100) == (90, 100) and C(md=2, lo=40, hi=95) == (40, 95) and C() == (90, 100)
with db: db.execute("replace into ranges values(1,70,100)")
assert C(md=1, lo=95, hi=100) == (70, 100) and C(md=2, lo=40, hi=60) == (55, 60)
with db: db.execute("replace into latest values(1,'x',0,0,0,?)", (json.dumps({"md": 2, "lo": 70, "hi": 100}),))
assert h.unit_want(db, 1, -1, 2) == 70 << 8 | 2 and h.unit_want(db, 1, -1, 1) == 95 << 8 | 1 and h.unit_want(db, 1, -2, 50 << 8 | 90) == 50 << 8 | 90 and h.unit_want(db, 1, -5, 2) == 2
with db: db.execute("replace into auto values(1,1,'')")
assert h.unit_want(db, 1, -1, 2) == 65 << 8 | 2 and h.unit_want(db, 1, -2, 50 << 8 | 90) == 45 << 8 | 90
for lo in range(10, 96):
    for hi in range(lo + 5, 101):
        for m in (1, 2):
            for on in (0, 1): v = h.own_low(m, on, lo, hi); assert 10 <= v <= 95 and hi - v >= 5, (lo, hi, m, on, v)
print("automatic mode tests pass")
import dash
for lo, d in (((90, 100), {"md": 1}), ((40, 95), {"md": 2, "lo": 40, "hi": 95})):
    with db: db.execute("delete from ranges"); db.execute("delete from auto")
    assert dash.chosen(1, d) == h.chosen(db, 1, d) == lo, "both programs agree"
assert dash.updating() is None; h.save("update-status.json", {"node": 2, "name": "x", "percent": 40, "text": "sending", "ok": None, "ts": 1}); assert dash.updating() is None, "no update running"
h.save("update.json", {"node": 2}); assert dash.updating() == {"node": 2, "percent": 40, "text": "sending"}
h.save("update-status.json", {"node": 2, "percent": 100, "text": "done", "ok": True, "ts": 1}); assert dash.updating() is None
print("update notice tests pass")
# the overload guard
with db: db.execute("delete from commands")
g = h.Guard(db); t = time.time(); r = lambda uw, mode=2, gv=120, age=2: {"mode": mode, "gv": gv, "age": age, "uw": uw}
for d in (r(9000, 0), r(9000, None), r(9000, gv=0), r(9000, age=60), r(6400), r(6400), r(6600), r(6400), r(6600)): g.see(2, d, t)
assert n() == 0, "quiet unless it's needed: other modes, no grid, old readings, one short rise"
g.see(2, r(6600), t); assert db.execute("select node, circuit, want, status, name from commands").fetchall() == [(2, -3, 0, "new", "Delta Pro Ultra to Backup (automatic, house used 6.6kw)")]
g.see(2, r(8000), t + 10); assert n() == 1, "asks once"
with db: db.execute("update commands set status='unsure'")
g.see(2, r(8000), t + 50); assert n() == 2, "and again if it's still needed"
g = h.Guard(db); g.see(2, r(7300), t + 60); assert n() == 2, "waits for a request in progress"
with db: db.execute("update commands set status='done'")
g.see(2, r(7300), t + 70); assert n() == 3, "over the limit: at once"
link = h.Link(); link.nodes = {"2": {"name": "Panel", "key": "11" * 16, "setup": "ecoflow:x"}}; link.seen["2"] = (7, 9)
s = h.Switcher(link, db); g = h.Guard(db); g.see(2, r(7300), time.time()); (a, k, m), = s.due(9000.0, None)
assert (a, k) == (2, 8) and __import__("struct").unpack("<IIIBBB", m)[3:] == (5, 0, 0), "reaches the board as: backup"
print("guard tests pass")
