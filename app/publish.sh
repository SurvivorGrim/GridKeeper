#!/bin/bash
# Puts both built apps on the hub, so the tablet and phone offer the update themselves.   ./build.sh N && ./build.sh N phone && ./publish.sh
set -euo pipefail; cd "$(dirname "$0")"
python3 - > /tmp/gk-apps.json <<'P'
import glob, hashlib, json, os, re, subprocess
aapt = os.path.expanduser("~/Android/Sdk/build-tools/36.1.0/aapt2"); out = {}
for kind, f in (("tablet", "GridKeeper.apk"), ("phone", "GridKeeper-phone.apk")):
    m = re.search(r"versionCode='(\d+)' versionName='([\d.]+)'", subprocess.run([aapt, "dump", "badging", f], capture_output=True, text=True, check=True).stdout); b = open(f, "rb").read()
    out[kind] = {"code": int(m[1]), "version": m[2], "size": len(b), "sha256": hashlib.sha256(b).hexdigest()}
assert out["tablet"]["code"] == out["phone"]["code"], "build both with the same version"
print(json.dumps(out))
P
ssh power-hub 'mkdir -p ~/lora/apps'
scp -q GridKeeper.apk power-hub:lora/apps/tablet.new; scp -q GridKeeper-phone.apk power-hub:lora/apps/phone.new; scp -q /tmp/gk-apps.json power-hub:lora/apps/apps.new
ssh power-hub 'cd ~/lora/apps && mv tablet.new tablet.apk && mv phone.new phone.apk && mv apps.new apps.json && cat apps.json'; rm /tmp/gk-apps.json
