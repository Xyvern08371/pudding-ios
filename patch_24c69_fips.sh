#!/bin/bash
set -euo pipefail

export IOS=/opt/work/ios27_mi17/ios27
export OBJ="$IOS/obj"
export HAKIOS=/opt/work/ios27_mi17/hyper-90a5447
export PACSTRIP="$HAKIOS/arch/arm64/tools/pacstrip"
OUT_APFS="$IOS/system27-prune-fips.apfs"

STORED="76B876206523A077023C9F0E0CB12EEEE21EF841EEB670CF19FADF12FC32A8DA"
COMPUTED="590D3D93BAC22943B052E3D69CBE0D4E475570F971DE3EB27A0EA8AF7109C99A"

echo "=== [FIPS] Patching 24C69 corecrypto HMAC in $IOS/dyld-strip ==="
python3 -B "$HAKIOS/darwin/tools/fips26.py" "$IOS/dyld-strip" "$STORED" "$COMPUTED"

echo "=== [APFS] Rebuilding $OUT_APFS (mkimage26.py --prune) ==="
rm -f "$OUT_APFS"
FACEID_V165=none LAUNCHDAEMONS="$IOS/jobs26" WORK="$IOS/image-tree-fips" \
  python3 -B "$HAKIOS/darwin/tools/mkimage26.py" --prune "$OUT_APFS" || true

test -s "$OUT_APFS"
python3 -c '
import struct, sys
with open(sys.argv[1], "rb") as f:
    f.seek(32)
    magic = f.read(4)
assert magic == b"NXSB", f"bad APFS magic: {magic!r}"
print("VERIFIED NXSB:", sys.argv[1])
' "$OUT_APFS"
