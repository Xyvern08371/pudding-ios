@echo off
setlocal
set "ROOT=%~dp0"
set "ADB=%ROOT%..\..\tools\platform-tools\adb.exe"
set "OUT=%ROOT%out\fw_wifi"

echo ========================================================================
echo  Xiaomi 17 (pudding) WCN7880 (peach) Wi-Fi Firmware Puller v4 (READ-ONLY)
echo ========================================================================
echo  Exact paths confirmed from phone:
echo    /vendor/firmware_mnt/image/peach/
echo    /vendor/firmware_mnt/image/tmel_peach_20.elf
echo    /mnt/vendor/persist/wlan/wlan_mac.bin
echo.

if exist "%OUT%" rmdir /s /q "%OUT%"
mkdir "%OUT%"

"%ADB%" devices
echo.
echo [1/3] Packing genuine PEACH (WCN7880) firmware read-only...
"%ADB%" shell "su -c 'rm -f /data/local/tmp/wifi_fw.tar; rm -rf /data/local/tmp/wifi_fw_stage && mkdir -p /data/local/tmp/wifi_fw_stage && cp -f /vendor/firmware_mnt/image/peach/amss20.bin /vendor/firmware_mnt/image/peach/phy_ucode20.elf /vendor/firmware_mnt/image/peach/aux_ucode20.elf /vendor/firmware_mnt/image/peach/regdb_xiaomi.bin /vendor/firmware_mnt/image/peach/qdss_trace_config_v2.cfg /vendor/firmware_mnt/image/peach/bd_p*.elf /vendor/firmware_mnt/image/peach/bdwlan.elf /vendor/firmware_mnt/image/tmel_peach_20.elf /mnt/vendor/persist/wlan/wlan_mac.bin /data/local/tmp/wifi_fw_stage/ && tar -cf /data/local/tmp/wifi_fw.tar -C /data/local/tmp/wifi_fw_stage . && chmod 644 /data/local/tmp/wifi_fw.tar && rm -rf /data/local/tmp/wifi_fw_stage'"

echo.
echo [2/3] Pulling wifi_fw.tar to PC and extracting into out\fw_wifi...
"%ADB%" pull /data/local/tmp/wifi_fw.tar "%OUT%\wifi_fw.tar"
"%ADB%" shell "su -c 'rm -f /data/local/tmp/wifi_fw.tar'" >nul 2>&1
if exist "%OUT%\wifi_fw.tar" (
    tar -xf "%OUT%\wifi_fw.tar" -C "%OUT%"
    del /f /q "%OUT%\wifi_fw.tar" >nul 2>&1
)

echo.
echo [3/3] Extracted genuine WCN7880 (peach) files in %OUT%:
dir /b "%OUT%"
echo.
echo Done! Tell Gemini when this finishes.
pause
