#!/usr/bin/env bash
# 把源码/补丁里硬编码的 Android 绝对路径改写为可配置的 Winlator rootfs 前缀。
#
# 背景：不同来源的 Wine 源码把运行时路径写死成不同的 Android 路径：
#   * Termux 面向的补丁（patches/dwproton/03-tgmux-shm-path.patch 等）写死
#     /data/data/com.termux/files/usr/tmp —— Winlator 无权限访问 com.termux，
#     wineserver 直接 chdir Permission denied。
#   * brunodev85 / as14725836 的 wine-10.10-custom（commit aa9e6c2c54
#     "server: Change paths to winlator rootfs"）把 wineserver 目录、z: 盘根、
#     nls 目录，以及 nsiproxy（b508ec51fa）的 ifaddrs 写死成
#     /data/data/com.winlator/files/rootfs —— 与本 workflow 的 Winlator-CN
#     布局（imagefs）不一致，且不跟随 android_rootfs 配置。
#
# 映射（对齐 hostei33/Wine-Builds 的 winlator-cn 环境）：
#   /data/data/com.termux/files/usr/glibc        ->  $ANDROID_PREFIX
#   /data/data/com.termux/files                  ->  $ANDROID_ROOTFS
#   /data/data/com.winlator/files/rootfs         ->  $ANDROID_ROOTFS
#     （rootfs/usr/... 随之变为 $ANDROID_PREFIX/...，因为 PREFIX = ROOTFS/usr）
#
# 用法: rewrite_termux_paths.sh <wine 源码目录>

set -u

SRC="${1:?用法: rewrite_termux_paths.sh <wine 源码目录>}"
ROOTFS="${ANDROID_ROOTFS:-/data/data/com.winlator/files/imagefs}"
PREFIX="${ANDROID_PREFIX:-${ROOTFS}/usr}"

TERMUX_FILES="/data/data/com.termux/files"
TERMUX_GLIBC="${TERMUX_FILES}/usr/glibc"
WINLATOR_LEGACY_ROOT="/data/data/com.winlator/files/rootfs"

if [ ! -d "$SRC" ]; then
  echo "[winlator-path] 源码目录不存在: $SRC" >&2
  exit 1
fi

cd "$SRC" || exit 1

mapfile -t FILES < <(
  grep -rl --binary-files=without-match -E 'com\.termux/files|com\.winlator/files/rootfs' . 2>/dev/null \
    | grep -v '^\./\.git/' || true
)

if [ ${#FILES[@]} -eq 0 ]; then
  echo "[winlator-path] 源码树里没有硬编码 Android 路径，跳过"
  exit 0
fi

# 先替换更长的前缀，避免留下 .../usr/glibc 这类错误路径
sed -i "s|${TERMUX_GLIBC}|${PREFIX}|g" "${FILES[@]}"
sed -i "s|${TERMUX_FILES}|${ROOTFS}|g" "${FILES[@]}"
# wine-10.10-custom 写死的旧 Winlator 根 -> 可配置前缀（幂等：目标等于旧根时 no-op）
sed -i "s|${WINLATOR_LEGACY_ROOT}|${ROOTFS}|g" "${FILES[@]}"

echo "[winlator-path] 已改写 ${#FILES[@]} 个文件: termux/winlator-rootfs -> ${ROOTFS}"

RESIDUAL="$(grep -rl --binary-files=without-match -E 'com\.termux/files|com\.winlator/files/rootfs' . 2>/dev/null | grep -v '^\./\.git/' || true)"
if [ -n "$RESIDUAL" ]; then
  echo "[winlator-path] WARN: 仍有残留:" >&2
  echo "$RESIDUAL" | head -10 >&2
fi
