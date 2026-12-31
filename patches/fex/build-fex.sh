#!/usr/bin/env bash
# Shared Wine/Hangover DLL build; standalone CI may provide explicit overrides.
set -euo pipefail
JOBS=${FEX_BUILD_JOBS:-8}
BUILD_TYPE=${FEX_BUILD_TYPE:-Release}
[[ $JOBS =~ ^[1-9][0-9]*$ ]] || { echo 'Invalid job count'; exit 1; }
mkdir -p /opt/toolchain-downloads
if [[ ${FEX_CUSTOM_TOOLCHAIN:-false} == true ]]; then
  FEX_LLVMMINGW_NAME=${LLVMMINGW_NAME:?}
  export PATH="/opt/${FEX_LLVMMINGW_NAME}/bin:${PATH}"
else
  FEX_LLVMMINGW_TAG="20250920"
  FEX_LLVMMINGW_NAME="llvm-mingw-${FEX_LLVMMINGW_TAG}-ucrt-ubuntu-22.04-x86_64"
  FEX_LLVMMINGW_DIR="/opt/${FEX_LLVMMINGW_NAME}"

  if [ ! -d "${FEX_LLVMMINGW_DIR}" ]; then
    cd /opt
    ARCHIVE="/opt/toolchain-downloads/fex-${FEX_LLVMMINGW_NAME}.tar.xz"
    if [ ! -s "$ARCHIVE" ]; then
      curl -fSL --retry 3 -o "$ARCHIVE" "https://github.com/bylaws/llvm-mingw/releases/download/${FEX_LLVMMINGW_TAG}/${FEX_LLVMMINGW_NAME}.tar.xz"
    fi
    tar -xJf "$ARCHIVE"
  fi

  export PATH="${FEX_LLVMMINGW_DIR}/bin:${PATH}"

  echo "=== FEX 交叉工具链检查 ==="

  for T in \
    arm64ec-w64-mingw32-clang \
    arm64ec-w64-mingw32-clang++ \
    arm64ec-w64-mingw32-dlltool \
    aarch64-w64-mingw32-clang \
    aarch64-w64-mingw32-clang++ \
    aarch64-w64-mingw32-dlltool
  do
    printf '%-38s ' "${T}"
    command -v "${T}" || echo MISSING
  done

  # ---------- 2) FEX 源码（Hangover 使用的 arm64ec 分支）----------
fi

if [[ ${FEX_CUSTOM_SOURCE:-false} != true ]]; then
  rm -rf /opt/fex-src

  git clone \
    --depth=1 \
    --branch arm64ec \
    --recurse-submodules \
    --shallow-submodules \
    https://github.com/AndreRH/FEX.git \
    /opt/fex-src

  cd /opt/fex-src

  if [[ ${FEX_STANDALONE:-false} == true ]]; then
    echo 'FEX_REPO=AndreRH/FEX' >> "$GITHUB_ENV"
    echo 'FEX_REF=arm64ec' >> "$GITHUB_ENV"
  fi
