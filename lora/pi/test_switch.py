"""Switch requests: sent once, never late, one at a time, and only for someone logged in on this page."""
import json, os, struct, tempfile, threading, time, http.client
d = tempfile.mkdtemp(); os.environ["POWERHUB_DATA"] = d
import lora_hub as h, dash
from http.server import ThreadingHTTPServer
h.save("nodes.json", {"1": {"name": "a", "key": "00" * 16}, "2": {"name": "Panel", "key": "11" * 16, "setup": "ecoflow:x"}})
db = h.database(); link = h.Link(); link.seen["2"] = (7, 9)
def add(ts=None, node=2, circuit=11, want=0): 
    with db: return db.execute("insert into commands(ts,node,circuit,want,name,status,text) values(?,?,?,?,'n','new','')", (ts or time.time(), node, circuit, want)).lastrowid
status = lambda i: db.execute("select status from commands where id=?", (i,)).fetchone()[0]
s = h.Switcher(link, db); t = 100.0
i = add(); (n, k, m), = s.due(t, None); assert (n, k) == (2, 8) and struct.unpack("<IIIBBB", m)[:2] == (7, i) and struct.unpack("<IIIBBB", m)[3:] == (1, 11, 0)
assert s.due(t + .5, None) == [] and s.due(t + 2, None)[0][2] == m, "repeats are identical"
j = add(want=1); s.answer(1, struct.pack("<IB", i, 2)); s.answer(2, struct.pack("<IB", i + 5, 2)); s.answer(2, b"x"); assert status(i) == "sending", "wrong node, number or shape"
s.answer(2, struct.pack("<IB", i, 1)); assert status(i) == "sending"; s.answer(2, struct.pack("<IB", i, 2)); assert status(i) == "done"
assert struct.unpack("<IIIBBB", s.due(t + 3, None)[0][2])[1] == j; assert s.due(t + 30, None) == [] and status(j) == "unsure"
for kw, busy in (({"ts": time.time() - 30}, None), ({"ts": time.time() + 99}, None), ({"node": 1}, None), ({}, 2)):
    t += 50; i = add(**kw); assert s.due(t, busy) == [] and status(i) == "failed", kw
i = add(); h.Switcher(link, db); assert status(i) == "unsure", "nothing old is sent after a restart"
# the web side
c = [{"n": n, "on": 1 if n != 5 else -1, "w": 0, "link": 0, "amps": 20, "name": f"C{n}"} for n in range(1, 13)]
def reading(age): 
    with db: db.execute("replace into latest values(2,'Panel',?,-50,9,?)", (time.time(), json.dumps({"panel": 1, "age": age, "c": c})))
reading(1); srv = ThreadingHTTPServer(("127.0.0.1", 0), dash.Handler); threading.Thread(target=srv.serve_forever, daemon=True).start()
dash.grant("tok"); host = f"127.0.0.1:{srv.server_port}"
def post(body, cookie="s=tok", kind="application/json", origin="https://" + host):
    k = http.client.HTTPConnection(host); k.request("POST", "/api/switch", body if isinstance(body, str) else json.dumps(body), {"Cookie": cookie, "Content-Type": kind, "Origin": origin}); r = k.getresponse(); return r.status, json.loads(r.read())
