#!/bin/bash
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

RN="$HAKIOS/darwin" source "$HAKIOS/darwin/userland/env.sh"

$DYN -DHAKIOS_IOS27 -I"$OBJ" -I"$HAKIOS/include" -bundle -framework CoreFoundation \
    -o "$OBJ/HakiosAudio.raw" "$OBJ/audio_plugin_24c69.c"
"$PACSTRIP" macho "$OBJ/HakiosAudio.raw" "$OBJ/HakiosAudio"
rm -f "$OBJ/HakiosAudio.raw"
"$LDID" -S "$OBJ/HakiosAudio"
ls -lh "$OBJ/HakiosAudio"
