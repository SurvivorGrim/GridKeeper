"""Grid Keeper dashboard. The only control is switching the Smart Home Panel's circuits, by hand.   dash.py run | password"""
import base64, csv, getpass, hashlib, hmac, http.cookies, io, json, os, secrets, shutil, socket, sqlite3, ssl, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
import weather

DIR = Path(os.environ.get("POWERHUB_DATA", Path.home() / ".power-hub"))
PORT = int(os.environ.get("POWERHUB_PORT", 8443))
WEB = Path(__file__).resolve().parent / "web"
APPS = Path(__file__).parent / "apps"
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

def save_password(pw):
    salt = secrets.token_bytes(16); tmp = DIR / "password.tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as h: json.dump([salt.hex(), digest(pw, salt)], h)
    os.replace(tmp, DIR / "password.json")   # all at once, so there is always a working password

def change_password(body):
    """From the Settings page. Needs the current one, with the same limit on guesses as signing in. Ends every sign-in."""
    old, new = (body.get("old"), body.get("new")) if isinstance(body, dict) else (None, None)
    if type(old) is not str or type(new) is not str: return 400, {"error": "bad request"}
    if not 10 <= len(new) <= 200: return 400, {"error": "Use at least 10 characters for the new password."}
    ok = check(old)
    if ok is None: return 429, {"error": "Too many tries. Wait a minute, then try again."}
    if not ok: return 403, {"error": "The current password isn't right. Nothing changed."}
    save_password(new); return 200, {"ok": True}

def set_password():
    a = getpass.getpass("New dashboard password (10+ characters): ")
    if len(a) < 10: sys.exit("Too short. Nothing changed.")
    if a != getpass.getpass("Again: "): sys.exit("They didn't match. Nothing changed.")
    save_password(a)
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
            if u["modes"]: u["range"] = chosen(int(i), u["data"])
            u["ampMax"] = AMP_UNITS.get(n["name"], 0)
            u["ampCharge"] = u["data"].get("am") if n["name"] == "Apex 300" else None   # it has a second limit, for charging only
        out.append(u)
    return {"now": time.time(), "labels": labels(), "settings": settings(), "weather": weather.show(DIR), "panels": weather.load(DIR / "panels.json").get("groups", []), "units": out, "commands": commands(), "layout": layout(), "sun": last_sun(), "sunToday": sun_today(), "outage": (outages(1, time.time() - 600) or [None])[0], "update": updating(), "genSafe": GEN_SAFE, "dcin": dpu_input(), "backup": next((p for p in problems() if p[0] == "backup"), None), "still": still_off(time.time()), "over": overload(time.time()), "dpu": {"max": DPU_MAX, "safe": DPU_SAFE, "peak10": peak(600), "peakDay": peak(86400)}}

SOURCE = {0: "the grid", 1: "battery", 2: "the generator", 3: "nothing: emergency stop", 4: "nothing: no power source"}

def outages(limit=50, since=None):
    """Newest first. since: only those still going on or that ended after it."""
    try: return [dict(zip(("id", "start", "end", "soc0", "soc1"), r)) for r in query("select id, start, end, soc0, soc1 from outages where ? is null or end is null or end > ? order by id desc limit ?", (since, since, limit))]
    except sqlite3.OperationalError: return []

def alert():
    """The little the app needs to warn about a blackout."""
    o = (outages(1, time.time() - 600) or [None])[0]
    quiet = settings()["quiet"]; more = {"warn": [p for p in problems() if ALERTS[p[0].rstrip("0123456789")] not in quiet]}   # a blackout always gets through
    if not o: return {"id": 0, **more}
    try: d = next(d for d in (json.loads(r[0]) for r in query("select data from latest")) if d.get("panel"))
    except (StopIteration, ValueError): d = {}
    return {"id": o["id"], "down": o["end"] is None, "secs": round((o["end"] or time.time()) - o["start"]), "soc": d.get("soc"), "use": d.get("uw"), "left": d.get("left"), **more}