ok = {"node": 2, "circuit": 11, "want": 0}; count = lambda: db.execute("select count(*) from commands").fetchone()[0]; before = count()
assert post(ok, cookie="")[0] == 401 and post(ok, cookie="s=bad")[0] == 401
assert post(ok, kind="text/plain")[0] == 403 and post(ok, origin="https://evil.example")[0] == 403
for bad in ("{", "[]", "null", {**ok, "want": 2}, {**ok, "want": True}, {**ok, "circuit": "11"}, {"node": 2}): assert post(bad)[0] == 400, bad
for bad in ({**ok, "circuit": 13}, {**ok, "circuit": 5}, {**ok, "node": 1}): assert post(bad)[0] == 409, bad
reading(60); assert post(ok)[0] == 409; reading(1); assert count() == before, "nothing refused was queued"
assert post(ok)[0] == 200 and post(ok)[0] == 409 and count() == before + 1, "one at a time"
assert dash.state()["commands"][0]["status"] == "new"
assert dash.state()["layout"] == {"feeds": {}, "solar": []}
for bad in ("[]", "{", '{"feeds": null}'): open(d + "/layout.json", "w").write(bad); assert dash.state()["layout"]["feeds"] == {}, bad
k = http.client.HTTPConnection(host); k.request("GET", "/api/log"); assert k.getresponse().status == 401, "the switch log needs a login"
# charging from the grid: number 0
with db: db.execute("update commands set status='done'")
def charge(force, gv=120, flags=15):
    with db: db.execute("replace into latest values(2,'Panel',?,-50,9,?)", (time.time(), json.dumps({"panel": 1, "age": 1, "gv": gv, "c": c, "src": [{"flags": flags, "force": force}]})))
on = {"node": 2, "circuit": 0, "want": 1}
for kw in ({"force": None}, {"force": 0, "gv": 0}, {"force": 0, "flags": 1}): charge(**kw); assert post(on)[0] == 409, kw
charge(1, gv=0); assert post({**on, "want": 0})[0] == 200, "stopping always works"
with db: db.execute("update commands set status='done'")
s = h.Switcher(link, db); charge(0); code, r = post(on); assert code == 200
(n, k, m), = s.due(9000.0, None); assert (n, k) == (2, 8) and struct.unpack("<IIIBBB", m)[3:] == (2, 1, 1) and struct.unpack("<IIIBBB", m)[1] == r["id"], struct.unpack("<IIIBBB", m)
# a Bluetti's working mode: number -1
with db: db.execute("update commands set status='done'")
def unit(node, md, age=1):
    with db: db.execute("replace into latest values(?,'x',?,-50,9,?)", (node, time.time(), json.dumps({"soc": 90, "age": age, "md": md})))
h.save("nodes.json", {"1": {"name": "Elite 200 V2", "key": "00" * 16}, "3": {"name": "Elite 100 V2", "key": "33" * 16}, "4": {"name": "Apex 300", "key": "22" * 16}, "2": {"name": "Panel", "key": "11" * 16, "setup": "ecoflow:x"}})
pv = {"node": 1, "circuit": -1, "want": 2}; unit(1, 1); unit(4, 1)
for w in (0, 3, 4, True): assert post({**pv, "want": w})[0] == 400, w
assert post({**pv, "node": 4})[0] == 409 and post({**pv, "node": 2})[0] == 409 and post({**pv, "node": 9})[0] == 409, "only checked units"
unit(1, None); assert post(pv)[0] == 409; unit(1, 1, 60); assert post(pv)[0] == 409; unit(1, 1)
for answer, want in ((2, "done"), (13, "failed"), (10, "failed"), (3, "unsure")):
    s = h.Switcher(link, db); code, r = post(pv); assert code == 200, r
    (n, k, m), = s.due(9000.0, None); assert (n, k) == (1, 8) and struct.unpack("<IIIBBB", m)[3:] == (3, 90, 2)
    s.answer(1, struct.pack("<IB", r["id"], answer)); assert status(r["id"]) == want
    text = db.execute("select text from commands where id=?", (r["id"],)).fetchone()[0]; assert "panel" not in text and "circuit" not in text, text
with db: db.execute("update commands set status='done'")
# charge range (-2), panel mode (-3) and reserve (-4)
with db: db.execute("replace into latest values(1,'x',?,-50,9,?)", (time.time(), json.dumps({"soc": 90, "age": 1, "md": 1, "lo": 95, "hi": 100, "ch": 2})))
def pan(mode=0, eps=1, force=0, gv=120, uw=2000):
    with db: db.execute("replace into latest values(2,'Panel',?,-50,9,?)", (time.time(), json.dumps({"panel": 1, "age": 1, "gv": gv, "c": c, "mode": mode, "eps": eps, "uw": uw, "src": [{"flags": 15, "force": force}]})))
