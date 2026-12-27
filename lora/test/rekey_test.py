"""rekey.py against a pretend board (pty) and a pretend hub folder."""
import json, os, pty, sqlite3, subprocess, sys, tempfile, threading, time, tty
from pathlib import Path
R = Path(__file__).resolve().parents[1]; OLD = "ab" * 16
def case(says=True, ok=True, radio=True, want=None, update=False, staged=None):
    d = Path(tempfile.mkdtemp()); (d / "nodes.json").write_text(json.dumps({"3": {"name": "Three", "key": OLD, "setup": "x"}, "4": {"name": "Four", "key": "cd" * 16}}))
    if update: (d / "update.json").write_text('{"node":3}')
    if staged: (d / "nodes-new.json").write_text(json.dumps({"3": staged}))
    db = sqlite3.connect(d / "hub.db", check_same_thread=False); db.execute("create table latest(node integer primary key,name,ts)"); db.execute("insert into latest values(3,'Three',1)"); db.commit()
    a, b = pty.openpty(); tty.setraw(b); got = []; stop = threading.Event()
    def board():
        while not stop.is_set():
            if says: os.write(a, b"noise\nREADY node 3 boot 9 version 00\n")
            if got and radio and json.loads((d / "nodes.json").read_text())["3"]["key"] == got[-1]: db.execute("update latest set ts=? where node=3", (time.time(),)); db.commit()
            time.sleep(.3)
    def listen():
        buf = b""
        while True:
            try: buf += os.read(a, 200)
            except OSError: return
            if b"\n" in buf:
                l, buf = buf.split(b"\n", 1); got.append(l.decode().split()[2]); assert l.startswith(b"KEY 3 ")
                if ok: os.write(a, b"OK node 3\n")
    for f in (board, listen): threading.Thread(target=f, daemon=True).start()
    r = subprocess.run([sys.executable, R / "rekey.py", os.ttyname(b), *([want] if want else [])], capture_output=True, text=True, env={**os.environ, "POWERHUB_DATA": str(d), "GK_HUB": f"{sys.executable} -", "GK_WAIT": "4"})
    stop.set(); n = json.loads((d / "nodes.json").read_text()); out = r.stdout + r.stderr
    for k in [OLD, *got, n["3"]["key"]]: assert k not in out, "key shown"
    assert n["4"]["key"] == "cd" * 16 and n["3"]["setup"] == "x" and (d / "nodes.json").stat().st_mode & 0o77 in (0, 0o44, 0o64)
    return r.returncode, out, n["3"]["key"], got, (d / "nodes-new.json").exists()
import concurrent.futures as cf
with cf.ThreadPoolExecutor(7) as ex:
    f = {n: ex.submit(case, **k) for n, k in dict(good={}, silent=dict(says=False), noack=dict(ok=False), noradio=dict(radio=False), wrong=dict(want="4"), busy=dict(update=True), again=dict(staged="ef" * 16)).items()}
r = {n: x.result() for n, x in f.items()}
c, o, k, g, left = r["good"]; assert c == 0 and "WORKS" in o and k == g[0] != OLD and len(k) == 32 and not left, o
for n in ("silent", "wrong", "busy"): assert r[n][0] and r[n][2] == OLD and not r[n][3], (n, r[n][1])
c, o, k, g, left = r["noack"]; assert c and k == OLD and left, o
c, o, k, g, left = r["noradio"]; assert c and "NOT CONFIRMED" in o and k == g[0], o
c, o, k, g, left = r["again"]; assert c == 0 and k == "ef" * 16 and not left, o
print("rekey: all 7 cases passed")
