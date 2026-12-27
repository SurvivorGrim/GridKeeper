"""Blackouts: noticed, recorded and reviewed correctly, with no false alarms."""
import json, os, tempfile, time
os.environ["POWERHUB_DATA"] = tempfile.mkdtemp()
import lora_hub as h, dash
h.save("nodes.json", {"2": {"name": "Smart Panel", "key": "x"}, "1": {"name": "Elite 200 V2", "key": "x"}})
db = h.database(); o = h.Outage(db); T0 = time.time() - 20000; t = T0
def panel(gv=120, soc=90, use=1000, gsta=1, age=1, on=1, psta=None): return {"panel": 1, "ver": 4, "gv": gv, "gsta": gsta, "age": age, "soc": soc, "uw": use, "gw": use if gv else 0, "psta": psta if psta is not None else 0 if gv else 1, "src": [{"pvl": 100, "pvh": 0, "in": 0, "out": 0 if gv else use}], "c": [{"n": 1, "on": on, "w": use, "link": 0, "amps": 20, "name": "Heater"}]}
def bat(soc=80, v=1200): return {"soc": soc, "ai": 0, "di": 0, "ao": 50, "do": 0, "v": v, "age": 1}
def go(n, p, b=None, step=10):
    global t
    for _ in range(n): t += step; o.see(2, p, t); o.see(1, b or bat(), t + 1)
count = lambda: db.execute("select count(*) from outages").fetchone()[0]
# nothing false: normal running, a board that has just started, old readings, a unit's own wall power being off
go(60, panel()); go(3, panel(gv=0, gsta=-1)); go(3, panel(gv=0, age=60)); go(5, panel(), bat(v=0)); go(3, panel()); assert count() == 0
assert len(o.recent) <= 64, "memory stays small"
# a real one: starts on the first reading, keeps the 5 minutes before
began = t + 10; go(6, panel(gv=0, use=2000), bat(v=0)); assert count() == 1 and dash.outages()[0]["end"] is None and abs(dash.outages()[0]["start"] - began) < 1
assert db.execute("select min(ts) from outage_log").fetchone()[0] < began - 280
go(1, panel()); assert dash.outages()[0]["end"] is None, "one good reading is not enough"
go(30, panel(gv=0, use=3000, soc=60, on=0), bat(soc=15, v=0))
o = h.Outage(db, t); assert o.open and o.id == 1, "carries on after a hub restart"
go(1, panel(gv=0, use=3000, soc=50, on=0), bat(soc=15, v=0)); back = t + 10; go(2, panel(soc=50)); x = dash.outages()[0]; assert abs(x["end"] - back) < 1 and (x["soc0"], x["soc1"]) == (90, 50), x
go(5, panel()); go(3, panel(gv=0)); assert count() == 1 and dash.outages()[0]["end"] is None, "failing again within 10 minutes is the same outage"
go(3, panel()); end = dash.outages()[0]["end"]; o = h.Outage(db, t); assert o.id == 1 and not o.open
go(90, panel()); assert db.execute("select max(ts) from outage_log").fetchone()[0] < end + 615, "stops 10 minutes after"
go(3, panel(gv=0)); go(3, panel()); assert count() == 2
# the review
with db: db.execute("insert into commands(ts,node,circuit,want,name,status,text) values(?,2,1,0,'Heater','done','Confirmed by the panel')", (began + 30,))
r = dash.review(1); said = [e[1] for e in r["events"]]
for want in ("Grid went down", "Grid came back", "House running on battery", "House running on the grid", "Heater off", "Heater on", "Elite 200 V2 lost wall power", "Elite 200 V2 has wall power again", "Elite 200 V2 fell below 20%", "Requested: Heater off. Confirmed by the panel"): assert want in said, (want, said)
assert r["events"] == sorted(r["events"]) and r["low"] == {2: 50, 1: 15} and r["peak"] == 3000, (r["low"], r["peak"])
hand = (6 * 2000 + 31 * 3000) * 10 / 3.6e6; assert abs(r["used"] - hand) < .1, (r["used"], hand)
json.dumps(r); assert dash.review(99) is None
c = dash.outage_csv(1).decode().splitlines(); assert len(c) == r["readings"] + 1 and "Smart Panel" in c[1] + c[2], c[:3]
assert dash.state()["outage"] is None, "an old outage isn't shown"; go(0, None)
with db: db.execute("insert into outages(start, soc0) values(?,80)", (time.time() - 50,))
assert dash.state()["outage"]["id"] == 3
# the two new panel settings
c = {"panel": 1, "mode": 0, "eps": 1, "ver": 4, "cw": 3600, "cmax": 100, "src": [{"force": 1}], "gv": 0}
assert dash.target(2, -8, 25, c) == ("Delta Pro Ultra charging power to 2,500w", None) and dash.target(2, -9, 90, c) == ("Delta Pro Ultra charge limit to 90%", None)
assert dash.target(2, -8, 25, {**c, "ver": 3})[1] and dash.target(2, -9, 90, {**c, "cmax": 0})[1] and dash.target(1, -8, 25, {"soc": 5})[1]
assert not {4, 73} & set(dash.ALLOWED[-8]) and not {79, 101} & set(dash.ALLOWED[-9]) and h.Switcher.wire(-8, 25) == (9, 0, 25) and h.Switcher.wire(-9, 90) == (10, 0, 90)
print("outage tests pass")

