"""Sun forecast with a pretend weather service, and which version each board runs."""
import http.client, json, os, pathlib, struct, tempfile, threading, time
from datetime import date, timedelta
d = tempfile.mkdtemp(); os.environ["POWERHUB_DATA"] = d; D = pathlib.Path(d)
import lora_hub as h, dash, weather
from http.server import ThreadingHTTPServer
assert dash.DIR == D
# a cloudless day: about 8-10 MJ in late December and 29-32 in late June at 40 north, turned around in the south, and no crash at the poles
assert 6 < weather.clear_day(40, date(2026, 12, 28)) < 11 and 28 < weather.clear_day(40, date(2026, 6, 21)) < 33 and weather.clear_day(-40, date(2026, 12, 28)) > 28
for lat in (-90, -70, 0, 70, 90):
    for m in range(1, 13): assert weather.clear_day(lat, date(2026, m, 21)) >= 0
# learning: needs 10 hours with real sun and room in the batteries; panels count from the day they were added
G = [{"name": "a", "count": 2, "watts": 500, "since": ""}]; H = lambda n, kwh, room=True: {("2030-01-01", i): (kwh, room) for i in range(n)}; sun = {("2030-01-01", i): 500 for i in range(24)}
assert weather.learn(H(9, .2), sun, G) == (1, 9) and abs(weather.learn(H(12, .2), sun, G)[0] - .5) < 1e-9 and weather.learn(H(12, .2, False), sun, G) == (1, 0) and weather.learn(H(12, 9), sun, G)[0] == 2 and weather.learn(H(12, .2), {}, G) == (1, 0)
assert abs(weather.learn(H(12, .1, .5), sun, G)[0] - .5) < 1e-9, "half the panels, half the kwh"
assert weather.learn(H(12, .2), sun, []) == (1, 0) and weather.learn(H(12, .2), sun, [{**G[0], "since": "2030-01-02"}]) == (1, 0) and weather.rated(G * 2) == 2000
now = time.mktime((2030, 1, 15, 9, 0, 0, 0, 0, -1)); today = date(2030, 1, 15); asked = []; broken = [None]
def answer(host, path, args):
    asked.append((host, args))
    if broken[0]: raise broken[0]
    if "geocoding" in host: return {"results": [{"name": "Testville", "admin1": "Anystate", "latitude": 40.12345, "longitude": -10.98765}]} if args["name"] != "nowhere" else {}
    t = [(date.today() if live else today) + timedelta(i) for i in range(-60, 3)]; k = [x.isoformat() for x in t]
    return {"daily": {"time": k, "shortwave_radiation_sum": [5.0] * 60 + [8.0, 2.0, None], "weather_code": [0] * 60 + [1, 63, None]},
            "hourly": {"time": [f"{x}T{i:02d}:00" for x in k for i in range(24)], "shortwave_radiation": [500 - 100 * abs(i - 13) if 8 < i < 18 else 0 for x in k for i in range(24)]}}
weather.get = answer; live = False
weather.refresh(D, {}, now); assert not asked and weather.show(D, now) is None, "nothing is asked without a place"
weather.save(D / "place.json", {"name": "Testville, Anystate", "lat": 40.1, "lon": -11.0}); made = {((today - timedelta(i)).isoformat(), 12): (.4, False) for i in range(1, 8)}
weather.refresh(D, made, now); assert weather.show(D, now)["days"][0]["kwh"] is None and weather.show(D, now)["could"] == {}, "no panels entered"
assert weather.set_groups(D, [{"name": "Roof", "count": 2, "watts": 500}, {"name": "", "count": 2, "watts": 500}], today) is None
weather.refresh(D, made, now); a, b = weather.show(D, now)["days"]
assert a["kwh"] == b["kwh"] == 4.0 and a["watts"] == 800 and len(weather.show(D, now)["could"]) == 7 and set(weather.show(D, now)["could"].values()) == {4.0} and a["pct"] > 70 and b["pct"] < 30 and (a["sky"], b["sky"]) == ("", "rain") and a["from"] < 13 <= a["to"], (a, b)
assert set(asked[-1][1]) == {"latitude", "longitude", "daily", "hourly", "timezone", "past_days", "forecast_days"} and asked[-1][1]["latitude"] == 40.1, "only the rounded place is sent"
assert a["by"] == .16 and "by" not in b and "hours" not in a and weather.by_now([0] * 9 + [100, 200, 400] + [0] * 12, now + 2.5 * 3600) == .5
assert weather.show(D, now + 13 * 3600)["days"] == [], "too old"; assert len(weather.show(D, now + 11 * 3600)["days"]) == 2
said = weather.load(D / "weather.json")["said"]; weather.refresh(D, {}, now + 7200); assert weather.load(D / "weather.json")["said"] == said == {"2030-01-15": {"mj": 8.0, "kwh": 4.0}}, "the morning's forecast stays"
assert weather.show(D, now)["could"] == {}, "only days that were recorded"
two = weather.load(D / "panels.json")["groups"]; assert [g["since"] for g in two] == ["", ""] and two[1]["name"] == "Group 2"
weather.set_groups(D, [*two, {"name": "Big", "count": 6, "watts": 400}], today); assert [g["since"] for g in weather.load(D / "panels.json")["groups"]] == ["", "", "2030-01-15"]
weather.refresh(D, made, now); x = weather.show(D, now); assert set(x["could"].values()) == {4.0} and x["days"][0]["kwh"] == round(4.4 * 2.5 * .8, 1), "past days don't get the new panels"
# from the page
live = True; h.save("nodes.json", {str(n): {"name": m, "key": "00" * 16} for n, m in ((1, "Elite 200 V2"), (2, "Smart Panel"), (5, "Elite 10"))}); db = h.database()
srv = ThreadingHTTPServer(("127.0.0.1", 0), dash.Handler); threading.Thread(target=srv.serve_forever, daemon=True).start(); host = f"127.0.0.1:{srv.server_port}"; dash.grant("one")
def call(path, body=None, cookie="s=one", origin="https://" + host):
    k = http.client.HTTPConnection(host); k.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), {"Cookie": cookie, "Content-Type": "application/json", "Origin": origin}); r = k.getresponse()
    return r.status, json.loads(r.read())
