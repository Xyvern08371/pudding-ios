#!/bin/bash
# Unpack iPhone18,3_27.3_24C69_Restore.ipsw into /opt/work/ios27_mi17/ios27
# Reuses ios-hyper's aea.py, mkvarskel.py, and lzbitmap/unzbm (no reinvented tools).
# Usage: bash unpack_24c69.sh [prep|app|sysos|rootfs|all]
set -euo pipefail
shopt -s inherit_errexit

STAGE=${1:-prep}
IPSW='/mnt/c/Users/叶晨安/Desktop/Apple/iPhone18,3_27.3_24C69_Restore.ipsw'
REPO='/opt/work/ios27_mi17/hyper-90a5447'
OUT='/opt/work/ios27_mi17/ios27'
WORK="$OUT/unpack.tmp"
mkdir -p "$OUT" "$WORK"

UNZBM="$WORK/unzbm"
AEA="$REPO/darwin/tools/aea.py"

fix_links() {
    local root="$1" log="$2"
    python3 - "$root" "$log" <<'PY'
import os, sys
root, made = sys.argv[1], 0
for line in open(sys.argv[2], errors='replace'):
    if 'link' not in line or 'was ignored : ' not in line:
        continue
    path, target = line.split('was ignored : ', 1)[1].rstrip('\n').split(' : ', 1)
    place = os.path.join(root, path)
    if os.path.lexists(place):
        if os.path.islink(place) or not os.path.isfile(place) or os.path.getsize(place) != 0:
            print(f'WARN: {place} is not empty file, skipping link -> {target}', file=sys.stderr)
            continue
        os.unlink(place)
    os.makedirs(os.path.dirname(place), exist_ok=True)
    os.symlink(target, place)
    made += 1
print(f'links: restored {made} symlinks in {root}')
PY
}

extract_dmg() {
    local dmg="$1" dest="$2" name="$3"
    rm -rf "$dest"
    mkdir -p "$dest"
    echo "[extract] $name -> $dest"
    7z x -y -snl "$dmg" -o"$dest" > "$WORK/$name.7z.log" 2>&1 || true
    if ! grep -q '^Everything is Ok' "$WORK/$name.7z.log"; then
        if grep -E '^ERROR' "$WORK/$name.7z.log" | grep -v -e 'link .*was ignored' -e 'Unsupported Method' | grep -q .; then
            grep -E '^ERROR' "$WORK/$name.7z.log" | grep -v -e 'link .*was ignored' -e 'Unsupported Method' | head >&2
            echo "ERROR: $name: 7z failed (see $WORK/$name.7z.log)" >&2
            exit 1
        fi
    fi
    find "$dest" -type f -name '*:com.apple.decmpfs' -print0 | sed -z 's/:com\.apple\.decmpfs$//' | xargs -0 -r -n 200 "$UNZBM"
    local left
    left=$(find "$dest" -name '*:com.apple.*' | wc -l)
    if [ "$left" -ne 0 ]; then
        echo "ERROR: $name: $left files are still compressed" >&2
        exit 1
    fi
    fix_links "$dest" "$WORK/$name.7z.log"
    touch "$dest/.done"
    echo "[extract] $name done: $(du -sh "$dest" | cut -f1)"
}

do_prep() {
    [ -f "$OUT/BuildManifest.plist" ] || unzip -o -q "$IPSW" BuildManifest.plist -d "$OUT"
    if [ ! -x "$UNZBM" ]; then
        cc -O2 -w -o "$UNZBM" "$REPO/kernel/deps/build/lzbitmap/unzbm.c" "$REPO/kernel/deps/build/lzbitmap/libzbitmap.c"
    fi
    echo "=== prep OK ==="
    ls -lh "$OUT/BuildManifest.plist" "$UNZBM"
    python3 -B "$AEA" info "$IPSW" 141-82051-108.dmg.aea
}

do_app() {
    local dmg="$WORK/141-82350-110.dmg"
    if [ -d "$OUT/cryptex/app" ] && [ -n "$(ls -A "$OUT/cryptex/app" 2>/dev/null)" ]; then
        echo "=== cryptex/app already unpacked ==="
        return 0
    fi
    unzip -o -q -j "$IPSW" 141-82350-110.dmg -d "$WORK"
    extract_dmg "$dmg" "$OUT/cryptex/app" cryptex-app
    rm -f "$dmg"
    echo "=== cryptex/app OK ==="
}

do_sysos() {
    local dmg="$WORK/141-82051-108.dmg"
    if [ -d "$OUT/cryptex/os" ] && [ -n "$(ls -A "$OUT/cryptex/os" 2>/dev/null)" ]; then
        echo "=== cryptex/os already unpacked ==="
        return 0
    fi
    echo "[aea] decrypting Cryptex1,SystemOS (141-82051-108.dmg.aea)..."
    python3 -B "$AEA" decrypt "$IPSW" 141-82051-108.dmg.aea "$dmg"
    extract_dmg "$dmg" "$OUT/cryptex/os" cryptex-os
    rm -f "$dmg"
    if [ -d "$OUT/cryptex/os/System/Library/Caches/com.apple.dyld" ]; then
        ln -sfn cryptex/os/System/Library/Caches/com.apple.dyld "$OUT/dyld"
    fi
    echo "=== cryptex/os OK ==="
}

do_rootfs() {
    local dmg="$WORK/141-80967-101.dmg"
    if [ -d "$OUT/rootfs" ] && [ -n "$(ls -A "$OUT/rootfs" 2>/dev/null)" ]; then
        echo "=== rootfs already unpacked ==="
        return 0
    fi
    echo "[aea] decrypting OS rootfs (141-80967-101.dmg.aea)..."
    python3 -B "$AEA" decrypt "$IPSW" 141-80967-101.dmg.aea "$dmg"
    echo "[var.skel] listing rootfs..."
    7z l -slt "$dmg" > "$WORK/rootfs.slt" 2>/dev/null || true
    python3 -B "$REPO/darwin/tools/mkvarskel.py" "$WORK/rootfs.slt" > "$OUT/var.skel.tmp"
    mv "$OUT/var.skel.tmp" "$OUT/var.skel"
    extract_dmg "$dmg" "$OUT/rootfs" rootfs
    rm -f "$dmg"
    echo "=== rootfs OK ==="
}

case "$STAGE" in
    prep)   do_prep ;;
    app)    do_prep; do_app ;;
    sysos)  do_prep; do_sysos ;;
    rootfs) do_prep; do_rootfs ;;
    all)    do_prep; do_app; do_sysos; do_rootfs ;;
    *)      echo "unknown stage: $STAGE" >&2; exit 1 ;;
esac
