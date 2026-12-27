cd "$(dirname "$0")"; mkdir -p /tmp/pwr-research/gk; i=0
shot(){ # name scenario size hash js
  python3 gk.py $1 $3 "$6" & s=$!; sleep 1.2
  p=$(mktemp -d); echo "user_pref(\"layout.css.devPixelsPerPx\",\"1.3889\");" > $p/user.js; timeout 60 firefox --headless --profile $p --window-size=$4 --screenshot /tmp/pwr-research/gk/$2.png "http://127.0.0.1:$1/$5" >/dev/null 2>&1; kill $s; }
while read -r port name sc size hash js; do shot $port $name $sc $size "$hash" "$js" & done
wait; ls -la /tmp/pwr-research/gk
