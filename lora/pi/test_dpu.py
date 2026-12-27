"""The Delta Pro Ultra's input limit (-13) and the extra warnings."""
import io, json, os, tempfile, time
d = tempfile.mkdtemp(); os.environ["POWERHUB_DATA"] = d
import lora_hub as h, dash, dpu_limit as L
from types import SimpleNamespace as N
h.save("nodes.json", {"1": {"name": "Elite 200 V2", "key": "00" * 16}, "2": {"name": "Smart Panel", "key": "11" * 16, "setup": "x"}})
db = h.database(); t = time.time()
def latest(node, ts, **k):
    with db: db.execute("replace into latest values(?,'x',?,-50,9,?)", (node, ts, json.dumps(k)))
latest(1, t, soc=90, age=1); latest(2, t, soc=95, age=1, panel=1, gv=120, c=[])
ran, reply, alive = [], {}, [False]
def fake(args): ran.append(args); return N(poll=lambda: None if alive[0] else 0, kill=lambda: alive.__setitem__(0, False), wait=lambda: 0), io.StringIO("noise\n" + json.dumps(reply))
def go(want, r, clock=[1000.0]):
    reply.clear(); reply.update(r); code, a = dash.switch({"node": 2, "circuit": -13, "want": want}); assert code == 200, a
    for _ in range(2): clock[0] += 5; x.check(clock[0])
    return db.execute("select status, text from commands where id=?", (a["id"],)).fetchone()
h.save("dpu.json", {"w": 1500, "ts": t, "source": 0}); x = h.DpuLimit(db, fake); x.read_at = 9e9
for bad in (9, 16, 27, 40, 1 << 8 | 57, 1 << 8 | 9, 2 << 8 | 12, True, -1): assert dash.switch({"node": 2, "circuit": -13, "want": bad})[0] == 400, bad   # gas never above 1500w
assert dash.switch({"node": 1, "circuit": -13, "want": 14})[0] == 409
assert go(14, {"ok": True, "w": 1400}) == ("done", "Confirmed by the Delta Pro Ultra") and ran == [["set", "1400"]] and dash.dpu_input()["w"] == 1400 and dash.dpu_input()["source"] == 0
s = go(1 << 8 | 40, {"ok": False, "w": 2700, "why": "kept"}); assert s[0] == "done" and "2700w" in s[1] and dash.dpu_input()["source"] == 1, s
s = go(14, {"ok": False, "w": 2700, "why": "It kept its limit at 2700w."}); assert s[0] == "failed" and dash.dpu_input()["w"] == 2700, "a gas limit that didn't take is a failure"
s = go(14, {"ok": True, "w": 1400}); assert dash.dpu_input()["source"] == 0
assert go(14, {"ok": False, "why": "not heard"})[0] == "failed" and go(14, {"ok": False, "sent": True, "why": "lost"})[0] == "unsure"
# a request straight in the database can't get past the gas limit, and an old one never runs
n = len(ran)
for ts, want in ((time.time(), 27), (time.time() - 60, 14)):
    with db: i = db.execute("insert into commands(ts,node,circuit,want,name,status,text) values(?,2,-13,?,'n','new','')", (ts, want)).lastrowid
    x.look = 0; x.check(9000.0 + want); assert db.execute("select status from commands where id=?", (i,)).fetchone()[0] == "failed"
