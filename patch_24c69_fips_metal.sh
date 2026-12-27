#!/bin/bash
# One-time rebuild of 24C69 system APFS with --prune --metal (keeps 280 .metallib shaders +
# /System/Library/Extensions/HakiosMetal.bundle -> /hakios/lib/HakiosMetal.bundle symlink).
# After this single push, all future Metal/GPU driver updates only touch the ~35 MB /hakios RAMDisk!
set -euo pipefail

export IOS=/opt/work/ios27_mi17/ios27
export OBJ="$IOS/obj"
export HAKIOS=/opt/work/ios27_mi17/hyper-90a5447
export PACSTRIP="$HAKIOS/arch/arm64/tools/pacstrip"
OUT_APFS="$IOS/system27-prune-fips-metal.apfs"

STORED="76B876206523A077023C9F0E0CB12EEEE21EF841EEB670CF19FADF12FC32A8DA"
COMPUTED="590D3D93BAC22943B052E3D69CBE0D4E475570F971DE3EB27A0EA8AF7109C99A"

echo "=== [FIPS] Ensuring 24C69 corecrypto HMAC is patched in $IOS/dyld-strip ==="
python3 -B "$HAKIOS/darwin/tools/fips26.py" "$IOS/dyld-strip" "$STORED" "$COMPUTED" || true

echo "=== [APFS] Building $OUT_APFS (mkimage26.py --prune --metal) ==="
rm -f "$OUT_APFS"
FACEID_V165=none LAUNCHDAEMONS="$IOS/jobs26" WORK="$IOS/image-tree-fips-metal" \
  python3 -B "$HAKIOS/darwin/tools/mkimage26.py" --prune --metal "$OUT_APFS" || true

test -s "$OUT_APFS"
python3 -c '
import sys
with open(sys.argv[1], "rb") as f:
    f.seek(32)
    magic = f.read(4)
assert magic == b"NXSB", f"bad APFS magic: {magic!r}"
print("VERIFIED NXSB (--metal):", sys.argv[1])
' "$OUT_APFS"
