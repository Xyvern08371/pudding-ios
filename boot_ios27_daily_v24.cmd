@echo off
setlocal
set "ROOT=%~dp0"
set "FB=%ROOT%..\..\tools\platform-tools\fastboot.exe"
set "IMG=%ROOT%out\pudding-ufs-user-boot.img"

echo ========================================================================
echo  Xiaomi 17 (pudding) iOS 27.3 (24C69) - Daily RAM-Only Boot (v24)
echo ========================================================================
echo  Hardware-verified features:
echo    - Display 1206x2622 3x + Dynamic Island + fb_direct=1
echo    - Adreno 840v2 GPU (Turnip Vulkan + metal2vulkan + HakiosMetal)
echo    - Synaptics S3910P Touch + PMK8850/TLMM Buttons + SCMI 3.03 GHz
echo    - Hardware Backlight + Battery/USB + Flashlight (torch=3)
echo    - SM8850 ADSP + AudioReach SPF + Dual CS35L43 Speakers + Volume
echo    - WCN7880 Wi-Fi 2.4 GHz (bd_p3.elf, WPA2/WPA3 Mixed, Safari)
echo.

pushd "%ROOT%"

echo [1/1] Packing v24 daily RAM-only boot image (fb_direct=1, no diag reboot)...
wsl -d Ubuntu2404 -- python3 -B build_ufs_user_boot.py --extents out/ios27_system_extents.json --m2v-gpu --extra-args "pcie_antldo=1 pcie_volts=1"
if errorlevel 1 (
    echo [ERROR] Pack v24 daily boot image failed!
    popd
    pause
    exit /b 1
)
popd

echo.
echo Put phone in Fastboot (Vol- + Power) and press any key to RAM-only boot...
pause
"%FB%" devices
"%FB%" boot "%IMG%"
echo.
pause
