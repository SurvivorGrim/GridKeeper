"""Guided setup for Grid Keeper. Run it on the Pi:  ~/pw/bin/python ~/lora/setup.py
Asks simple questions, puts the software on each radio board, and pairs it with its unit. Safe to run again at any time."""
import asyncio, getpass, json, os, re, secrets, subprocess, sys, time
from pathlib import Path
import dash, ecoflow_login
from lora_hub import load, save

HERE = Path(__file__).resolve().parent
FW = HERE / "fw"
USB = {(0x10C4, 0xEA60), (0x1A86, 0x55D4), (0x1A86, 0x7523)}   # the USB chips on these boards
BLUETTI = {"EL200": "Elite 200 V2", "EL100": "Elite 100 V2", "AP300": "Apex 300", "EL10": "Elite 10"}   # how each one's Bluetooth name starts; the page goes by the names on the right
MAKER_BLUETTI, MAKER_ECOFLOW = 0x0F06, 0xB5B5
PANEL = "Smart Panel"

class Stop(Exception): pass

def say(*a): print(*a, flush=True)
def title(t): say(f"\n=== {t} ===")
def ask(q, default=""):
    a = input(f"{q}{f' [{default}]' if default else ''}: ").strip()
    return a or default
def yes(q, default=True): return ask(q + " (y/n)", "y" if default else "n").lower().startswith("y")
def pick(q, options):
    """options: list of words. Returns the index."""
    for i, o in enumerate(options, 1): say(f"  {i}. {o}")
    while True:
        a = ask(q)
        if a.isdigit() and 1 <= int(a) <= len(options): return int(a) - 1
        say("Type one of the numbers.")

def service(what, name="power-lora"): subprocess.run(["sudo", "systemctl", what, name], check=False)

# ---- boards on USB
def ports():
    from serial.tools import list_ports
    return [p.device for p in list_ports.comports() if (p.vid, p.pid) in USB]

def one_board():
    while True:
        p = ports()
        if len(p) == 1: return p[0]
        say("No board found. Check the cable: many USB cables only charge and carry no data." if not p else "More than one board is plugged in. Leave only the one you're setting up.")
        if not yes("Look again?"): raise Stop("Stopped. Nothing was changed.")