def model_names(): return {int(i): n["name"] for i, n in json.loads((DIR / "nodes.json").read_text()).items()}
def labels():
    """Names chosen on the page, kept only here: by board number, and "dpu" for the Delta Pro Ultra. The model stays in nodes.json, since sizes and limits go by it."""
    try: d = json.loads((DIR / "labels.json").read_text())
    except (OSError, ValueError): return {}
    return {k: v for k, v in d.items() if isinstance(v, str) and v} if isinstance(d, dict) else {}
def unit_names(): l = labels(); return {i: l.get(str(i), n) for i, n in model_names().items()}
def dpu_name(): return labels().get("dpu", "Delta Pro Ultra")
def good_name(t): return type(t) is str and 1 <= len(t) <= 30 and t.isascii() and t.isprintable() and t == t.strip()
def rename_unit(body):
    """A name for a unit, used by this page and its warnings. An empty one brings the model name back."""
    try: who, text = body["who"], body["text"]
    except (KeyError, TypeError): return 400, {"error": "bad request"}
    if type(who) is not str or who != "dpu" and who not in map(str, model_names()): return 400, {"error": "bad request"}
    if text != "" and not good_name(text): return 400, {"error": "Use 1 to 30 plain letters, numbers and signs."}
    with lock:
        d = labels(); d.pop(who, None)
        if text: d[who] = text
        tmp = DIR / "labels.json.tmp"; tmp.write_text(json.dumps(d)); tmp.replace(DIR / "labels.json")
    return 200, {"ok": True}

ALERTS = {"low": "low", "silent": "silent", "dpuload": "load", "feed": "still", "backup": "backup"}   # each kind of warning, and its switch on the Settings page
LOW_LEVELS, MAIN_AMPS = (10, 15, 20, 25, 30, 40), (30, 40, 50, 60, 70, 80, 90, 100)
def settings():
    """Choices made on the Settings page. prices: [from when, cents per kwh], oldest first, so a new price doesn't change what past days cost."""
    try: d = json.loads((DIR / "settings.json").read_text())
    except (OSError, ValueError): d = {}
    if not isinstance(d, dict): d = {}
    return {"prices": d.get("prices") or [], "low": d.get("low", 25), "main": d.get("main", 100), "quiet": d.get("quiet") or []}
def set_settings(body):
    try: price, low, main = body["price"], body["low"], body["main"]
    except (KeyError, TypeError): return 400, {"error": "bad request"}
    if type(low) is not int or low not in LOW_LEVELS or type(main) is not int or main not in MAIN_AMPS: return 400, {"error": "bad request"}
    if price is not None and (type(price) not in (int, float) or not 1 <= price <= 200): return 400, {"error": "Enter the price in cents, from 1 to 200. For example 14.5"}
    quiet = body.get("quiet", settings()["quiet"])
    if type(quiet) is not list or any(type(q) is not str or q not in ALERTS.values() for q in quiet): return 400, {"error": "bad request"}
    with lock:
        d, today = settings(), time.mktime((*time.localtime(time.time())[:3], 0, 0, 0, 0, 0, -1)); old = d["prices"]
        if price is None: new = []
        elif old and old[-1][1] == price: new = old
        else: new = [p for p in old if p[0] < today] + [[today, price]]   # changed twice on one day: the last one counts
        tmp = DIR / "settings.json.tmp"; tmp.write_text(json.dumps({"prices": new, "low": low, "main": main, "quiet": sorted(set(quiet))})); tmp.replace(DIR / "settings.json")
    return 200, settings()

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
        if old and old[1]["soc"] >= 20 > d["soc"]: events.append((ts, f"{dpu_name() if d.get('panel') else name} fell below 20%"))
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

