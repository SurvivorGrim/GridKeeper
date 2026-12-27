"""Runs on the hub, sent over SSH by rekey.py.  stage <id> | commit <id> | heard <id> <since>"""
import json, os, secrets, sqlite3, subprocess, sys, time
from pathlib import Path
DIR = Path(os.environ.get("POWERHUB_DATA", Path.home() / ".power-hub"))
def load(n, d):
    try: return json.loads((DIR / n).read_text())
    except FileNotFoundError: return d
def save(n, data):
    tmp = DIR / (n + ".tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f: json.dump(data, f); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, DIR / n)
what, node = sys.argv[1:3]
nodes = load("nodes.json", {}); new = load("nodes-new.json", {})
if node not in nodes: sys.exit("The hub doesn't know this board")
if what == "stage":
    if load("update.json", None): sys.exit("A board update is running")
    if node not in new: new[node] = secrets.token_hex(16); save("nodes-new.json", new)
    print(json.dumps({"name": nodes[node]["name"], "key": new[node]}))
elif what == "commit":
    if node not in new: sys.exit("No new key is waiting")
    nodes[node]["key"] = new[node]; save("nodes.json", nodes)
    if "POWERHUB_DATA" not in os.environ: subprocess.run(["sudo", "systemctl", "restart", "power-lora"], check=True)
    del new[node]
    if new: save("nodes-new.json", new)
    else: (DIR / "nodes-new.json").unlink()
    print(time.time())
elif what == "heard":
    db = sqlite3.connect(f"file:{DIR / 'hub.db'}?mode=ro", uri=True); end = time.time() + float(os.environ.get("GK_WAIT", 50))
    while time.time() < end:
        r = db.execute("select max(ts) from latest where node=?", (int(node),)).fetchone()[0]
        if r and r > float(sys.argv[3]): print("yes"); break
        time.sleep(1)
    else: print("no")
