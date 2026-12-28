"""Checks the board's panel reader against the original library, on a recorded session.   test_panel.py <capture.json> <panel_test binary>"""
import json, pathlib, random, subprocess, sys
sys.path[:0] = [str(pathlib.Path.home() / "ef")]
import lora_hub as h
log = [r for r in json.load(open(sys.argv[1])) if r[1] == "pkt" and r[4:6] in ([12, 1], [12, 32])]
def board(lines):
    out = subprocess.run([sys.argv[2]], input="\n".join(lines), capture_output=True, text=True, check=True).stdout.split("\n")
    names = [[0, 0, ""] for _ in range(12)]; data = None
    for l in out:
        if l.startswith("4 "): h.panel_names(bytes.fromhex(l[2:]), names)
        if l.startswith("3 "): data = bytes.fromhex(l[2:])
    return h.panel(data, names)
got = board([f"{r[5]} {r[8]}" for r in log])
from eflib.pb import pd303_pb2 as p
t, s = p.ProtoTime(), p.ProtoPushAndSet()
for r in log:
    if r[5] == 1: t.ParseFromString(bytes.fromhex(r[8]))
    else: s.MergeFromString(bytes.fromhex(r[8]))
hall, back, load = s.load_incre_info.hall1_incre_info, s.backup_incre_info, t.load_info
for i, c in enumerate(got["c"]):
    info, sta = getattr(hall, f"ch{i+1}_info"), getattr(hall, f"ch{i+1}_sta")
    assert (c["name"], c["on"], c["link"], c["amps"]) == (info.ch_name.decode() if isinstance(info.ch_name, bytes) else info.ch_name, sta.load_sta, info.splitphase.link_ch, info.set_amp), (i, c)
    assert abs(c["w"] - load.hall1_watt[i]) <= .5, (i, c)
assert abs(got["uw"] - t.watt_info.all_hall_watt) <= .5 and abs(got["gw"] - t.watt_info.grid_watt) <= .5
assert (got["soc"], got["gv"], got["psta"], got["gsta"], got["left"]) == (back.backup_bat_per, s.master_incre_info.grid_vol, s.power_sta, s.master_incre_info.grid_sta, t.backup_info.backup_discharge_time)
e = back.Energy1_info; assert got["src"][0]["soc"] == e.battery_percentage and got["src"][0]["flags"] & 3 == e.is_enable | e.is_connect << 1
random.seed(1)   # damaged messages must never crash the board (the test program is built with memory checks)
for _ in range(25):
    bad = []
    for r in log:
        b = bytearray.fromhex(r[8]); [b.__setitem__(random.randrange(len(b)), random.randrange(256)) for _ in range(random.randrange(6)) if b]; bad.append(f"99 {bytes(b[:random.randrange(1, len(b) + 1)]).hex()}")
    board(bad)
print("panel tests pass:", len(log), "messages,", sum(1 for c in got["c"] if c["name"]), "names")
from google.protobuf.message import Message
for circuit in range(1, 13):   # the switch message must be byte for byte what the original library sends
    for link in (0, 3, 12):
        for on in (0, 1):
            if link == circuit: continue
            m = p.ProtoPushAndSet()
            for c in (circuit, link):
                if c: x = getattr(m.load_incre_info.hall1_incre_info, f"ch{c}_sta"); x.load_sta = on; x.ctrl_mode = p.RLY_HAND_CTRL_MODE
            mine = subprocess.run([sys.argv[2], str(circuit), str(link), str(on)], capture_output=True, text=True, check=True).stdout
            assert mine == m.SerializeToString(deterministic=True).hex(), (circuit, link, on, mine, m.SerializeToString().hex())
print("switch message tests pass")
for source in (1, 2, 3):
    for on in (0, 1):
        m = p.ProtoPushAndSet(); setattr(m, f"ch{source}_force_charge", on)
        if on: m.smart_backup_mode = 0
        mine = subprocess.run([sys.argv[2], str(source), str(on)], capture_output=True, text=True, check=True).stdout
        assert mine == m.SerializeToString(deterministic=True).hex(), (source, on, mine)
