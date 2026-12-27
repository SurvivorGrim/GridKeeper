import os, struct, tempfile
os.environ["POWERHUB_DATA"] = tempfile.mkdtemp()
import lora_hub as h
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
h.save("nodes.json", {"1": {"name": "t", "key": "00" * 16}, "2": {"name": "u", "key": "11" * 16}})
def pkt(node, boot, ctr, key, kind=1, msg=b"hi"):
    p = struct.pack("<BBBBII", 0xB7, 1, node, kind, boot, ctr); return p + AESGCM(key).encrypt(p, msg, p)
l = h.Link(); K = bytes(16)
good = pkt(1, 1, 1, K)
assert l.open(good) == (1, 1, b"hi")
assert l.open(good) is None, "replay"
assert l.open(pkt(1, 1, 2, b"x" * 16)) is None, "wrong key"
bad = bytearray(pkt(1, 1, 3, K)); bad[2] = 2; assert l.open(bytes(bad)) is None, "node swapped"
bad = bytearray(pkt(1, 1, 3, K)); bad[13] ^= 1; assert l.open(bytes(bad)) is None, "tampered"
assert l.open(pkt(1, 2, 1, K)) and l.open(pkt(1, 1, 99, K)) is None, "old boot"
assert l.open(pkt(9, 1, 1, K)) is None and l.open(b"") is None and l.open(b"\xb7" * 40) is None
assert l.open(pkt(1, 3, 1, K, kind=0x81)) is None, "reflected hub message"
s = l.seal(1, 1, b"-50"); assert AESGCM(K).decrypt(s[:12], s[12:], s[:12]) == b"-50" and s[3] == 0x81
l2 = h.Link(); assert l2.boot == l.boot + 1 and l2.open(pkt(1, 2, 1, K)) is None, "replay after restart"
assert oct(os.stat(h.DIR / "nodes.json").st_mode)[-3:] == "600"
print("link tests pass")