loud = [False]
def overload(t):
    """The house uses more than the Delta Pro Ultra can give, or nearly. Only while it carries the house: on the grid it carries nothing."""
    for ts, raw in query("select ts, data from latest"):
        try: d = json.loads(raw)
        except ValueError: continue
        if d.get("panel"):
            carries = d.get("mode") == 2 or d.get("gv", 0) < 90 and d.get("gsta", -1) != -1
            use = d.get("uw", 0) if carries and t - ts + d.get("age", 0) < 60 else 0
            loud[0] = use > (DPU_SAFE - 500 if loud[0] else DPU_SAFE)   # one alert, not one for every wobble around the limit
            if loud[0]: return [["dpuload", f"Too much for the {dpu_name()}" if use > DPU_MAX else f"Close to the {dpu_name()}'s limit", f"The house uses {use / 1000:.1f}kw. It can give {DPU_MAX / 1000:.1f}kw. Turn something off."]]
    return []

SILENT = 600   # seconds
BACKUPS = Path.home() / "gridkeeper-backups"
def status():
    """For the Settings page: when the last backup came in, how long the hub has been up and how full it is."""
    made = [f.stat().st_mtime for f in BACKUPS.glob("gridkeeper-*.tar.age")]; disk = shutil.disk_usage(DIR)
    try: up = float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError): up = None
    try: boards = {n: b["id"] for n, b in json.loads((DIR / "boards.json").read_text()).items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError): boards = {}
    try: v = json.loads((WEB / "changes.json").read_text())
    except (OSError, ValueError): v = None
    return {"backup": max(made, default=None), "up": up, "free": disk.free, "size": disk.total, "boards": boards, "versions": v}

def set_place(body):
    """Where the sun forecast is for: a town or postal code. Empty turns the forecast off."""
    q = body.get("place") if isinstance(body, dict) else None
    if type(q) is not str or len(q) > 60 or not q.isprintable(): return 400, {"error": "Enter a town or ZIP code."}
    q = q.strip()
    if not q:
        for f in ("place.json", "weather.json"): (DIR / f).unlink(missing_ok=True)
        return 200, {"weather": None}
    try: p = weather.find(q)
    except (OSError, ValueError, KeyError, TypeError): return 503, {"error": "The weather service didn't answer. Try again later."}
    if not p: return 404, {"error": "That place wasn't found. Try the ZIP code, or a bigger town nearby."}
    with lock: (DIR / "weather.json").unlink(missing_ok=True); weather.save(DIR / "place.json", p)
    look_up(); return 200, {"weather": weather.show(DIR)}

