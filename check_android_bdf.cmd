@echo off
setlocal
pushd "%~dp0"
set "ADB=..\..\tools\platform-tools\adb.exe"
if not exist "out" mkdir "out"
set "OUT=out\android_bdf_check2.txt"

echo === Check Xiaomi 17 BDF and nearby 5GHz Wi-Fi ===
"%ADB%" wait-for-device

echo === [1] Nearby Wi-Fi scan results in Android === > "%OUT%"
"%ADB%" shell "cmd wifi list-scan-results" >> "%OUT%" 2>&1
echo. >> "%OUT%"

echo === [2] Device-tree cnss and bdf paths === >> "%OUT%"
"%ADB%" shell "su -c 'find /proc/device-tree -iname *cnss* -o -iname *bdf* 2>/dev/null'" >> "%OUT%" 2>&1
echo. >> "%OUT%"

echo === [3] Device-tree cnss properties === >> "%OUT%"
"%ADB%" shell "su -c 'for f in /proc/device-tree/soc/*cnss*/* /proc/device-tree/soc/*wlan*/*; do if [ -f $f ]; then echo --- $f ---; strings $f 2>/dev/null | head -n 5; fi; done'" >> "%OUT%" 2>&1
echo. >> "%OUT%"

echo === [4] /vendor/etc/wifi/peach_v2/WCNSS_qcom_cfg.ini === >> "%OUT%"
"%ADB%" shell "su -c 'grep -i -e bd_ -e bdf -e board -e country -e band -e 5g /vendor/etc/wifi/peach_v2/WCNSS_qcom_cfg.ini 2>/dev/null'" >> "%OUT%" 2>&1
echo. >> "%OUT%"

type "%OUT%"
echo.
echo === Done, saved to %OUT% ===
popd
pause
