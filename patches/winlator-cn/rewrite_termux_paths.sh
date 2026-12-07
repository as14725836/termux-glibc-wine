#!/usr/bin/env bash
# 把补丁/脚本里硬编码的 Termux 路径改写为 Winlator 的 rootfs 路径。
#
# 背景：仓库里面向 Termux 的补丁（如 patches/dwproton/03-tgmux-shm-path.patch）
# 会把 wine 的 temp 目录、machine-id、Z: 盘根目录等写死成
#   /data/data/com.termux/files/usr/tmp
# 这类字符串会进到编译产物的常量里。装到 Winlator 里运行时，app 没有访问
# com.termux 目录的权限，于是 wineserver 直接失败：
#   wine: chdir to /data/data/com.termux/files/usr/tmp/.wine-<pid>/server-xxx : Permission denied
#
# 映射关系（对齐 hostei33/Wine-Builds 的 winlator 环境）：
#   /data/data/com.termux/files/usr/glibc  ->  $ANDROID_PREFIX        (.../imagefs/usr)
#   /data/data/com.termux/files            ->  $ANDROID_ROOTFS        (.../imagefs)
#
# 用法: rewrite_termux_paths.sh <wine 源码目录>

set -u

SRC="${1:?用法: rewrite_termux_paths.sh <wine 源码目录>}"
ROOTFS="${ANDROID_ROOTFS:-/data/data/com.winlator/files/imagefs}"
PREFIX="${ANDROID_PREFIX:-${ROOTFS}/usr}"

TERMUX_FILES="/data/data/com.termux/files"
TERMUX_GLIBC="${TERMUX_FILES}/usr/glibc"

if [ ! -d "$SRC" ]; then
  echo "[winlator-path] 源码目录不存在: $SRC" >&2
  exit 1
fi

cd "$SRC" || exit 1

mapfile -t FILES < <(
  grep -rl --binary-files=without-match 'com\.termux/files' . 2>/dev/null \
    | grep -v '^\./\.git/' || true
)

if [ ${#FILES[@]} -eq 0 ]; then
  echo "[winlator-path] 源码树里没有 Termux 路径，跳过"
  exit 0
fi

# 先替换更长的 glibc 前缀，避免留下 .../usr/glibc 这种错误路径
sed -i "s|${TERMUX_GLIBC}|${PREFIX}|g" "${FILES[@]}"
sed -i "s|${TERMUX_FILES}|${ROOTFS}|g" "${FILES[@]}"

echo "[winlator-path] 已改写 ${#FILES[@]} 个文件: ${TERMUX_FILES} -> ${ROOTFS}"

RESIDUAL="$(grep -rl --binary-files=without-match 'com\.termux/files' . 2>/dev/null | grep -v '^\./\.git/' || true)"
if [ -n "$RESIDUAL" ]; then
  echo "[winlator-path] WARN: 仍有残留:" >&2
  echo "$RESIDUAL" | head -10 >&2
fi
