#!/bin/bash
# Extract 24C69 SpringBoard hook addresses, rebuild libhakios-sb.dylib with -DHAKIOS_IOS27,
# and repack /hakios md1 ramdisk into $IOS/root26-darwin-24c69-diag.apfs.
set -euo pipefail

export XNUDEPS=/opt/work/ios27_mi17/pudding-build-1o1c7ljh/trial-rgkpz37n/deps
export THEOS=/opt/work/ios27_mi17/pudding-build-1o1c7ljh/inputs/theos
export DARWIN_SDK=/opt/work/xcode/sdk16/iPhoneOS16.5.sdk
export DARWIN_LD="$THEOS/toolchain/linux/iphone/bin/ld"
export LDID="$THEOS/toolchain/linux/iphone/bin/ldid"
export IOS=/opt/work/ios27_mi17/ios27
export OBJ="$IOS/obj"
export BOARD=none
export HAKIOS=/opt/work/ios27_mi17/hyper-90a5447
export PACSTRIP="$HAKIOS/arch/arm64/tools/pacstrip"
export PATH="$XNUDEPS/host/bin:$THEOS/toolchain/linux/iphone/bin:$PATH"
export BUILD=24C69

if [ ! -s "$IOS/root26-darwin-24c69.apfs" ] || [ ! -s "$OBJ/libhakios-sb.dylib" ]; then
    echo "=== [1/3] Extracting 24C69 SpringBoard symbols from dyld_shared_cache_arm64e.symbols ==="
    python3 -B find_sb_symbols_24c69.py

    echo "=== [2/3] Generating 24C69 inj26 script and rebuilding libhakios-sb.dylib ==="
    python3 - << 'PYEOF'
import json, os, sys
from pathlib import Path

sym_path = Path('out/sb-symbols-24c69.json')
data = json.loads(sym_path.read_text())
syms = data.get('symbols', {})

def pick(name, required=False):
    vals = syms.get(name) or []
    if not vals:
        if required:
            sys.exit(f'ERROR: required symbol {name} not found in {sym_path}')
        return ''
    return vals[0]

sb_act = pick('SB_ACTIVATION', required=True)
sb_set = pick('SB_SETUP', required=True)
sb_snp = pick('SB_SNAPSHOT_FORMAT', required=False)
sb_lng = pick('SB_LONG_PRESS', required=False)
sb_pst = pick('SB_POSTER', required=False)

hakios = Path(os.environ['HAKIOS'])
ios = Path(os.environ['IOS'])
src = (hakios / 'darwin/userland/inj26.sh').read_text()

old_rn = 'RN=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)'
assert old_rn in src, 'RN anchor not found in inj26.sh'
src = src.replace(old_rn, f'RN="{hakios}/darwin"', 1)

anchor = '*)\techo "inj26.sh: no SpringBoard addresses for $BUILD'
assert anchor in src, 'wildcard case anchor not found in inj26.sh'
case_line = (
    f"24C69)\tSB_ACTIVATION={sb_act} SB_SETUP={sb_set} "
    f"SB_SNAPSHOT_FORMAT='{sb_snp}' SB_LONG_PRESS='{sb_lng}' SB_POSTER='{sb_pst}' "
    f"SB_DEFS=(-DHAKIOS_IOS27) ;;\n"
)
src = src.replace(anchor, case_line + anchor, 1)

old_tune = (
    'python3 -I "$RN/../components/audiotune/mktune.py" "$IOS/rootfs/Library/Audio/Tunings/N104/VAD" "$OBJ/audiotune-gen/audiotune_files.h"\n'
    '$DYN -O2 -I"$OBJ/audiotune-gen" -dynamiclib -install_name /hakios/lib/libhakios-audiotune.dylib -o "$O/libhakios-audiotune.dylib" "$RN/../components/audiotune/inject_audiotune.c"'
)
assert old_tune in src, 'audiotune anchor not found in inj26.sh'
new_tune = (
    'if [ -d "$IOS/rootfs/Library/Audio/Tunings/N104/VAD" ]; then\n'
    '\tpython3 -I "$RN/../components/audiotune/mktune.py" "$IOS/rootfs/Library/Audio/Tunings/N104/VAD" "$OBJ/audiotune-gen/audiotune_files.h"\n'
    '\t$DYN -O2 -I"$OBJ/audiotune-gen" -dynamiclib -install_name /hakios/lib/libhakios-audiotune.dylib -o "$O/libhakios-audiotune.dylib" "$RN/../components/audiotune/inject_audiotune.c"\n'
    'else\n'
    '\techo "  (skipping libhakios-audiotune.dylib: no N104/VAD in 24C69 rootfs)"\n'
    'fi'
)
src = src.replace(old_tune, new_tune, 1)

