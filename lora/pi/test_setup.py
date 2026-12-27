"""The guided setup with a pretend board, pretend Bluetooth and typed-in answers. Needs pyserial."""
import os, pty, tempfile, threading, json, builtins, re
d = tempfile.mkdtemp(); os.environ["POWERHUB_DATA"] = d
import setup
setup.time.sleep = lambda s: None
from lora_hub import load, save
got, calls, said = [], [], []
def board(refuse=False):
    """A board on a pretend USB port that answers like the real one."""
    m, s = pty.openpty(); import tty; tty.setraw(s); tty.setraw(m)
    def run():
        b = b""
        while True:
            try: b += os.read(m, 200)
            except OSError: return
            while b"\n" in b:
                l, b = b.split(b"\n", 1); l = l.decode(); got.append(l)
                os.write(m, (b"ERR hex\n" if refuse else b"bluetooth: noise\nOK node %d\n" % int(l.split()[1]) if l.startswith("KEY") else b"OK unit, restarting\n"))
    threading.Thread(target=run, daemon=True).start(); return os.ttyname(s)
def answers(*a):
    it = iter(a); builtins.input = lambda q="": (said.append(q), next(it))[1]
setup.say = lambda *a: said.append(" ".join(map(str, a)))
setup.service = lambda what, name="power-lora": calls.append(what)
setup.flash = lambda port, env: calls.append("flash " + env)
chip = ["esp32s3"]; setup.chip = lambda port: chip[0]
async def near(secs=15): return [(-40, "AA:BB:CC:DD:EE:01", "EL200V2123", "Elite 200 V2"), (-50, "AA:BB:CC:DD:EE:02", "EF-XX", "EcoFlow")]
setup.scan = near

assert setup.kind("EL10123", {}) == "Elite 10" and setup.kind("EL100V2", {}) == "Elite 100 V2" and setup.kind("AP300", {setup.MAKER_BLUETTI: b""}) == "Apex 300"
assert setup.kind("", {setup.MAKER_ECOFLOW: b""}) == "EcoFlow" and setup.kind("TV", {1: b""}) is None and "know" in setup.kind("ZZ9", {setup.MAKER_BLUETTI: b""})

# a battery: found, flashed, given its key and address; its AC powers the router
p = board(); setup.one_board = lambda: p
answers("1", "1", "", "", "5", "Office", "y", "n"); assert setup.attempt(setup.add_unit), said[-3:]
n = load("nodes.json", {}); assert n["1"]["name"] == "Elite 200 V2" and re.fullmatch("[0-9a-f]{32}", n["1"]["key"]) and got == [f"KEY 1 {n['1']['key']}", "UNIT AA:BB:CC:DD:EE:01"], got
assert load("layout.json", {}) == {"feeds": {"1": 5}, "powers": {"1": "Office"}, "board": {"1": ["ac"]}} and calls == ["stop", "flash node", "start"]
assert not any(n["1"]["key"] in s for s in said)   # a key is never shown

# a replacement board for it: same number, new key, counting from the start
save("seen.json", {"1": [90, 5]}); old = n["1"]["key"]; got.clear()
answers("1", "1", "", "y", "", "", "", "n", "n"); assert setup.attempt(setup.add_unit)
n = load("nodes.json", {}); assert list(n) == ["1"] and n["1"]["key"] != old and load("seen.json", {}) == {}

# a board that refuses leaves everything as it was, and the radio service comes back
save("seen.json", {"1": [3, 4]}); keep = load("nodes.json", {}); bad = board(True); setup.one_board = lambda: bad; calls.clear()
answers("1", "1", "", "y"); assert not setup.attempt(setup.add_unit) and load("nodes.json", {}) == keep and load("seen.json", {}) == {"1": [3, 4]} and calls[-1] == "start"

# the wrong kind of board is refused before anything is written to it
chip[0] = "esp32"; calls.clear(); answers("1", "1", ""); assert not setup.attempt(setup.add_unit) and calls == ["stop", "start"]

# the panel: needs the EcoFlow login; its address goes over the radio, not USB
save("ecoflow.json", {"user_id": "1"}); setup.one_board = lambda: p; got.clear(); calls.clear()
answers("2", "1", "y", "", ""); assert setup.attempt(setup.add_unit), said[-3:]
n = load("nodes.json", {}); assert n["2"]["name"] == "Smart Panel" and n["2"]["setup"] == "ecoflow:aa:bb:cc:dd:ee:02" and len(got) == 1 and "flash tbnode" in calls

chip[0] = "esp32s3"; answers(""); assert not setup.attempt(setup.receiver)   # a Heltec can't be the receiver
chip[0] = "esp32"; answers(""); assert setup.attempt(setup.receiver) and "flash tbhub" in calls and load("setup.json", {})["receiver"]
answers("1"); assert setup.attempt(setup.dpu) and load("config.json", {}) == {"dpu": "AA:BB:CC:DD:EE:02"}
assert setup.attempt(setup.check)
print("setup tests pass")