P = lambda x, **k: call("/api/place", {"place": x}, **k)
assert P("00001", cookie="s=no")[0] == 401 and P("00001", origin="https://evil")[0] == 403
for bad in (None, 5, "x" * 61, "a\nb", ["x"]): assert P(bad)[0] == 400, bad
assert call("/api/place", [])[0] == 400 and P("nowhere")[0] == 404
asked.clear(); code, r = P(" 00001 "); assert code == 200 and r["weather"]["place"] == "Testville, Anystate" and len(r["weather"]["days"]) == 2, r
assert weather.load(D / "place.json") == {"name": "Testville, Anystate", "lat": 40.1, "lon": -11.0} and asked[0][1]["name"] == "00001" and asked[0][1]["countryCode"] == "US" and len(asked) == 2
assert call("/api/settings", {"price": 14, "low": 25, "main": 100})[0] == 200 and dash.state()["weather"]["place"] == "Testville, Anystate", "saving settings keeps it"
for e in (OSError("no internet"), ValueError("not json"), KeyError("daily"), TypeError("x")):
    broken[0] = e; dash.look_up(); assert len(dash.state()["weather"]["days"]) == 2 and P("00002")[0] == 503 and weather.load(D / "place.json")["name"] == "Testville, Anystate", "the old forecast and place stay"