# sign-ins: kept without the cookie itself, ended by time or by a new password; and what the app asks for
import threading, http.client
from http.server import ThreadingHTTPServer
srv = ThreadingHTTPServer(("127.0.0.1", 0), dash.Handler); threading.Thread(target=srv.serve_forever, daemon=True).start()
def ask(tok, path="/api/alert"):
    k = http.client.HTTPConnection("127.0.0.1", srv.server_port); k.request("GET", path, headers={"Cookie": "s=" + tok}); r = k.getresponse(); b = r.read(); return r.status, b
dash.grant("secret-token"); f = h.DIR / "sessions.json"; text = f.read_text(); assert "secret-token" not in text and oct(f.stat().st_mode)[-3:] == "600"
dash.sessions.clear(); assert ask("secret-token")[0] == 401; dash.sessions.update(json.loads(text)); assert ask("secret-token")[0] == 200 and ask("other")[0] == 401 and ask(list(dash.sessions)[0])[0] == 401
with db: db.execute("replace into latest values(2,'x',?,-50,9,?)", (time.time(), json.dumps(panel(gv=0, soc=77))))
a = json.loads(ask("secret-token")[1]); assert a["id"] == 3 and a["down"] is True and a["soc"] == 77 and 45 < a["secs"] < 70, a
assert ask("secret-token", "/api/outage?id=1")[0] == 200 and ask("secret-token", "/api/outage?id=x")[0] == 400 and ask("secret-token", "/api/outage?id=77")[0] == 404 and ask("secret-token", "/api/outage.csv?id=1")[1].startswith(b"time,") and ask("", "/api/outage.csv?id=1")[0] == 401
(h.DIR / "password.json").write_text('["aa","bb"]'); assert ask("secret-token")[0] == 401, "a new password ends old sign-ins"
dash.grant("t2"); dash.sessions[dash.sid("t2")][0] = time.time() - 1; assert ask("t2")[0] == 401
print("sign-in tests pass")

# priorities and generator settings
c = {**c, "ver": 5, "gv": 120, "odd": 0, "prio": [[1, 1, 0]] * 12, "gen": {"w": 2000, "max": None}, "c": [{"n": 5, "name": "Office"}]}
assert dash.target(2, -10, 5 << 2 | 1, c) == ("Office to nice to have", None) and dash.target(2, -11, 14, c) == ("Generator battery charging power to 1,400w", None)
for kw in ({"ver": 4}, {"gv": 0}, {"odd": 1}, {"prio": None}, {"c": []}): assert dash.target(2, -10, 5 << 2 | 1, {**c, **kw})[1], kw
assert dash.target(2, -12, 50, c)[1], "not reported yet"
assert not {3, 0, 1, 2, 23, 52} & set(dash.ALLOWED[-10]) and len(dash.ALLOWED[-10]) == 36 and not {4, 51} & set(dash.ALLOWED[-11]) and not {29, 121} & set(dash.ALLOWED[-12])
assert h.Switcher.wire(-10, 5 << 2 | 1) == (11, 5, 1) and h.Switcher.wire(-11, 14) == (12, 0, 14) and h.Switcher.wire(-12, 50) == (13, 0, 50) and h.PANEL.size + h.EXTRA.size + h.PRIO.size + h.GEN.size <= 170
print("priority and generator tests pass")