pan(); P = lambda n, w, node=2: {"node": node, "circuit": n, "want": w}
for bad in (P(-2, 95 << 8 | 97, 1), P(-2, 80 << 8 | 20, 1), P(-2, 5 << 8 | 50, 1), P(-2, 90 << 8 | 101, 1), P(-3, 1), P(-3, 3), P(-4, 9), P(-4, 51), P(-5, 3, 1), P(-5, 4, 1), P(-6, 0, 1), P(-6, 13, 1), P(-9, 0)): assert post(bad)[0] == 400, bad
for bad in (P(-3, 2, 1), P(-4, 30, 1), P(-2, 20 << 8 | 80, 2), P(-2, 20 << 8 | 80, 4), P(-5, 1, 1), P(-6, 5, 1)): assert post(bad)[0] == 409, bad
pan(None, None); assert post(P(-3, 2))[0] == 409 and post(P(-4, 30))[0] == 409
pan(force=1); assert post(P(-3, 2))[0] == 409; pan(gv=0); assert post(P(-3, 2))[0] == 409; pan()
for body, want, name in ((P(-2, 20 << 8 | 80, 1), (4, 75, 80), "Elite 200 V2 battery range to 20-80%"), (P(-3, 2), (5, 0, 2), "Delta Pro Ultra to Self-powered"), (P(-3, 0), (5, 0, 0), "Delta Pro Ultra to Backup"), (P(-4, 35), (6, 0, 35), "Battery floor to 35%"), (P(-5, 0, 1), (7, 0, 0), "Elite 200 V2 to Standard charging")):
    s = h.Switcher(link, db); code, r = post(body); assert code == 200, (body, r)
    (n, k, m), = s.due(9000.0, None); assert (n, struct.unpack("<IIIBBB", m)[3:]) == (body["node"], want); s.answer(n, struct.pack("<IB", r["id"], 2))
    assert db.execute("select status, name from commands where id=?", (r["id"],)).fetchone() == ("done", name)
# with the newer board software: Silent, the grid input limit (only on checked units), and the Apex 300
with db: db.execute("update commands set status='done'")
def new(node, **k):
    with db: db.execute("replace into latest values(?,'x',?,-50,9,?)", (node, time.time(), json.dumps({"soc": 90, "age": 1, "md": 1, "lo": 95, "hi": 100, "ch": 0, "am": 10, **k})))
dash.AMP_UNITS = {}; new(1); new(4); assert post(P(-6, 5, 1))[0] == 409, "amps not checked yet"
dash.AMP_UNITS = {"Elite 200 V2": 12}; new(1, am=-1); assert post(P(-6, 5, 1))[0] == 409; new(1); assert post(P(-6, 5, 4))[0] == 409
for body, want, name in ((P(-5, 1, 1), (7, 0, 1), "Elite 200 V2 to Silent charging"), (P(-6, 5, 1), (8, 0, 5), "Elite 200 V2 grid input limit to 5a"), (P(-1, 2, 4), (3, 90, 2), "Apex 300 to Prioritize Solar"), (P(-1, 1, 4), (3, 95, 1), "Apex 300 to Prioritize Grid")):
    s = h.Switcher(link, db); code, r = post(body); assert code == 200, (body, r)
    (n, k, m), = s.due(9000.0, None); assert (n, struct.unpack("<IIIBBB", m)[3:]) == (body["node"], want); s.answer(n, struct.pack("<IB", r["id"], 2))
    assert db.execute("select status, name from commands where id=?", (r["id"],)).fetchone() == ("done", name)
