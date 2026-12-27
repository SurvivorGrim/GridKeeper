#!/bin/bash
# Builds and signs GridKeeper.apk. Keep signing/ safe: without that key, updates need an uninstall first.
set -euo pipefail; umask 077
cd "$(dirname "$0")"; V=${1:-1}; KIND=${2:-tablet}   # ./build.sh <version> [phone]
[ $KIND = phone ] && { MIN=30; OUT=GridKeeper-phone.apk; IS=true; } || { MIN=29; OUT=GridKeeper.apk; IS=false; }
export JAVA_HOME=~/Android/jdk PATH=~/Android/jdk/bin:$PATH
BT=~/Android/Sdk/build-tools/36.1.0; JAR=~/Android/Sdk/platforms/android-36/android.jar; WK=lib/webkit-1.18.0.jar
if [ ! -f signing/release.p12 ]; then
  head -c 24 /dev/urandom | base64 | tr -d '/+=' > signing/password
  keytool -genkeypair -keystore signing/release.p12 -storetype PKCS12 -storepass:file signing/password -alias grid -keyalg EC -groupname secp256r1 -validity 10950 -dname CN=GridKeeper
fi
O=$(mktemp -d); trap 'rm -rf "$O"' EXIT; mkdir "$O"/{gen,cls,dex}
cp -r res "$O/res"; echo "<resources><bool name=\"phone\">$IS</bool></resources>" > "$O/res/values/kind.xml"
$BT/aapt2 compile --dir "$O/res" -o "$O/res.zip"
$BT/aapt2 link -o "$O/a.apk" -I $JAR --manifest AndroidManifest.xml --java "$O/gen" --min-sdk-version $MIN --target-sdk-version 36 --version-code "$V" --version-name "1.$V" "$O/res.zip"
# Warnings in our own code stop the build; the ones about Google's library (annotations it doesn't ship) don't matter
javac -Xlint:all,-deprecation,-options --release 17 -cp $JAR:$WK -d "$O/cls" "$O"/gen/home/gridkeeper/R.java src/home/gridkeeper/*.java 2> "$O/log" || { cat "$O/log"; exit 1; }
if grep -E '^src/.*warning:' "$O/log"; then exit 1; fi
# R8 keeps only the few parts of Google's WebView library that are used, and stops if anything needed is missing
printf '%s\n' '-dontobfuscate' '-keep class home.gridkeeper.** { *; }' '-keep interface org.chromium.support_lib_boundary.** { *; }' '-dontwarn androidx.annotation.**' '-dontwarn org.jspecify.**' > "$O/rules"
java -cp $BT/lib/d8.jar com.android.tools.r8.R8 --release --min-api $MIN --lib $JAR --pg-conf "$O/rules" --output "$O/dex" "$O"/cls/home/gridkeeper/*.class $WK lib/core-1.1.0.jar
(cd "$O/dex" && zip -q ../a.apk classes.dex)
if [ $KIND = phone ]; then   # the built-in WireGuard connection
  mkdir -p "$O/n/lib/arm64-v8a"
  (cd tunnel && PATH=~/Android/go-tool/go/bin:$PATH GOTOOLCHAIN=local CGO_ENABLED=0 GOOS=android GOARCH=arm64 go build -trimpath -ldflags "-s -w" -o "$O/n/lib/arm64-v8a/libtunnel.so" .)
  (cd "$O/n" && zip -q ../a.apk lib/arm64-v8a/libtunnel.so)
fi
$BT/zipalign -f 4 "$O/a.apk" "$O/b.apk"
$BT/apksigner sign --ks signing/release.p12 --ks-pass file:signing/password --out $OUT "$O/b.apk"
$BT/apksigner verify --verbose --print-certs $OUT | grep -E '^Verif|SHA-256 digest' | head -8; $BT/aapt2 dump badging $OUT | grep -E "^package|permission|sdkVersion|targetSdk"