fi
cd /opt/fex-src
# ---- 版本标签：depth=1 克隆既没有祖先链也没有上游 FEX-* 标签，git describe 只能看到
# ---- 打在 HEAD 上的 hangover-*，独立构建的发布名会变成 fex-hangover-12.0-rc3…
# ---- 这里用 blobless 加深历史（只补提交/树），再把「本地已有提交」对应的上游标签
# ---- 补成轻量标签；不整仓拉标签，避免为历史标签再下几十 MB。
fex_sync_tags() {
  local n _sha
  local remote_tags=/tmp/fex-remote-tags.txt
  local local_commits=/tmp/fex-local-commits.txt
  local local_tags=/tmp/fex-local-tags.txt
  if ! git ls-remote --tags origin 'refs/tags/FEX-*' 'refs/tags/hangover-*' > "${remote_tags}" 2>/dev/null \
     || [ ! -s "${remote_tags}" ]; then
    echo "[fex-version] WARN: 远端标签列表获取失败"
    return 1
  fi
  git rev-list HEAD > "${local_commits}"
  awk 'NR==FNR{k[$1]=1;next}
       {sha=$1; ref=$2; sub(/^refs\/tags\//,"",ref); sub(/\^\{\}$/,"",ref);
        if (ref ~ /^(FEX-|hangover-)/ && (sha in k)) print ref, sha}' \
      "${local_commits}" "${remote_tags}" > "${local_tags}" || true
  while read -r n _sha; do
    [ -n "${n}" ] || continue
    git tag -f "${n}" "${_sha}" >/dev/null 2>&1 || true
  done < "${local_tags}"
  echo "[fex-version] 上游标签匹配: $(cut -d' ' -f1 "${local_tags}" | tr '\n' ' ')"
  git describe --tags --match 'FEX-*' >/dev/null 2>&1
}
if [[ ${FEX_STANDALONE:-false} == true && ${FEX_CUSTOM_SOURCE:-false} != true ]]; then
  git fetch -q --deepen=300 --filter=blob:none --no-tags origin arm64ec 2>/dev/null \
    || git fetch -q --deepen=300 --no-tags origin arm64ec 2>/dev/null || true
  fex_sync_tags || true
  if ! git describe --tags --match 'FEX-*' >/dev/null 2>&1; then
    echo "[fex-version] 300 层内未命中 FEX-* 标签，继续加深历史"
    git fetch -q --deepen=1200 --filter=blob:none --no-tags origin arm64ec 2>/dev/null \
      || git fetch -q --deepen=1200 --no-tags origin arm64ec 2>/dev/null || true
    fex_sync_tags || true
  fi
  if git describe --tags --match 'FEX-*' >/dev/null 2>&1; then
    echo "[fex-version] FEX 上游版本 = $(git describe --tags --match 'FEX-*' --abbrev=7)"
  else
    echo "[fex-version] WARN: 仍未命中 FEX-* 标签，版本探测将退回 hangover-*"
  fi
fi
if [[ ${FEX_STANDALONE:-false} == true ]]; then
  echo "LLVMMINGW_NAME=${FEX_LLVMMINGW_NAME}" >> "$GITHUB_ENV"
  echo "/opt/${FEX_LLVMMINGW_NAME}/bin" >> "$GITHUB_PATH"
fi
git rev-parse HEAD
if [[ ${FEX_OFFICIAL_PATCHES:-false} != true ]]; then
  git log -1 --oneline || true

  # ---- [Termux patch] FEX stats 文件改到 /data/data/com.termux/files/usr/tmp（不再用 /dev/shm）----
  python3 "${GITHUB_WORKSPACE}/patches/fex/termux-shm-dir.py" /opt/fex-src

  # ---- [Termux patch] x86 DIV/IDIV 除数为 0 时必须抛 #DE / EXCEPTION_INT_DIVIDE_BY_ZERO ----
  # ARM64 的 udiv/sdiv 除零不陷入（返回 0），FEX 原实现直接静默继续执行。
  # Enigma 等壳用 div eax(0) 触发除零测试；不抛异常会被判定为模拟器并退出。
  if [ -f "${GITHUB_WORKSPACE}/patches/fex/div-zero-exception.py" ]; then
    echo "=== [Termux patch] FEX DIV/IDIV 除零 -> FAULT_SIGFPE (Windows #DE) ==="
    python3 "${GITHUB_WORKSPACE}/patches/fex/div-zero-exception.py" /opt/fex-src
  fi
  # ---- [Termux patch] 64 位 DIV/IDIV：Quotient/Remainder 与已 kill 的 Lower/Divisor 别名 ----
  # 分配器先把本指令被 kill 的源寄存器放回空闲池再分配目标（取编号最小的空闲），
  # 于是 Quotient 可能落到 Divisor 的宿主寄存器上；随后的 msub 读到被覆盖的除数，
  # 余数算成 Lower - q*q（q=1 时就是 key-1）-> 查表索引偏移 -> 解引用垃圾指针崩溃。
  # 改成先算进 scratch（TMP1..TMP4）再搬回 Quotient/Remainder。
  if [ -f "${GITHUB_WORKSPACE}/patches/fex/div-alias-safe.py" ]; then
    echo "=== [Termux patch] FEX 64 位 DIV/IDIV 别名安全 ==="
    python3 "${GITHUB_WORKSPACE}/patches/fex/div-alias-safe.py" /opt/fex-src \
      || { echo "::error::FEX DIV 别名安全补丁未应用"; exit 1; }
  fi
  # ---- [Termux patch] 异常 RIP 精确化：每条 x86 指令都写 _GuestOpcode RIP 表项 ----
  # RestoreRIPFromHostPC() 只能靠 block 内 RIP 表回推 guest RIP，而 RIP 表项只在
  # ExtendedDebugInfo(=Config.GDBSymbols()，需 ENABLE_GDB_SYMBOLS，未编入会 ERROR_AND_DIE)
  # 或指令有潜在内存访问时才发出。固定 ExtendedDebugInfo=true，SEH 里的 RIP 才是精确值。
  if [ -f "${GITHUB_WORKSPACE}/patches/fex/precise-fault-rip.py" ]; then
    echo "=== [Termux patch] FEX precise fault RIP (ExtendedDebugInfo=true) ==="
    python3 "${GITHUB_WORKSPACE}/patches/fex/precise-fault-rip.py" /opt/fex-src \
      || { echo "::error::FEX precise fault RIP 补丁未应用"; exit 1; }
  fi

  # ---- [Termux patch] full SMC 保留指令校验，不改写应用 JIT 页权限 ----
  if grep -q ProtectRWXIntervalsInternal /opt/fex-src/Source/Windows/Common/InvalidationTracker.cpp; then
    if git apply --reverse --check "${GITHUB_WORKSPACE}/patches/fex/full-smc.patch" >/dev/null 2>&1; then
      echo "full SMC page permission patch already applied"
    else
      git apply "${GITHUB_WORKSPACE}/patches/fex/full-smc.patch" || exit 1
      echo "Applied full SMC page permission patch"
    fi
  else
    echo "Skipping full SMC patch on legacy tracker"
  fi
  # ---- [Termux patch] mtrack 下对 guest RWX 页走 full 指令校验（混合 SMC 检测）----
  if [ -f "${GITHUB_WORKSPACE}/patches/fex/smc-mtrack-rwx-full.py" ]; then
    python3 "${GITHUB_WORKSPACE}/patches/fex/smc-mtrack-rwx-full.py" /opt/fex-src \
      || { echo "::error::FEX SMC 混合模式补丁未应用"; exit 1; }
  fi
  # ---- [Termux patch] DiskCache 多重块/SMC：命中路径按整段 span 登记代码页 + extents 自检 ----
  # 实测 ikkon_Claude3.7sonnet.exe 在 FEX_DISKCACHE=1 + FEX_MULTIBLOCK=1 下随机 0xC0000005；
  # 命中路径只登记被哈希的精确 extents 所在的页，in-block data 与多块空洞所在页漏登记，
  # guest 改写这些页时本 block 不失效 -> 旧宿主代码继续用旧数据。
  if [ -f "${GITHUB_WORKSPACE}/patches/fex/diskcache-smc-extents.py" ]; then
    echo "=== [Termux patch] FEX DiskCache SMC 区间 / extents 校验 ==="
    python3 "${GITHUB_WORKSPACE}/patches/fex/diskcache-smc-extents.py" /opt/fex-src \
      || { echo "::error::FEX DiskCache SMC 区间补丁未应用"; exit 1; }
  fi
  # ---- [Termux patch] DiskCache 多重块条目不缓存（FEX_DISKCACHE=1 + FEX_MULTIBLOCK=1 定点 0xC0000005）----
  # 实测：DISKCACHE=1 + MULTIBLOCK=0 正常；DISKCACHE=1 + MULTIBLOCK=1 每次都在 guest 0x409E7A
  # 取非法/NULL 地址（补了代码页 span 登记与 extents 自检后依旧复现）。磁盘条目只保存宿主代码
  # 与 entrypoint，重放后与现场编译的多块不等价 -> 只缓存单块编译单元，并把 FormatVersion +1
  # 让旧库里的多重块条目随 MachineBucketHash 变化被自动清理。
  if [ -f "${GITHUB_WORKSPACE}/patches/fex/diskcache-skip-multiblock.py" ]; then
    echo "=== [Termux patch] FEX DiskCache 跳过多重块缓存 ==="
    python3 "${GITHUB_WORKSPACE}/patches/fex/diskcache-skip-multiblock.py" /opt/fex-src \
      || { echo "::error::FEX DiskCache 多重块缓存跳过补丁未应用"; exit 1; }
  fi

  # ---- [termux-align] wine <-> libwow64fex WOW64 bridge interface alignment ----
  if [ -f "${GITHUB_WORKSPACE}/patches/fex/wow64-bridge-bytes.py" ]; then
    python3 "${GITHUB_WORKSPACE}/patches/fex/wow64-bridge-bytes.py" /opt/fex-src \
      && echo "OK: wow64 bridge interface alignment patch applied" \
      || echo "WARN: wow64 bridge alignment patch not applied (FEX layout changed?)"
  fi

  # ---- [termux-align] wine syscall 编号：跳过 Ntdll*WindowProc_*/NtCurrentTeb ----
  # FEX 的 ParseWineSyscallNumbers() 按“Nt* 导出按 RVA 排序后的下标 = syscall id”推算
  # wine 的 syscall 编号；但 wine 的 ntdll 多导出了 4 个以 Nt 开头却不是 syscall 的
  # 窗口过程桩（NtdllDefWindowProc_A/W、NtdllDialogWndProc_A/W，RVA 排在所有真
  # syscall 之前），导致编号整体 +4：
  #   NtAllocateVirtualMemory 0x18->0x1c、NtContinue 0x43->0x47、
  #   NtProtectVirtualMemory 0x50->0x54、NtRaiseException 0xcf->0xd3
  if [ -f "${GITHUB_WORKSPACE}/patches/fex/wine-syscall-numbers.py" ]; then
    python3 "${GITHUB_WORKSPACE}/patches/fex/wine-syscall-numbers.py" /opt/fex-src \
      || { echo "::error::wine syscall-id filter 补丁未应用"; exit 1; }
  fi
fi
build_dll() (
  local dir=$1 triple=$2 target=$3 dll="Bin/lib${3}.dll"
  mkdir -p "$dir"
  cd "$dir"
  cmake \
    -DCMAKE_BUILD_TYPE="$BUILD_TYPE" \
    -DCMAKE_C_COMPILER_LAUNCHER=/usr/bin/ccache \
    -DCMAKE_CXX_COMPILER_LAUNCHER=/usr/bin/ccache \
    -DCMAKE_TOOLCHAIN_FILE=../"${TOOLCHAIN_REL:-Data/CMake/toolchain_mingw.cmake}" \
    -DENABLE_LTO=False \
    -DENABLE_ASSERTIONS=False \
    -DTUNE_ARCH=generic \
    -DTUNE_CPU=none \
    -DMINGW_TRIPLE="$triple" \
    -DBUILD_TESTS=OFF \
    -DBUILD_TESTING=OFF \
    ..

  make -j"$JOBS" "$target"
  test -s "$dll"
  if [[ $BUILD_TYPE == Release ]]; then
    llvm-strip --strip-all "$dll" || echo 'WARN: keeping unstripped DLL'
  fi
  ls -lh "$dll"
)
if [[ ${FEX_BUILD_EC:-true} == true ]]; then
  build_dll build_ec arm64ec-w64-mingw32 arm64ecfex
fi
if [[ ${FEX_BUILD_PE:-true} == true ]]; then
  build_dll build_pe aarch64-w64-mingw32 wow64fex
fi
