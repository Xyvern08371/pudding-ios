$ErrorActionPreference = "Continue"
$Root = $PSScriptRoot
$AppleDir = Split-Path (Split-Path $Root -Parent) -Parent
$Adb = Join-Path $AppleDir "tools\platform-tools\adb.exe"
$Fb = Join-Path $AppleDir "tools\platform-tools\fastboot.exe"
$Pinfile = Join-Path $AppleDir "tools\pinfile\pinfile"
$OutDir = Join-Path $Root "out"
$LogFile = Join-Path $OutDir "run_24c69_ufs_boot.log"

$RemoteImg = "/data/local/tmp/ios27_system.apfs"
$RemoteTmp = "/data/local/tmp/ios27_system.tmp"
$WslDistro = "Ubuntu2404"
$WslSys = "/opt/work/ios27_mi17/ios27/system27-prune-fips.apfs"
$WslSysUnc = "\\wsl.localhost\$WslDistro\opt\work\ios27_mi17\ios27\system27-prune-fips.apfs"
$PushedMarker = Join-Path $OutDir "last_pushed_apfs.txt"

Start-Transcript -Path $LogFile -Force | Out-Null

try {
    Write-Host "============================================================"
    Write-Host "  Pudding (Xiaomi 17) iOS 27.3 (24C69) UFS RO Temp Boot"
    Write-Host "  RAM-only fastboot boot, no partition/slot_b writes"
    Write-Host "============================================================"
    Write-Host ""

    if (-not (Test-Path $Adb)) { throw "adb.exe not found: $Adb" }
    if (-not (Test-Path $Fb)) { throw "fastboot.exe not found: $Fb" }
    if (-not (Test-Path $Pinfile)) { throw "pinfile not found: $Pinfile" }

    Write-Host "[1/4] Checking ADB device and root..."
    $adbTmp = "C:\Users\Public\adb_tmp"
    try {
        New-Item -ItemType Directory -Path $adbTmp -Force | Out-Null
        $env:TEMP = $adbTmp
        $env:TMP = $adbTmp
    } catch {
        $adbTmp = Join-Path $OutDir "tmp"
        New-Item -ItemType Directory -Path $adbTmp -Force | Out-Null
        $env:TEMP = $adbTmp
        $env:TMP = $adbTmp
    }
    & $Adb start-server | Out-Null
    $dev = (& $Adb shell getprop ro.product.device 2>$null | Out-String).Trim()
    Write-Host "  ro.product.device = $dev"
    if ($dev -ne "pudding") {
        throw "Expected device 'pudding' in HyperOS with USB debugging enabled, got: '$dev'"
    }

    & $Adb push $Pinfile /data/local/tmp/pinfile
    if ($LASTEXITCODE -ne 0) { throw "adb push pinfile failed" }
    & $Adb shell "su -c 'chmod 755 /data/local/tmp/pinfile'"
    if ($LASTEXITCODE -ne 0) { throw "su chmod pinfile failed (check root grant for Shell)" }

    $fipsExists = (& wsl -d $WslDistro -- bash -lc "test -s '$WslSys' && echo yes || echo no" 2>$null | Out-String).Trim()
    if ($fipsExists -ne "yes") {
        Write-Host ""
        Write-Host "[0/4] Patching 24C69 corecrypto FIPS HMAC & building system27-prune-fips.apfs in WSL..."
        Push-Location $Root
        try {
            & wsl -d $WslDistro -- bash -c "sed 's/\r$//' patch_24c69_fips.sh | bash"
            if ($LASTEXITCODE -ne 0) { throw "patch_24c69_fips.sh failed (exit $LASTEXITCODE)" }
        } finally {
            Pop-Location
        }
    }

    $sysMeta = (& wsl -d $WslDistro -- stat -c "%s:%Y" $WslSys 2>&1 | Out-String).Trim()
    $sysSize = [int64]($sysMeta.Split(':')[0])
    Write-Host "  WSL system27-prune-fips.apfs = $sysMeta"
    if ($sysSize -le 0) { throw "Cannot stat $WslSys in WSL ($WslDistro): $sysMeta" }

    $pinMiB = [int][Math]::Ceiling(([double]$sysSize) / 1048576.0)
    if (($pinMiB % 2) -ne 0) { $pinMiB += 1 }
    $pinBytes = [int64]$pinMiB * 1048576
    Write-Host "  Target pinned file size = $pinMiB MiB ($pinBytes bytes)"

    $remSizeStr = (& $Adb shell "su -c 'stat -c %s $RemoteImg 2>/dev/null || echo 0'" 2>$null | Out-String).Trim()
    $remMagic = ""
    if ($remSizeStr -eq "$pinBytes") {
        $remMagic = (& $Adb shell "su -c '/data/local/tmp/pinfile rawreadat $RemoteImg /dev/block/by-name/userdata 0 4096 2>/dev/null | dd bs=1 skip=32 count=4 2>/dev/null'" 2>$null | Out-String).Trim()
    }
    $lastMarker = if (Test-Path $PushedMarker) { (Get-Content $PushedMarker -Raw).Trim() } else { "" }
    $wantMarker = "$WslSys|$sysMeta"
    Write-Host "  Phone $RemoteImg size = $remSizeStr bytes, raw APFS magic = '$remMagic'"

    if (($remSizeStr -ne "$pinBytes") -or ($remMagic -ne "NXSB") -or ($lastMarker -ne $wantMarker)) {
        & $Adb shell "su -c 'rm -f $RemoteImg'" | Out-Null
        Write-Host "  Pushing system27-prune-fips.apfs to phone (5.45 GB, ~3 min, please wait)..."
        if (-not (Test-Path $WslSysUnc)) {
            throw "Cannot access $WslSysUnc from Windows; ensure WSL $WslDistro is running."
        }
        & $Adb push $WslSysUnc $RemoteTmp
        if ($LASTEXITCODE -ne 0) { throw "adb push system27-prune-fips.apfs failed" }

        Write-Host "  Creating pinned file ($pinMiB MiB) and raw-writing APFS below FBE..."
        & $Adb shell "su -c 'rm -f $RemoteImg && /data/local/tmp/pinfile create $RemoteImg $pinMiB'"
        if ($LASTEXITCODE -ne 0) { throw "pinfile create failed" }

        & $Adb shell "su -c '/data/local/tmp/pinfile rawwrite $RemoteImg /dev/block/by-name/userdata all --yes < $RemoteTmp && rm -f $RemoteTmp'"
        if ($LASTEXITCODE -ne 0) { throw "pinfile rawwrite failed" }

        $verMagic = (& $Adb shell "su -c '/data/local/tmp/pinfile rawreadat $RemoteImg /dev/block/by-name/userdata 0 4096 2>/dev/null | dd bs=1 skip=32 count=4 2>/dev/null'" 2>$null | Out-String).Trim()
        Write-Host "  Verified raw APFS magic on userdata = '$verMagic'"
        if ($verMagic -ne "NXSB") { throw "Raw APFS magic check failed (expected NXSB, got '$verMagic')" }
        Set-Content -Path $PushedMarker -Value $wantMarker -NoNewline
    } else {
        Write-Host "  FIPS-patched pinned APFS already present and verified (NXSB), skipping upload/write."
    }

    Write-Host "  Checking pinfile status and exporting extents..."
    & $Adb shell "su -c '/data/local/tmp/pinfile status $RemoteImg'"
    $extJson = (& $Adb shell "su -c '/data/local/tmp/pinfile extents $RemoteImg --json'" 2>&1 | Out-String)
    if ($LASTEXITCODE -ne 0) { throw "pinfile extents failed: $extJson" }
    $extPath = Join-Path $OutDir "ios27_system_extents.json"
    [System.IO.File]::WriteAllText($extPath, $extJson.Replace("`r`n", "`n"), (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "  Saved $extPath"

    Push-Location $Root
    try {
        Write-Host ""
        Write-Host "[2/4] Building read-only sweet_ufs root kernel in WSL (first build ~4 min)..."
        & wsl -d $WslDistro -- python3 -B pudding_ufs_root.py
        if ($LASTEXITCODE -ne 0) { throw "pudding_ufs_root.py failed (exit $LASTEXITCODE)" }

        $sbRoot = "/opt/work/ios27_mi17/ios27/root26-darwin-24c69-keepawake.apfs"
        $sbExists = (& wsl -d $WslDistro -- bash -lc "test -s '$sbRoot' && echo yes || echo no" 2>$null | Out-String).Trim()
        if ($sbExists -ne "yes") {
            Write-Host ""
            Write-Host "[2.5/4] Rebuilding libhakios-backlight (+24h keep-awake) & repacking /hakios md1 (~5s)..."
            & wsl -d $WslDistro -- bash -c "sed 's/\r$//' build_24c69_sb_root.sh | bash"
            if ($LASTEXITCODE -ne 0) { throw "build_24c69_sb_root.sh failed (exit $LASTEXITCODE)" }
        }

        Write-Host ""
        Write-Host "[3/4] Packing out/pudding-ufs-user-boot.img..."
        & wsl -d $WslDistro -- python3 -B build_ufs_user_boot.py --extents out/ios27_system_extents.json
        if ($LASTEXITCODE -ne 0) { throw "build_ufs_user_boot.py failed (exit $LASTEXITCODE)" }
    } finally {
        Pop-Location
    }

    $bootImg = Join-Path $OutDir "pudding-ufs-user-boot.img"
    if (-not (Test-Path $bootImg)) { throw "Missing $bootImg" }

    Write-Host ""
    Write-Host "[4/4] Ready to reboot to Fastboot and run temporary RAM boot:"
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
    if ($LASTEXITCODE -ne 0) { throw "fastboot boot failed" }

    Write-Host ""
    Write-Host "DONE! Watch the phone screen. If it stops at fips with two hashes, send a photo."
}
catch {
    Write-Host ""
    Write-Host "[ERROR] $_" -ForegroundColor Red
}
finally {
    Stop-Transcript | Out-Null
}
