#!/usr/bin/env bash
# Builds the supplier APK pointing at the given server URL.  Usage: ./build-apk.sh https://lte-tracker.example.workers.dev
set -euo pipefail
URL="${1:?server URL needed}"; URL="${URL%/}"
cd "$(dirname "$0")"
SDK=/usr/lib/android-sdk/platforms/android-23/android.jar
rm -rf build && mkdir -p build/gen build/classes build/dex build/stubs
cat > res/values/strings.xml <<XML
<?xml version="1.0" encoding="utf-8"?>
<resources>
    <string name="app_name">LTE Tracker</string>
    <string name="server_url">$URL</string>
</resources>
XML
aapt package -f -m -J build/gen -M AndroidManifest.xml -S res -I "$SDK"
javac -source 8 -target 8 -nowarn -Xlint:-options -bootclasspath "$SDK" -d build/stubs stubs/android/webkit/RenderProcessGoneDetail.java
javac -encoding UTF-8 -source 8 -target 8 -nowarn -Xlint:-options -bootclasspath "$SDK" -cp build/stubs -d build/classes build/gen/com/lte/tracker/R.java src/com/lte/tracker/MainActivity.java
dalvik-exchange --dex --output=build/dex/classes.dex build/classes
aapt package -f -0 arsc -M AndroidManifest.xml -S res -I "$SDK" -F build/unsigned.apk build/dex
zipalign -f -p 4 build/unsigned.apk build/aligned.apk
[ -f lte.keystore ] || keytool -genkeypair -keystore lte.keystore -storepass lte-tracker -keypass lte-tracker -alias lte -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=LTE Tracker" >/dev/null 2>&1
apksigner sign --ks lte.keystore --ks-pass pass:lte-tracker --key-pass pass:lte-tracker --out ../LTE-Tracker.apk build/aligned.apk
zipalign -c -p 4 ../LTE-Tracker.apk && apksigner verify ../LTE-Tracker.apk && echo "APK ready: $(cd .. && pwd)/LTE-Tracker.apk -> $URL"
