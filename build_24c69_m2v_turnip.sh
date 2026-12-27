#!/bin/bash
# Build Adreno 840v2 Turnip + metal2vulkan + metal27.sh (HakiosMetalCA.m) for Xiaomi 17 (pudding) iOS 27.3 (24C69).
# Reuses existing v9 kernel and --metal system APFS; only builds /hakios md1 -> $IOS/root26-darwin-24c69-m2v.apfs.
set -euo pipefail

export XNUDEPS=/opt/work/ios27_mi17/pudding-build-1o1c7ljh/trial-rgkpz37n/deps
export THEOS=/opt/work/ios27_mi17/pudding-build-1o1c7ljh/inputs/theos
export DARWIN_SDK=/opt/work/xcode/sdk16/iPhoneOS16.5.sdk
export SDK="$DARWIN_SDK"
export LDID="$THEOS/toolchain/linux/iphone/bin/ldid"
export IOS=/opt/work/ios27_mi17/ios27
export OBJ="$IOS/obj"
export EXT="$XNUDEPS/external"
export HAKIOS=/opt/work/ios27_mi17/hyper-90a5447
export PACSTRIP="$HAKIOS/arch/arm64/tools/pacstrip"
export PATH="$HOME/.cargo/bin:$XNUDEPS/host/bin:$THEOS/toolchain/linux/iphone/bin:$PATH"
export BUILD=24C69

FW_SRC="${1:-$(pwd)/out/fw}"
for fw in gen80200_gmu.bin gen80200_sqe.fw gen80200_aqe.fw gen80200_zap.mbn; do
    if [ ! -s "$FW_SRC/$fw" ]; then
        echo "ERROR: missing Adreno 840v2 firmware: $FW_SRC/$fw" >&2
        exit 1
    fi
done

# Auto-detect LLVM toolchain in WSL (prefer llvm-21 -> 20 -> 19 -> 18)
LLVM_DIR=""
for cand in /usr/lib/llvm-21/bin /usr/lib/llvm-20/bin /usr/lib/llvm-19/bin /usr/lib/llvm-18/bin; do
    if [ -x "$cand/clang" ] && [ -x "$cand/ld64.lld" ] && [ -x "$cand/llvm-nm" ]; then
        LLVM_DIR="$cand"
        break
    fi
done
if [ -z "$LLVM_DIR" ]; then
    echo "ERROR: need clang + ld64.lld + llvm-nm in /usr/lib/llvm-*/bin" >&2
    exit 1
