$ErrorActionPreference = "Continue"
$Root = $PSScriptRoot
$AppleDir = Split-Path (Split-Path $Root -Parent) -Parent
$Adb = Join-Path $AppleDir "tools\platform-tools\adb.exe"
$Fb = Join-Path $AppleDir "tools\platform-tools\fastboot.exe"
$Pinfile = Join-Path $AppleDir "tools\pinfile\pinfile"
$OutDir = Join-Path $Root "out"
$FwDir = Join-Path $OutDir "fw"
$LogFile = Join-Path $OutDir "run_24c69_native_metal.log"

$RemoteImg = "/data/local/tmp/ios27_system.apfs"
$RemoteTmp = "/data/local/tmp/ios27_system.tmp"
$WslDistro = "Ubuntu2404"
$WslSys = "/opt/work/ios27_mi17/ios27/system27-prune-fips-metal.apfs"
$WslSysUnc = "\\wsl.localhost\$WslDistro\opt\work\ios27_mi17\ios27\system27-prune-fips-metal.apfs"
$PushedMarker = Join-Path $OutDir "last_pushed_apfs.txt"

Start-Transcript -Path $LogFile -Force | Out-Null

try {
    Write-Host "============================================================"
    Write-Host "  Pudding (Xiaomi 17) iOS 27.3 (24C69) Native A8XX Metal"
    Write-Host "  Zero Vulkan | No Kernel Rebuild | RAM-only Fastboot Boot"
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

    Write-Host "[1/5] Checking ADB device (pudding) and extracting Adreno 840v2 firmware..."
    & $Adb start-server | Out-Null
    $dev = (& $Adb shell getprop ro.product.device 2>$null | Out-String).Trim()
    Write-Host "  ro.product.device = $dev"
    if ($dev -ne "pudding") {
        throw "Expected device 'pudding' in HyperOS with USB debugging enabled, got: '$dev'"
    }

    $fwFiles = @("gen80200_gmu.bin", "gen80200_sqe.fw", "gen80200_aqe.fw", "gen80200_zap.mbn")
    foreach ($fw in $fwFiles) {
        $localFw = Join-Path $FwDir $fw
        if ((Test-Path $localFw) -and ((Get-Item $localFw).Length -gt 0)) {
            Write-Host "  Firmware already extracted: $fw"
            continue
        }
        $remotePath = (& $Adb shell "su -c 'for d in /vendor/firmware /vendor/firmware_mnt/image /odm/firmware /vendor/etc/firmware; do [ -f `$d/$fw ] && echo `$d/$fw && break; done'" 2>$null | Out-String).Trim()
        if (-not $remotePath) {
            $remotePath = (& $Adb shell "su -c 'find /vendor /odm -name $fw 2>/dev/null | head -n 1'" 2>$null | Out-String).Trim()
        }
        if (-not $remotePath) {
            throw "Could not find $fw on phone (/vendor or /odm)."
        }
        Write-Host "  Pulling $remotePath -> $localFw"
        & $Adb shell "su -c 'cp $remotePath /data/local/tmp/$fw && chmod 644 /data/local/tmp/$fw'"
        & $Adb pull "/data/local/tmp/$fw" $localFw
        & $Adb shell "su -c 'rm -f /data/local/tmp/$fw'" | Out-Null
        if (-not (Test-Path $localFw) -or ((Get-Item $localFw).Length -eq 0)) {
            throw "Failed to pull $fw from $remotePath"
        }
    }

    & $Adb push $Pinfile /data/local/tmp/pinfile
    if ($LASTEXITCODE -ne 0) { throw "adb push pinfile failed" }
    & $Adb shell "su -c 'chmod 755 /data/local/tmp/pinfile'"
    if ($LASTEXITCODE -ne 0) { throw "su chmod pinfile failed" }

    Write-Host ""
    Write-Host "[2/5] Ensuring system27-prune-fips-metal.apfs (--metal, one-time build)..."
    $metalSysExists = (& wsl -d $WslDistro -- bash -lc "test -s '$WslSys' && echo yes || echo no" 2>$null | Out-String).Trim()
    if ($metalSysExists -ne "yes") {
        Push-Location $Root
        try {
            & wsl -d $WslDistro -- bash -c "sed 's/\r$//' patch_24c69_fips_metal.sh | bash"
            if ($LASTEXITCODE -ne 0) { throw "patch_24c69_fips_metal.sh failed (exit $LASTEXITCODE)" }
        } finally {
            Pop-Location
        }
    }

    $sysMeta = (& wsl -d $WslDistro -- stat -c "%s:%Y" $WslSys 2>&1 | Out-String).Trim()
    $sysSize = [int64]($sysMeta.Split(':')[0])
    if ($sysSize -le 0) { throw "Cannot stat $WslSys in WSL: $sysMeta" }
    $pinMiB = [int][Math]::Ceiling(([double]$sysSize) / 1048576.0)
    if (($pinMiB % 2) -ne 0) { $pinMiB += 1 }
    $pinBytes = [int64]$pinMiB * 1048576

    $remSizeStr = (& $Adb shell "su -c 'stat -c %s $RemoteImg 2>/dev/null || echo 0'" 2>$null | Out-String).Trim()
    $remMagic = ""
    if ($remSizeStr -eq "$pinBytes") {
        $remMagic = (& $Adb shell "su -c '/data/local/tmp/pinfile rawreadat $RemoteImg /dev/block/by-name/userdata 0 4096 2>/dev/null | dd bs=1 skip=32 count=4 2>/dev/null'" 2>$null | Out-String).Trim()
    }
    $lastMarker = if (Test-Path $PushedMarker) { (Get-Content $PushedMarker -Raw).Trim() } else { "" }
    $wantMarker = "$WslSys|$sysMeta"

    if (($remSizeStr -ne "$pinBytes") -or ($remMagic -ne "NXSB") -or ($lastMarker -ne $wantMarker)) {
        & $Adb shell "su -c 'rm -f $RemoteImg'" | Out-Null
        Write-Host "  Pushing --metal system APFS to phone (one-time ~3 min; future Metal updates only touch 35 MB RAMDisk)..."
        if (-not (Test-Path $WslSysUnc)) { throw "Cannot access $WslSysUnc from Windows." }
        & $Adb push $WslSysUnc $RemoteTmp
        if ($LASTEXITCODE -ne 0) { throw "adb push system27-prune-fips-metal.apfs failed" }

        & $Adb shell "su -c 'rm -f $RemoteImg && /data/local/tmp/pinfile create $RemoteImg $pinMiB'"
        if ($LASTEXITCODE -ne 0) { throw "pinfile create failed" }

        & $Adb shell "su -c '/data/local/tmp/pinfile rawwrite $RemoteImg /dev/block/by-name/userdata all --yes < $RemoteTmp && rm -f $RemoteTmp'"
        if ($LASTEXITCODE -ne 0) { throw "pinfile rawwrite failed" }

        $verMagic = (& $Adb shell "su -c '/data/local/tmp/pinfile rawreadat $RemoteImg /dev/block/by-name/userdata 0 4096 2>/dev/null | dd bs=1 skip=32 count=4 2>/dev/null'" 2>$null | Out-String).Trim()
        if ($verMagic -ne "NXSB") { throw "Raw APFS magic check failed: '$verMagic'" }
        Set-Content -Path $PushedMarker -Value $wantMarker -NoNewline
    } else {
        Write-Host "  --metal pinned APFS already present and verified (NXSB), skipping upload."
    }

    $extJson = (& $Adb shell "su -c '/data/local/tmp/pinfile extents $RemoteImg --json'" 2>&1 | Out-String)
    if ($LASTEXITCODE -ne 0) { throw "pinfile extents failed: $extJson" }
    $extPath = Join-Path $OutDir "ios27_system_extents.json"
    [System.IO.File]::WriteAllText($extPath, $extJson.Replace("`r`n", "`n"), (New-Object System.Text.UTF8Encoding($false)))

    Push-Location $Root
    try {
        Write-Host ""
        Write-Host "[3/5] Verifying existing v9 kernel (no rebuild needed) & building Native A8XX Metal..."
        & wsl -d $WslDistro -- python3 -B pudding_ufs_root.py
        if ($LASTEXITCODE -ne 0) { throw "pudding_ufs_root.py failed (exit $LASTEXITCODE)" }

        $metalRoot = "/opt/work/ios27_mi17/ios27/root26-darwin-24c69-metal-v3.apfs"
        $metalRootExists = (& wsl -d $WslDistro -- bash -lc "test -s '$metalRoot' && echo yes || echo no" 2>$null | Out-String).Trim()
        if ($metalRootExists -ne "yes") {
            & wsl -d $WslDistro -- bash -c "sed 's/\r$//' build_24c69_native_metal.sh | bash"
            if ($LASTEXITCODE -ne 0) { throw "build_24c69_native_metal.sh failed (exit $LASTEXITCODE)" }
        } else {
            Write-Host "  Native A8XX Metal /hakios md1 already built, skipping rebuild."
        }

        Write-Host ""
        Write-Host "[4/5] Packing out/pudding-ufs-user-boot.img (gpu=1 metal=1)..."
        & wsl -d $WslDistro -- python3 -B build_ufs_user_boot.py --extents out/ios27_system_extents.json --metal-gpu
        if ($LASTEXITCODE -ne 0) { throw "build_ufs_user_boot.py failed (exit $LASTEXITCODE)" }
    } finally {
        Pop-Location
    }

    $bootImg = Join-Path $OutDir "pudding-ufs-user-boot.img"
    if (-not (Test-Path $bootImg)) { throw "Missing $bootImg" }

    Write-Host ""
    Write-Host "[5/5] Ready to reboot to Fastboot and run temporary RAM boot (Native A8XX Metal):"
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
} finally {
    Stop-Transcript | Out-Null
    Write-Host ""
    Write-Host "Log saved to: $LogFile"
    Read-Host "Press Enter to close"
}
