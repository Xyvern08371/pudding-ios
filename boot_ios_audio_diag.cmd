@echo off
setlocal
set "ROOT=%~dp0"
set "FB=%ROOT%..\..\tools\platform-tools\fastboot.exe"
set "IMG=%ROOT%out\pudding-ufs-user-boot.img"

echo [1/2] Packing 120s iOS Desktop Audio Diagnostic boot image (adsp=1 spk=1)...
pushd "%ROOT%"
wsl -d Ubuntu2404 -- python3 -B build_ufs_user_boot.py --extents out/ios27_system_extents.json --m2v-gpu --return-after 120
if errorlevel 1 (
    echo Pack failed!
    popd
    pause
    exit /b 1
)
popd

echo.
echo [2/2] Put phone in Fastboot (Vol- + Power) and press any key to boot...
echo       After entering iOS Desktop, try pressing Volume+/playing a ringtone.
echo       At 120s it will return to the blue log screen automatically - please snap a photo!
pause
"%FB%" devices
"%FB%" boot "%IMG%"
echo.
pause
