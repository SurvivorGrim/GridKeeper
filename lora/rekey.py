"""Give the board on USB a new LoRa key. Never shows a key; safe to run again.  rekey.py <port> [expected id]"""
import json, os, re, shlex, subprocess, sys, time
from pathlib import Path
import serial
HUB = shlex.split(os.environ.get("GK_HUB", "ssh -o BatchMode=yes power-hub python3 -"))
CODE = (Path(__file__).parent / "hub_rekey.py").read_text()
def hub(*a):
    r = subprocess.run([*HUB, *map(str, a)], input=CODE, capture_output=True, text=True)
    if r.returncode: sys.exit("Hub: " + (r.stderr.strip().splitlines() or ["failed"])[-1])
    return r.stdout.strip()
def wait(s, pattern, secs):
    end = time.time() + secs
    while time.time() < end:
        m = re.search(pattern, s.readline().decode("ascii", "replace"))
        if m: return m
def restart(s):
    try: s.dtr = False; s.rts = True; time.sleep(.15); s.reset_input_buffer(); s.rts = False
    except OSError: pass
    return wait(s, r"READY node (\d+)", 12)
s = serial.Serial(sys.argv[1], 115200, timeout=.5)
m = restart(s)
if not m: sys.exit("The board didn't say which one it is. Nothing changed.")
node = m[1]
if len(sys.argv) > 2 and sys.argv[2] != node: sys.exit(f"This is board {node}, not {sys.argv[2]}. Nothing changed.")
new = json.loads(hub("stage", node))
print(f"Board {node}: {new['name']}", flush=True)
s.write(f"KEY {node} {new['key']}\n".encode())
if not wait(s, rf"OK node {node}\b", 6): sys.exit("The board didn't confirm. Run this again; the new key is kept on the hub.")
print("New key saved on the board", flush=True)
since = hub("commit", node)
print("Hub switched to the new key", flush=True)
if not restart(s): print("The board didn't report its restart", flush=True)
if hub("heard", node, since) != "yes": sys.exit("NOT CONFIRMED: no radio message with the new key yet")
print("WORKS: the hub hears it with the new key", flush=True)
