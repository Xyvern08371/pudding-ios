$ErrorActionPreference = "Continue"
$Root = $PSScriptRoot
$AppleDir = Split-Path (Split-Path $Root -Parent) -Parent
$Adb = Join-Path $AppleDir "tools\platform-tools\adb.exe"
$Fb = Join-Path $AppleDir "tools\platform-tools\fastboot.exe"
$Pinfile = Join-Path $AppleDir "tools\pinfile\pinfile"
$OutDir = Join-Path $Root "out"
$FwDir = Join-Path $OutDir "fw"
$LogFile = Join-Path $OutDir "run_24c69_m2v_turnip.log"

$RemoteImg = "/data/local/tmp/ios27_system.apfs"
$WslDistro = "Ubuntu2404"

Start-Transcript -Path $LogFile -Force | Out-Null

try {
    Write-Host "============================================================"
    Write-Host "  Pudding (Xiaomi 17) iOS 27.3 (24C69) Turnip + metal2vulkan"
    Write-Host "  Adreno 840v2 | No Kernel Rebuild | No 5.95GB APFS Rebuild"
    Write-Host "============================================================"
    Write-Host ""

    if (-not (Test-Path $Adb)) { throw "adb.exe not found: $Adb" }
    if (-not (Test-Path $Fb)) { throw "fastboot.exe not found: $Fb" }
    if (-not (Test-Path $Pinfile)) { throw "pinfile not found: $Pinfile" }

    New-Item -ItemType Directory -Path $FwDir -Force | Out-Null
    $adbTmp = "C:\Users\Public\adb_tmp"
    try {
        New-Item -ItemType Directory -Path $adbTmp -Force | Out-Null
        $env:TEMP = $adbTmp; $env:TMP = $adbTmp
    } catch {
        $adbTmp = Join-Path $OutDir "tmp"
        New-Item -ItemType Directory -Path $adbTmp -Force | Out-Null
        $env:TEMP = $adbTmp; $env:TMP = $adbTmp
    }

    Write-Host "[1/4] Checking ADB device (pudding), firmware, and existing --metal pinned APFS..."
    & $Adb start-server | Out-Null
    $dev = (& $Adb shell getprop ro.product.device 2>$null | Out-String).Trim()
    Write-Host "  ro.product.device = $dev"
    if ($dev -ne "pudding") {
        throw "Expected device 'pudding' in HyperOS with USB debugging enabled, got: '$dev'"
    }

    foreach ($fw in @("gen80200_gmu.bin", "gen80200_sqe.fw", "gen80200_aqe.fw", "gen80200_zap.mbn")) {
        $localFw = Join-Path $FwDir $fw
        if (-not (Test-Path $localFw) -or ((Get-Item $localFw).Length -eq 0)) {
            throw "Missing $localFw (run run_24c69_native_metal.cmd once first to pull firmware)"
        }
    }

    $FwAdspDir = Join-Path $OutDir "fw_adsp"
    $AcdbFile = Join-Path $OutDir "acdb\odm\etc\acdbdata\Mi\Mi_acdb_cal.acdb"
    New-Item -ItemType Directory -Path $FwAdspDir -Force | Out-Null
    New-Item -ItemType Directory -Path (Split-Path $AcdbFile -Parent) -Force | Out-Null

    if (-not (Test-Path (Join-Path $FwAdspDir "adsp.mdt")) -or ((Get-Item (Join-Path $FwAdspDir "adsp.mdt")).Length -eq 0)) {
        Write-Host "  Pulling SM8850 ADSP firmware (/vendor/firmware_mnt/image/adsp* + adsp_dtb*)..."
        & $Adb shell "su -c 'cd /vendor/firmware_mnt/image && tar -cf /data/local/tmp/adsp_fw.tar adsp.* adsp_dtb.* && chmod 644 /data/local/tmp/adsp_fw.tar'"
        if ($LASTEXITCODE -ne 0) { throw "Failed to pack ADSP firmware on phone" }
        $adspTar = Join-Path $OutDir "adsp_fw.tar"
        & $Adb pull /data/local/tmp/adsp_fw.tar $adspTar
        if ($LASTEXITCODE -ne 0) { throw "adb pull adsp_fw.tar failed" }
        & $Adb shell "su -c 'rm -f /data/local/tmp/adsp_fw.tar'" | Out-Null
        Push-Location $Root
        try {
            & wsl -d $WslDistro -- tar -xf out/adsp_fw.tar -C out/fw_adsp
            if ($LASTEXITCODE -ne 0) { throw "Failed to extract out/adsp_fw.tar in WSL" }
        } finally { Pop-Location }
        Remove-Item $adspTar -Force -ErrorAction SilentlyContinue
    } else {
        Write-Host "  ADSP firmware already cached in out\fw_adsp."
    }

    if (-not (Test-Path $AcdbFile) -or ((Get-Item $AcdbFile).Length -eq 0)) {
        Write-Host "  Pulling Xiaomi audio calibration (/odm/etc/acdbdata/Mi/Mi_acdb_cal.acdb)..."
        & $Adb shell "su -c 'cp /odm/etc/acdbdata/Mi/Mi_acdb_cal.acdb /data/local/tmp/Mi_acdb_cal.acdb && chmod 644 /data/local/tmp/Mi_acdb_cal.acdb'"
        if ($LASTEXITCODE -ne 0) { throw "Failed to copy Mi_acdb_cal.acdb on phone" }
        & $Adb pull /data/local/tmp/Mi_acdb_cal.acdb $AcdbFile
        if ($LASTEXITCODE -ne 0) { throw "adb pull Mi_acdb_cal.acdb failed" }
        & $Adb shell "su -c 'rm -f /data/local/tmp/Mi_acdb_cal.acdb'" | Out-Null
    } else {
        Write-Host "  Mi_acdb_cal.acdb already cached."
    }

    & $Adb push $Pinfile /data/local/tmp/pinfile
    if ($LASTEXITCODE -ne 0) { throw "adb push pinfile failed" }
    & $Adb shell "su -c 'chmod 755 /data/local/tmp/pinfile'"
    if ($LASTEXITCODE -ne 0) { throw "su chmod pinfile failed" }

    $extJson = (& $Adb shell "su -c '/data/local/tmp/pinfile extents $RemoteImg --json'" 2>&1 | Out-String)
    if ($LASTEXITCODE -ne 0) { throw "pinfile extents failed: $extJson" }
    $extPath = Join-Path $OutDir "ios27_system_extents.json"
    [System.IO.File]::WriteAllText($extPath, $extJson.Replace("`r`n", "`n"), (New-Object System.Text.UTF8Encoding($false)))

    Push-Location $Root
    try {
        Write-Host ""
        Write-Host "[2/4] Generating pudding audio graphs, building v13 kernel (ADSP+CS35L43), and packing /hakios md1..."
        & wsl -d $WslDistro -- python3 -B gen_pudding_audio_headers.py
        if ($LASTEXITCODE -ne 0) { throw "Failed to generate SM8850 audio graph headers (exit $LASTEXITCODE)" }

        & wsl -d $WslDistro -- python3 -B pudding_ufs_root.py
        if ($LASTEXITCODE -ne 0) { throw "pudding_ufs_root.py failed (exit $LASTEXITCODE)" }

        $m2vRoot = "/opt/work/ios27_mi17/ios27/root26-darwin-24c69-m2v-adsp.apfs"
        $m2vExists = (& wsl -d $WslDistro -- bash -lc "test -s '$m2vRoot' && echo yes || echo no" 2>$null | Out-String).Trim()
        if ($m2vExists -ne "yes") {
            & wsl -d $WslDistro -- bash -c "sed 's/\r$//' build_24c69_m2v_turnip.sh | bash"
            if ($LASTEXITCODE -ne 0) { throw "build_24c69_m2v_turnip.sh failed (exit $LASTEXITCODE)" }
        } else {
            Write-Host "  Turnip + metal2vulkan + ADSP /hakios md1 already built, skipping rebuild."
        }

        Write-Host ""
        Write-Host "[3/4] Packing out/pudding-ufs-user-boot.img (GPU + Brightness + Battery + Audio)..."
        & wsl -d $WslDistro -- python3 -B build_ufs_user_boot.py --extents out/ios27_system_extents.json --m2v-gpu
        if ($LASTEXITCODE -ne 0) { throw "build_ufs_user_boot.py failed (exit $LASTEXITCODE)" }
    } finally {
        Pop-Location
    }

    $bootImg = Join-Path $OutDir "pudding-ufs-user-boot.img"
    if (-not (Test-Path $bootImg)) { throw "Missing $bootImg" }

    Write-Host ""
    Write-Host "[4/4] Ready to reboot to Fastboot and run temporary RAM boot (Turnip + metal2vulkan):"
    Write-Host "      $bootImg"
    Read-Host "Press Enter to reboot phone to Fastboot and boot (or Ctrl+C to cancel)"

    & $Adb reboot bootloader
    Write-Host "  Waiting for fastboot device..."
    $found = $false
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 2
        $fbOut = (& $Fb devices 2>&1 | Out-String)
        if ($fbOut -match "fastboot") { $found = $true; break }
    }
    if (-not $found) { throw "Timed out waiting for fastboot device." }

    & $Fb boot $bootImg
    if ($LASTEXITCODE -ne 0) { throw "fastboot boot failed (exit $LASTEXITCODE)" }
    Write-Host "  fastboot boot succeeded!"
} catch {
    Write-Host ""
    Write-Host "ERROR: $_" -ForegroundColor Red
} finally {
    Stop-Transcript | Out-Null
    Write-Host ""
    Write-Host "Log saved to: $LogFile"
    Read-Host "Press Enter to close"
}
