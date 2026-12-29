#!/bin/bash
set -o pipefail
export XNU_SRC=/opt/work/pudding-build-ext4/trial-v20-4kjb1wsn-cdc/xnu
export XNUDEPS=/opt/work/pudding-build-ext4/trial-v20-4kjb1wsn-cdc/deps
source /root/darwin_kernel/darwin/kernel/env.sh
source /root/darwin_kernel/darwin/kernel/lib.sh || true
K=$DARWIN_KERNEL
JOBS=22
export PATH=$XNUDEPS/host/bin:$PATH
KERNEL_CONFIG=DEVELOPMENT
ARCH_CONFIG=ARM64
MACHINE_CONFIG=BCM2837
UPSTREAM_TAG=$(cat $K/UPSTREAM | grep -o 'xnu-[0-9.]*' | head -1)
[ -n "$UPSTREAM_TAG" ] || UPSTREAM_TAG=xnu-12377.121.6
XNU_ARCH=arm64
BUILD_WERROR=0
BUILD_LTO=0
WIFI_OBJECT=$XNUDEPS/build/ath11k/out/ath11k.o
[ -f "$WIFI_OBJECT" ] || WIFI_OBJECT=
HOST_CC="clang -include $XNUDEPS/hostinc/hostcompat.h -I$XNUDEPS/hostinc -Wno-unused-command-line-argument -Wno-error=implicit-function-declaration"
echo "XNU_SRC=$XNU_SRC XNUDEPS=$XNUDEPS ARCH=$ARCH_CONFIG MACH=$MACHINE_CONFIG KCFG=$KERNEL_CONFIG XNU_ARCH=$XNU_ARCH JOBS=$JOBS UPSTREAM=$UPSTREAM_TAG"
cd "$XNU_SRC" && XNU_KERNEL_BUILD=1 make DEFAULT_TARGET=build DARWIN_OBJECTS="$WIFI_OBJECT" \
  SDKROOT=iphoneos ARCH_CONFIGS="$ARCH_CONFIG" MACHINE_CONFIGS="$MACHINE_CONFIG" \
  KERNEL_CONFIGS="$KERNEL_CONFIG" ARCH_STRING_FOR_CURRENT_MACHINE_CONFIG=$XNU_ARCH \
  RC_DARWIN_KERNEL_VERSION=${UPSTREAM_TAG#xnu-} \
  BUILD_WERROR="$BUILD_WERROR" BUILD_LTO="$BUILD_LTO" DO_CTFMERGE=0 BUILD_DSYM=0 PLUTIL=plutil \
  HOST_CC="$HOST_CC" HOST_FLEX=flex HOST_BISON=bison HOST_GM4=m4 CC=xnu-clang CXX=xnu-clang++ LOGCOLORS=n -j$JOBS
echo "BUILD_RC=$?"