broken[0] = None; assert P("")[1] == {"weather": None} and not (D / "weather.json").exists() and dash.state()["weather"] is None
asked.clear(); dash.look_up(); assert not asked
one = {"name": "Roof", "count": 2, "watts": 400}; Q = lambda x, **k: call("/api/panels", {"groups": x}, **k); keep = (D / "panels.json").read_text()
for bad in (None, {}, [5], [one] * 9, [{**one, "count": 0}], [{**one, "count": True}], [{**one, "count": 2.5}], [{**one, "watts": 5}], [{**one, "watts": "400"}], [{**one, "name": "a\nb"}], [{**one, "name": None}]): assert Q(bad)[0] == 400, bad
assert call("/api/panels", [])[0] == 400 and Q([one], cookie="s=no")[0] == 401 and (D / "panels.json").read_text() == keep
code, r = Q([one]); assert code == 200 and r["panels"][0]["watts"] == 400 and r["weather"] is None and dash.state()["panels"] == r["panels"]; assert Q([])[1]["panels"] == []
# solar by hour, from the recorded minutes: a full battery that takes solar, a part hour and a generator are not used for learning
t0 = int(time.time() // 3600 - 30) * 3600
def mins(node, h, w, soc, n=60): db.executemany("insert into history(node, ts, soc, pin, pout, din, dout) values(?,?,?,0,0,?,0)", [(node, t0 + h * 3600 + i * 60, soc, w) for i in range(n)])
db.execute("insert into latest values(2,'p',?,0,0,?)", (time.time(), json.dumps({"panel": 1})))
mins(1, 0, 300, 80); mins(5, 0, 0, 100); mins(1, 1, 300, 97); mins(1, 2, 300, 80, 20); mins(1, 3, 100, 80); mins(2, 3, 1000, 60); db.execute("insert into day_wh values(?,-1,1000)", (t0 + 3 * 3600,)); db.commit()
key = lambda h: (time.strftime("%Y-%m-%d", time.localtime(t0 + h * 3600)), time.localtime(t0 + h * 3600).tm_hour); s = {k: (round(v[0], 3), bool(v[1])) for k, v in dash.solar_hours().items()}
assert s == {key(0): (.3, True), key(1): (0, False), key(3): (0, False)}, s
# two equal groups, two batteries: the one with room counts alone. Unequal groups or one battery with both: a full one drops the hour
mins(1, 5, 300, 97); mins(3, 5, 200, 80); mins(1, 6, 500, 97); db.commit(); g2 = [{"name": "a", "count": 2, "watts": 400, "since": ""}, {"name": "b", "count": 2, "watts": 400, "since": ""}]
S5 = lambda g: (weather.save(D / "panels.json", {"groups": g}), {k: (round(v[0], 3), v[1]) for k, v in dash.solar_hours().items()})[1]
assert S5(g2)[key(5)] == (.2, .5) and S5(g2)[key(6)] == (0, 0) and S5([g2[0], {**g2[1], "watts": 300}])[key(5)] == (0, 0) and S5(g2[:1])[key(5)] == (0, 0)
# today so far: from midnight, without the generator, and the minutes a full battery took less
mid = time.mktime((2031, 3, 5, 0, 0, 0, 0, 0, -1)); put = lambda node, m, w, soc: db.execute("insert into history(node, ts, soc, pin, pout, din, dout) values(?,?,?,0,0,?,0)", (node, mid + m * 60, soc, w))
for m in range(60): put(1, 600 + m, 600, 99 if m < 40 else 90); put(3, 600 + m, 300, 80); put(1, m - 60, 900, 100)
db.execute("insert into day_wh values(?,-1,100)", (mid + 3600,)); db.commit(); dash.sun_cache[0] = 0; assert dash.sun_today(mid + 700 * 60) == {"kwh": .8, "full": 40}, dash.sun_cache
dash.sun_cache[0] = 0; assert dash.sun_today(mid + 3 * 86400) is None, "nothing recorded yet"; dash.sun_cache[0] = 0; assert "sunToday" in dash.state()
# the app's own updates: only when signed in, nothing else can be read this way
dash.APPS = D / "apps"; dash.APPS.mkdir(); assert call("/api/app")[1] == {}; (dash.APPS / "apps.json").write_text('{"tablet": {"code": 7}}'); (dash.APPS / "tablet.apk").write_bytes(b"PK123"); assert call("/api/app")[1]["tablet"]["code"] == 7 and call("/api/app", cookie="s=no")[0] == 401
def raw(path, cookie="s=one"): k = http.client.HTTPConnection(host); k.request("GET", path, headers={"Cookie": cookie}); r = k.getresponse(); return r.status, r.read()
assert raw("/app/tablet.apk") == (200, b"PK123") and raw("/app/tablet.apk", "s=no")[0] == 401 and raw("/app/phone.apk")[0] == 503 and raw("/app/apps.json")[0] == raw("/app/../dash.py")[0] == raw("/app/update")[0] == 404
# versions: one board at a time, only boards that have been heard, again after a restart, saved for the page
link = h.Link(); link.seen = {"1": (7, 1), "2": (3, 1)}; v = h.Versions(link); reply = lambda i: struct.pack("<4s4sBBBBHH", bytes(4), bytes.fromhex(i), 0, 0, 0, 9, 0, 0) + bytes(32); assert len(reply("814a3f82")) == 48
assert v.due(100) == [(1, 4, b"")] and v.due(105) == [] and v.due(116) == [(2, 4, b"")] and v.due(140) == [], "node 5 was never heard, the others were just asked"
v.heard(1, reply("814a3f82")); v.heard(2, b"short"); assert v.due(500) == [(2, 4, b"")] and v.due(520) == []
v.heard(2, reply("f4f87b12")); assert v.due(5000) == []; link.seen["1"] = (8, 1); assert v.due(6000) == [(1, 4, b"")]; v.heard(1, reply("1fe8455b"))
s = call("/api/status")[1]; assert s["boards"] == {"1": "1fe8455b", "2": "f4f87b12"} and s["versions"]["version"] == s["versions"]["list"][0]["version"] and s["versions"]["board"] in s["versions"]["boards"].values()
(D / "boards.json").write_text("[]"); assert call("/api/status")[1]["boards"] == {}
print("weather and versions: all checks passed")
