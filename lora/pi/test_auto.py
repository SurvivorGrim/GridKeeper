"""Automatic mode: simulated days, and that it does nothing unless it's on and the readings are fresh."""
import json, os, random, tempfile, time
os.environ["POWERHUB_DATA"] = tempfile.mkdtemp()
import lora_hub as h
A = h.Auto
def day(sun, load=300, soc=97.0, start=1, size=2074):
    """One simulated day, minute by minute. Returns the mode changes and the lowest battery level."""
    md, last, rows, changes, low = start, -9999, [], [], 100
    for m in range(1440):
        dc = max(0, sun(m)); use = load(m) if callable(load) else load
        # As recorded on the real Elite 200: no DC at 100% until it's back at 99%, and Customized charges from the grid at 98%
        full = soc >= 99.9 or m and full and soc > 99.4
        if full: dc = 0
        grid = 1240 if md == 1 and (soc < 98.4 or m and grid and soc < 99.9) else 0
        soc = min(100, soc + (dc + grid - use) / 60 / size * 100); low = min(low, soc)
        rows = (rows + [(round(soc), use, dc, grid)])[-15:]
        want, _ = A.decide(rows, md, (m - last) * 60)
        if want: changes.append((m, want)); md, last = want, m
    return changes, low, md
random.seed(2)
arch = lambda peak: lambda m: peak * max(0, 1 - ((m - 750) / 330) ** 2)
ch, low, md = day(arch(1000)); print("sunny", ch, round(low)); assert [w for _, w in ch] == [2, 1] and low >= 89.5 and md == 1
ch, low, md = day(arch(200)); print("winter", ch, round(low)); assert ch == [] and low > 94
ch, low, md = day(lambda m: 0); assert ch == [] and low > 94
cloudy = lambda m: arch(1000)(m) * (.15 if (m // 7) % 3 == 0 else 1)
ch, low, md = day(cloudy); print("passing clouds", ch, round(low)); assert len(ch) <= 4 and low >= 89.5 and md == 1
wild = [random.random() for _ in range(300)]
ch, low, md = day(lambda m: arch(900)(m) * wild[m // 5]); print("wild", ch, round(low)); assert len(ch) <= 14 and low >= 88 and md == 1
starts = [m for m, w in ch if w == 2]; assert all(b - a >= 30 for a, b in zip(starts, starts[1:]))
ch, low, md = day(arch(1000), load=lambda m: 1500 if 700 < m < 760 else 300); print("big load at noon", ch, round(low)); assert low >= 88 and md == 1
assert A.decide([(80, 300, 0, 0)], 2, 0)[0] == 1, "a low battery goes back at once"
assert A.decide([(97, 300, 900, 0)] * 15, 3, 9e9)[0] is None and A.decide([(97, 300, 900, 0)] * 5, 1, 9e9)[0] is None and A.decide([], 1, 0)[0] is None
assert A.decide([(92, 300, 900, 0)] * 15, 1, 9e9)[0] is None and A.decide([(100, 300, 290, 0)] * 15, 1, 9e9)[0] == 2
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
a = A(db); a.check(0); assert db.execute("select node,circuit,want,status,name from commands").fetchall() == [(1, -1, 2, "new", "Elite 200 V2 to PV Priority UPS (automatic)")]
a.check(30); a.check(100); assert n() == 1, "asks once"
for size, load in ((2074, 450), (1024, 500), (2074, 100)):   # other batteries and loads
    for peak in (150, 400, 700, 1100):
        for k in range(6):
            wild = [random.random() for _ in range(300)]; ch, low, md = day(lambda m: arch(peak)(m) * (1 if k == 0 else wild[m // 5]), load=load, size=size)
            assert low >= 87 and md == 1 and len(ch) <= 16, (size, load, peak, k, ch, low)
print("automatic mode tests pass")
import dash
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
