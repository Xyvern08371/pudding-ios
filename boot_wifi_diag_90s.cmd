@echo off
setlocal
set "ROOT=%~dp0"
set "FB=%ROOT%..\..\tools\platform-tools\fastboot.exe"
set "IMG=%ROOT%out\pudding-ufs-user-boot.img"

echo ========================================================================
echo  Xiaomi 17 (pudding) v24 + bd_p3.elf (Dual-MAC DBS + Primary P3 BDF)
echo ========================================================================
echo  Restores primary Xiaomi 17 BDF (bd_p3.elf, 24 APs vs 13 on bd_p3s.elf)
echo  and combines it with v24 Dual-MAC DBS WMI_INIT (TLV 515 + TLV 587).
echo.

pushd "%ROOT%"

echo [1/2] Repacking /hakios APFS with primary bd_p3.elf (fast, reuses GPU/m2v)...
wsl -d Ubuntu2404 -- bash build_24c69_m2v_turnip.sh
if errorlevel 1 (
    echo [ERROR] APFS repack failed!
    popd
    pause
    exit /b 1
)

echo.
echo [2/2] Packing v24 diag boot image (bd_p3.elf + Dual-MAC DBS)...
wsl -d Ubuntu2404 -- python3 -B build_ufs_user_boot.py --extents out/ios27_system_extents.json --m2v-gpu --no-fb-direct --diag-wifi --return-after 150 --extra-args "pcie_antldo=1 pcie_volts=1"
if errorlevel 1 (
    echo [ERROR] Pack v24 boot image failed!
    popd
    pause
    exit /b 1
)
popd

echo.
echo Put phone in Fastboot (Vol- + Power) and press any key to boot...
pause
"%FB%" devices
"%FB%" boot "%IMG%"
echo.
pause
