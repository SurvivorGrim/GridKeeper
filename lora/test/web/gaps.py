import subprocess, re, sys, collections
since = sys.argv[1]
out = subprocess.run(["journalctl", "-u", "power-lora", "--since", since, "--no-pager", "-o", "short-unix"], capture_output=True, text=True).stdout
last, gaps, n, ages, ev = {}, collections.defaultdict(list), collections.Counter(), collections.defaultdict(list), []
import time
f = lambda t: time.strftime("%H:%M:%S", time.localtime(t))
for l in out.splitlines():
    m = re.match(r"([\d.]+) \S+ \S+ (.*)", l)
    if not m: continue
    t, s = float(m[1]), m[2]
    k = re.match(r"(Elite 200 V2|Elite 100 V2|Elite 10|Apex 300|Smart Panel): (.*)", s)
    if k:
        a = re.search(r'"age":(\d+)|age (\d+)', k[2]); a = int(a[1] or a[2]) if a else None
        st = re.search(r'"st":"([^"]*)"', k[2])
        if k[1] in last and t - last[k[1]] > 40: gaps[k[1]].append((f(last[k[1]]), round(t - last[k[1]])))
        last[k[1]] = t; n[k[1]] += 1
        if a and a > 40: ages[k[1]].append((f(t), a))
        if st: ages[k[1]].append((f(t), st[1]))
    elif re.search("ignored|ERR|receiver|READY|Started|update", s): ev.append(f(t) + " " + s[:70])
for k in sorted(n): print(k, "readings", n[k], "| radio gaps >40s:", gaps[k][-14:], "| Bluetooth stale/none:", len(ages[k]), ages[k][-8:])
print(collections.Counter(re.sub(r"^\S+ |[\d.-]+", "", e) for e in ev).most_common(8)); print(ev[-12:])