# the Elite 100 keeps its limit elsewhere: only with a board that reports it there, never above 9 A
assert h.Switcher.wire(-6, 9, "Elite 100 V2") == (8, 1, 9) and h.Switcher.wire(-6, 9, "Apex 300") == (8, 1, 9) and h.Switcher.wire(-6, 9, "Elite 200 V2") == h.Switcher.wire(-7, 9, "Apex 300") == (8, 0, 9)
dash.AMP_UNITS = {"Elite 100 V2": 9}
assert dash.amps("Elite 100 V2", {"am": 2}) == 0 and dash.amps("Elite 100 V2", {"am": 2, "a3": -1}) == 0 and dash.amps("Elite 100 V2", {"am": 2, "a3": 9}) == 9 and dash.amps("Apex 300", {"am": 12}) == 0
for want, d, fine in ((8, {"am": 2}, 0), (8, {"am": 2, "a3": 9}, 1), (10, {"am": 2, "a3": 9}, 0)): assert (dash.target(3, -6, want, {"md": 1, "hi": 100, **d})[1] is None) == bool(fine), (want, d)
for i, dc, good in ((1, 0, False), (3, 0, False), (1, 1, True), (3, 1, True), (0, 0, True), (4, 0, True)):   # the Apex has DC only with the Hub D1
    got = dash.target(4, -14, i << 8 | (3 if i == 4 else 1 if i < 2 else 0), {"soc": 90, "ac": 1, "dc": dc, "x": 40}); assert (got[1] is None) == good, (i, dc, got)
# the Apex: a confirmed input limit is followed by the same charging limit, once; nothing follows a failure
dash.AMP_UNITS = {"Apex 300": 12}; assert dash.amps("Apex 300", {"am": 10, "a3": 12}) == 12 and dash.amps("Apex 300", {"am": 10}) == 0
assert post(P(-7, 9, 4))[0] == 400, "only the hub itself asks for this one"
link.nodes = h.load("nodes.json", {})   # the device list with the Apex in it
for result, after in ((13, 0), (2, 1)):
    with db: db.execute("update commands set status='done'")
    new(4, a3=12); s = h.Switcher(link, db); code, r = post(P(-6, 9, 4)); assert code == 200, r
    (n, k, m), = s.due(9000.0, None); assert struct.unpack("<IIIBBB", m)[3:] == (8, 1, 9); s.answer(4, struct.pack("<IB", r["id"], result))
    more = s.due(9001.0, None); assert len(more) == after
    if after:
        i, op = struct.unpack("<IIIBBB", more[0][2])[1], struct.unpack("<IIIBBB", more[0][2])[3:]; assert op == (8, 0, 9) and i > r["id"]
        s.answer(4, struct.pack("<IB", i, 2)); assert s.due(9002.0, None) == []
assert all(dash.mode_name(u, m) == h.mode_name(u, m) for u in dash.MODE_UNITS for m in (1, 2)); unit(4, 1); new(1)
# Self-powered only while the Delta Pro Ultra can carry the house; Backup always; nothing for a board being updated
with db: db.execute("update commands set status='done'")
pan(uw=5800); assert post(P(-3, 2))[0] == 409 and "5.8kw" in post(P(-3, 2))[1]["error"]; assert post(P(-3, 0))[0] == 200
with db: db.execute("update commands set status='done'"); db.execute("insert into history(node,ts,soc,pin,pout) values(2,?,90,9000,9000)", (int(time.time() - 300),))
pan(); assert post(P(-3, 2))[0] == 409, "a peak a few minutes ago counts"
with db: db.execute("update history set ts=ts-900")
h.save("update.json", {"node": 2}); h.save("update-status.json", {"node": 2, "percent": 5, "text": "sending", "ok": None}); assert post(P(-3, 2))[0] == 409 and post(P(-4, 40))[0] == 409
(h.DIR / "update.json").unlink(); assert post(P(-3, 2))[0] == 200 and dash.state()["dpu"]["peakDay"] == 9000
# the automatic mode toggle
def auto(body, cookie="s=tok", origin="https://" + host):
    k = http.client.HTTPConnection(host); k.request("POST", "/api/auto", json.dumps(body), {"Cookie": cookie, "Content-Type": "application/json", "Origin": origin}); r = k.getresponse(); return r.status
