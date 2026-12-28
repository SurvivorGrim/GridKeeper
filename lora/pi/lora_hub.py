"""Talks to the LoRa receiver on USB. Checks and decrypts node messages, stores the latest, and answers.

  lora_hub.py run              the service
  lora_hub.py add <id> <name>  make a key for a new node (prints the KEY line to give it)
  lora_hub.py name <id> <name> rename a node; its screen follows (20 characters at most)
  lora_hub.py update <id> <firmware.bin>   send new software to a node (Ctrl-C only stops watching)
  lora_hub.py panel <id> <address>   make a node read the Smart Home Panel at this Bluetooth address
  lora_hub.py stop             cancel an update
  lora_hub.py read <id> <from:to> ...   show a Bluetti's settings by number (reading only), as JSON
"""
import collections, hashlib, json, os, secrets, sqlite3, struct, subprocess, sys, tempfile, time, zlib
from pathlib import Path
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

DIR = Path(os.environ.get("POWERHUB_DATA", Path.home() / ".power-hub"))
PORT = "/dev/power-lora"
MAGIC, VERSION = 0xB7, 1

def load(name, default):
    try: return json.loads((DIR / name).read_text())
    except FileNotFoundError: return default

def save(name, data):
    DIR.mkdir(mode=0o700, exist_ok=True)
    tmp = DIR / (name + ".tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(data, f); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, DIR / name)

class Link:
    """Packet rules: genuine (AES-GCM), from a known node, and newer than anything seen before."""
    def __init__(self):
        self.nodes = load("nodes.json", {})
        self.seen = {k: tuple(v) for k, v in load("seen.json", {}).items()}
        self.boot = load("boot.json", 0) + 1
        save("boot.json", self.boot)
        self.ctr = 0

    def open(self, pkt):
        if len(pkt) < 28 or pkt[0] != MAGIC or pkt[1] != VERSION or pkt[3] & 0x80: return None
        node = self.nodes.get(str(pkt[2]))
        if not node: return None
        try: msg = AESGCM(bytes.fromhex(node["key"])).decrypt(pkt[:12], pkt[12:], pkt[:12])
        except InvalidTag: return None
        n = struct.unpack("<II", pkt[4:12])
        old = self.seen.get(str(pkt[2]), (0, 0))
        if n <= old: return None
        self.seen[str(pkt[2])] = n
        if n[0] != old[0] or n[1] % 20 == 0: save("seen.json", self.seen)
        return pkt[2], pkt[3], msg

    def seal(self, node, kind, msg):
        self.ctr += 1
        head = struct.pack("<BBBBII", MAGIC, VERSION, node, kind | 0x80, self.boot, self.ctr)
        return head + AESGCM(bytes.fromhex(self.nodes[str(node)]["key"])).encrypt(head, msg, head)

def database():
    db = sqlite3.connect(DIR / "hub.db")
    db.execute("pragma journal_mode=wal")
    db.execute("create table if not exists latest(node integer primary key, name text, ts real, rssi real, snr real, data text)")
    db.execute("create table if not exists history(node integer, ts integer, soc real, pin real, pout real, primary key(node, ts))")
    if "din" not in [c[1] for c in db.execute("pragma table_info(history)")]:   # solar/DC kept apart from the totals
        db.execute("alter table history add column din real"); db.execute("alter table history add column dout real")
    db.execute("create index if not exists sun on history(node, ts) where din > 10")
    db.execute("create table if not exists commands(id integer primary key autoincrement, ts real, node integer, circuit integer, want integer, name text, status text, text text, done real)")
    if "arg" not in [c[1] for c in db.execute("pragma table_info(commands)")]: db.execute("alter table commands add column arg text")   # a circuit's new name
    db.execute("create table if not exists outages(id integer primary key autoincrement, start real, end real, soc0 real, soc1 real)")
    db.execute("create table if not exists outage_log(outage integer, ts real, node integer, data text)"); db.execute("create index if not exists outage_rows on outage_log(outage, ts)")
    db.execute("create table if not exists auto(node integer primary key, enabled integer, text text)")
    db.execute("create table if not exists ranges(node integer primary key, lo integer, hi integer)")   # what was chosen on the page; the unit's own limits follow from it
    db.execute("create table if not exists room(node integer primary key, hi integer)")   # the high level that was chosen, while automatic mode holds grid charging below it
    db.execute("create table if not exists day_wh(day integer, what integer, wh real, primary key(day, what))")   # see count_day
    return db

def remember(db, node, d, now):
    """One reading a minute, kept for 90 days. Only fresh ones."""
    if not isinstance(d, dict) or d.get("soc") is None or d.get("age", 0) > 60: return
    pv = sum(s["pvl"] + s["pvh"] for s in d["src"]) if d.get("panel") else None   # solar or generator into the Delta Pro Ultra: kept in din, not part of pin
    if d.get("panel"): d = {"soc": d["soc"], "ai": d["gw"], "di": 0, "ao": d["uw"], "do": 0}
    with db:
        db.execute("insert or replace into history(node, ts, soc, pin, pout, din, dout) values(?,?,?,?,?,?,?)", (node, int(now // 60 * 60), d["soc"], d["ai"] + d["di"], d["ao"] + d["do"], d["di"] if pv is None else pv, d["do"]))
        db.execute("delete from history where ts < ?", (now - 90 * 86400,))

PANEL = struct.Struct("<BBBbbbBbBhhH12b12h" + "BBBhhhh" * 3)   # layout: Wire in include/panel.h
EXTRA = struct.Struct("<bbBH")   # added in version 2
GEN = struct.Struct("<HHbbB")   # added in version 5: generator settings, and whether the list has something unknown in it
PRIO = struct.Struct("<B12B")   # added in version 3: the outage priority list

def panel(msg, names):
    """The Smart Home Panel's readings as the dashboard wants them. names: 12 entries of [linked circuit, amps, name]."""
    v = PANEL.unpack(msg[:PANEL.size])
    if v[0] not in (1, 2, 3, 4, 5, 6): raise ValueError("unknown panel message")
    on, watts = v[12:24], v[24:36]
    src = [dict(zip(("flags", "soc", "ctrl", "out", "in", "pvl", "pvh"), v[36 + 7 * i:43 + 7 * i])) for i in range(3)]
    for s in src: s["force"], s["ctrl"] = {1: 0, 2: 1}.get(s["ctrl"] >> 4), s["ctrl"] & 15   # charging from the grid on request; None = not known
    mode, eps, cmax, cw = EXTRA.unpack_from(msg, PANEL.size) if v[0] >= 2 else (-1, -1, 0, 0)
    mid, *prio = PRIO.unpack_from(msg, PANEL.size + EXTRA.size) if v[0] >= 3 else [0] * 13
    gw, gmax, gtype, gset, odd = GEN.unpack_from(msg, PANEL.size + EXTRA.size + PRIO.size) if v[0] >= 5 else (65535, 65535, -1, -1, 0)
    main, = struct.unpack_from("<H", msg, PANEL.size + EXTRA.size + PRIO.size + GEN.size) if v[0] >= 6 else (65535,)
    known = lambda x: x if x not in (65535, -1) else None
    # [switched on, place in the list, has a type] for each circuit; None = the panel hasn't sent the list
    prio = [[p >> 7, p & 63, p >> 6 & 1] for p in prio] if any(prio) else None
    return {"panel": 1, "ver": v[0], "gen": {"w": known(gw), "max": known(gmax), "type": known(gtype), "set": known(gset)}, "odd": odd, "main": known(main), "mode": mode if mode >= 0 else None, "eps": eps if eps >= 0 else None, "cmax": cmax, "cw": cw, "age": v[1], "heap": v[2], "bt": v[3], "psta": v[4], "gsta": v[5], "gv": v[6], "soc": v[7] if v[7] >= 0 else None, "reserve": v[8],
            "gw": v[9], "uw": v[10], "left": v[11], "src": src, "prio": prio, "mid": mid,
            "c": [{"n": i + 1, "on": on[i], "w": watts[i], "link": names[i][0], "amps": names[i][1], "name": names[i][2]} for i in range(12)]}

def new_names(names, renamed):
    """Puts names the panel just confirmed into the list right away: the board takes up to a minute to send its whole list again. True if anything changed."""
    changed = False
    while renamed:
        node, n, text = renamed.pop(0); known = names.get(str(node))
        if known and known[n - 1][2] != text: known[n - 1][2] = text; changed = True
    return changed

def late_names(db, node, names):
    """A rename without a final answer counts as done once the panel's own list shows the new name. A STOP stays."""
    with db:
        for i, n, text, new in db.execute("select id, want, text, arg from commands where id in (select max(id) from commands where circuit=-16 and node=? and ts>? group by want) and status='unsure'", (node, time.time() - 7200)).fetchall():
            if not text.startswith("STOP") and names[n - 1][2] == new: db.execute("update commands set status='done', text=? where id=?", ("The panel shows the new name", i))

def count_day(db, d, last, now):
    """Adds the watt-hours since the last panel reading to the 5 minutes they belong to (day = when those start): what 1 to 12 = that circuit, -1 = a generator into the Delta Pro Ultra, 0 = seconds counted.
    A gap of over 3 minutes isn't guessed. Returns the time to give as last with the next reading."""
    if d.get("age", 99) > 60: return last
    if last and 0 < now - last <= 180:
        secs, day = now - last, int(now // 300 * 300)
        add = {c["n"]: max(0, c["w"]) * secs / 3600 for c in d["c"] if c["on"] != 0}
        if load("dpu.json", {"source": 1}).get("source", 0) == 0: add[-1] = sum(s["pvl"] + s["pvh"] for s in d["src"]) * secs / 3600
        with db:
            db.execute("delete from day_wh where day < ?", (now - 90 * 86400,))
            db.executemany("insert into day_wh values(?,?,?) on conflict(day, what) do update set wh = wh + excluded.wh", [(day, 0, secs), *((day, k, v) for k, v in add.items() if v)])
    return now

def panel_names(msg, names):
    """Updates names from one part of the list. Returns True if anything changed."""
    i, p, old = msg[0], 1, [list(x) for x in names]
    while p + 3 <= len(msg) and i < 12:
        link, amps, n = msg[p:p + 3]; p += 3
        if p + n > len(msg): break
        names[i] = [link, amps, msg[p:p + n].decode("utf-8", "replace")]; p += n; i += 1
    return names != old

class BadImage(Exception): pass

class Updater:
    """Sends one image to one node: a burst of pieces, then asks what is missing, until it has everything.
    The node keeps what it already received, so this can stop and start again at any point."""
    CHUNK, BURST = 168, 16
    BEGIN, DATA, POLL, FINISH = 2, 3, 4, 5
    IDLE, RECEIVING, INSTALLING, FAILED = range(4)
    WHY = {1: "it doesn't fit", 2: "flash memory error", 3: "out of memory", 5: "damaged file"}

    def __init__(self, link, node, raw, now):
        if len(raw) < 1000 or raw[0] != 0xE9 or raw[23] != 1 or hashlib.sha256(raw[:-32]).digest() != raw[-32:]:
            raise BadImage("not a complete firmware file")
        if b"POWERNODE:" not in raw: raise BadImage("not node software")
        self.link, self.node, self.raw, self.digest, self.chip = link, node, raw, raw[-32:], raw[12]
        self.packed = zlib.compress(raw, 9)
        self.count = -(-len(self.packed) // self.CHUNK)
        self.plan, self.todo, self.next, self.wait = "begin", [], now, 6
        self.heard, self.misses, self.finished = now, 0, False
        self.percent, self.text, self.result = 0, "contacting node", None

    def due(self, now):
        """Called when the radio is free. Returns the next messages to send, if it's time."""
        if self.result is not None or now < self.next: return []
        if now - self.heard > (600 if self.finished else 1800):
            self.end(False, "the node stopped answering"); return []
        self.misses += 1
        if self.plan == "begin":
            boot = self.link.seen.get(str(self.node), (0, 0))[0]
            out, self.wait = [(self.BEGIN, struct.pack("<III", boot, len(self.packed), len(self.raw)) + self.digest)], 6
        elif self.plan == "data":
            out = [(self.DATA, struct.pack("<H", i) + self.packed[i * self.CHUNK:(i + 1) * self.CHUNK]) for i in self.todo[:self.BURST]]
            out, self.plan, self.wait = out + [(self.POLL, b"")], "poll", 1.5
        elif self.plan == "finish":
            out, self.plan, self.wait, self.finished = [(self.FINISH, self.digest[:4])], "poll", 5, True
        else:
            out, self.wait = [(self.POLL, b"")], 5 if self.finished else 1.5
        if self.misses > 10: self.wait = 10
        self.next = float("inf")
        return out

    def sent(self, now):
        """The radio finished sending. Only counts if that was ours: replies to other boards must not hold us up."""
        if self.next == float("inf"): self.next = now + self.wait

    def status(self, msg, now):
        if len(msg) != 48 or self.result is not None: return
        image, running, state, detail, trial, chip, base, missing = struct.unpack("<4s4sBBBBHH", msg[:16])
        mine = image == self.digest[:4]
        self.heard, self.misses, self.next = now, 0, now + .35 + .15 * (len(self.link.nodes) - 1)
        if chip != self.chip: self.end(False, "that software is for a different board")
        elif running == self.digest[:4]:
            self.percent, self.plan, self.next, self.finished = 100, "poll", now + 5, True
            if trial: self.text = "installed, checking that it works"
            else: self.end(True, "new version running and approved")
        elif state == self.RECEIVING and mine:
            self.percent, self.text = 100 * (self.count - missing) // self.count, "sending"
            self.todo = [base + i for i in range(256) if not msg[16 + i // 8] >> (i % 8) & 1]
            self.plan = "data" if self.todo else "finish"
        elif state == self.INSTALLING: self.plan, self.next, self.text, self.finished = "poll", now + 5, "installing", True
        elif state == self.FAILED and detail == 9: self.plan, self.next, self.finished, self.text = "begin", now + 5, False, "restarting to make room"
        elif self.finished: self.end(False, f"install failed: {self.WHY.get(detail, detail)}" if state == self.FAILED else "node is back on its old version")
        elif state == self.FAILED and mine: self.end(False, self.WHY.get(detail, str(detail)))
        else: self.plan, self.next = "begin", now

    def end(self, ok, text): self.result, self.text = ok, text

class Versions:
    """Which software each board runs. A board answers an empty "what is missing?" with the start of its version's fingerprint; that changes nothing on it. Asked again after it restarts."""
    def __init__(self, link): self.link, self.known, self.next, self.tried = link, load("boards.json", {}), 0, {}
    def due(self, now):
        if now < self.next: return []
        self.next = now + 15
        for n in sorted(self.link.nodes, key=lambda n: self.tried.get(n, -1e9)):   # one at a time, the one asked longest ago first
            boot = self.link.seen.get(n, (0, 0))[0]
            if boot and self.known.get(n, {}).get("boot") != boot and now - self.tried.get(n, -1e9) > 300: self.tried[n] = now; return [(int(n), Updater.POLL, b"")]
        return []
    def heard(self, node, msg):
        if len(msg) != 48: return
        new = {"id": msg[4:8].hex(), "boot": self.link.seen.get(str(node), (0, 0))[0]}
        if self.known.get(str(node)) != new: self.known[str(node)] = new; save("boards.json", self.known)

UNIT = (-1, -2, -5, -6, -7, -14, -15)   # requests for a Bluetti; the others go to the panel
class Switcher:
    """Passes circuit switch requests from the dashboard to the board at the panel, one at a time, and records the outcome.
    A request is sent within seconds or not at all, and repeats carry the same number, so the board acts only once."""
    TEXT = {2: ("done", "Confirmed by the panel"), 3: ("unsure", "Sent, but the panel didn't confirm it. Check that it happened."),
            10: ("failed", "Not switched: the board has lost the panel's Bluetooth"), 11: ("failed", "Not switched: the panel hasn't sent the details yet"),
            12: ("failed", "Not switched: the request arrived too late"), 13: ("failed", "Not switched: the panel kept its old setting"),
            14: ("unsure", "STOP: the panel reports other details for this circuit than before. Check its breaker size and pairing in the EcoFlow app.")}

    def __init__(self, link, db):
        self.link, self.db, self.cmd, self.look, self.renamed = link, db, None, 0, []
        with db: db.execute("update commands set status='unsure', text='The hub restarted before this was confirmed. Check the circuit.' where status in ('new','sending')")

    def finish(self, status, text):
        c = self.cmd["circuit"]
        if c == -16: text = text.replace("Not switched", "Not renamed").replace("may not have switched, so check the circuit", "may not have been renamed, so check the name").replace("Check the circuit.", "Check the name.")
        if c == -16 and status == "done": self.renamed.append((self.cmd["node"], self.cmd["want"], self.cmd["arg"]))
        if c == -16 and status == "unsure" and not text.startswith("STOP"): text = "Sent, but not confirmed yet. Checking the panel's list of names, which takes about a minute."
        if c < 0: text = text.replace("Check the circuit", "Check the setting")
        if c in UNIT: text = text.replace("the panel", "the unit")
        with self.db:
            self.db.execute("update commands set status=?, text=?, done=? where id=?", (status, text, time.time(), self.cmd["id"]))
            unit = self.link.nodes.get(str(self.cmd["node"]), {}).get("name")
            if c == -2 and status == "done": self.db.execute("replace into ranges values(?,?,?)", (self.cmd["node"], self.cmd["want"] >> 8, self.cmd["want"] & 255))
            if status == "done" and (c == -2 or c == -15 and self.cmd["want"] >> 8 == self.cmd["want"] & 255): self.db.execute("delete from room where node=?", (self.cmd["node"],))
            if c == -6 and unit == "Apex 300" and status == "done":   # its two limits are kept the same
                self.db.execute("insert into commands(ts, node, circuit, want, name, status, text) values(?,?,-7,?,?,'new','')", (time.time(), self.cmd["node"], self.cmd["want"], f"{unit} charging limit to {self.cmd['want']}a"))
        print(f"switch {self.cmd['id']}: circuit {self.cmd['circuit']} to {self.cmd['want']}: {status}", flush=True)
        self.cmd = None

    def due(self, now, busy_node):
        if not self.cmd and now - self.look > .2:
            self.look = now
            row = self.db.execute("select id, ts, node, circuit, want, arg from commands where status='new' and circuit != -13 order by id limit 1").fetchone()
            if row:
                self.cmd = dict(zip(("id", "ts", "node", "circuit", "want", "arg"), row), start=now, next=now, heard=False)
                if not 0 <= time.time() - row[1] < 10: self.finish("failed", "Not switched: the request was too old"); return []
                if row[3] not in UNIT and not self.link.nodes.get(str(row[2]), {}).get("setup"): self.finish("failed", "Not switched: that isn't the panel's board"); return []
                if busy_node == row[2]: self.finish("failed", "Not switched: the panel's board is being updated"); return []
                with self.db: self.db.execute("update commands set status='sending' where id=?", (row[0],))
        if not self.cmd or now < self.cmd["next"]: return []
        c = self.cmd
        if now - c["start"] > (30 if c["circuit"] < 0 else 20):
            self.finish("unsure", "No final answer. Check the circuit." if c["heard"] else "No answer from the board. It may not have switched, so check the circuit.")
            return []
        c["next"] = now + 1.8
        boot = self.link.seen.get(str(c["node"]), (0, 0))[0]
        if c["circuit"] == -16:   # a circuit's new name, stored in the panel: NameMsg in main.cpp
            return [(c["node"], 10, struct.pack("<IIIB", boot, c["id"] & 0xFFFFFFFF, int(c["ts"]), c["want"]) + c["arg"].encode("ascii"))]
        if "send" not in c: c["send"] = unit_want(self.db, c["node"], c["circuit"], c["want"])   # worked out once, so repeats are identical
        return [(c["node"], 8, struct.pack("<IIIBBB", boot, c["id"] & 0xFFFFFFFF, int(c["ts"]), *self.wire(c["circuit"], c["send"], self.link.nodes.get(str(c["node"]), {}).get("name"))))]

    @staticmethod
    def wire(n, want, unit=None):
        """What the board gets: operation, circuit, want. Numbers up to 0 in the circuit column stand for other things."""
        if n > 0: return 1, n, want
        return {0: (2, 1, want),          # charge source 1 from the grid
                -1: (3, want >> 8 or LOWS.get(want, 0), want & 255),   # a Bluetti's working mode, with its low limit
                -2: (4, want >> 8, want & 255),   # its charge range, low and high
                -15: (4, want >> 8, want & 255),  # the same, asked by automatic mode itself: room for solar, or back to the chosen level
                -3: (5, 0, want),         # the panel's mode: 0 backup with EPS, 2 self-powered
                -4: (6, 0, want),         # backup reserve
                -6: (8, int(unit in ("Elite 100 V2", "Apex 300")), want),   # a Bluetti's grid input current, in amps: setting 2272 on these two, 2214 on the Elite 200
                -7: (8, 0, want),         # the Apex's charging current (2214), kept equal to its input current: see finish
                -8: (9, 0, want),         # the panel's grid charging power, in hundreds of watts
                -9: (10, 0, want),        # the battery level it stops charging at
                -10: (11, want >> 2, want & 3),   # a circuit's group in the outage list: 0 non-priority, 1 nice to have, 2 must have
                -14: (14, want >> 8, want & 255),   # a Bluetti's AC output, DC output, ECO for AC, ECO for DC (0 off, 1 on) or screen timeout (2 to 5)
                -11: (12, 0, want),       # the generator's battery charging power, in hundreds of watts
                -12: (13, 0, want),       # the most the generator can give, in hundreds of watts
                -5: (7, 0, want)}[n]      # a Bluetti's charging speed

    def answer(self, node, msg):
        if not self.cmd or node != self.cmd["node"] or len(msg) != 5: return
        n, status = struct.unpack("<IB", msg)
        if n != self.cmd["id"] & 0xFFFFFFFF: return
        self.cmd["heard"] = True
        if status in self.TEXT: self.finish(*self.TEXT[status])

class Reader:
    """Asks a Bluetti's board for blocks of settings, one at a time. Reading only: the board has no way to change one from this."""
    def __init__(self, link, job, now):
        self.link, self.node, self.todo, self.got, self.refused = link, job["node"], [tuple(b) for b in job["blocks"]], {}, []
        self.next, self.tries, self.id, self.done = now, 0, job["id"], False

    def due(self, now):
        if self.done or now < self.next: return []
        if self.todo and self.tries >= 8: self.refused.append([*self.todo.pop(0), "no answer"]); self.tries = 0
        if not self.todo: self.done = True; return []
        self.tries += 1; self.next = now + 6
        boot = self.link.seen.get(str(self.node), (0, 0))[0]
        return [(self.node, 9, struct.pack("<IHB", boot, *self.todo[0]))]

    def answer(self, node, msg, now):
        if node != self.node or len(msg) < 4 or not self.todo: return
        start, count, ok = struct.unpack("<HBB", msg[:4])
        if (start, count) != self.todo[0] or ok and len(msg) != 4 + 2 * count: return
        if ok: self.got.update({start + i: v for i, v in enumerate(struct.unpack(f"<{count}H", msg[4:]))})
        else: self.refused.append([start, count, "refused by the unit"])
        self.todo.pop(0); self.tries, self.next = 0, now + .3

# A Bluetti's modes, as this page names them: 1 Prioritize Grid (Customized UPS, Custom), 2 Prioritize Solar (PV Priority UPS, Self consumption).
LOWS = {1: 95, 2: 80}   # the unit's own low limit in each mode, if nothing else is known
FLOOR, NET = 90, 5      # the level to use the grid at until one is chosen, and how far below it the unit's own limit sits while the hub watches
def mode_name(unit, mode): return {1: "Prioritize Grid", 2: "Prioritize Solar"}[mode]

def own_low(mode, auto, lo, hi):
    """The low limit the unit itself gets. On the grid it stays nearly full. On solar it's the chosen level, or a bit below it in automatic
    mode: the hub acts first, and the unit's own limit still holds if the hub or the radio fails."""
    return max(10, min(95, hi - 5) if mode == 1 else min(lo - NET if auto else lo, hi - 5))

ROOM = 5   # how far below the chosen high level grid charging stops while there's sun
def held(lo, hi): return max(lo + 5, hi - ROOM)

def chosen(db, node, d):
    """The range chosen on the page: (use the grid at, charge from the grid up to). Until one is chosen the unit's own settings count."""
    row = db.execute("select lo, hi from ranges where node=?", (node,)).fetchone()
    on = db.execute("select enabled from auto where node=?", (node,)).fetchone()
    hi = d.get("hi") if (d.get("hi") or 0) >= 15 else 100
    room = db.execute("select hi from room where node=?", (node,)).fetchone()
    if room and hi == held(min(row[0] if row else FLOOR, room[0] - 5), room[0]): hi = room[0]   # held lower for solar, not chosen
    if row: return min(row[0], hi - 5), hi
    return min(d["lo"] if d.get("md") == 2 and not (on and on[0]) and (d.get("lo") or 0) >= 10 else FLOOR, hi - 5), hi

def unit_want(db, node, n, want):
    """Turns a request for a mode or a range into what the unit should get: its own low limit depends on both, and on automatic mode."""
    if n not in (-1, -2, -15): return want
    try: d = json.loads(db.execute("select data from latest where node=?", (node,)).fetchone()[0])
    except (TypeError, ValueError): return want
    on = db.execute("select enabled from auto where node=?", (node,)).fetchone(); on = bool(on and on[0])
    lo, hi = chosen(db, node, d); real = d["hi"] if (d.get("hi") or 0) >= 15 else hi   # the unit's own high level can be lower for now
    if n == -1: return own_low(want, on, lo, min(hi, real)) << 8 | want
    if n == -15: return own_low(1 if d.get("md") == 1 else 2, on, lo, want & 255) << 8 | want & 255
    return own_low(1 if d.get("md") == 1 else 2, on, want >> 8, want & 255) << 8 | want & 255

class Auto:
    """Automatic mode for a Bluetti: as much solar and as little grid as possible, with the battery kept for outages.
    Solar once it covers everything going out. If it falls short, the battery fills the gap down to the chosen level, and then the grid
    takes over until solar covers it again. After the sun is gone it goes back to the grid, to be full for the night.
    Off unless someone turned it on. It works on 15-minute averages, so a passing cloud or a short load changes nothing.
    An Elite takes no solar at 100%, so while there's sun the grid charges it only to 5% below the chosen high level."""
    SHY = ("Elite 200 V2", "Elite 100 V2")   # measured on the 200; the 100 is taken to be the same. The Apex 300 keeps using solar when full
    WINDOW, REST, BACK, DARK = 15 * 60, 30 * 60, 2, 15   # seconds averaged, seconds between starts, % above the low level to start at, watts that count as no sun

    def __init__(self, db): self.db, self.look = db, float("-inf")

    @classmethod
    def decide(cls, rows, md, rest, lo=FLOOR):
        """rows: (soc, out, dc in, ac in), oldest first. rest: seconds since the last mode change. Returns (new mode or None, why)."""
        if md not in (1, 2): return None, "Paused: the unit is in a mode Grid Keeper doesn't use"
        if not rows: return None, "Waiting for readings"
        soc = rows[-1][0]
        if md == 2 and soc <= lo: return 1, f"Battery reached {lo}%"
        if len(rows) < 12: return None, "Waiting for 15 minutes of readings"
        out, dc, ac = (sum(r[i] for r in rows) / len(rows) for i in (1, 2, 3))
        now = f"Solar {dc:.0f}w, usage {out:.0f}w (15 min average)"
        if md == 2:
            # A full battery takes no DC at all, so only readings below 99% can tell that the sun is gone
            seen = [r[2] for r in rows if r[0] < 99]
            if len(seen) >= 10 and sum(seen) / len(seen) < cls.DARK: return 1, "No sun. " + now
            return None, now
        # The Elite takes no DC at all at 100% , which hides good sun. If the battery held while the grid
        # gave next to nothing, solar carried the load, even though the average DC looks too low.
        carried = soc >= rows[0][0] - 1 and soc >= 98 and ac < out * .1 and dc > out * .7
        if dc < cls.DARK or dc < out * 1.1 and not carried: return None, "Waiting for more sun. " + now
        if soc < lo + cls.BACK: return None, f"Enough sun, waiting for the battery to reach {lo + cls.BACK}%"
        if rest < cls.REST: return None, "Enough sun, waiting a while since the last change"
        return 2, now

    @classmethod
    def sunny(cls, rows):
        """Whether there's any sun, or None if it can't be told: a full Elite shows 0 W in full sun."""
        seen = [r[2] for r in rows if r[0] < 100 or r[2] > 0]
        return sum(seen) / len(seen) >= cls.DARK if len(rows) >= 12 and len(seen) >= 3 else None

    def room(self, node, name, d, t, lo, hi, sun):
        """Moves the level grid charging stops at. sun True: leave room, False: back to the chosen level, None: leave it. Returns whether room is left now."""
        low, now = held(lo, hi), d.get("hi")
        if now not in (low, hi) or low >= hi: return False
        want = {True: low, False: hi, None: now}[sun]
        last = self.db.execute("select max(ts) from commands where node=? and circuit=-15", (node,)).fetchone()[0] or 0
        if want != now and t - last >= self.REST and not self.db.execute("select 1 from commands where status in ('new','sending') and circuit != -13 and ts > ?", (t - 40,)).fetchone():
            if want == low: self.db.execute("replace into room values(?,?)", (node, hi))   # kept before sending, so a lost answer can't be taken for a choice
            self.db.execute("insert into commands(ts, node, circuit, want, name, status, text) values(?,?,-15,?,?,'new','')", (t, node, hi << 8 | want, f"{name} grid charging up to {want}% (automatic)"))
        return now == low

    def grid(self, t):
        """The grid as the Smart Panel sees it: True, False in an outage, None if it can't be told. A Bluetti can't tell:
        in an outage its circuit may get power from the Delta Pro Ultra. Also returns the panel's mode."""
        out = self.db.execute("select 1 from outages where end is null").fetchone()
        for ts, raw in self.db.execute("select ts, data from latest"):
            try: d = json.loads(raw)
            except (TypeError, ValueError): continue
            if isinstance(d, dict) and d.get("panel"):
                if t - ts + d.get("age", 999) > 120 or d.get("gsta", 0) < 0: return False if out else None, None
                return d.get("gv", 0) >= 90 and not out, d.get("mode")
        return False if out else True, None   # no Smart Panel here

    def refilled(self, node, t, hi):
        """After an outage the battery fills up before it's used for solar again: until it's nearly full, or the unit has stopped charging.
        Not every unit goes to 100% on the grid: the Elite 200 tops up from 98%, the Apex 300 stayed at 93% with its low limit at 95%."""
        end = self.db.execute("select max(end) from outages where end > ?", (t - 86400,)).fetchone()[0]
        if not end or (self.db.execute("select max(soc) from history where node=? and ts>=?", (node, end)).fetchone()[0] or 0) >= hi - 3: return True
        count, extra = self.db.execute("select count(*), avg(pin - din - pout) from history where node=? and ts>? and din is not null", (node, t - self.WINDOW)).fetchone()
        return t - end > self.WINDOW and count >= 12 and extra < 30

    def check(self, now, busy_node=None):
        if now - self.look < 60: return
        self.look, t = now, time.time()
        self.tidy(busy_node)
        units, (grid, panel_mode) = [], self.grid(t)
        for node, old in self.db.execute("select node, text from auto where enabled=1 order by node").fetchall():
            row = self.db.execute("select name, ts, data from latest where node=?", (node,)).fetchone()
            try: d = json.loads(row[2])
            except (TypeError, ValueError): d = {}
            units.append((node, old, row, d if isinstance(d, dict) else {}))
        # While the Delta Pro Ultra runs the house, a refill comes out of it: one unit at a time
        filling = {n for n, _, _, d in units if d.get("md") == 1 and d.get("ai", 0) - d.get("ao", 0) > 100} if panel_mode == 2 else set()
        for node, old, row, d in units:
            last = self.db.execute("select max(ts) from commands where node=? and circuit=-1", (node,)).fetchone()[0] or 0
            lo, hi = chosen(self.db, node, d); sun = None
            if node == busy_node: want, why = None, "Paused while the board is updated"
            elif not row or t - row[1] + d.get("age", 999) > 120: want, why = None, "Paused: no fresh readings"
            elif grid is False: want, why = None, "Paused: the grid is down"
            else:
                rows = self.db.execute("select soc, pout, din, pin - din from history where node=? and ts>? and din is not null order by ts", (node, t - self.WINDOW)).fetchall()
                want, why = self.decide(rows, d.get("md"), t - last, lo)
                full = self.refilled(node, t, hi)
                if d.get("md") == 1 and row[0] in self.SHY: sun = False if not full else self.sunny(rows) if grid else None   # after an outage it fills up first
                if want == 2 and grid is None: want, why = None, "Paused: the Smart Panel can't say whether the grid is up"
                elif want == 2 and not full: want, why = None, "Refilling after the outage"
                elif want == 1 and filling and d["soc"] > lo: want, why = None, "Waiting for another battery to refill first"
            with self.db:
                if want and t - last > 120 and not self.db.execute("select 1 from commands where status in ('new','sending') and circuit != -13 and ts > ?", (t - 40,)).fetchone():
                    self.db.execute("insert into commands(ts, node, circuit, want, name, status, text) values(?,?,-1,?,?,'new','')", (t, node, want, f"{row[0]} to {mode_name(row[0], want)} (automatic)"))
                    if want == 1 and panel_mode == 2: filling.add(node)
                elif not want and self.room(node, row[0] if row else "", d, t, lo, hi, sun) and d.get("md") == 1 and grid: why += ". Leaving room for solar"
                if why != old: self.db.execute("update auto set text=? where node=?", (why, node))

    def tidy(self, busy_node):
        """Automatic mode was turned off while room was left for solar, and the unit couldn't be told then: back to the chosen level."""
        t = time.time()
        for node, name, ts, raw in self.db.execute("select l.node, l.name, l.ts, l.data from latest l join room r on r.node = l.node left join auto a on a.node = l.node where coalesce(a.enabled, 0) = 0").fetchall():
            d = json.loads(raw)
            if node == busy_node or t - ts + d.get("age", 999) > 45: continue
            lo, hi = chosen(self.db, node, d)
            with self.db:
                if d.get("hi") == hi: self.db.execute("delete from room where node=?", (node,))
                else: self.room(node, name, d, t, lo, hi, False)

class Guard:
    """Self-powered runs the house from the Delta Pro Ultra, which can give 7,200 W. Goes back to Backup when the house
    uses more than that once, or more than 6,500w in two readings in a row. Always on; does nothing in other modes."""
    MAX, HIGH = 7200, 6500

    def __init__(self, db): self.db, self.high, self.last = db, 0, float("-inf")

    def see(self, node, d, t):
        if d.get("mode") != 2 or d["gv"] < 90 or d["age"] > 20: self.high = 0; return   # without the grid there's nothing to go back to
        self.high = self.high + 1 if d["uw"] > self.HIGH else 0
        if d["uw"] <= self.MAX and self.high < 2 or t - self.last < 45: return
        with self.db:
            if self.db.execute("select 1 from commands where status in ('new','sending') and circuit != -13 and ts > ?", (t - 40,)).fetchone(): return   # tries again with the next reading
            self.db.execute("insert into commands(ts, node, circuit, want, name, status, text) values(?,?,-3,0,?,'new','')", (t, node, f"Delta Pro Ultra to Backup (automatic, house used {d['uw'] / 1000:.1f}kw)"))
        self.last = t
        print(f"guard: house uses {d['uw']} W while self-powered, going back to backup", flush=True)

class Outage:
    """Notices when the grid goes down and keeps every reading from 5 minutes before until 10 minutes after, to look at later.
    It only watches and records; it never switches anything."""
    BEFORE, AFTER = 300, 600

    def __init__(self, db, t=None):
        self.db, self.recent, self.back = db, collections.deque(), None
        t = t or time.time()   # carry on after a restart
        row = db.execute("select id, end from outages where end is null or end > ? order by id desc limit 1", (t - self.AFTER,)).fetchone()
        self.id, self.open, self.until = (row[0], row[1] is None, (row[1] or 0) + self.AFTER) if row else (None, False, 0)

    def see(self, node, d, t):
        if self.id and not self.open and t > self.until: self.id = None
        raw = json.dumps(d)
        # A board that has just started reports 0 V until the panel's first message; gsta is -1 until then
        if d.get("panel") and d["age"] <= 20 and d["gsta"] >= 0:
            if d["gv"] < 90:
                self.back = None
                if not self.open: self.begin(d, t)
            elif self.open:
                self.back = self.back or t
                if t > self.back: self.finish(d)   # two good readings in a row
        self.recent.append((t, node, raw))
        while self.recent[0][0] < t - self.BEFORE: self.recent.popleft()
        if self.id:
            with self.db: self.db.execute("insert into outage_log values(?,?,?,?)", (self.id, t, node, raw))

    def begin(self, d, t):
        self.open = True
        if self.id:   # it came back for a moment and failed again: the same outage
            with self.db: self.db.execute("update outages set end=null, soc1=null where id=?", (self.id,))
        else:
            with self.db:
                self.id = self.db.execute("insert into outages(start, soc0) values(?,?)", (t, d["soc"])).lastrowid
                self.db.executemany("insert into outage_log values(?,?,?,?)", [(self.id, *r) for r in self.recent if r[0] >= t - self.BEFORE])
                self.db.execute("delete from outage_log where outage in (select id from outages where start < ?)", (t - 365 * 86400,)); self.db.execute("delete from outages where start < ?", (t - 365 * 86400,))
        print(f"outage {self.id}: grid down", flush=True)

    def finish(self, d):
        self.open, self.until = False, self.back + self.AFTER
        with self.db: self.db.execute("update outages set end=?, soc1=? where id=?", (self.back, d["soc"], self.id))
        print(f"outage {self.id}: grid back", flush=True); self.back = None

class DpuLimit:
    """The Delta Pro Ultra's own limit for power coming in on its solar ports: request number -13, want = source << 8 | hundreds of watts
    (source 0 gas generator, 1 solar). It goes over the hub's Bluetooth in a separate program, so the radio never waits for it.
    The unit decides what it accepts (1000 to 2700w with nothing connected) and what it really kept is what gets recorded."""
    GAS_MAX, LONGEST, DAY = 15, 100, 86400

    def __init__(self, db, start=None):
        self.db, self.job, self.look = db, None, 0
        self.start = start or self.launch
        old = load("dpu.json", {}); self.read_at = 0 if not old else old["ts"] + self.DAY - time.time() + time.monotonic()

    def launch(self, args):
        out = tempfile.TemporaryFile("w+")
        return subprocess.Popen([sys.executable, str(Path(__file__).with_name("dpu_limit.py")), *args], stdout=out, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL), out

    def check(self, now):
        if self.job: return self.collect(now)
        if now - self.look < .5: return
        self.look = now
        row = self.db.execute("select id, ts, want from commands where status='new' and circuit=-13 order by id limit 1").fetchone()
        if row:
            i, ts, want = row; source, w = want >> 8, (want & 255) * 100
            if not 0 <= time.time() - ts < 10: return self.finish(i, "failed", "Not changed: the request was too old")
            if source not in (0, 1) or source == 0 and w > self.GAS_MAX * 100: return self.finish(i, "failed", "Not changed: over the gas generator's limit")
            with self.db: self.db.execute("update commands set status='sending' where id=?", (i,))
            self.job = (i, source, w, now, *self.start(["set", str(w)]))
        elif now > self.read_at:
            self.read_at = now + 3600; self.job = (None, None, None, now, *self.start(["read"]))

    def finish(self, i, status, text):
        with self.db: self.db.execute("update commands set status=?, text=?, done=? where id=?", (status, text, time.time(), i))
        print(f"dpu limit {i}: {status}, {text}", flush=True)

    def collect(self, now):
        i, source, asked, began, proc, out = self.job
        if proc.poll() is None:
            if now - began < self.LONGEST: return
            proc.kill(); proc.wait()
        self.job = None; out.seek(0)
        try: r = json.loads(out.read().strip().split("\n")[-1])
        except ValueError: r = {"ok": False, "sent": True, "why": "No final answer. Check the limit."}
        finally: out.close()
        w, old = r.get("w"), load("dpu.json", {})
        if w: save("dpu.json", {"w": w, "ts": time.time(), "source": source if i and (r["ok"] or w > 1500) else old.get("source", 0) if w <= 1500 else 1}); self.read_at = now + self.DAY
        else: self.read_at = now + (30 if r.get("sent") else 3600)
        if not i: return
        if r["ok"]: self.finish(i, "done", "Confirmed by the Delta Pro Ultra")
        elif source == 1 and w and 1500 < w < asked: self.finish(i, "done", f"The Delta Pro Ultra lowered it to {w}w, the most it accepts now")
        else: self.finish(i, "unsure" if r.get("sent") and not w else "failed", r["why"])

def run():
    import serial
    link, db = Link(), database()
    while True:
        try:
            with serial.Serial(PORT, 115200, timeout=.02, exclusive=True) as port:
                print("receiver connected", flush=True)
                serve(port, link, db)
        except (serial.SerialException, OSError) as e:
            print("receiver lost:", e, flush=True); time.sleep(3)

def report(up, node, name):
    save("update-status.json", {"node": node, "name": name, "percent": up.percent, "text": up.text, "ok": up.result, "ts": time.time()})

def serve(port, link, db):
    buf, note, look, up, shown = b"", 0, 0, None, None
    names, clock, counted = load("panel.json", {}), {}, None
    switcher, auto, guard, outage, dpu = Switcher(link, db), Auto(db), Guard(db), Outage(db), DpuLimit(db)
    reader, versions = None, Versions(link)
    queue, waiting, last = [], 0, 0  # the receiver takes two messages at a time: one on the air, one ready
    while True:
        now = time.monotonic()
        if now - note > 10:
            note = now; port.write(f"NOTE {len(link.nodes)} known  {time.strftime('%H:%M')}\n".encode())
        if now - look > 1:
            look, job = now, load("update.json", None)
            if job and not up:
                try:
                    up = Updater(link, job["node"], (DIR / "update.bin").read_bytes(), now)
                    print(f"update for node {up.node}: {up.count} pieces", flush=True)
                except (BadImage, OSError) as e: print("update refused:", e, flush=True); (DIR / "update.json").unlink()
            elif up and not job: up, queue = None, []; print("update stopped", flush=True)
            ask = load("read.json", None)
            if ask and not reader and not up: reader = Reader(link, ask, now)
        if up:
            if not queue and not waiting: queue = [(up.node, *m) for m in up.due(now)]
            if (up.percent, up.text) != shown:
                shown = up.percent, up.text; report(up, up.node, link.nodes[str(up.node)]["name"])
                if up.percent % 10 == 0 or up.result is not None: print("update:", up.percent, "%", up.text, flush=True)
            if up.result is not None: (DIR / "update.json").unlink(missing_ok=True); up, queue = None, []
        auto.check(now, up.node if up else None); dpu.check(now)
        queue[:0] = switcher.due(now, up.node if up else None)
        if reader and not up and not switcher.cmd:
            queue += reader.due(now)
            if reader.done:
                save("read-result.json", {"id": reader.id, "got": reader.got, "refused": reader.refused})
                (DIR / "read.json").unlink(missing_ok=True); reader = None
        if not up and not reader and not switcher.cmd and not queue and not waiting: queue += versions.due(now)
        if waiting and now - last > 4: waiting = 0
        while queue and waiting < 2:
            port.write(b"TX " + link.seal(*queue.pop(0)).hex().encode() + b"\n"); waiting += 1; last = now
        buf += port.read(port.in_waiting or 1)
        *lines, buf = buf.split(b"\n")
        for raw in lines:
            w = raw.decode("ascii", "replace").strip().split(" ")
            if w[0] in ("READY", "ERR"): print(*w, flush=True)
            if w[0] == "SENT" or w[:2] in (["ERR", "send"], ["ERR", "length"], ["ERR", "hex"]):
                waiting, last = max(0, waiting - 1), time.monotonic()
                if up and not waiting and not queue: up.sent(last)
            if w[0] != "RX" or len(w) != 4: continue
            try: rssi, snr, pkt = float(w[1]), float(w[2]), bytes.fromhex(w[3])
            except ValueError: continue
            got = link.open(pkt)
            if not got: print(f"ignored packet, {len(pkt)} bytes at {rssi:.0f} dBm", flush=True); continue
            node, kind, msg = got
            if kind == 2 and up and node == up.node: up.status(msg, time.monotonic())
            if kind == 2: versions.heard(node, msg)
            if kind == 5:
                switcher.answer(node, msg)
                if new_names(names, switcher.renamed): save("panel.json", names)
                continue
            if kind == 6:
                if reader: reader.answer(node, msg, time.monotonic())
                continue
            if kind not in (1, 3, 4): continue
            name, setup = link.nodes[str(node)]["name"], link.nodes[str(node)].get("setup")
            queue.insert(0, (node, 1, f"{rssi:.0f}|{name[:20]}".encode("ascii", "replace")))
            if setup and (not up or up.finished):
                if kind == 1 and b'"no unit"' in msg:
                    queue.append((node, 6, f"{setup} {load('ecoflow.json', {})['user_id']}".encode()))
                if b'"need time"' in msg or time.monotonic() - clock.get(node, -9e9) > 600:
                    clock[node] = time.monotonic()
                    queue.append((node, 7, struct.pack("<Ih", int(time.time()), time.localtime().tm_gmtoff // 60)))
            if kind != 1:
                known = names.setdefault(str(node), [[0, 0, ""] for _ in range(12)])
                try:
                    if kind == 4:
                        if panel_names(msg, known): save("panel.json", names)
                        late_names(db, node, known)
                        continue
                    msg = json.dumps(panel(msg, known)).encode()
                except (ValueError, struct.error, IndexError) as e: print(f"{name}: bad panel message ({e})", flush=True); continue
            with db: db.execute("replace into latest values(?,?,?,?,?,?)", (node, name, time.time(), rssi, snr, msg.decode("utf-8", "replace")))
            try: remember(db, node, json.loads(msg), time.time())
            except (ValueError, KeyError, TypeError): pass
            try: outage.see(node, json.loads(msg), time.time())
            except (ValueError, KeyError, TypeError, AttributeError) as e: print("outage log:", e, flush=True)
            if kind == 3:
                try: counted = count_day(db, json.loads(msg), counted, time.time())
                except (ValueError, KeyError, TypeError, sqlite3.Error) as e: print("day totals:", e, flush=True)
            if kind == 3: d = json.loads(msg); guard.see(node, d, time.time()); msg = f"{d['soc']}% use {d['uw']}w grid {d['gw']}w age {d['age']} memory {d['heap']}K".encode()
            print(f"{name}: {msg.decode('utf-8', 'replace')} {rssi:.0f} dBm snr {snr}", flush=True)

def update(node, path):
    if node not in load("nodes.json", {}): sys.exit("Unknown id")
    if load("update.json", None): sys.exit("An update is already running (use stop to cancel it)")
    raw = Path(path).read_bytes()
    try: up = Updater(None, int(node), raw, 0)
    except BadImage as e: sys.exit(f"Refused: {e}")
    print(f"{len(up.packed) // 1000} KB to send, about {up.count * .33 / 60:.0f} minutes with a good signal")
    (DIR / "update.bin").write_bytes(raw)
    began = time.time()
    save("update.json", {"node": int(node)})
    old = None
    while True:
        time.sleep(1)
        s = load("update-status.json", {})
        if s.get("ts", 0) < began: continue
        if (s["percent"], s["text"]) != old: old = s["percent"], s["text"]; print(f"{time.strftime('%H:%M:%S')} {s['percent']:3d}% {s['text']}", flush=True)
        if s["ok"] is not None: sys.exit(0 if s["ok"] else 1)

def read(node, ranges):
    if node not in load("nodes.json", {}) or load("update.json", None): sys.exit("Unknown id, or an update is running")
    blocks = [(a, min(40, hi - a)) for lo, hi in (map(int, r.split(":")) for r in ranges) for a in range(lo, hi, 40)]
    (DIR / "read.json").unlink(missing_ok=True); time.sleep(1.5)
    job = secrets.token_hex(4); save("read.json", {"id": job, "node": int(node), "blocks": blocks})
    end = time.time() + 60 + 50 * len(blocks)
    while time.time() < end:
        time.sleep(.5); r = load("read-result.json", {})
        if r.get("id") == job: print(json.dumps(r)); return
    (DIR / "read.json").unlink(missing_ok=True); sys.exit("No answer")

def add(node, name):
    nodes = load("nodes.json", {})
    if not 1 <= int(node) <= 250 or node in nodes: sys.exit("Use a free id from 1 to 250")
    nodes[node] = {"name": name, "key": secrets.token_hex(16)}
    save("nodes.json", nodes)
    print("KEY", node, nodes[node]["key"])

def setup_panel(node, address):
    nodes = load("nodes.json", {})
    if node not in nodes or len(address) != 17 or "user_id" not in load("ecoflow.json", {}): sys.exit("Unknown id, bad address, or no EcoFlow login yet")
    nodes[node]["setup"] = "ecoflow:" + address.lower()
    save("nodes.json", nodes)
    print("Saved. Now run: sudo systemctl restart power-lora")

def rename(node, name):
    nodes = load("nodes.json", {})
    if node not in nodes or not 1 <= len(name) <= 20 or not name.isascii() or not name.isprintable(): sys.exit("Unknown id, or name isn't 1-20 plain characters")
    nodes[node]["name"] = name
    save("nodes.json", nodes)
    print("Saved. Now run: sudo systemctl restart power-lora")

if __name__ == "__main__":
    if sys.argv[1:2] == ["run"]: run()
    elif sys.argv[1:2] == ["add"] and len(sys.argv) == 4: add(sys.argv[2], sys.argv[3])
    elif sys.argv[1:2] == ["name"] and len(sys.argv) == 4: rename(sys.argv[2], sys.argv[3])
    elif sys.argv[1:2] == ["update"] and len(sys.argv) == 4: update(sys.argv[2], sys.argv[3])
    elif sys.argv[1:2] == ["panel"] and len(sys.argv) == 4: setup_panel(sys.argv[2], sys.argv[3])
    elif sys.argv[1:2] == ["read"] and len(sys.argv) > 3: read(sys.argv[2], sys.argv[3:])
    elif sys.argv[1:2] == ["stop"]: (DIR / "update.json").unlink(missing_ok=True)
    else: sys.exit(__doc__)
