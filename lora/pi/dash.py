"""Grid Keeper dashboard. The only control is switching the Smart Home Panel's circuits, by hand.   dash.py run | password"""
import base64, csv, getpass, hashlib, hmac, http.cookies, io, json, os, secrets, socket, sqlite3, ssl, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

DIR = Path(os.environ.get("POWERHUB_DATA", Path.home() / ".power-hub"))
PORT = int(os.environ.get("POWERHUB_PORT", 8443))
WEB = Path(__file__).resolve().parent / "web"
WEEK = 7 * 86400
sessions, fails, lock = {}, [], threading.Lock()

def sid(token): return hashlib.sha256(token.encode()).hexdigest()   # only this is stored, never the cookie itself
def salt_now():
    try: return json.loads((DIR / "password.json").read_text())[0]
    except (OSError, ValueError, IndexError): return ""
def keep():
    """Saves the sign-ins, so a restart doesn't end them. Call with the lock held."""
    for k in [k for k, v in sessions.items() if v[0] < time.time()]: del sessions[k]
    tmp = DIR / "sessions.tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f: json.dump(sessions, f)
    os.replace(tmp, DIR / "sessions.json")
def grant(token):
    with lock: sessions[sid(token)] = [time.time() + WEEK, salt_now()]; keep()   # tied to the password: changing it ends every sign-in

def digest(pw, salt): return hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1).hex()

