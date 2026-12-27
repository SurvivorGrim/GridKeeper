"""Reading a Bluetti's settings by number: the hub's side."""
import os, struct, tempfile
os.environ["POWERHUB_DATA"] = tempfile.mkdtemp()
import lora_hub as h
class L: seen = {"3": (7, 1)}
def new(*b): return h.Reader(L, {"id": "x", "node": 3, "blocks": b}, 0)
r = new((2207, 2), (2300, 1), (2400, 1))
assert r.due(0) == [(3, 9, struct.pack("<IHB", 7, 2207, 2))] and r.due(1) == [] and len(r.due(6)) == 1
ok = struct.pack("<HBB2H", 2207, 2, 1, 9, 65535)
r.answer(4, ok, 7); r.answer(3, ok[:-1], 7); r.answer(3, struct.pack("<HBB", 2208, 2, 0), 7); r.answer(3, b"", 7); assert not r.got and len(r.todo) == 3
r.answer(3, ok, 7); assert r.got == {2207: 9, 2208: 65535}
r.answer(3, ok, 7); assert len(r.todo) == 2, "a repeated answer changes nothing"
r.due(8); r.answer(3, struct.pack("<HBB", 2300, 1, 0), 9); assert r.refused == [[2300, 1, "refused by the unit"]]
t = 10
while not r.done and t < 500: r.due(t); t += 1
assert r.done and r.refused[1] == [2400, 1, "no answer"]
print("read tests pass")