is_on = lambda: db.execute("select enabled from auto where node=1").fetchone()
assert auto({"node": 1, "on": 1}, cookie="") == 401 and auto({"node": 1, "on": 1}, origin="https://evil.example") == 403
assert auto({"node": 1, "on": 2}) == 400 and auto({"node": 1}) == 400 and auto([]) == 400 and auto({"node": 4, "on": 1}) == 409 and is_on() is None
new(4); assert auto({"node": 4, "on": 1}) == 200 and auto({"node": 4, "on": 0}) == 200 and auto({"node": 9, "on": 1}) == 409
assert auto({"node": 1, "on": 1}) == 200 and is_on() == (1,) and [u["auto"] for u in dash.state()["units"] if u["id"] == 1] == [{"on": 1, "text": "Starting"}]
with db: db.execute("update commands set status='done'")
code, r = post(pv); assert code == 409 and "Turn off Automatic" in r["error"] and is_on() == (1,), "no mode by hand while automatic is on"
# turning it on or off on solar moves the unit's own low limit, and never the mode
last = lambda: db.execute("select id, circuit, want, name from commands order by id desc limit 1").fetchone()
def sent(answer=2):
    s = h.Switcher(link, db); db.execute("update commands set status='new' where id=?", (last()[0],)); db.commit()
    (n, k, m), = s.due(9000.0, None); s.answer(n, struct.pack("<IB", last()[0], answer)); return n, struct.unpack("<IIIBBB", m)[3:]
def clear():
    with db: db.execute("update commands set status='done'")
with db: db.execute("replace into ranges values(1,70,100)")
new(1, md=2, lo=65); clear(); assert auto({"node": 1, "on": 0}) == 200 and is_on() == (0,) and last()[1:] == (-2, 70 << 8 | 100, "Elite 200 V2 battery range to 70-100%") and sent() == (1, (4, 70, 100))
new(1, md=2, lo=70); clear(); assert auto({"node": 1, "on": 1}) == 200 and sent() == (1, (4, 65, 100))
i = last()[0]; clear(); assert auto({"node": 1, "on": 1}) == 200 and last()[0] == i, "already on: nothing to send"
with db: db.execute("update latest set ts=ts-500 where node=1")
assert auto({"node": 1, "on": 0}) == 200 and is_on() == (0,) and last()[0] == i, "turning off always works, even with old readings"
assert auto({"node": 1, "on": 1}) == 409 and is_on() == (0,)
new(1, md=1); assert auto({"node": 1, "on": 1}) == 200 and last()[0] == i, "on the grid nothing has to change"
# a range counts once the unit confirms it
for answer, kept in ((13, (70, 100)), (2, (60, 95))):
    clear(); new(1, md=1); assert post(P(-2, 60 << 8 | 95, 1))[0] == 200 and sent(answer) == (1, (4, 90, 95)) and db.execute("select lo, hi from ranges where node=1").fetchone() == kept
