#!/usr/bin/env bash
# Build the ARM64EC Wine CPU DLL (box64ec.dll) for Termux glibc Wine.
# The output is a PE DLL: it is loaded by Wine on the ARM64 Linux/Wine host,
# so no Termux-glibc linked ELF is produced here.
set -euo pipefail
JOBS=${BOX64EC_BUILD_JOBS:-8}
BUILD_TYPE=${BOX64EC_BUILD_TYPE:-Release}
REPO=${BOX64EC_SOURCE_REPO:-ptitSeb/box64}
REF=${BOX64EC_SOURCE_REF:-}
OUT=/opt/box64-ec
SRC=/opt/box64-ec-src
PIN="${GITHUB_WORKSPACE:-.}/patches/fex/box64ec-pin.txt"
[[ $JOBS =~ ^[1-9][0-9]*$ ]] || { echo 'Invalid job count'; exit 1; }
if [ -z "$REF" ] && [ -f "$PIN" ]; then
  REF=$(sed -n '1{s/#.*//;s/[[:space:]]//g;p;q}' "$PIN")
fi
REF=${REF:-main}

echo "box64ec source: ${REPO} @ ${REF}"
if ! command -v arm64ec-w64-mingw32-clang >/dev/null 2>&1; then
  for D in /opt/llvm-mingw-*/bin /tmp/llvm-mingw-*/bin; do
    [ -x "${D}/arm64ec-w64-mingw32-clang" ] || continue
    export PATH="${D}:${PATH}"
    echo "Using toolchain from ${D}"
    break
  done
fi
command -v arm64ec-w64-mingw32-clang
command -v arm64ec-w64-mingw32-dlltool

rm -rf "$SRC" "$OUT"
mkdir -p "$SRC" "$OUT"
git -C "$SRC" init -q
# Avoid checkout filters/credential prompts and keep the pinned tree pristine.
git -C "$SRC" remote add origin "https://github.com/${REPO}.git"
git -C "$SRC" fetch -q --depth=1 origin "$REF"
git -C "$SRC" checkout -q --detach FETCH_HEAD
git -C "$SRC" rev-parse HEAD

# Build only the PE module.  NOBOX64 skips the Linux box64 executable and
# keeps this usable on an x86_64 GitHub runner with the ARM64EC cross toolchain.
cmake -S "$SRC" -B "$SRC/build-box64ec" -G Ninja \
  -DCMAKE_TOOLCHAIN_FILE="$SRC/wine/toolchain_mingw_arm64ec.cmake" \
  -DCMAKE_BUILD_TYPE="$BUILD_TYPE" \
  -DARM64=ON \
  -DARM_DYNAREC=ON \
  -DNOBOX64=ON \
  -DARM64EC=ON \
  -DWOW64=OFF \
  -DBOX32=OFF \
  -DWINLATOR_GLIBC=ON
cmake --build "$SRC/build-box64ec" --target box64ec -j "$JOBS"

DLL="$(find "$SRC/build-box64ec" -name box64ec.dll -type f -print -quit)"
test -n "$DLL" && test -s "$DLL"
install -m0644 "$DLL" "$OUT/box64ec.dll"

echo "box64ec.dll machine/export precheck:"
file "$OUT/box64ec.dll"
ls -lh "$OUT/box64ec.dll"