assert got["src"][0]["force"] == back.ch1_info.force_charge_sta and got["src"][0]["ctrl"] == back.ch1_info.ctrl_sta, got["src"][0]
print("charge message tests pass")
for arg, kw in [(-2, {"smart_backup_mode": 2, "eps_mode_info": False}), (-1, {"smart_backup_mode": 0}), (-3, {"eps_mode_info": True})] + [(n, {"backup_reserve_soc": n}) for n in range(10, 51)]:
    m = p.ProtoPushAndSet(**kw); mine = subprocess.run([sys.argv[2], str(arg)], capture_output=True, text=True, check=True).stdout
    assert mine == m.SerializeToString(deterministic=True).hex(), (arg, mine, m.SerializeToString().hex())
assert (got["mode"], got["eps"], got["reserve"], got["cmax"], got["cw"]) == (s.smart_backup_mode, s.eps_mode_info, s.backup_reserve_soc, s.foce_charge_hight, s.charge_watt_power), got
want = [[int(c.load_is_enable), c.load_priority, int(bool(c.load_priority_type))] for c in s.LoadStrategyCfg.hall1_ch_info[-12:]]   # each message repeats the whole list
assert got["prio"] == want and got["mid"] == s.LoadStrategyCfg.mid_priority_ch_discharge_low, (got["prio"], want)
print("priority list tests pass", got["prio"], got["mid"])
print("mode and reserve message tests pass", got["mode"], got["eps"], got["reserve"], got["cmax"], got["cw"])
# A new name must change nothing else: the message is byte for byte what the original library writes for the panel's own entry with another name
whole = p.ProtoPushAndSet(); whole.load_incre_info.CopyFrom(s.load_incre_info); text = "New name 12"
full = whole.SerializeToString().hex()
for n in range(1, 13):
    m = p.ProtoPushAndSet(); x = getattr(m.load_incre_info.hall1_incre_info, f"ch{n}_info"); x.CopyFrom(getattr(hall, f"ch{n}_info"))
    for f in ("load_rly_cnt", "history_ch_watt_max", "load_sta", "ctrl_mode"): x.ClearField(f)
    x.ch_name = text.encode() if isinstance(x.ch_name, bytes) else text
    mine = subprocess.run([sys.argv[2], "name", str(n), text, full], capture_output=True, text=True, check=True).stdout
    assert mine == m.SerializeToString(deterministic=True).hex() + f" {text} 1 1", (n, mine, m.SerializeToString().hex())
for bad in ("", " a", "a ", "x" * 31, "caf\u00e9", "a\nb"): assert subprocess.run([sys.argv[2], "name", "11", bad, full], capture_output=True, text=True).stdout == "refused", bad
assert subprocess.run([sys.argv[2], "name", "11", text, "00"], capture_output=True, text=True).stdout == "refused", "nothing heard from the panel yet"
# the panel cuts its list anywhere, even inside a circuit: with only part of the messages, a rename is either refused or complete
raw, right, no, yes = [r[8] for r in log if r[5] == 32], {}, 0, 0
for n in range(1, 13): right[n] = subprocess.run([sys.argv[2], "name", str(n), text, *raw], capture_output=True, text=True, check=True).stdout; assert right[n].endswith(f" {text} 1 1"), n
for a in range(len(raw)):
    for b in range(a + 1, len(raw) + 1):
        for n in range(1, 13):
            r = subprocess.run([sys.argv[2], "name", str(n), text, *raw[a:b]], capture_output=True, text=True, check=True).stdout
            assert r in ("refused", right[n]), (a, b, n, r); no += r == "refused"; yes += r != "refused"
assert no and yes; print("pieces of the list:", no, "refused,", yes, "complete")
print("rename message tests pass")
