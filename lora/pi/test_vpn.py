"""The phone's access request: signed in only, our page only, public key only, and nothing given out before approval."""
import base64, http.client, json, os, ssl, subprocess, sys, tempfile, time
from pathlib import Path
d = Path(tempfile.mkdtemp()); (d / "nodes.json").write_text("{}")
env = {**os.environ, "POWERHUB_DATA": str(d), "POWERHUB_PORT": "18457"}
import importlib; os.environ.update(env); sys.path.insert(0, str(Path(__file__).parent)); dash = importlib.import_module("dash")
(d / "password.json").write_text(json.dumps(["ab" * 16, "x"])); dash.grant("tok")
p = subprocess.Popen([sys.executable, Path(__file__).parent / "dash.py", "run"], env=env, stdout=subprocess.DEVNULL)
def ask(body, cookie="s=tok", origin="https://127.0.0.1:18457", kind="application/json"):
    c = http.client.HTTPSConnection("127.0.0.1", 18457, context=ssl._create_unverified_context(), timeout=5)
    c.request("POST", "/api/vpn", body if isinstance(body, str) else json.dumps(body), {"Cookie": cookie, "Origin": origin, "Content-Type": kind}); r = c.getresponse(); return r.status, json.loads(r.read())
try:
    for _ in range(50):
        try: ask({}); break
        except OSError: time.sleep(.1)
    a, b = (base64.b64encode(os.urandom(32)).decode() for _ in "ab"); req = d / "vpn-request.json"
    assert ask({"pub": a}, cookie="s=no")[0] == 401 and ask({"pub": a}, origin="https://evil")[0] == 403 and ask({"pub": a}, kind="text/plain")[0] == 403
    for bad in ({}, [], {"pub": 5}, {"pub": "x" * 44}, {"pub": a[:-4]}, {"pub": a + "\n"}, "nope"): assert ask(bad)[0] == 400, bad
    assert not req.exists()
    s, r = ask({"pub": a}); assert s == 200 and r["ready"] is False and len(r["code"]) == 14 and set(r) == {"ready", "code"}, r
    assert json.loads(req.read_text())["pub"] == a and req.stat().st_mode & 0o77 == 0
    (d / "vpn.json").write_text(json.dumps({"pub": a, "peer": "P", "endpoint": "192.0.2.1:51820", "addr": "10.0.40.2"}))
    assert ask({"pub": a})[1] == {"ready": True, "peer": "P", "endpoint": "192.0.2.1:51820", "addr": "10.0.40.2"}
    s, r = ask({"pub": b}); assert s == 200 and set(r) == {"ready", "code"}, r
    print("vpn request: all checks passed")
finally: p.kill()
