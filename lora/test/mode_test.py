"""The Bluetti write messages, and that nothing else can be written.   mode_test.py <mode_test binary>"""
import struct, subprocess, sys
def crc(b):
    c = 0xFFFF
    for x in b:
        c ^= x
        for _ in range(8): c = c >> 1 ^ 0xA001 if c & 1 else c >> 1
    return c
f = lambda r, v: subprocess.run([sys.argv[1], str(r), str(v)], capture_output=True, text=True).stdout
ok = {(2005, 1), (2005, 2), (2020, 0), (2020, 1), (2020, 2)} | {(r, v) for r in (2214, 2272) for v in range(1, 13)} | {(r, v) for r in (2011, 2012, 2014, 2017) for v in (0, 1)} | {(2067, v) for v in range(2, 6)} | {(2022, v) for v in range(10, 96)} | {(2023, v) for v in range(15, 101)}
for r in (0, 2004, 2005, 2006, 2010, 2011, 2012, 2013, 2014, 2015, 2016, 2017, 2018, 2019, 2066, 2067, 2068, 2020, 2021, 2022, 2023, 2024, 2200, 2201, 2202, 2203, 2213, 2214, 2215, 2271, 2272, 2273, 2005 + 65536):
    for v in (-1, 0, 1, 2, 3, 4, 5, 6, 9, 10, 12, 13, 14, 15, 95, 96, 100, 101, 257, 266):
        b = struct.pack(">BBHH", 1, 6, r & 65535, v & 65535)
        assert f(r, v) == ((b + struct.pack("<H", crc(b))).hex() if (r, v) in ok else "refused"), (r, v, f(r, v))
print("bluetti message tests pass")