new(1, md=1, hi=95); assert [u["range"] for u in dash.state()["units"] if u["id"] == 1] == [(60, 95)]
assert auto({"node": 1, "on": 0}) == 200
with db: db.execute("delete from ranges")
clear(); new(1)
# outputs, ECO and screen (-14): only with a board that reports "x", and only what is known
with db: db.execute("update commands set status='done'")
X = lambda ea, ed, sc: (ea + 1) + 3 * (ed + 1) + 9 * (sc + 1)
new(1, ac=1, dc=0); assert post(P(-14, 0, 1))[0] == 409, "an older board must never get this"
for bad in (2, 255, 1 << 8 | 2, 4 << 8 | 1, 4 << 8 | 6, 5 << 8, -1): assert post(P(-14, bad, 1))[0] == 400, bad
new(1, ac=1, dc=-1, x=X(0, -1, 3)); assert post(P(-14, 1 << 8, 1))[0] == 409 and post(P(-14, 3 << 8, 1))[0] == 409, "unknown settings"
u = next(u for u in dash.state()["units"] if u["id"] == 1)["data"]; assert (u["ea"], u.get("ed"), u["sc"]) == (0, None, 3)
new(1, ac=1, dc=1, x=X(1, 1, 3))
for want, wire, name in ((0, (14, 0, 0), "AC output to off"), (1 << 8 | 1, (14, 1, 1), "DC output to on"), (2 << 8, (14, 2, 0), "turn off AC when idle to off"), (3 << 8, (14, 3, 0), "turn off DC when idle to off"), (4 << 8 | 5, (14, 4, 5), "screen timeout to never")):
    s = h.Switcher(link, db); code, r = post(P(-14, want, 1)); assert code == 200, r
    (n, k, m), = s.due(9000.0, None); assert (n, struct.unpack("<IIIBBB", m)[3:]) == (1, wire); s.answer(1, struct.pack("<IB", r["id"], 2))
    assert db.execute("select status, name from commands where id=?", (r["id"],)).fetchone() == ("done", "Elite 200 V2 " + name)
# nothing is assumed about what's plugged in: every output can always be switched, whatever an old layout.json says
h.save("layout.json", {"board": {"1": ["ac", "dc"]}, "powers": {"1": "x"}})
assert all(dash.target(1, -14, w, {"ac": 1, "dc": 1, "x": X(0, 0, 3)})[1] is None for w in (0, 1, 1 << 8, 1 << 8 | 1, 2 << 8, 2 << 8 | 1, 3 << 8 | 1, 4 << 8 | 5))
pan(); assert post(P(-14, 0, 2))[0] == 409, "not the panel"
# the Delta Pro Ultra's overload warning: only while it carries the house, and steady around the limit
warned = lambda **k: (pan(**k), [p[1] for p in dash.problems() if p[0] == "dpuload"])[1]
def pan(mode=0, gv=120, uw=2000, gsta=0):
    with db: db.execute("replace into latest values(2,'Panel',?,-50,9,?)", (time.time(), json.dumps({"panel": 1, "age": 1, "soc": 90, "gv": gv, "gsta": gsta, "c": c, "mode": mode, "eps": 1, "uw": uw, "src": [{"flags": 15, "force": 0}]})))
assert warned(uw=10000) == [], "never on the grid"
assert warned(mode=2, uw=5700) == [] and warned(mode=2, uw=6000) == ["Close to the Delta Pro Ultra's limit"] and len(warned(mode=2, uw=5500)) == 1 and warned(mode=2, uw=5200) == [] and warned(mode=2, uw=5500) == []
assert warned(gv=0, uw=8000) == ["Too much for the Delta Pro Ultra"] and dash.state()["over"] and warned(gv=0, gsta=-1, uw=8000) == []
print("switch tests pass")

# renaming a circuit: number -16, with the text; the message to the board is its own kind
with db: db.execute("update commands set status='done'")
def named(ver=6, gv=120, amps=20):
    with db: db.execute("replace into latest values(2,'Panel',?,-50,9,?)", (time.time(), json.dumps({"panel": 1, "ver": ver, "age": 1, "gv": gv, "c": [{**x, "amps": amps} for x in c], "src": [{"flags": 15, "force": 0}]})))