assert len(ran) == n
# it doesn't hold up circuit switches, and they don't hold it up
c = [{"n": 11, "on": 1, "w": 0, "link": 0, "amps": 20, "name": "C"}]; latest(2, time.time(), soc=95, age=1, panel=1, gv=120, c=c)
assert dash.switch({"node": 2, "circuit": -13, "want": 14})[0] == 200 and dash.switch({"node": 2, "circuit": -13, "want": 15})[0] == 409
code, a = dash.switch({"node": 2, "circuit": 11, "want": 0}); assert code == 200
link = h.Link(); link.nodes["2"]["setup"] = "x"; sw = h.Switcher.__new__(h.Switcher); sw.link, sw.db, sw.cmd, sw.look = link, db, None, 0
assert sw.due(50.0, None) and sw.cmd["id"] == a["id"], "the radio takes the circuit, never the limit"
# a program that hangs is stopped
alive[0] = True; x.look = 0; x.check(20000.0); assert x.job; x.check(20050.0); assert x.job; x.check(20101.0); assert not x.job
# the program sends one kind of settings message, with exactly the bytes it was started for
P = lambda dst, s, i, p=b"": N(dst=dst, cmd_set=s, cmd_id=i, payload=p)
assert L.allowed(P(2, 0xFE, 0x11, b"ab"), b"ab") and not L.allowed(P(2, 0xFE, 0x11, b"ac"), b"ab") and not L.allowed(P(2, 0xFE, 0x11, b""), None) and not L.allowed(P(2, 2, 0x70), b"ab") and L.allowed(P(2, 2, 0x67), None)
# warnings
t = time.time(); keys = lambda now=None: [p[0] for p in dash.problems(now)]
latest(1, t, soc=90, age=1); latest(2, t, soc=95, age=1, panel=1); assert keys() == [] and dash.alert() == {"id": 0, "warn": []}
latest(1, t, soc=24, age=1); assert keys() == ["low1"]; latest(2, t, soc=10, age=1, panel=1); assert dash.problems()[1][1] == "Delta Pro Ultra is low"
assert keys(t + 700) == ["silent1", "silent2"]; latest(1, t, soc=90, age=900); assert "silent1" in keys(); latest(1, t, st="no unit"); assert "silent1" in keys()
h.save("update.json", {"node": 1}); h.save("update-status.json", {"node": 1, "percent": 5, "text": "sending", "ok": None}); assert "silent1" not in keys()
(h.DIR / "update.json").unlink(); latest(1, t, soc=90, age=1); latest(2, t, soc=95, age=1, panel=1); dash.BACKUPS = h.DIR / "b"; assert keys() == []
dash.BACKUPS.mkdir(); f = dash.BACKUPS / "gridkeeper-1.tar.age"; f.write_text("x"); assert keys() == []; os.utime(f, (t - 4 * 86400,) * 2); assert keys() == ["backup"]
# after an outage: a circuit that charges a battery and stayed off is reported once the panel had time to turn it back on
import shutil; shutil.rmtree(dash.BACKUPS); h.save("layout.json", {"feeds": {"1": 5}})
C = lambda on: [{"n": 5, "on": on, "w": 0, "link": 0, "name": "Office"}, {"n": 6, "on": 0, "w": 0, "link": 0, "name": "Shed"}]
db.execute("create table if not exists outages(id integer primary key,start,end,soc0,soc1)"); db.execute("delete from outages"); db.commit()
latest(1, t, soc=90, age=1); latest(2, t, soc=95, age=1, panel=1, gv=120, c=C(0)); assert keys() == []   # no outage: someone chose to turn it off
db.execute("insert into outages values(1,?,?,95,90)", (t - 900, t - 60)); db.commit(); assert keys() == []   # give the panel two minutes
db.execute("update outages set end=?", (t - 200,)); db.commit(); assert keys() == ["feed1"] and "Office is still off" in dash.problems()[0][1] and "Elite 200 V2" in dash.problems()[0][2], dash.problems()
latest(2, t, soc=95, age=1, panel=1, gv=0, c=C(0)); assert keys() == []   # down again
latest(2, t, soc=95, age=1, panel=1, gv=120, c=C(1)); assert keys() == []   # back on
latest(2, t, soc=95, age=1, panel=1, gv=120, c=C(0)); db.execute("update outages set end=null"); db.commit(); assert "feed1" not in keys(); db.execute("update outages set end=?", (t - 90000,)); db.commit(); assert keys() == []
print("dpu tests pass")
