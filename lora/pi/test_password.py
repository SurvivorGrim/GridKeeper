"""Changing the password from the page, and which warnings the phone app gets."""
import http.client, json, os, pathlib, tempfile, threading, time
d = tempfile.mkdtemp(); os.environ["POWERHUB_DATA"] = d
import lora_hub as h, dash
from http.server import ThreadingHTTPServer
dash.save_password("old password 1"); f = pathlib.Path(d) / "password.json"; assert f.stat().st_mode & 0o777 == 0o600 and dash.check("old password 1") is True
h.save("nodes.json", {"1": {"name": "Elite 200 V2", "key": "00" * 16}}); db = h.database(); dash.BACKUPS = pathlib.Path(d) / "b"; dash.BACKUPS.mkdir()
srv = ThreadingHTTPServer(("127.0.0.1", 0), dash.Handler); threading.Thread(target=srv.serve_forever, daemon=True).start(); host = f"127.0.0.1:{srv.server_port}"
def call(path, body=None, cookie="s=one", origin="https://" + host):
    k = http.client.HTTPConnection(host); k.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), {"Cookie": cookie, "Content-Type": "application/json", "Origin": origin}); r = k.getresponse()
    return r.status, json.loads(r.read()), r.getheader("Set-Cookie")
dash.grant("one"); dash.grant("phone"); new = {"old": "old password 1", "new": "new password 2"}
assert call("/api/password", new, cookie="s=nobody")[0] == 401 and call("/api/password", new, origin="https://evil")[0] == 403
for bad in ({}, [], {"old": "old password 1"}, {"old": "old password 1", "new": "short"}, {"old": "old password 1", "new": "x" * 201}, {"old": "old password 1", "new": 5}): assert call("/api/password", bad)[0] == 400, bad
before = f.read_text(); assert call("/api/password", {**new, "old": "wrong"})[0] == 403 and f.read_text() == before
code, _, cookie = call("/api/password", new); assert code == 200 and "HttpOnly; Secure; SameSite=Strict" in cookie and f.stat().st_mode & 0o777 == 0o600
assert dash.check("new password 2") is True and dash.check("old password 1") is False
assert call("/api/status")[0] == 401 and call("/api/status", cookie="s=phone")[0] == 401, "every other sign-in ends"
mine = cookie.split(";")[0]; code, s, _ = call("/api/status", cookie=mine); assert code == 200 and s["backup"] is None and s["free"] > 0
for _ in range(6): r = call("/api/password", {**new, "old": "wrong"}, cookie=mine)
assert r[0] == 429 and dash.check("new password 2") is None, "guessing is stopped here and at signing in"
# phone alerts: a kind that is turned off doesn't go to the app, but the page still knows; a blackout always goes out
now = time.time(); db.execute("insert into latest values(1,'x',?,0,0,?)", (now, json.dumps({"soc": 10, "age": 1}))); db.commit()
b = dash.BACKUPS / "gridkeeper-1.tar.age"; b.write_text("x"); os.utime(b, (now - 5 * 86400,) * 2)
keys = lambda: [p[0] for p in dash.alert()["warn"]]; good = {"price": None, "low": 25, "main": 100}
assert keys() == ["low1", "backup"]; assert dash.set_settings({**good, "quiet": ["backup"]})[0] == 200 and keys() == ["low1"] and len(dash.problems()) == 2 and dash.state()["backup"]
assert dash.set_settings(good)[1]["quiet"] == ["backup"], "an older page doesn't undo it"
for bad in ("low", ["blackout"], [1], [["low"]], None): assert dash.set_settings({**good, "quiet": bad})[0] == 400, bad
dash.set_settings({**good, "quiet": list(dash.ALERTS.values())}); assert keys() == []
db.execute("insert into outages values(1,?,null,90,null)", (now - 60,)); db.commit(); assert dash.alert()["down"] is True
print("password and alert tests pass")