out_sh = ios / 'inj26-24c69.sh'
out_sh.write_text(src)
PYEOF

    bash "$IOS/inj26-24c69.sh"
fi

echo "=== [3/3] Repacking /hakios md1 with quiet-screen backboardd/SpringBoard diagnostic rc.jobs ==="
cat > "$IOS/rc.jobs.diag" << 'EOF'
# Quiet-screen diagnostic rc.jobs for Pudding 24C69 display bring-up
/bin/sleep 35
# Freeze wifid/locationd console spam (SIGSTOP stops spam without triggering launchd respawn)
/bin/ps -A -o pid=,comm= | while read p c; do
    case "$c" in
        *wifid*|*locationd*|*parsed*) kill -STOP "$p" 2>/dev/null || true ;;
    esac
done
/bin/sleep 2
echo ""
echo ""
echo "================ PUDDING DISPLAY DIAG ================"
/bin/ps -A -o pid,ppid,time,comm | while read p pp t c; do
    case "$c" in
        *COMM*|*backboardd*|*SpringBoard*|*PosterBoard*|*lsd*|*iconservices*|*WindowServer*)
            echo "$p $pp $t $c" ;;
    esac
done
echo "--- CrashReporter ---"
/bin/ls -lt /var/mobile/Library/Logs/CrashReporter /Library/Logs/CrashReporter 2>/dev/null | /usr/bin/head -n 15 || true
for f in /var/mobile/Library/Logs/CrashReporter/backboardd* /Library/Logs/CrashReporter/backboardd* /var/mobile/Library/Logs/CrashReporter/SpringBoard* /Library/Logs/CrashReporter/SpringBoard*; do
    if [ -f "$f" ]; then
        echo "--- CRASH: $f ---"
        /usr/bin/head -n 25 "$f" 2>/dev/null || true
        break
    fi
done
echo "================ END DIAG ================"
EOF

echo "=== [2.5/3] Rebuilding libhakios-backlight.dylib with +24h keep-awake (no Auto-Lock blackout) ==="
RN="$HAKIOS/darwin" source "$HAKIOS/darwin/userland/env.sh"
python3 - << 'PYEOF'
import os
from pathlib import Path
src = (Path(os.environ['HAKIOS']) / 'components/brightness/inject_backlight.c').read_text()
old = '''\t(void)timeout;
\t(void)reset_after_grace;
\tboot_grace = false;
\tsay("hakios: SpringBoard: idle timer left as iOS sets it (no boot grace): Auto-Lock is live\\n");'''
new = '''\t(void)reset_after_grace;
\tboot_grace = true;
\toriginal_timeout = (double (*)(id, SEL, double))method_setImplementation(m, (IMP)timeout);
\tsay("hakios: SpringBoard: idle timer +24h keep-awake active (Auto-Lock held off)\\n");'''
assert old in src, 'inject_backlight.c anchor not found'
(Path(os.environ['IOS']) / 'inject_backlight_keepawake.c').write_text(src.replace(old, new, 1))
PYEOF
$DYN -dynamiclib -install_name /hakios/lib/libhakios-backlight.dylib -framework CoreFoundation -lobjc \
    -o "$OBJ/libhakios-backlight.dylib" "$IOS/inject_backlight_keepawake.c"

TMP_ROOT="$IOS/root26-darwin-pudding.sh"
sed 's|^python3 "\$RN/../components/opengl/fat-arm64.py" "\$T/lib/libvulkan_freedreno.dylib"$|[ -f "$T/lib/libvulkan_freedreno.dylib" ] \&\& python3 "$RN/../components/opengl/fat-arm64.py" "$T/lib/libvulkan_freedreno.dylib"|' \
    "$HAKIOS/darwin/userland/root26-darwin.sh" > "$TMP_ROOT"
sed -i "s|^RN=.*$|RN=\"$HAKIOS/darwin\"|" "$TMP_ROOT"
RC_JOBS="$IOS/rc.jobs.diag" bash "$TMP_ROOT"

cp -f "$IOS/root26-darwin.apfs" "$IOS/root26-darwin-24c69-keepawake.apfs"
ls -lh "$IOS/root26-darwin-24c69-keepawake.apfs" "$OBJ/libhakios-backlight.dylib" "$OBJ/libhakios-sb.dylib"
echo "=== 24C69 keep-awake /hakios md1 ready ==="
