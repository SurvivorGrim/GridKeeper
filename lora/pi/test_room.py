"""Room for solar: whole days with the hub's real code, a made-up clock and a unit that behaves like the recorded Elite 200."""
import json, os, random, struct, tempfile, time
os.environ["POWERHUB_DATA"] = tempfile.mkdtemp()
import lora_hub as h, dash
real, clock = time.time, [1.8e9]; time.time = lambda: clock[0]
h.save("nodes.json", {"1": {"name": "Elite 200 V2", "key": "00" * 16}, "4": {"name": "Apex 300", "key": "00" * 16}})
db = h.database(); db.execute("pragma synchronous=off"); link = h.Link(); link.nodes = h.load("nodes.json", {})
arch = lambda p: lambda m: p * max(0, 1 - ((m - 750) / 330) ** 2)

def run(sun, load=430, size=2074, room=True, node=1, outage=None, lose=False, end=1440, start=99.0):
    """Returns a dict: solar and grid in kWh, lowest and last level, and what was sent."""
    with db:
        for t in ("commands", "history", "latest", "ranges", "room", "auto", "outages"): db.execute("delete from " + t)
        db.execute("insert into auto values(?,1,'')", (node,))
    clock[0] += 1e6; name = link.nodes[str(node)]["name"]; h.Auto.SHY = ("Elite 200 V2",) if room else ()
    a, s, u = h.Auto(db), h.Switcher(link, db), {"md": 1, "lo": 95, "hi": 100}
    soc, full, fill, took, buy, low, sent, shown, texts, nums = start, False, False, 0, 0, 100, [], set(), set(), []
    for m in range(end):
        clock[0] += 60; out = outage and outage[0] <= m < outage[1]
        full = soc >= 99.9 or full and soc > 99.4; dc = 0 if full else sun(m)
        starts, stops = (u["hi"] - 1.6, u["hi"] - .1) if u["md"] == 1 else (u["lo"], u["lo"] + 1)
        fill = not out and (soc < starts or fill and soc < stops); ac = 1240 if fill else 0
        soc = min(100, soc + (dc + ac - load) / 60 / size * 100); low = min(low, soc); took += dc / 6e4; buy += ac / 6e4
        d = {"soc": round(soc), "age": 1, "ai": ac, "di": dc, "ao": load, "do": 0, **u}
        with db:
            db.execute("replace into latest values(?,?,?,-50,9,?)", (node, name, clock[0], json.dumps(d)))
            db.execute("replace into latest values(2,'Panel',?,-50,9,?)", (clock[0], json.dumps({"panel": 1, "age": 1, "soc": 99, "gv": 0 if out else 120, "gsta": 0, "mode": 0, "uw": 900})))
            if outage and m == outage[0]: db.execute("insert into outages(start,end,soc0) values(?,null,99)", (clock[0],))
            if outage and m == outage[1]: db.execute("update outages set end=?", (clock[0],))
        h.remember(db, node, d, clock[0]); a.check(m * 60.0 + 1e9)
        for k, x, message in s.due(m * 60.0, None):
            op, lo, want = struct.unpack("<IIIBBB", message)[3:]; assert not out, "nothing is sent in an outage"
            if op == 3: assert u["hi"] - lo >= 5, ("the board would refuse this", u, lo); u.update(md=want, lo=lo)
            else: assert op == 4 and 10 <= lo <= 95 and want - lo >= 5; u.update(lo=lo, hi=want)
            sent.append((m, op, lo, want)); s.answer(node, struct.pack("<IB", s.cmd["id"], 3 if lose and op == 4 else 2))
        assert h.chosen(db, node, {**d, **u}) == dash.chosen(node, {**d, **u}) == (90, 100), ("the page must keep showing what was chosen", m, u)
        texts.add(db.execute("select text from auto where node=?", (node,)).fetchone()[0].split("(15 min average)")[-1])
    return dict(took=took, buy=buy - (soc - start) / 100 * size / 1000, low=low, soc=soc, sent=sent, u=u, texts=texts, limits=[x for x in sent if x[1] == 4])

random.seed(4); W = [random.random() for _ in range(300)]; cloud = lambda p: lambda m: arch(p)(m) * W[m // 5]
for title, sun, least in (("weak clear", arch(200), .3), ("weak clouds", cloud(500), .1), ("strong", arch(1000), -.05), ("strong clouds", cloud(1000), -.1)):
    a, b = run(sun, room=False), run(sun); total = sum(map(sun, range(1440))) / 6e4
    print(f"{title:14} sun {total:.1f}  solar used {a['took']:.2f} -> {b['took']:.2f}  grid {a['buy']:.2f} -> {b['buy']:.2f}  lowest {a['low']:.0f} -> {b['low']:.0f}  midnight {b['soc']:.0f}  limits {b['limits']}")
    assert b["took"] >= a["took"] + least and b["low"] >= 89 and b["soc"] > 97 and b["u"]["md"] == 1 and b["u"]["hi"] == 100 and len(b["limits"]) <= 8, title
    assert all(y[0] - x[0] >= 30 for x, y in zip(b["limits"], b["limits"][1:])), "at least 30 minutes apart"
assert run(arch(200))["took"] > .95 * sum(map(arch(200), range(1440))) / 6e4, "nearly all of a weak sun"
assert any("Leaving room for solar" in x for x in run(arch(200))["texts"])
r = run(lambda m: 0); assert r["sent"] == [] and r["low"] > 97, "no sun: nothing changes"
r = run(arch(300), node=4); assert r["limits"] == [], "never on the Apex 300"
r = run(arch(200), lose=True); assert r["u"]["hi"] == 100 and r["soc"] > 97, "answers lost: still back to 100 for the night"
r = run(arch(200), outage=(700, 760)); print("outage at noon", r["sent"], round(r["low"])); assert r["u"]["hi"] == 100 and r["soc"] > 97
after = [x for x in r["limits"] if x[0] >= 760]; assert after and after[0][3] == 100, "after an outage it fills up first"
# automatic mode turned off while room is left: back to the chosen level, even if the unit couldn't be told at once
r = run(arch(200), end=750); assert r["u"]["hi"] == 95 and db.execute("select hi from room").fetchall() == [(100,)]
with db: db.execute("update auto set enabled=0"); db.execute("update commands set status='done', ts=ts-9999")
s = h.Switcher(link, db); h.Auto(db).check(9e9); assert db.execute("select circuit, want from commands order by id desc limit 1").fetchone() == (-15, 100 << 8 | 100)
(_, _, m), = s.due(1e10, None); assert struct.unpack("<IIIBBB", m)[3:] == (4, 95, 100); s.answer(1, struct.pack("<IB", s.cmd["id"], 2)); assert not db.execute("select 1 from room").fetchone()
# from the page: turning it off sends the chosen range right away
r = run(arch(200), end=750); assert dash.set_auto({"node": 1, "on": 0})[0] == 200 and db.execute("select circuit, want from commands order by id desc limit 1").fetchone() == (-2, 90 << 8 | 100)
assert -15 not in dash.ALLOWED, "the page can't ask for this itself"
# a level chosen on the unit or in the Bluetti app is respected
with db: db.execute("delete from room")
assert h.chosen(db, 1, {"md": 1, "lo": 90, "hi": 95}) == (90, 95) and h.held(90, 95) == 95 and h.held(20, 100) == 95 and h.held(92, 100) == 97
print("room tests pass")