re = {"node": 2, "circuit": -16, "want": 11, "text": "Water Softener 2"}
named(); before = count()
for bad in ("", " a", "a ", "x" * 31, "caf\u00e9", "a\nb", 5, None): assert post({**re, "text": bad})[0] == 400, bad
for bad in (0, 13, True): assert post({**re, "want": bad})[0] == 400, bad
for kw in ({"ver": 5}, {"gv": 0}, {"amps": 0}): named(**kw); assert post(re)[0] == 409, kw
named(); assert count() == before; assert post(re)[0] == 200
s = h.Switcher(link, db); assert db.execute("select status from commands order by id desc limit 1").fetchone()[0] == "unsure", "a restart drops it"
assert post(re)[0] == 200; i = db.execute("select max(id) from commands").fetchone()[0]; t = 9000.0
(n, k, m), = s.due(t, None); assert (n, k) == (2, 10) and struct.unpack("<IIIB", m[:13])[1::2] == (i, 11) and m[13:] == b"Water Softener 2" and s.due(t + 2, None)[0][2] == m
s.answer(2, struct.pack("<IB", i, 14)); assert status(i) == "unsure" and "STOP" in db.execute("select text from commands where id=?", (i,)).fetchone()[0]
assert not s.renamed, "only a confirmed name counts"
assert post(re)[0] == 200; i += 1; s.due(t + 5, None); s.answer(2, struct.pack("<IB", i, 2)); assert status(i) == "done" and s.renamed == [(2, 11, "Water Softener 2")]
names = {"2": [[0, 15, f"Old {k}"] for k in range(1, 13)]}; assert h.new_names(names, s.renamed) and not s.renamed and names["2"][10] == [0, 15, "Water Softener 2"] and names["2"][9][2] == "Old 10" and not h.new_names(names, [(2, 11, "Water Softener 2"), (7, 1, "x")])
one = lambda i: db.execute("select status, text from commands where id=?", (i,)).fetchone()
shown = [[0, 15, "x"] for _ in range(12)]; shown[10][2] = "Water Softener 2"; h.late_names(db, 2, shown); assert one(i - 1)[0] == "unsure", "a STOP stays, and so does an older try"
assert post(re)[0] == 200; i += 1; s.due(t + 9, None); s.answer(2, struct.pack("<IB", i, 3)); assert one(i)[0] == "unsure" and "list of names" in one(i)[1] and not s.renamed
shown[10][2] = "Old"; h.late_names(db, 2, shown); assert one(i)[0] == "unsure"; shown[10][2] = "Water Softener 2"; h.late_names(db, 7, shown); assert one(i)[0] == "unsure"; h.late_names(db, 2, shown); assert one(i)[0] == "done"
assert post(re)[0] == 200; i += 1; s.due(t + 13, None); s.answer(2, struct.pack("<IB", i, 14)); h.late_names(db, 2, shown); assert one(i)[0] == "unsure" and one(i)[1].startswith("STOP")
# renaming a unit: kept here only, and the model name stays what sizes and limits go by
def call(body):
    k = http.client.HTTPConnection(host); k.request("POST", "/api/name", json.dumps(body), {"Cookie": "s=tok", "Content-Type": "application/json", "Origin": "https://" + host}); return k.getresponse().status
for bad in ({}, {"who": "9", "text": "a"}, {"who": 1, "text": "a"}, {"who": "1", "text": "caf\u00e9"}, {"who": "../x", "text": "a"}): assert call(bad) == 400, bad
model = dash.model_names()[1]
assert call({"who": "1", "text": "Den"}) == 200 and call({"who": "dpu", "text": "Big one"}) == 200
assert dash.unit_names()[1] == "Den" and dash.model_names()[1] == model and dash.dpu_name() == "Big one" and dash.state()["labels"] == {"1": "Den", "dpu": "Big one"}
assert call({"who": "1", "text": ""}) == 200 and call({"who": "dpu", "text": ""}) == 200 and dash.unit_names()[1] == model and dash.dpu_name() == "Delta Pro Ultra"
print("rename tests pass")
