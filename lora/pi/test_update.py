"""Runs the updater against a pretend node: lost packets, restarts, lost replies, failed installs."""
import hashlib, os, random, struct, tempfile, zlib
os.environ["POWERHUB_DATA"] = tempfile.mkdtemp()
import lora_hub as h
h.save("nodes.json", {"1": {"name": "t", "key": "00" * 16}})
def image(size=60000, mark=b"POWERNODE:x"):
    b = bytearray(random.randbytes(size)); b[0], b[12], b[23] = 0xE9, 9, 1; b[100:100 + len(mark)] = mark
    return bytes(b) + hashlib.sha256(b).digest()
class Node:
    def __init__(s, loss, outcome="good", chip=9): s.loss, s.outcome, s.chip, s.boot, s.run, s.flash, s.img, s.trial, s.st = loss, outcome, chip, 5, b"oldv", {}, None, 0, 0; s.job = None
    def restart(s): s.boot += 1; s.st = 0; s.job = None
    def take(s, kind, m):
        if kind == 2:
            boot, n, raw = struct.unpack("<III", m[:12])
            if boot == s.boot and m[12:16] != s.run:
                if s.img != m[12:]: s.flash, s.img = {}, m[12:]
                s.job, s.n, s.raw, s.st = m[12:], n, raw, 1
        if kind == 3 and s.st == 1: s.flash[struct.unpack("<H", m[:2])[0]] = m[2:]
        if kind == 3: return None
        if kind == 5 and s.st == 1:
            out = zlib.decompress(b"".join(s.flash[i] for i in range(len(s.flash)))); assert len(out) == s.raw and out[-32:] == s.job
            if s.outcome == "good": s.run, s.trial = s.job[:4], 3
            s.restart(); return None
        s.trial = max(0, s.trial - 1)
        c = -(-s.n // 168) if s.st else 0; miss = [i for i in range(c) if i not in s.flash]; base = miss[0] if miss else c
        bits = bytearray(32)
        for i in range(256):
            if base + i >= c or base + i in s.flash: bits[i // 8] |= 1 << i % 8
        return struct.pack("<4s4sBBBBHH", (s.job or bytes(4))[:4], s.run, s.st, 0, s.trial > 0, s.chip, base, len(miss)) + bytes(bits)
def go(node, img, restart_at=None):
    link = h.Link(); link.seen["1"] = (node.boot if restart_at is None else 1, 0)
    up, t, sent = h.Updater(link, 1, img, 0), 0.0, 0
    while up.result is None and t < 20000:
        for kind, m in up.due(t):
            t += .26; sent += 1
            if sent == restart_at: node.restart()
            if random.random() < node.loss: continue
            r = node.take(kind, m)
            if r and random.random() >= node.loss: up.sent(t); link.seen["1"] = (node.boot, 0); up.status(r, t); break
        else:
            if up.next == float("inf"): up.sent(t)
        t += .02
    return up, t
random.seed(4)
for loss in (0, .1, .4):
    for restart in (None, 150):
        img = image(); up, t = go(Node(loss), img, restart); assert up.result is True, (loss, restart, up.text)
        print(f"loss {loss:.0%} restart {restart}: {t:.0f} s for {up.count} pieces")
up, _ = go(Node(.1, "bad"), image()); assert up.result is False and "old version" in up.text
up, _ = go(Node(0, chip=0), image()); assert up.result is False and "different board" in up.text
up, t = go(Node(1), image()); assert up.result is False and t > 1700
for bad in (image(mark=b""), image()[:-1], b"", image()[1:]):
    try: h.Updater(None, 1, bad, 0); assert False
    except h.BadImage: pass
link = h.Link(); up = h.Updater(link, 1, image(), 0); n = Node(0)   # other boards' traffic must not delay an update
up.due(0); up.sent(1); up.status(n.take(2, struct.pack("<III", 5, len(up.packed), len(up.raw)) + up.digest), 2); before = up.next
for t in range(20): up.sent(2 + t / 10)
assert up.next == before and len(up.due(before)) == 17
print("update tests pass")