def solar_hours():
    """{(day, hour): (kwh, share)} for hours that were recorded nearly whole, for weather.learn(). A full battery takes less than its panels could give. When as many
    batteries get sun as there are equal panel groups, each has one group, so those with room still count (share = their part). Otherwise one full battery drops the hour."""
    panels = {n for n, raw in query("select node, data from latest") if json.loads(raw).get("panel")}; out, a = {}, time.time() - 60 * 86400
    groups = weather.load(DIR / "panels.json").get("groups", [])
    for node, h, kwh, top, n, peak in query("select node, cast(ts / 3600 as int) h, sum(din) / 60000, max(soc), count(*), max(din) from history where ts > ? and din is not null group by node, h", (a,)):
        o = out.setdefault(h, [[], 0]); o[1] = max(o[1], n)
        if peak > 10: o[0].append((kwh * 60 / n, top < 95))
    try: gen = dict(query("select cast(day / 3600 as int) h, sum(wh) / 1000 from day_wh where what = -1 and day > ? group by h", (a,)))
    except sqlite3.OperationalError: gen = {}
    now, res = int(time.time() // 3600), {}
    for h, (units, n) in out.items():
        if n < 50 or h >= now: continue
        t = time.localtime(h * 3600); day = time.strftime("%Y-%m-%d", t); there = [g["count"] * g["watts"] for g in groups if g.get("since", "") <= day]
        room = [k for k, r in units if r]; each = len(units) == len(there) and len(set(there)) == 1
        share = 0 if gen.get(h) else 1 if len(room) == len(units) else len(room) / len(units) if each else 0
        res[day, t.tm_hour] = (sum(room) if share else 0, share)
    return res

sun_cache = [0, None]
def sun_today(now=None):
    """Solar kwh since midnight, the same sum as on History, and for how many minutes a full battery was holding it back. Looked up at most every 30 seconds."""
    now = now or time.time()
    if 0 <= now - sun_cache[0] < 30: return sun_cache[1]
    a = time.mktime((*time.localtime(now)[:3], 0, 0, 0, 0, 0, -1))
    try: kwh, n = query("select sum(din) / 60000, count(din) from history where ts >= ? and ts <= ?", (a, now))[0]; full = query("select count(distinct cast(ts / 60 as int)) from history where ts >= ? and ts <= ? and din > 10 and soc >= 99", (a, now))[0][0]
    except sqlite3.OperationalError: return None
    try: gen = query("select sum(wh) / 1000 from day_wh where what = -1 and day >= ?", (a,))[0][0] or 0
    except sqlite3.OperationalError: gen = 0
    sun_cache[:] = now, {"kwh": round(max(0, kwh - gen), 2), "full": full} if n else None
    return sun_cache[1]

def set_panels(body):
    """The solar panel groups, for the forecast."""
    with lock: bad = weather.set_groups(DIR, body.get("groups") if isinstance(body, dict) else None)
    if bad: return 400, {"error": bad}
    look_up(); return 200, {"panels": weather.load(DIR / "panels.json")["groups"], "weather": weather.show(DIR)}

def look_up():
    """Asks for the forecast. Past hours tell how the panels do."""
    try: weather.refresh(DIR, solar_hours())
    except (OSError, ValueError, KeyError, TypeError, IndexError, sqlite3.Error) as e: print("weather:", type(e).__name__, flush=True)   # not the address: it holds the place
def keep_looking():
    while True: look_up(); time.sleep(weather.HOUR)

def problems(t=None):
    """What the app warns about besides a blackout. [key, title, text]; the key stays the same while the problem lasts."""
    t, out, up = t or time.time(), [], updating() or {}
    for i, name in unit_names().items():
        row = query("select ts, data from latest where node=?", (i,))
        try: ts, d = row[0][0], json.loads(row[0][1])
        except (IndexError, ValueError): ts, d = 0, {}
        name, soc, panel = (dpu_name() if d.get("panel") else name), d.get("soc"), d.get("panel")
        if up.get("node") == i: continue
        if soc is None or t - ts + d.get("age", 0) > SILENT: out.append([f"silent{i}", f"{'Smart Panel' if panel else name}: no readings", "Nothing heard for over 10 minutes."])
        elif soc < settings()["low"]: out.append([f"low{i}", f"{name} is low", f"Battery at {soc:.0f}%."])
    out += overload(t) + still_off(t)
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
    """What feeds what, for the map. Written by hand in layout.json: feeds {node: circuit}, solar [{name, to: [nodes]}]."""
    try: d = json.loads((DIR / "layout.json").read_text())
    except (OSError, ValueError): d = {}
    d = d if isinstance(d, dict) else {}
    return {"feeds": d.get("feeds") or {}, "solar": d.get("solar") or []}

def commands(limit=5):
    cols = ("id", "ts", "node", "circuit", "want", "name", "status", "text", "done")
    try: return [dict(zip(cols, r)) for r in query(f"select {','.join(cols)} from commands order by id desc limit ?", (limit,))]
    except sqlite3.OperationalError: return []

def mode_name(unit, mode): return {1: "Prioritize Grid", 2: "Prioritize Solar"}[mode]   # same as in lora_hub.py
FLOOR = 90
def is_auto(node):
    try: return bool((query("select enabled from auto where node=?", (node,)) or [[0]])[0][0])
    except sqlite3.OperationalError: return False
def chosen(node, d):   # same as in lora_hub.py
    """The range chosen on the page: (use the grid at, charge from the grid up to). Until one is chosen the unit's own settings count."""
    try: row = (query("select lo, hi from ranges where node=?", (node,)) or [None])[0]
    except sqlite3.OperationalError: row = None
    hi = d.get("hi") if (d.get("hi") or 0) >= 15 else 100
    try: room = (query("select hi from room where node=?", (node,)) or [None])[0]
    except sqlite3.OperationalError: room = None
    if room and hi == max(min(row[0] if row else FLOOR, room[0] - 5) + 5, room[0] - 5): hi = room[0]   # automatic mode holds it lower for solar
    if row: return min(row[0], hi - 5), hi
    return min(d["lo"] if d.get("md") == 2 and not is_auto(node) and (d.get("lo") or 0) >= 10 else FLOOR, hi - 5), hi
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
           -16: range(1, 13), -14: [i << 8 | v for i, vs in enumerate(((0, 1), (0, 1), (0, 1), (0, 1), (2, 3, 4, 5))) for v in vs],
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
SWITCHES = (("ac", "AC output"), ("dc", "DC output"), ("ea", "turn off AC when idle"), ("ed", "turn off DC when idle"), ("sc", "screen timeout"))
SCREENS = {2: "30 seconds", 3: "1 minute", 4: "5 minutes", 5: "never"}

def target(node, n, want, d):
    """What a request would change, in words, or why it can't."""
    if n > 0:
        c = next((c for c in d.get("c", []) if c["n"] == n), None)
        return (c["name"], None) if c and c["on"] >= 0 and c["name"] else (None, "That circuit isn't known yet.")
    if n == -14:
        key, what = SWITCHES[want >> 8]; name = model_names().get(node); shown = unit_names().get(node)
        # Only a board that reports "x" knows this request; an older one would take it for something else
        if not name or d.get("panel") or "x" not in d or extras(d).get(key, -1) < 0: return None, "This unit's setting can't be changed here."
        if key in ("dc", "ed") and name == "Apex 300" and d.get("dc") != 1: return None, "The Apex 300 has no DC output of its own, only with the Hub D1 box."
        return f"{shown} {what} to {SCREENS[want & 255] if key == 'sc' else 'on' if want & 1 else 'off'}", None
    if n in (-1, -2, -5, -6):
        name = model_names().get(node); shown = unit_names().get(node)
        if not adjustable(name, d) or d.get("md") not in (1, 2, 3, 4) or n == -2 and not d.get("hi", 0) > 0 or n == -5 and (d.get("ch", -1) < 0 or want == 1 and "am" not in d) or n == -6 and (not amps(name, d) or want > AMP_UNITS[name]): return None, "This unit's setting can't be changed here."
        if n == -5: return f"{shown} to {('Standard', 'Silent', 'Turbo')[want]} charging", None
        if n == -6: return f"{shown} grid input limit to {want}a", None
        if n == -1 and is_auto(node): return None, "Turn off Automatic to choose a mode."
        return (f"{shown} to {mode_name(name, want)}" if n == -1 else f"{shown} battery range to {want >> 8}-{want & 255}%"), None
    if not d.get("panel"): return None, "That isn't the panel."
    if n == -13: return f"{dpu_name()} input: {'solar' if want >> 8 else 'gas generator'}, up to {(want & 255) * 100:,}w", None
    if n == -16:
        c = next((c for c in d.get("c", []) if c["n"] == want), None)
        if d.get("ver", 0) < 6: return None, "The panel's board needs its update first."
        if not c or not c["name"] or not c["amps"]: return None, "That circuit isn't known yet."
        if d["gv"] < 90: return None, "Not during an outage. Rename it when the grid is back."
        return f"{c['name']} renamed", None
    s = d["src"][0]
    if n == 0:   # charging the Delta Pro Ultra from the grid
        if s.get("force") is None or s["flags"] & 3 != 3: return None, "The panel hasn't reported its charge setting yet."
        if want and d["gv"] < 90: return None, "The grid is down, so it can't charge from it."
        return f"{dpu_name()} grid charging", None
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
    if n == -4: return f"Battery floor to {want}%", None
    if n in (-8, -9):
        if d.get("ver", 0) < 4: return None, "The panel's board needs its update first."
        if not d.get("cw" if n == -8 else "cmax"): return None, "The panel hasn't reported this setting yet."
        return f"{dpu_name()} charging power to {want * 100:,}w" if n == -8 else f"{dpu_name()} charge limit to {want}%", None
    if s.get("force"): return None, "Stop charging from the grid first."
    if d["gv"] < 90: return None, "The grid is down. Change the mode when it's back."
    if want:
        used = max(d["uw"], peak(600))
        if used > DPU_SAFE: return None, f"The house used up to {used / 1000:.1f}kw in the last 10 minutes. The {dpu_name()} can give {DPU_MAX / 1000:.1f}kw, so Self-powered is only allowed below {DPU_SAFE / 1000:.1f}kw."
    return f"{dpu_name()} to " + ("Self-powered" if want else "Backup"), None

def switch(body):
    """Hands one request to the hub service. Returns (http code, answer)."""
    try: node, circuit, want = (body[k] for k in ("node", "circuit", "want"))
    except (KeyError, TypeError): return 400, {"error": "bad request"}
    if type(node) is not int or type(circuit) is not int or type(want) is not int or want not in ALLOWED.get(min(circuit, 0), ()): return 400, {"error": "bad request"}
    arg = body.get("text") if circuit == -16 else None
    if circuit == -16 and not good_name(arg): return 400, {"error": "Use 1 to 30 plain letters, numbers and signs."}
    row = query("select ts, data from latest where node=?", (node,))
    if not row: return 409, {"error": "Nothing heard from that board yet."}
    d = json.loads(row[0][1])
    own = circuit == -13   # goes straight from the hub to the Delta Pro Ultra, so the panel's board doesn't matter
    if not own and (updating() or {}).get("node") == node: return 409, {"error": "Its board is being updated. Try again in a few minutes."}
    name, why = target(node, circuit, want, d)
    if why: return 409, {"error": why}
    if arg: name += f" to {arg}"
    if not own and time.time() - row[0][0] + d["age"] > 45: return 409, {"error": "The readings are too old to switch safely."}
    db = sqlite3.connect(DIR / "hub.db", timeout=5)
    try:
        with db:
            db.execute("begin immediate")
            if db.execute("select 1 from commands where status in ('new','sending') and (circuit = -13) = ? and ts > ?", (own, time.time() - (110 if own else 40))).fetchone(): return 409, {"error": "Another switch is still in progress."}
            cur = db.execute("insert into commands(ts, node, circuit, want, name, status, text, arg) values(?,?,?,?,?,'new','',?)", (time.time(), node, circuit, want, name, arg))
            return 200, {"id": cur.lastrowid}
    finally: db.close()

def set_auto(body):
    """Turns automatic mode on or off for one unit."""
    try: node, on = body["node"], body["on"]
    except (KeyError, TypeError): return 400, {"error": "bad request"}
    if type(node) is not int or type(on) is not int or on not in (0, 1): return 400, {"error": "bad request"}
    row = query("select data, ts from latest where node=?", (node,))
    if on and not (row and adjustable(json.loads((DIR / "nodes.json").read_text()).get(str(node), {}).get("name", ""), json.loads(row[0][0]))): return 409, {"error": "This unit has no automatic mode yet."}
    db = sqlite3.connect(DIR / "hub.db", timeout=5)
    try:
        with db:
            db.execute("begin immediate")
            was = db.execute("select enabled from auto where node=?", (node,)).fetchone()
            if bool(was and was[0]) != bool(on) and row:
                # The mode stays as it is. On solar the unit's own low limit moves: a bit below the chosen level while the hub watches it, on it when it doesn't.
                d = json.loads(row[0][0])
                if d.get("hi", 0) > 0 and (d.get("md") == 2 or not on and chosen(node, d)[1] != d["hi"]):
                    cant = time.time() - row[0][1] + d.get("age", 0) > 45 or db.execute("select 1 from commands where status in ('new','sending') and circuit != -13 and ts > ?", (time.time() - 40,)).fetchone()
                    if cant and on: return 409, {"error": "Not now: another change is in progress, or the readings are too old. Try again in a moment."}
                    lo, hi = chosen(node, d)   # turning it off always works; the page then shows if the unit's own limit differs
                    if not cant: db.execute("insert into commands(ts, node, circuit, want, name, status, text) values(?,?,-2,?,?,'new','')", (time.time(), node, lo << 8 | hi, f"{unit_names().get(node)} battery range to {lo}-{hi}%"))
            db.execute("replace into auto values(?,?,?)", (node, on, "Starting" if on else ""))
            db.execute("create table if not exists auto_log(ts real, node integer, enabled integer)")
            db.execute("insert into auto_log values(?,?,?)", (time.time(), node, on))
    finally: db.close()
    return 200, {"on": on}

def split(grid, use, pv, units):
    """Watts running on grid, battery, solar, then charging from grid, battery, solar. The same sums as energy() in app.js; see there. units: [in, solar in, out]."""
    pos = lambda v: max(0, v)
    if use is None: grid = use = sum(i for i, _, _ in units)
    grid, use, pv = pos(grid), pos(use), pos(pv)
    big = grid - use + pv; big_sun = min(pos(big), pv); big_grid = pos(big) - big_sun
    f = [(grid - big_grid) / use, pos(-big) / use, (pv - big_sun) / use] if use else [0, 0, 0]
    wall = own = sun_run = sun_charge = 0
    for i, s, o in units:
        n = i + s - o; c = pos(n); k = min(c, s); wall += c - k; own += pos(-n); sun_charge += k; sun_run += s - k
    wall = min(wall, use); rest = use - wall
    return [rest * f[0], rest * f[1] + own, rest * f[2] + sun_run, wall * f[0] + big_grid, wall * f[1], wall * f[2] + big_sun + sun_charge]

done_days = {}
def days(count=30, now=None, since=None):
    """Kwh for each day, newest first, or only what lies after since, still split at midnight: the six parts of split(), how many minutes were counted, and how long automatic mode was on for each unit."""
    now = now or time.time(); today = time.localtime(now)[:3]
    start = lambda back: time.mktime((*today[:2], today[2] - back, 0, 0, 0, 0, 0, -1))
    panels = {n for n, raw in query("select node, data from latest") if json.loads(raw).get("panel")}
    try: log = query("select ts, node, enabled from auto_log order by ts, rowid")
    except sqlite3.OperationalError: log = []
    prices, out = settings()["prices"], []
    for back in range(count):
        a, b = start(back), start(back - 1); whole = not since or a >= since
        if not whole: a = since
        if a >= b: break
        if back and whole and a in done_days: r = done_days[a]
        else:
            r, last, minute = {"day": a, "kwh": [0] * 6, "minutes": 0}, {}, None
            def count_minute():
                live = {n: v for n, v in last.items() if minute - v[0] <= 180}   # a reading missed now and then doesn't matter
                p = next((live[n] for n in live if n in panels), None)
                if panels and not p or not live: return
                u = [(v[1] - v[3], v[3], v[2]) for n, v in live.items() if n not in panels]
                w = split(p[1], p[2], p[3], u) if p else split(0, None, 0, u)
                r["kwh"] = [x + y / 60000 for x, y in zip(r["kwh"], w)]; r["minutes"] += 1
            for ts, node, i, o, s in query("select ts, node, pin, pout, din from history where ts >= ? and ts < ? and din is not null order by ts", (a, b)):
                if minute is not None and ts != minute: count_minute()
                minute = ts; last[node] = (ts, i, o, s)
            if minute is not None: count_minute()
            r["kwh"] = [round(x, 3) for x in r["kwh"]]
            if back and whole: done_days[a] = r
        if not r["minutes"]: continue
        hours = {}
        if log and log[0][0] < b:   # not known for days before this was recorded
            for node in {n for _, n, _ in log}:
                on, began, total = 0, a, 0
                for ts, n, e in [*log, (min(b, now), node, 0)]:
                    if n != node or ts > min(b, now): continue
                    if on: total += max(0, ts - max(began, a))
                    on, began = e, ts
                hours[node] = round(total / 3600, 1)
        try: c = dict(query("select what, sum(wh) from day_wh where day >= ? and day < ? group by what", (a, b)))
        except sqlite3.OperationalError: c = {}
        price = next((p for t, p in reversed(prices) if t <= a), prices[0][1] if prices else None)   # days before the first price use that one
        out.append({**r, "circuits": {w: round(v / 1000, 3) for w, v in c.items() if w > 0}, "gen": round(c.get(-1, 0) / 1000, 3), "counted": round(c.get(0, 0) / 60), "price": price, "auto": hours if log and log[0][0] < b else None, "autoFrom": log[0][0] if log and a < log[0][0] < b else None})
    return out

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
            if url.path == "/api/app":   # the newest phone and tablet app, put here by publish.sh
                try: return self.send(200, json.loads((APPS / "apps.json").read_text()))
                except (OSError, ValueError): return self.send(200, {})
            if url.path in ("/app/tablet.apk", "/app/phone.apk"): return self.send(200, (APPS / url.path[5:]).read_bytes(), "application/vnd.android.package-archive")
            if url.path == "/api/status": return self.send(200, status())
            if url.path == "/api/days":
                s = int(parse_qs(url.query).get("s", ["0"])[0]); return self.send(200, days(since=time.time() - min(2 * 86400, max(600, s))) if s else days())
            if url.path == "/api/log": return self.send(200, commands(300))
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
        if self.path in ("/api/switch", "/api/auto", "/api/vpn", "/api/name", "/api/settings", "/api/password", "/api/place", "/api/panels"):
            if not self.user(): return self.send(401, {"error": "log in"})
            # Only this page may ask: other sites can't send this content type, or our strict cookie
            if self.headers.get("Content-Type") != "application/json" or self.headers.get("Origin") != "https://" + self.headers.get("Host", ""): return self.send(403, {"error": "not allowed"})
            if self.path == "/api/password":
                try: code, r = change_password(json.loads(raw))
                except (ValueError, OSError): return self.send(400, {"error": "Not changed. Try again."})
                if code != 200: return self.send(code, r)
                t = secrets.token_urlsafe(32); grant(t)   # this page stays signed in
                return self.send(200, r, extra=[("Set-Cookie", f"s={t}; Path=/; Max-Age={WEEK}; HttpOnly; Secure; SameSite=Strict")])
            try: return self.send(*{"/api/switch": switch, "/api/auto": set_auto, "/api/vpn": vpn, "/api/name": rename_unit, "/api/settings": set_settings, "/api/place": set_place, "/api/panels": set_panels}[self.path](json.loads(raw)))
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

def start_auto_log():
    """When automatic mode was on, for the daily totals. Starts with how things are now."""
    try:
        with sqlite3.connect(DIR / "hub.db", timeout=5) as db:
            db.execute("create table if not exists auto_log(ts real, node integer, enabled integer)")
            if not db.execute("select 1 from auto_log").fetchone(): db.execute("insert into auto_log select ?, node, enabled from auto", (time.time(),))
    except sqlite3.Error as e: print("auto log:", e, flush=True)

def run():
    DIR.mkdir(mode=0o700, exist_ok=True); start_auto_log()
    key, crt = DIR / "tls.key", DIR / "tls.crt"
    if not crt.exists():
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "3650", "-subj", "/CN=power-hub",
                        "-addext", f"subjectAltName=DNS:power-hub,DNS:power-hub.local,IP:{own_ip()}", "-keyout", key, "-out", crt], check=True, capture_output=True, umask=0o077)
    try: sessions.update(json.loads((DIR / "sessions.json").read_text()))
    except (OSError, ValueError): pass
    s = Server(("", PORT), Handler)
    s.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); s.ctx.minimum_version = ssl.TLSVersion.TLSv1_2; s.ctx.load_cert_chain(crt, key)
    threading.Thread(target=keep_looking, daemon=True).start()
    print("dashboard on port", PORT, flush=True); s.serve_forever()

if __name__ == "__main__":
    {"run": run, "password": set_password}.get(sys.argv[1] if sys.argv[1:] else "", lambda: sys.exit(__doc__))()