fi
export LLVM="$LLVM_DIR"
echo "=== Using LLVM toolchain: $LLVM ==="
# LLVM 18/19 llvm-as does not support LLVM 20+ 'captures(none)' attribute in .ll fixtures; wrap llvm-as cleanly.
if [ "$LLVM_DIR" = "/usr/lib/llvm-18/bin" ] || [ "$LLVM_DIR" = "/usr/lib/llvm-19/bin" ]; then
    COMPAT_BIN="$IOS/llvm-compat-bin"
    rm -rf "$COMPAT_BIN"
    mkdir -p "$COMPAT_BIN"
    for f in "$LLVM_DIR"/*; do
        ln -sf "$f" "$COMPAT_BIN/$(basename "$f")"
    done
    rm -f "$COMPAT_BIN/llvm-as"
    cat > "$COMPAT_BIN/llvm-as" <<LLVMASEOF
#!/bin/bash
set -euo pipefail
REAL_AS="$LLVM_DIR/llvm-as"
ARGS=()
IN_FILE=""
for a in "\$@"; do
    if [ -f "\$a" ] && [[ "\$a" == *.ll ]]; then
        IN_FILE="\$a"
    else
        ARGS+=("\$a")
    fi
done
if [ -n "\$IN_FILE" ]; then
    sed -E 's/captures\(none\)/nocapture/g; s/captures\([^)]*\)//g' "\$IN_FILE" | "\$REAL_AS" "\${ARGS[@]}" -
else
    exec "\$REAL_AS" "\$@"
fi
LLVMASEOF
    chmod +x "$COMPAT_BIN/llvm-as"
    # LLVM 18 does not ship built-in <ptrauth.h> (added in LLVM 19); provide non-PAC shim for arm64-apple-ios16.0.
    COMPAT_INC="$IOS/llvm-compat-inc"
    mkdir -p "$COMPAT_INC"
    cat > "$COMPAT_INC/ptrauth.h" <<'PTRAUTHEOF'
#ifndef __PTRAUTH_H
#define __PTRAUTH_H
#include <stdint.h>
typedef enum {
  ptrauth_key_asia = 0,
  ptrauth_key_asib = 1,
  ptrauth_key_asda = 2,
  ptrauth_key_asdb = 3,
  ptrauth_key_process_independent_code = ptrauth_key_asia,
  ptrauth_key_process_dependent_code = ptrauth_key_asib,
  ptrauth_key_process_independent_data = ptrauth_key_asda,
  ptrauth_key_process_dependent_data = ptrauth_key_asdb,
  ptrauth_key_function_pointer = ptrauth_key_process_independent_code,
  ptrauth_key_return_address = ptrauth_key_process_dependent_code,
  ptrauth_key_frame_pointer = ptrauth_key_process_dependent_data,
  ptrauth_key_block_function = ptrauth_key_asia,
  ptrauth_key_cxx_vtable_pointer = ptrauth_key_asda,
  ptrauth_key_method_list_pointer = ptrauth_key_asda,
  ptrauth_key_objc_isa_pointer = ptrauth_key_asda,
  ptrauth_key_objc_super_pointer = ptrauth_key_asda,
  ptrauth_key_block_descriptor_pointer = ptrauth_key_asda
} ptrauth_key;
typedef uintptr_t ptrauth_extra_data_t;
typedef uintptr_t ptrauth_generic_signature_t;
#define ptrauth_strip(__value, __key) (__value)
#define ptrauth_blend_discriminator(__pointer, __integer) ((ptrauth_extra_data_t)0)
#define ptrauth_sign_constant(__value, __key, __data) (__value)
#define ptrauth_sign_unauthenticated(__value, __key, __data) (__value)
#define ptrauth_auth_and_resign(__value, __old_key, __old_data, __new_key, __new_data) (__value)
#define ptrauth_auth_function(__value, __old_key, __old_data) (__value)
#define ptrauth_auth_data(__value, __old_key, __old_data) (__value)
#define ptrauth_string_discriminator(__string) ((ptrauth_extra_data_t)0)
#define ptrauth_type_discriminator(__type) ((ptrauth_extra_data_t)0)
#define ptrauth_sign_generic_data(__value, __data) ((ptrauth_generic_signature_t)0)
#define ptrauth_cxx_vtable_pointer(__key, __address_discrimination, __extra_discrimination)
#define __ptrauth(__key, __address, __extra)
#define __ptrauth_restricted_intptr(__key, __address, __extra)
#endif
PTRAUTHEOF
    for cc in clang clang++; do
        rm -f "$COMPAT_BIN/$cc"
        cat > "$COMPAT_BIN/$cc" <<CCEOF
#!/bin/bash
for a in "\$@"; do
    case "\$a" in
        -c|-E|-S|-x) exec "$LLVM_DIR/$cc" -idirafter "$COMPAT_INC" "\$@" ;;
    esac
done
exec "$LLVM_DIR/$cc" "\$@"
CCEOF
        chmod +x "$COMPAT_BIN/$cc"
    done
    export LLVM="$COMPAT_BIN"
    echo "=== Enabled LLVM-18 compat wrappers (llvm-as captures + ptrauth.h) ==="
fi
export PATH="$LLVM:$PATH"
export RUSTUP_USE_CURL=1
echo "=== WSL proxy env: http_proxy=${http_proxy:-${HTTP_PROXY:-<none>}} https_proxy=${https_proxy:-${HTTPS_PROXY:-<none>}} ==="

# Ensure rustup + Rust 1.99.1 + aarch64-apple-ios target (required by external/metal2vulkan/build.sh)
RUST_VER=1.99.1
if ! command -v rustup >/dev/null 2>&1; then
    echo "=== Installing rustup (Rust $RUST_VER) in WSL... ==="
    curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --default-toolchain "$RUST_VER" --profile minimal
    export PATH="$HOME/.cargo/bin:$PATH"
fi
if ! rustup toolchain list | grep -q "^$RUST_VER"; then
    echo "=== Installing Rust $RUST_VER + aarch64-apple-ios target... ==="
    rustup toolchain install "$RUST_VER" --profile minimal --target aarch64-apple-ios
elif ! rustup target list --toolchain "$RUST_VER" --installed 2>/dev/null | grep -qx aarch64-apple-ios; then
    echo "=== Adding aarch64-apple-ios target to Rust $RUST_VER... ==="
    rustup target add --toolchain "$RUST_VER" aarch64-apple-ios
fi

echo "=== [1/4] Building Turnip Vulkan driver for Adreno 840v2 (external/turnip/build.sh) ==="
if [ ! -s "$OBJ/libvulkan_freedreno.dylib" ]; then
    bash "$HAKIOS/external/turnip/build.sh"
else
    echo "  (reusing existing $OBJ/libvulkan_freedreno.dylib)"
fi

echo "=== [2/4] Building AdrenoMetal + metal2vulkan bridge (external/metal2vulkan/build.sh) ==="
if [ ! -s "$EXT/m2v/out/frontend.o" ] || [ ! -s "$EXT/m2v/out/libadreno_metal_bridge.a" ]; then
    bash "$HAKIOS/external/metal2vulkan/build.sh"
else
    echo "  (reusing existing $EXT/m2v/out/{frontend.o,libadreno_metal_bridge.a})"
fi

echo "=== [3/4] Building HakiosMetal with metal2vulkan (darwin/userland/metal27.sh) ==="
if [ -s "$OBJ/HakiosMetal" ] && [ "$(stat -c %s "$OBJ/HakiosMetal")" -gt 20000000 ] && [ ! "$EXT/m2v/out/frontend.o" -nt "$OBJ/HakiosMetal" ]; then
    echo "  (reusing existing metal2vulkan $OBJ/HakiosMetal)"
else
    bash "$HAKIOS/darwin/userland/metal27.sh"
fi

echo "=== [4/4] Repacking /hakios md1 with Adreno 840v2 firmware + Turnip + HakiosMetal (metal_m2v=1) ==="
if [ ! -e "$HOME/theos" ] && [ -d "$THEOS" ]; then
    ln -s "$THEOS" "$HOME/theos"
fi
mkdir -p "$IOS/fw-pudding/fw"
for fw in gen80200_gmu.bin gen80200_sqe.fw gen80200_aqe.fw gen80200_zap.mbn; do
    cp -f "$FW_SRC/$fw" "$IOS/fw-pudding/fw/$fw"
done
ADSP_FW_SRC="$(pwd)/out/fw_adsp"
if [ -s "$ADSP_FW_SRC/adsp.mdt" ]; then
    cp -f "$ADSP_FW_SRC"/adsp.* "$ADSP_FW_SRC"/adsp_dtb.* "$IOS/fw-pudding/fw/" 2>/dev/null || true
    echo "  Added SM8850 ADSP firmware from $ADSP_FW_SRC"
fi
WIFI_FW_SRC="$(pwd)/out/fw_wifi"
if [ -s "$WIFI_FW_SRC/amss20.bin" ]; then
    for wfw in amss20.bin phy_ucode20.elf aux_ucode20.elf regdb_xiaomi.bin tmel_peach_20.elf qdss_trace_config_v2.cfg wlan_mac.bin bdwlan.elf; do
        if [ -s "$WIFI_FW_SRC/$wfw" ]; then
            cp -f "$WIFI_FW_SRC/$wfw" "$IOS/fw-pudding/fw/$wfw"
        fi
    done
    if [ -s "$WIFI_FW_SRC/bd_p3.elf" ]; then
        cp -f "$WIFI_FW_SRC/bd_p3.elf" "$IOS/fw-pudding/fw/bd_p2.elf"
        echo "  Added WCN7880 (peach) Wi-Fi firmware from $WIFI_FW_SRC (Xiaomi 17 primary bd_p3.elf -> bd_p2.elf)"
    elif [ -s "$WIFI_FW_SRC/bd_p3s.elf" ]; then
        cp -f "$WIFI_FW_SRC/bd_p3s.elf" "$IOS/fw-pudding/fw/bd_p2.elf"
        echo "  Added WCN7880 (peach) Wi-Fi firmware from $WIFI_FW_SRC (Xiaomi 17 second-source bd_p3s.elf -> bd_p2.elf)"
    elif [ -s "$WIFI_FW_SRC/bd_p2.elf" ]; then
        cp -f "$WIFI_FW_SRC/bd_p2.elf" "$IOS/fw-pudding/fw/bd_p2.elf"
        echo "  Added WCN7880 (peach) Wi-Fi firmware from $WIFI_FW_SRC (bd_p2.elf)"
    fi
    if [ -s "$WIFI_FW_SRC/bd_p2.elf" ]; then
        cp -f "$WIFI_FW_SRC/bd_p2.elf" "$IOS/fw-pudding/fw/bdwlan.elf"
        echo "  Staged real bd_p2.elf as bdwlan.elf fallback (selectable via nw_pk_bd=1)"
    fi
fi

# Ensure keep-awake libhakios-backlight.dylib and 24C69 libhakios-sb.dylib are present
if [ ! -s "$OBJ/libhakios-sb.dylib" ] || [ ! -s "$OBJ/libhakios-backlight.dylib" ]; then
    bash build_24c69_sb_root.sh
fi

# Temporarily move unused 13MB libhakios-air.dylib out of $OBJ during packing so md1 stays well under Fastboot max size
AIR_BAK=""
if [ -f "$OBJ/libhakios-air.dylib" ]; then
    AIR_BAK="$IOS/libhakios-air.dylib.bak"
    mv -f "$OBJ/libhakios-air.dylib" "$AIR_BAK"
fi
cleanup_air() {
    if [ -n "$AIR_BAK" ] && [ -f "$AIR_BAK" ]; then
        mv -f "$AIR_BAK" "$OBJ/libhakios-air.dylib" || true
    fi
}
trap cleanup_air EXIT

TMP_ROOT="$IOS/root26-darwin-pudding-m2v.sh"
python3 - << 'PYEOF'
import os
from pathlib import Path

hakios = Path(os.environ['HAKIOS'])
ios = Path(os.environ['IOS'])
src = (hakios / 'darwin/userland/root26-darwin.sh').read_text()

src = src.replace(
    'RN=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)',
    f'RN="{hakios}/darwin"',
    1,
)
old_fw = 'if [ -n "$BOARD" ] && [ -d "$IOS_REPO/firmware/$BOARD/fw" ]; then'
assert old_fw in src, 'fw anchor not found in root26-darwin.sh'
new_fw = f'''if [ -d "{ios}/fw-pudding/fw" ]; then
\tcp -r "{ios}/fw-pudding/fw" "$T/fw"
\tPLAIN=(--plain fw)
\techo "  firmware of pudding (Adreno 840v2): $(find "$T/fw" -type f | wc -l) files"
elif [ -n "$BOARD" ] && [ -d "$IOS_REPO/firmware/$BOARD/fw" ]; then'''
src = src.replace(old_fw, new_fw, 1)

# Prune any /hakios/lib/*.dylib lines in inject.conf whose dylib was not built (e.g. libhakios-audiotune.dylib on 24C69),
# otherwise dyld aborts the target daemon (such as audiomxd) at launch due to missing DYLD_INSERT_LIBRARIES!
old_conf = 'conf.write_text(text)'
assert old_conf in src, 'conf.write_text anchor not found in root26-darwin.sh'
new_conf = '''kept = []
for ln in lines:
    parts = ln.split()
    if parts and parts[0].startswith('/hakios/lib/'):
        rel = parts[0][len('/hakios/'):]
        if not (conf.parent.parent / rel).exists():
            print(f'  (pruned missing dylib from inject.conf: {parts[0]} -> {" ".join(parts[1:])})')
            continue
    kept.append(ln)
text = '\\n'.join(kept) + '\\n'
conf.write_text(text)'''
src = src.replace(old_conf, new_conf, 1)

(ios / 'root26-darwin-pudding-m2v.sh').write_text(src)
PYEOF

# Ensure libhakios-wifid.dylib is built and /hakios/bin/net_test wifi runs at boot for en0 DHCP/configd
if [ ! -s "$OBJ/libhakios-wifid.dylib" ] && [ -f "$HAKIOS/components/wifi/inject_wifid.c" ]; then
    "$LLVM/clang" --target=arm64-apple-ios16.0 -isysroot "$DARWIN_SDK" -O2 -dynamiclib \
        -install_name /hakios/lib/libhakios-wifid.dylib -lobjc -fuse-ld=lld \
        -o "$OBJ/libhakios-wifid.dylib" "$HAKIOS/components/wifi/inject_wifid.c" && "$LDID" -S "$OBJ/libhakios-wifid.dylib" || true
fi
if [ -f "$IOS/rc.jobs.diag" ] && ! grep -q "net_test wifi" "$IOS/rc.jobs.diag"; then
    printf '\n/hakios/bin/net_test wifi &\n' >> "$IOS/rc.jobs.diag"
fi

BOARD=none RC_JOBS="$IOS/rc.jobs.diag" bash "$TMP_ROOT"
cp -f "$IOS/root26-darwin.apfs" "$IOS/root26-darwin-24c69-m2v.apfs"
cp -f "$IOS/root26-darwin.apfs" "$IOS/root26-darwin-24c69-m2v-adsp.apfs"
ls -lh "$IOS/root26-darwin-24c69-m2v-adsp.apfs" "$OBJ/libvulkan_freedreno.dylib" "$OBJ/HakiosMetal"
echo "=== 24C69 Adreno 840v2 Turnip + metal2vulkan + ADSP /hakios md1 ready ==="