def esptool(port, *args):
    r = subprocess.run([sys.executable, "-m", "esptool", "--port", port, *args], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr

def chip(port):
    code, out = esptool(port, "chip_id")
    if code: raise Stop("The board didn't answer. Unplug it, plug it in again and retry. Last line: " + (out.strip().splitlines() or ["none"])[-1])
    return "esp32s3" if "ESP32-S3" in out else "esp32"

def flash(port, env):
    d = FW / env; boot = "0x0" if env == "node" else "0x1000"
    say("Putting the software on the board. About a minute; don't unplug it.")
    code, out = esptool(port, "--baud", "460800", "write_flash", boot, str(d / "bootloader.bin"), "0x8000", str(d / "partitions.bin"), "0xe000", str(d / "boot_app0.bin"), "0x10000", str(d / "firmware.bin"))
    if code: raise Stop("That didn't work: " + (out.strip().splitlines() or ["no reason given"])[-1])
    say("Software installed.")

def tell(port, lines, wait=20):
    """Sends lines to the board, waiting for OK after each. lines: [(text, expected answer)]. Never shows the text: it may be a key."""
    import serial
    with serial.Serial(port, 115200, timeout=1) as s:
        for text, want in lines:
            time.sleep(3); s.reset_input_buffer(); s.write((text + "\n").encode()); end = time.time() + wait
            while True:
                l = s.readline().decode("ascii", "replace").strip()
                if l.startswith(want): break
                if l.startswith("ERR") or time.time() > end: raise Stop("The board didn't accept its settings" + (f" ({l})" if l.startswith("ERR") else "") + ". Try again.")

def receiver():
    title("The receiver board")
    say("This board stays plugged into the Pi and listens to all the others.\nPut its ANTENNA on first (without one it can be damaged). Then plug it into the Pi, with no other board plugged in.")
    ask("Press Enter when it's in"); port = one_board()
    if chip(port) != "esp32": raise Stop("This is a Heltec V3. The receiver should be a LilyGO T-Beam v1.1 or LoRa32 V2.1.")
    service("stop"); flash(port, "tbhub"); service("start")
    save("setup.json", {**load("setup.json", {}), "receiver": True}); say("The receiver is ready.")

# ---- finding units over Bluetooth
def kind(name, makers):
    if MAKER_BLUETTI in makers or name.upper().startswith(tuple(BLUETTI)):
        return next((v for k, v in BLUETTI.items() if name.upper().startswith(k)), "a Bluetti this program doesn't know")
    if MAKER_ECOFLOW in makers: return "EcoFlow"

async def scan(secs=15):
    from bleak import BleakScanner
    found = await BleakScanner.discover(secs, return_adv=True)
    return sorted(((a.rssi, d.address, a.local_name or "", kind(a.local_name or "", a.manufacturer_data)) for d, a in found.values() if kind(a.local_name or "", a.manufacturer_data)), reverse=True)

def address(which):
    """The Bluetooth address of a unit: chosen from what's nearby, or typed."""
    while True:
        say("Looking for units over Bluetooth. Close the vendor's app on every phone first: a unit that's talking to an app stays hidden.")
        try: seen = [x for x in asyncio.run(scan()) if (x[3] == "EcoFlow") == (which == "EcoFlow")]
        except Exception as e: say(f"Bluetooth isn't working on this Pi ({type(e).__name__})."); seen = []
        i = pick("Which one", [f"{n or 'no name'}  {a}  ({k}, signal {r})" for r, a, n, k in seen] + ["Look again (move the Pi closer if it isn't listed)", "Type the address myself", "Stop"])
        if i < len(seen): return seen[i][1], seen[i][3]
        if i == len(seen) + 1:
            a = ask("Address, like AA:BB:CC:DD:EE:FF").upper()
            if re.fullmatch(r"([0-9A-F]{2}:){5}[0-9A-F]{2}", a): return a, None
            say("That isn't an address.")
        if i == len(seen) + 2: raise Stop("Stopped. Nothing was changed.")

def register(name, setup=None):
    """A new key for a new unit, or for a new board at a unit that's already there. Call with power-lora stopped."""
    nodes, seen = load("nodes.json", {}), load("seen.json", {})
    same = [i for i, n in nodes.items() if n["name"] == name]
    if same and yes(f"{name} is already set up. Is this a replacement board for it?"): i = same[0]
    else: i = next(str(k) for k in range(1, 251) if str(k) not in nodes)
    before = nodes.get(i), seen.get(i)
    nodes[i] = {"name": name, "key": secrets.token_hex(16), **({"setup": setup} if setup else {})}
    seen.pop(i, None)   # a new board counts from the start again
    save("nodes.json", nodes); save("seen.json", seen)
    return i, nodes[i]["key"], before

def undo(i, before):
    for f, old in zip(("nodes.json", "seen.json"), before):
        d = load(f, {}); d.pop(i, None)
        if old: d[i] = old
        save(f, d)

def eco_login():
    if "user_id" in load("ecoflow.json", {}): return
    say("\nEcoFlow units only talk to their owner, so Grid Keeper needs your account's ID number, once.\nYour email and password go only to EcoFlow and are not saved.")
    if subprocess.run([sys.executable, str(HERE / "ecoflow_login.py")]).returncode: raise Stop("No EcoFlow login yet. Try again when you have it.")

def add_unit():
    title("Add a unit")
    panel = pick("What is it", ["A Bluetti battery", "An EcoFlow Smart Home Panel 2"]) == 1
    if panel: eco_login()
    addr, name = address("EcoFlow" if panel else "Bluetti")
    if panel:
        name = PANEL
        if not yes("Sure that's the panel, not the battery? The Delta Pro Ultra's name usually starts with EF-YJ, the panel's doesn't"): raise Stop("Nothing was changed.")
    elif name not in BLUETTI.values():
        names = list(BLUETTI.values()); say("Which model is it?"); name = names[pick("Model", names)]
    say(f"\nNow its radio board: a {'LilyGO T-Beam v1.1 or LoRa32 V2.1' if panel else 'Heltec WiFi LoRa 32 V3'}.\nANTENNA on first. Then UNPLUG the receiver from the Pi, and plug this board in instead.")
    ask("Press Enter when it's in"); service("stop")
    try:
        port = one_board(); want = "esp32" if panel else "esp32s3"
        if chip(port) != want: raise Stop("That's the wrong kind of board for this unit.")
        flash(port, "tbnode" if panel else "node")
        i, key, before = register(name, "ecoflow:" + addr.lower() if panel else None)
        try: tell(port, [(f"KEY {i} {key}", f"OK node {i}")] + ([] if panel else [("UNIT " + addr, "OK unit")]))
        except BaseException: undo(i, before); raise
        say(f"\nDone. Unplug this board and put it next to the {name}, powered by any USB port that stays on. Then plug the receiver back into the Pi.")
        ask("Press Enter when the receiver is back in")
    finally: service("start")
    where(i, name, panel)

# ---- how the house is wired
def where(i, name, panel):
    l = load("layout.json", {}); 
    if not panel:
        c = ask(f"Which Smart Panel circuit (1-12) charges the {name}? Enter if none or no panel")
        l.setdefault("feeds", {}).pop(i, None)
        if c.isdigit() and 1 <= int(c) <= 12: l["feeds"][i] = int(c)
        p = ask(f"What does the {name} power, in a word or two? Enter to skip")[:30]
        l.setdefault("powers", {}).pop(i, None)
        if p: l["powers"][i] = p
        say("\nSafety: turning off an output that powers a radio board, this Pi or your router would cut Grid Keeper off, and you couldn't turn it back on from the page. Those outputs get locked.")
        own = [k for k, w in (("ac", "AC outlets"), ("dc", "DC or USB ports")) if yes(f"Do the {name}'s {w} power a radio board, the Pi or the router?", False)]
        l.setdefault("board", {}).pop(i, None)
        if own: l["board"][i] = own
    save("layout.json", l)

def wiring():
    title("What feeds what")
    n = load("nodes.json", {})
    for i, x in n.items():
        if "setup" not in x: where(i, x["name"], False)
    if not n: say("Add a unit first.")

def dpu():
    title("Delta Pro Ultra input limit")
    say("Lets the page limit how much a generator or solar panels on its DC ports may put in. The Pi has to be within Bluetooth range of it.")
    eco_login(); a, _ = address("EcoFlow"); save("config.json", {**load("config.json", {}), "dpu": a}); service("restart"); say("Saved.")

def password(): title("Page password"); dash.set_password()

def check():
    title("Check")
    n = load("nodes.json", {})
    for s in ("power-lora", "power-dash"):
        up = subprocess.run(["systemctl", "is-active", s], capture_output=True, text=True).stdout.strip() == "active"
        say(f"  {'ok  ' if up else 'NOT '} {s} {'is running' if up else 'running. See why: journalctl -u ' + s + ' -n 30'}")
    say(f"  {'ok  ' if (dash.DIR / 'password.json').exists() else 'NOT '} page password set")
    say(f"  {'ok  ' if Path('/dev/power-lora').exists() else 'NOT '} receiver plugged in")
    try: rows = {str(r[0]): (r[1], json.loads(r[2])) for r in dash.query("select node, ts, data from latest")}
    except Exception: rows = {}
    for i, x in n.items():
        ts, d = rows.get(i, (0, {})); fresh = time.time() - ts < 120
        say(f"  {'ok  ' if fresh and d.get('soc') is not None else 'NOT '} {x['name']}: " + (f"battery {d['soc']:.0f}%" if fresh and d.get("soc") is not None else "its board is heard, but it isn't reading the unit yet" if fresh else "nothing heard yet (a new board can take two minutes)"))
    say(f"\nYour page: https://{dash.own_ip()}:{dash.PORT}\nThe browser will warn about the certificate, because the Pi made its own. That's expected on your own network.")

MENU = [("Set up the receiver board", receiver), ("Add a battery or Smart Panel", add_unit), ("Delta Pro Ultra input limit (optional)", dpu), ("What feeds what", wiring), ("Page password", password), ("Check everything", check)]

def attempt(f):
    try: f(); return True
    except Stop as e: say(f"\n{e}")
    except SystemExit as e: say(f"\n{e}")
    return False

def main():
    if not sys.stdin.isatty() and not os.environ.get("GK_TEST"): sys.exit("Run this in a terminal")
    say("Grid Keeper setup. You can stop with Ctrl-C and run it again later; what's done stays done.")
    if not (dash.DIR / "password.json").exists(): attempt(password)
    if not load("setup.json", {}).get("receiver") and not load("nodes.json", {}): attempt(receiver)
    while not load("nodes.json", {}):
        if not yes("\nAdd your first unit now?"): break
        attempt(add_unit)
    while True:
        say(""); i = pick("What next", [m[0] for m in MENU] + ["Finish"])
        if i == len(MENU): return attempt(check)
        attempt(MENU[i][1])

if __name__ == "__main__":
    try: main()
    except (KeyboardInterrupt, EOFError): say("\nStopped. Run it again any time.")
