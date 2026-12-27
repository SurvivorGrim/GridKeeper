"""The Delta Pro Ultra's limit for power coming in on its solar ports (gas generator or solar), over the hub's own Bluetooth.

  dpu_limit.py read          show the limit now
  dpu_limit.py set <watts>   change it, then read it back

Prints one line of JSON. The only setting it can change is this one: every other message that isn't login, time or
"send me your readings" is refused. The unit's Bluetooth address is in ~/.power-hub/config.json: {"dpu": "AA:BB:..."} Protocol library: eflib from github.com/rabits/ha-ef-ble, kept in ~/ef.
"""
import asyncio, json, os, pathlib, sys
LOW, HIGH, STEP = 500, 5600, 100   # 5600 = high voltage port 4000 + low voltage port 1600

def answer(**k): print(json.dumps(k), flush=True); sys.exit(0 if k.get("ok") else 1)

def allowed(p, payload):
    """payload: the one settings message this run may send, or None."""
    if (p.dst, p.cmd_set, p.cmd_id) == (0x02, 0xFE, 0x11): return payload is not None and bytes(p.payload) == payload
    return (p.dst, p.cmd_set, p.cmd_id) == (2, 2, 0x67) or p.dst == 0x35 or (p.cmd_set, p.cmd_id) in ((1, 0x52), (1, 0x53), (1, 0x55))

async def main(want):
    sys.path.insert(0, str(pathlib.Path.home() / "ef"))
    from bleak import BleakScanner
    from eflib.devices import dpu
    from eflib.pb import yj751_sys_pb2 as y
    data = pathlib.Path(os.environ.get("POWERHUB_DATA", pathlib.Path.home() / ".power-hub"))
    try: ADDR = json.loads((data / "config.json").read_text())["dpu"].upper()
    except (OSError, ValueError, KeyError): return dict(ok=False, why="The Delta Pro Ultra's Bluetooth address isn't set in config.json.")
    user, found, key = json.loads((data / "ecoflow.json").read_text())["user_id"], {}, dpu.Device.MANUFACTURER_KEY
    def cb(d, a):
        if d.address == ADDR and key in a.manufacturer_data: found["x"] = (d, a)
    async with BleakScanner(cb):
        for _ in range(50):
            if found: break
            await asyncio.sleep(.5)
    if not found: return dict(ok=False, why="The Delta Pro Ultra wasn't heard. The EcoFlow app may be connected to it.")
    d, a = found["x"]; dev = dpu.Device(d, a, a.manufacturer_data[key][1:17].decode())
    payload = None if want is None else y.ConfigWrite(cfg_oil_max_charge_power=want).SerializeToString()
    real, now, sent = dev.send_packet, {}, False
    async def guarded(p, *x, **k):
        if allowed(p, payload): return await real(p, *x, **k)
    dev.send_packet = guarded
    def got(p):
        if (p.src, p.cmd_set, p.cmd_id) != (2, 0xFE, 0x15): return
        m = y.DisplayPropertyUpload()
        try: m.ParseFromString(p.payload)
        except Exception: return
        if m.HasField("oil_max_charge_power"): now["w"] = m.oil_max_charge_power; now["n"] = now.get("n", 0) + 1
    dev.on_packet_parsed(got)
    async def until(test, secs):
        for _ in range(secs * 5):
            if test(): return True
            await asyncio.sleep(.2)
        return test()
    before = None
    try:
        await dev.connect(user, max_attempts=2)
        await asyncio.wait_for(dev.wait_until_authenticated_or_error(), 30)
        if not await until(lambda: "w" in now, 25): return dict(ok=False, why="Connected, but it didn't report the limit. Nothing was changed.")
        before = now["w"]
        if want is None or before == want: return dict(ok=True, w=before, before=before)
        for _ in range(2):
            sent = True
            await dev._send_module_command(dst=0x02, cmd_func=0xFE, cmd_id=0x11, message=y.ConfigWrite(cfg_oil_max_charge_power=want))
            if await until(lambda: now["w"] == want, 10): return dict(ok=True, w=want, before=before)
        return dict(ok=False, w=now["w"], before=before, why=f"It kept its limit at {now['w']}w.")
    except Exception as e:
        return dict(ok=False, sent=sent, before=before, why=f"Bluetooth problem ({type(e).__name__}). " + ("Check the limit." if sent else "Nothing was changed."))
    finally:
        try: await asyncio.wait_for(dev.disconnect(), 5)
        except Exception: pass

if __name__ == "__main__":
    a = sys.argv[1:]
    if a == ["read"]: want = None
    elif len(a) == 2 and a[0] == "set" and a[1].isdigit() and LOW <= int(a[1]) <= HIGH and int(a[1]) % STEP == 0: want = int(a[1])
    else: sys.exit(__doc__)
    answer(**asyncio.run(main(want)))