def set_password():
    a = getpass.getpass("New dashboard password (10+ characters): ")
    if len(a) < 10: sys.exit("Too short. Nothing changed.")
    if a != getpass.getpass("Again: "): sys.exit("They didn't match. Nothing changed.")
    salt = secrets.token_bytes(16)
    f = DIR / "password.json"; f.unlink(missing_ok=True)
    with os.fdopen(os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as h: json.dump([salt.hex(), digest(a, salt)], h)
    print("Password saved.")

def check(pw):
    with lock:
        now = time.monotonic()
        fails[:] = [t for t in fails if now - t < 60]
        if len(fails) >= 5: return None
        fails.append(now)  # counts as a failure until proven right
    try: salt, want = json.loads((DIR / "password.json").read_text())
    except FileNotFoundError: return False
    ok = hmac.compare_digest(digest(pw, bytes.fromhex(salt)), want)
    if ok:
        with lock: fails.remove(now)
    return ok

def query(sql, args=()):
    db = sqlite3.connect(f"file:{DIR / 'hub.db'}?mode=ro", uri=True, timeout=5)
    try: return db.execute(sql, args).fetchall()
    finally: db.close()

def state():
    nodes = json.loads((DIR / "nodes.json").read_text())
    rows = {str(r[0]): r for r in query("select node, ts, rssi, data from latest")}
    try: autos = {str(r[0]): {"on": r[1], "text": r[2]} for r in query("select node, enabled, text from auto")}
    except sqlite3.OperationalError: autos = {}
    out = []
    for i, n in sorted(nodes.items(), key=lambda x: int(x[0])):
        u = {"id": int(i), "name": n["name"], "seen": None, "rssi": None, "data": {}, "modes": False, "amps": False, "auto": autos.get(i)}
        if i in rows:
            _, u["seen"], u["rssi"], raw = rows[i]
            try: u["data"] = extras(json.loads(raw))
            except ValueError: pass
            u["modes"], u["amps"] = adjustable(n["name"], u["data"]), amps(n["name"], u["data"])
            u["ampMax"] = AMP_UNITS.get(n["name"], 0)
            u["ampCharge"] = u["data"].get("am") if n["name"] == "Apex 300" else None   # it has a second limit, for charging only
        out.append(u)
    return {"now": time.time(), "units": out, "commands": commands(), "layout": layout(), "sun": last_sun(), "outage": (outages(1, time.time() - 600) or [None])[0], "update": updating(), "genSafe": GEN_SAFE, "dcin": dpu_input(), "backup": next((p for p in problems() if p[0] == "backup"), None), "still": still_off(time.time()), "dpu": {"max": DPU_MAX, "safe": DPU_SAFE, "peak10": peak(600), "peakDay": peak(86400)}}

SOURCE = {0: "the grid", 1: "battery", 2: "the generator", 3: "nothing: emergency stop", 4: "nothing: no power source"}

def outages(limit=50, since=None):
    """Newest first. since: only those still going on or that ended after it."""
    try: return [dict(zip(("id", "start", "end", "soc0", "soc1"), r)) for r in query("select id, start, end, soc0, soc1 from outages where ? is null or end is null or end > ? order by id desc limit ?", (since, since, limit))]
    except sqlite3.OperationalError: return []

def alert():
    """The little the app needs to warn about a blackout."""
    o = (outages(1, time.time() - 600) or [None])[0]
    more = {"warn": problems()}
    if not o: return {"id": 0, **more}
    try: d = next(d for d in (json.loads(r[0]) for r in query("select data from latest")) if d.get("panel"))
    except (StopIteration, ValueError): d = {}
    return {"id": o["id"], "down": o["end"] is None, "secs": round((o["end"] or time.time()) - o["start"]), "soc": d.get("soc"), "use": d.get("uw"), "left": d.get("left"), **more}

def unit_names(): return {int(i): n["name"] for i, n in json.loads((DIR / "nodes.json").read_text()).items()}

def outage_rows(oid):
    out = []
    for ts, node, raw in query("select ts, node, data from outage_log where outage=? order by ts, rowid", (oid,)):
        try: d = json.loads(raw)
        except ValueError: continue
        if d.get("soc") is not None: out.append((ts, node, d))
    return out

def review(oid):
    """What happened during one outage: totals, a timeline and the curves."""
    o = next((x for x in outages(10**6) if x["id"] == oid), None)
    if not o: return None
    names, rows, start, end = unit_names(), outage_rows(oid), o["start"], o["end"] or time.time()
    events = [(start, "Grid went down")] + ([(o["end"], "Grid came back")] if o["end"] else [])
    series, last, used, dc, peak_use, low = {}, {}, 0, 0, 0, {}
    for ts, node, d in rows:
        name, old, inside = names.get(node, f"Board {node}"), last.get(node), start <= ts <= end
        if old and ts - old[0] > 90: events.append((old[0], f"No readings from {name} for {ts - old[0]:.0f} seconds"))
        if inside: low[node] = min(low.get(node, 101), d["soc"])
        if old and old[1]["soc"] >= 20 > d["soc"]: events.append((ts, f"{'Delta Pro Ultra' if d.get('panel') else name} fell below 20%"))
        if d.get("panel"):
            sun = sum(s["pvl"] + s["pvh"] for s in d["src"])
            if inside:
                peak_use, step = max(peak_use, d["uw"]), min(60, ts - max(old[0], start)) if old else 0
                used += d["uw"] * step / 3.6e6; dc += sun * step / 3.6e6
            if old:
                if d["psta"] != old[1]["psta"]: events.append((ts, f"House running on {SOURCE.get(d['psta'], 'an unknown source')}"))
                for c, b in zip(d["c"], old[1]["c"]):
                    if c["on"] != b["on"] and b["on"] >= 0 and not (c["link"] and c["link"] < c["n"]): events.append((ts, f"{c['name'] or 'Circuit ' + str(c['n'])} {({0: 'off', 1: 'on'}).get(c['on'], 'emergency stop')}"))
            series.setdefault(node, []).append([ts, d["soc"], d["uw"]])
        else:
            if old and min(d.get("v", -1), old[1].get("v", -1)) >= 0 and (d["v"] < 800) != (old[1]["v"] < 800): events.append((ts, f"{name} {'lost wall power' if d['v'] < 800 else 'has wall power again'}"))
            series.setdefault(node, []).append([ts, d["soc"], d.get("ao", 0) + d.get("do", 0)])
        last[node] = (ts, d)
    for ts, circuit, want, name, text in query("select ts, circuit, want, name, text from commands where ts between ? and ? order by ts", (start - 300, end + 600)):
        events.append((ts, f"Requested: {name}{'' if circuit < 0 else ' on' if want else ' off'}. {text}"))
    thin = lambda v: v[::max(1, len(v) // 500)]
    return {**o, "now": time.time(), "used": round(used, 2), "dc": round(dc, 2), "peak": peak_use, "low": low, "readings": len(rows), "events": sorted(events)[:400], "series": {n: thin(v) for n, v in series.items()}}

def outage_csv(oid):
    names, out = unit_names(), io.StringIO(); w = csv.writer(out)
    w.writerow(["time", "device", "battery %", "AC in W", "DC in W", "AC out W", "DC out W", "wall V", "grid W", "house W", "house runs on", "circuits on", "circuit watts"])
    for ts, node, d in outage_rows(oid):
        at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)); name = names.get(node, node)
        if d.get("panel"): w.writerow([at, name, d["soc"], sum(s["in"] for s in d["src"]), sum(s["pvl"] + s["pvh"] for s in d["src"]), sum(s["out"] for s in d["src"]), "", d["gv"], d["gw"], d["uw"], SOURCE.get(d["psta"], ""), " ".join(str(c["n"]) for c in d["c"] if c["on"] == 1), " ".join(str(c["w"]) for c in d["c"])])
        else: w.writerow([at, name, d["soc"], d.get("ai"), d.get("di"), d.get("ao"), d.get("do"), d["v"] / 10 if d.get("v", -1) >= 0 else "", "", "", "", "", ""])
    return out.getvalue().encode()

def dpu_input():
    """The Delta Pro Ultra's limit for its solar ports, as last read: watts, when, and what it was chosen for."""
    try: return json.loads((DIR / "dpu.json").read_text())
    except (OSError, ValueError): return None

def still_off(t):
    """After an outage: circuits that charge a battery but didn't come back on. The panel keeps one off that was switched by hand."""
    o = (outages(1) or [None])[0]
    if not o or not o["end"] or not 120 < t - o["end"] < 86400: return []
    for ts, raw in query("select ts, data from latest"):
        try: d = json.loads(raw)
        except ValueError: continue
        if d.get("panel") and t - ts + d.get("age", 0) < 120 and d.get("gv", 0) >= 90:
            names, off = unit_names(), {c["n"]: c["name"] or f"Circuit {c['n']}" for c in d.get("c", []) if c["on"] == 0}
            return [[f"feed{u}", f"{off[n]} is still off", f"The power is back, but this circuit charges the {names.get(int(u), 'battery')}. Turn it on."] for u, n in layout()["feeds"].items() if n in off]
    return []

LOW, SILENT = 25, 600   # percent, seconds
BACKUPS = Path.home() / "gridkeeper-backups"
def problems(t=None):
    """What the app warns about besides a blackout. [key, title, text]; the key stays the same while the problem lasts."""
    t, out, up = t or time.time(), [], updating() or {}
    for i, name in unit_names().items():
        row = query("select ts, data from latest where node=?", (i,))
        try: ts, d = row[0][0], json.loads(row[0][1])
        except (IndexError, ValueError): ts, d = 0, {}
        name, soc, panel = ("Delta Pro Ultra" if d.get("panel") else name), d.get("soc"), d.get("panel")
        if up.get("node") == i: continue
        if soc is None or t - ts + d.get("age", 0) > SILENT: out.append([f"silent{i}", f"{'Smart Panel' if panel else name}: no readings", "Nothing heard for over 10 minutes."])
        elif soc < LOW: out.append([f"low{i}", f"{name} is low", f"Battery at {soc:.0f}%."])
    out += still_off(t)
    made = [f.stat().st_mtime for f in BACKUPS.glob("gridkeeper-*.tar.age")]   # put here by recovery/backup.py on the PC
    if made and t - max(made) > 3 * 86400: out.append(["backup", "No recent backup", f"The last one is {(t - max(made)) / 86400:.0f} days old. The PC makes one a day while it's on."])
    return out

def updating():
    """The board update being sent, if any. Readings from every board come less often meanwhile."""
    try:
        json.loads((DIR / "update.json").read_text()); s = json.loads((DIR / "update-status.json").read_text())
        return {"node": s["node"], "percent": s["percent"], "text": s["text"]} if s["ok"] is None else None
    except (OSError, ValueError, KeyError): return None

def last_sun():
    """When each unit last received real sun (more than 30 W, so first light doesn't count), to tell where the solar switches point."""
    try: return {n: t for n, t in query("select node, max(ts) from history where din > 30 group by node")}
    except sqlite3.OperationalError: return {}

def layout():
    """What feeds what, for the map. Written by hand in layout.json: feeds {node: circuit}, powers {node: text}, solar [{name, to: [nodes]}]."""
    try: d = json.loads((DIR / "layout.json").read_text())
    except (OSError, ValueError): d = {}
    d = d if isinstance(d, dict) else {}
    return {"feeds": d.get("feeds") or {}, "powers": d.get("powers") or {}, "solar": d.get("solar") or [], "board": d.get("board") or {}}

def commands(limit=5):
    cols = ("id", "ts", "node", "circuit", "want", "name", "status", "text", "done")
    try: return [dict(zip(cols, r)) for r in query(f"select {','.join(cols)} from commands order by id desc limit ?", (limit,))]
    except sqlite3.OperationalError: return []

def mode_name(unit, mode):   # same as in lora_hub.py
    return {1: "Custom", 2: "Self consumption"}[mode] if unit.startswith("Apex") else {1: "Customized UPS", 2: "PV Priority UPS"}[mode]
AMP_UNITS = {"Apex 300": 12, "Elite 200 V2": 12, "Elite 100 V2": 9}   # units whose grid input current was compared with the Bluetti app, and the most to allow
def amps(name, d):
    """The unit's grid input limit, or 0 if it can't be changed here. All but the Elite 200 keep it in another place, which newer boards report as a3."""
    return max(0, d.get("am" if name == "Elite 200 V2" else "a3", 0)) if name in AMP_UNITS else 0
def adjustable(name, d):
    """Whether this unit's settings can be changed. The Apex needs a board that sets the low limit along with the mode ("am" marks it)."""
    return name in MODE_UNITS and (not name.startswith("Apex") or "am" in d)
MODE_UNITS = ("Elite 200 V2", "Elite 100 V2", "Apex 300")   # the 200 and the Apex were checked on the real thing; the 100 reports the same settings, and its board reads every change back
ALLOWED = {0: (0, 1), -1: (1, 2), -2: [lo << 8 | hi for lo in range(10, 96) for hi in range(lo + 5, 101)], -3: (0, 2), -4: range(10, 51), -5: (0, 1, 2), -6: range(1, 13), -8: range(5, 73), -9: range(80, 101),
           -10: [n << 2 | g for n in range(1, 13) for g in range(3)], -11: range(5, 51), -12: range(30, 121),
           -14: [i << 8 | v for i, vs in enumerate(((0, 1), (0, 1), (0, 1), (0, 1), (2, 3, 4, 5))) for v in vs],
           -13: [*range(10, 16), *[1 << 8 | w for w in range(10, 57)]]}   # numbers: see Switcher.wire in lora_hub.py

GROUPS = ("non-priority", "nice to have", "must have")
GEN_SAFE = 1450   # watts: the most your gas generator keeps up with; measure it
DPU_MAX = 7200   # watts, the Delta Pro Ultra's own figure
DPU_SAFE = 5760   # 80% of it: above this, Self-powered can't be chosen

def peak(secs):
    """The highest house use lately, from the saved minutes."""
    try: return query("select max(h.pout) from history h join latest l on l.node = h.node where h.ts > ? and l.data like '%\"panel\"%'", (time.time() - secs,))[0][0] or 0
    except sqlite3.OperationalError: return 0

def extras(d):
    """Unpacks "x" (packExtras in include/bluetti_mode.h): ECO for AC, ECO for DC, screen timeout. Left out when not known."""
    x = d.get("x")
    if type(x) is int: d.update({k: v - 1 for k, v in zip(("ea", "ed", "sc"), (x % 3, x // 3 % 3, x // 9)) if v})
    return d
SWITCHES = (("ac", "AC output"), ("dc", "DC output"), ("ea", "ECO mode for AC"), ("ed", "ECO mode for DC"), ("sc", "screen timeout"))
SCREENS = {2: "30 seconds", 3: "1 minute", 4: "5 minutes", 5: "never"}

def target(node, n, want, d):
    """What a request would change, in words, or why it can't."""
    if n > 0:
        c = next((c for c in d.get("c", []) if c["n"] == n), None)
        return (c["name"], None) if c and c["on"] >= 0 and c["name"] else (None, "That circuit isn't known yet.")
    if n == -14:
        key, what = SWITCHES[want >> 8]; name = unit_names().get(node)
        # Only a board that reports "x" knows this request; an older one would take it for something else
        if not name or d.get("panel") or "x" not in d or extras(d).get(key, -1) < 0: return None, "This unit's setting can't be changed here."
        if key in ("dc", "ed") and name == "Apex 300" and d.get("dc") != 1: return None, "The Apex 300 has no DC output of its own, only with the Hub D1 box."
        # layout.json "board": outputs that power a LoRa board, the hub or the router. Off (or ECO, which turns it off later) would leave nobody able to turn it back on
        if want >> 8 < 4 and want & 1 == (want >> 8 >= 2) and ("ac", "dc")[want >> 8 & 1] in layout()["board"].get(str(node), ()): return None, "This output powers part of Grid Keeper, so you couldn't turn it back on from here. Use the button on the unit."
        return f"{name} {what} to {SCREENS[want & 255] if key == 'sc' else 'on' if want & 1 else 'off'}", None
    if n in (-1, -2, -5, -6):
        name = json.loads((DIR / "nodes.json").read_text()).get(str(node), {}).get("name")
        if not adjustable(name, d) or d.get("md") not in (1, 2, 3, 4) or n == -2 and not d.get("hi", 0) > 0 or n == -5 and (d.get("ch", -1) < 0 or want == 1 and "am" not in d) or n == -6 and (not amps(name, d) or want > AMP_UNITS[name]): return None, "This unit's setting can't be changed here."
        if n == -5: return f"{name} to {('Standard', 'Silent', 'Turbo')[want]} charging", None
        if n == -6: return f"{name} grid input limit to {want}a", None
        if n == -1 and want == 1 and "am" in d and d.get("hi", 0) < 100: return None, "Set the high limit of the charge range to 100% first."
        return (f"{name} to {mode_name(name, want)}" if n == -1 else f"{name} charge range to {want >> 8}-{want & 255}%"), None
    if not d.get("panel"): return None, "That isn't the panel."
    if n == -13: return f"Delta Pro Ultra input: {'solar' if want >> 8 else 'gas generator'}, up to {(want & 255) * 100:,}w", None
    s = d["src"][0]
    if n == 0:   # charging the Delta Pro Ultra from the grid
        if s.get("force") is None or s["flags"] & 3 != 3: return None, "The panel hasn't reported its charge setting yet."
        if want and d["gv"] < 90: return None, "The grid is down, so it can't charge from it."
        return "Delta Pro Ultra grid charging", None
    if n in (-10, -11, -12):
        if d.get("ver", 0) < 5: return None, "The panel's board needs its update first."
        if n == -10:
            c = next((c for c in d.get("c", []) if c["n"] == want >> 2), None)
            if not c or not d.get("prio") or d.get("odd"): return None, "The panel hasn't sent a priority list that can be changed here. Use the EcoFlow app."
            if d["gv"] < 90: return None, "Not during an outage: the panel could switch circuits right away. Use the circuit switches instead."
            return f"{c['name'] or 'Circuit ' + str(c['n'])} to {GROUPS[want & 3]}", None
        if d["gen"]["w" if n == -11 else "max"] is None: return None, "The panel hasn't reported this setting yet."
        return f"Generator {'battery charging power' if n == -11 else 'maximum power'} to {want * 100:,}w", None
    if d.get("mode") is None or d.get("eps") is None: return None, "The panel hasn't reported this setting yet."
    if n == -4: return f"Backup reserve to {want}%", None
    if n in (-8, -9):
        if d.get("ver", 0) < 4: return None, "The panel's board needs its update first."
        if not d.get("cw" if n == -8 else "cmax"): return None, "The panel hasn't reported this setting yet."
        return f"Delta Pro Ultra charging power to {want * 100:,}w" if n == -8 else f"Delta Pro Ultra charge limit to {want}%", None
    if s.get("force"): return None, "Stop charging from the grid first."
    if d["gv"] < 90: return None, "The grid is down. Change the mode when it's back."
    if want:
        used = max(d["uw"], peak(600))
        if used > DPU_SAFE: return None, f"The house used up to {used / 1000:.1f}kw in the last 10 minutes. The Delta Pro Ultra can give {DPU_MAX / 1000:.1f}kw, so Self-powered is only allowed below {DPU_SAFE / 1000:.1f}kw."
    return "Delta Pro Ultra to " + ("Self-powered" if want else "Backup"), None

def switch(body):
    """Hands one request to the hub service. Returns (http code, answer)."""
    try: node, circuit, want = (body[k] for k in ("node", "circuit", "want"))
    except (KeyError, TypeError): return 400, {"error": "bad request"}
    if type(node) is not int or type(circuit) is not int or type(want) is not int or want not in ALLOWED.get(min(circuit, 0), ()): return 400, {"error": "bad request"}
    row = query("select ts, data from latest where node=?", (node,))
    if not row: return 409, {"error": "Nothing heard from that board yet."}
    d = json.loads(row[0][1])
    own = circuit == -13   # goes straight from the hub to the Delta Pro Ultra, so the panel's board doesn't matter
    if not own and (updating() or {}).get("node") == node: return 409, {"error": "Its board is being updated. Try again in a few minutes."}
    name, why = target(node, circuit, want, d)
    if why: return 409, {"error": why}
    if not own and time.time() - row[0][0] + d["age"] > 45: return 409, {"error": "The readings are too old to switch safely."}
    db = sqlite3.connect(DIR / "hub.db", timeout=5)
    try:
        with db:
            db.execute("begin immediate")
            if db.execute("select 1 from commands where status in ('new','sending') and (circuit = -13) = ? and ts > ?", (own, time.time() - (110 if own else 40))).fetchone(): return 409, {"error": "Another switch is still in progress."}
            if circuit == -1: db.execute("update auto set enabled=0, text='' where node=?", (node,))   # choosing a mode by hand ends automatic
            cur = db.execute("insert into commands(ts, node, circuit, want, name, status, text) values(?,?,?,?,?,'new','')", (time.time(), node, circuit, want, name))
            return 200, {"id": cur.lastrowid}
    finally: db.close()

def set_auto(body):
    """Turns automatic mode on or off for one unit."""
    try: node, on = body["node"], body["on"]
    except (KeyError, TypeError): return 400, {"error": "bad request"}
    if type(node) is not int or type(on) is not int or on not in (0, 1): return 400, {"error": "bad request"}
    row = query("select data from latest where node=?", (node,))
    if on and not (row and adjustable(json.loads((DIR / "nodes.json").read_text()).get(str(node), {}).get("name", ""), json.loads(row[0][0]))): return 409, {"error": "This unit has no automatic mode yet."}
    db = sqlite3.connect(DIR / "hub.db", timeout=5)
    try:
        with db: db.execute("replace into auto values(?,?,?)", (node, on, "Starting" if on else ""))
    finally: db.close()
    return 200, {"on": on}

def history(secs):
    step = max(60, secs // 400)
    out = {}
    for node, ts, *v in query("select node, min(ts), avg(soc), avg(pin), avg(pout) from history where ts > ? group by node, ts / ? order by 2", (time.time() - secs, step)):
        out.setdefault(node, []).append([ts, *(round(x, 1) for x in v)])
    return out

def vpn(body):
    """The phone app's own way home. It sends only the public half of its key; access starts once that key is added to the router by hand."""
    pub = body.get("pub") if isinstance(body, dict) else None
    try: good = isinstance(pub, str) and len(pub) == 44 and len(base64.b64decode(pub, validate=True)) == 32
    except ValueError: good = False
    if not good: return 400, {"error": "bad request"}
    try: v = json.loads((DIR / "vpn.json").read_text())
    except (OSError, ValueError): v = {}
    if v.get("pub") == pub: return 200, {"ready": True, "peer": v["peer"], "endpoint": v["endpoint"], "addr": v["addr"]}
    h = hashlib.sha256(pub.encode()).hexdigest()[:12].upper()
    with lock:
        tmp = DIR / "vpn-request.tmp"
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f: json.dump({"pub": pub, "ts": time.time()}, f)
        os.replace(tmp, DIR / "vpn-request.json")
    return 200, {"ready": False, "code": f"{h[:4]}-{h[4:8]}-{h[8:]}"}

class Handler(BaseHTTPRequestHandler):
    timeout = 20
    def log_message(self, *a): pass
    def send(self, code, body, kind="application/json", extra=()):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        for k, v in (("Content-Type", kind + "; charset=utf-8"), ("Content-Length", len(data)), ("Cache-Control", "no-store"),
                     ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                     ("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'"), *extra):
            self.send_header(k, str(v))
        self.end_headers(); self.wfile.write(data)
    def user(self):
        try: t = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))["s"].value
        except (KeyError, http.cookies.CookieError): return None
        with lock:
            s = sessions.get(sid(t))
        if s and s[0] > time.time() and s[1] == salt_now(): return t
    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/style.css": return self.send(200, (WEB / "style.css").read_bytes(), "text/css")
        if url.path == "/icon.svg": return self.send(200, (WEB / "icon.svg").read_bytes(), "image/svg+xml")
        if not self.user():
            return self.send(200, (WEB / "login.html").read_bytes(), "text/html") if url.path == "/" else self.send(401, {"error": "log in"})
        if url.path == "/": return self.send(200, (WEB / "index.html").read_bytes(), "text/html")
        if url.path == "/app.js": return self.send(200, (WEB / "app.js").read_bytes(), "text/javascript")
        try:
            if url.path == "/api/state": return self.send(200, state())
            if url.path == "/api/alert": return self.send(200, alert())
            if url.path == "/api/outages": return self.send(200, outages())
            if url.path in ("/api/outage", "/api/outage.csv"):
                oid = int(parse_qs(url.query).get("id", ["0"])[0]); r = review(oid) if url.path == "/api/outage" else outage_csv(oid)
                if not r: return self.send(404, {"error": "not found"})
                return self.send(200, r) if url.path == "/api/outage" else self.send(200, r, "text/csv", [("Content-Disposition", f'attachment; filename="outage-{oid}.csv"')])
            if url.path == "/api/log": return self.send(200, commands(100))
            if url.path == "/api/history":
                return self.send(200, history(min(90 * 86400, max(600, int(parse_qs(url.query).get("s", ["86400"])[0])))))
        except ValueError: return self.send(400, {"error": "bad request"})
        except (sqlite3.Error, OSError): return self.send(503, {"error": "no data yet"})
        self.send(404, {"error": "not found"})
    def do_POST(self):
        try: n = int(self.headers.get("Content-Length", 0))
        except ValueError: n = 0
        if not 0 <= n < 2000: return self.send(400, {"error": "bad request"})
        raw = self.rfile.read(n)
        if self.path in ("/api/switch", "/api/auto", "/api/vpn"):
            if not self.user(): return self.send(401, {"error": "log in"})
            # Only this page may ask: other sites can't send this content type, or our strict cookie
            if self.headers.get("Content-Type") != "application/json" or self.headers.get("Origin") != "https://" + self.headers.get("Host", ""): return self.send(403, {"error": "not allowed"})
            try: return self.send(*{"/api/switch": switch, "/api/auto": set_auto, "/api/vpn": vpn}[self.path](json.loads(raw)))
            except ValueError: return self.send(400, {"error": "bad request"})
            except (sqlite3.Error, OSError): return self.send(503, {"error": "The hub isn't ready. Nothing was switched."})
        body = parse_qs(raw.decode("utf-8", "replace"))
        if self.path == "/login":
            ok = check(body.get("password", [""])[0])
            if not ok: return self.send(303, b"", extra=[("Location", "/?wait" if ok is None else "/?wrong")])
            t = secrets.token_urlsafe(32)
            grant(t)
            return self.send(303, b"", extra=[("Location", "/"), ("Set-Cookie", f"s={t}; Path=/; Max-Age={WEEK}; HttpOnly; Secure; SameSite=Strict")])
        if self.path == "/logout":
            with lock: sessions.pop(sid(self.user_token() or ""), None); keep()
            return self.send(303, b"", extra=[("Location", "/")])
        self.send(404, {"error": "not found"})
    def user_token(self):
        try: return http.cookies.SimpleCookie(self.headers.get("Cookie", ""))["s"].value
        except (KeyError, http.cookies.CookieError): return None

def own_ip():
    """This computer's address on the home network, for the certificate."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try: s.connect(("192.0.2.1", 9)); return s.getsockname()[0]   # sends nothing; only asks which address would be used
        except OSError: return "127.0.0.1"

class Server(ThreadingHTTPServer):
    daemon_threads = True
    def finish_request(self, sock, addr):  # TLS handshake in the worker thread, so one stuck client can't block others
        sock.settimeout(20)
        try:
            if sock.recv(1, socket.MSG_PEEK) not in (b"\x16", b""):  # typed http:// by mistake: send them to https
                sock.recv(4000)
                sock.sendall(f"HTTP/1.1 301 Moved\r\nLocation: https://{sock.getsockname()[0]}:{PORT}/\r\nContent-Length: 0\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n".encode())
                return
        except OSError: return
        try: tls = self.ctx.wrap_socket(sock, server_side=True)
        except (ssl.SSLError, OSError): return
        with tls: self.RequestHandlerClass(tls, addr, self)
    def handle_error(self, *a): pass

def run():
    DIR.mkdir(mode=0o700, exist_ok=True)
    key, crt = DIR / "tls.key", DIR / "tls.crt"
    if not crt.exists():
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "3650", "-subj", "/CN=power-hub",
                        "-addext", f"subjectAltName=DNS:power-hub,DNS:power-hub.local,IP:{own_ip()}", "-keyout", key, "-out", crt], check=True, capture_output=True, umask=0o077)
    try: sessions.update(json.loads((DIR / "sessions.json").read_text()))
    except (OSError, ValueError): pass
    s = Server(("", PORT), Handler)
    s.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); s.ctx.minimum_version = ssl.TLSVersion.TLSv1_2; s.ctx.load_cert_chain(crt, key)
    print("dashboard on port", PORT, flush=True); s.serve_forever()

if __name__ == "__main__":
    {"run": run, "password": set_password}.get(sys.argv[1] if sys.argv[1:] else "", lambda: sys.exit(__doc__))()
