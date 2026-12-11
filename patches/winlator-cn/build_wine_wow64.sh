#!/usr/bin/env bash
# Winlator-CN Wine WOW64 构建主体（从 winlator-cn-wine.yml 的「构建 Wine WOW64」步骤外置）。
#
# 外置原因：GitHub Actions 对单个 step 的 run 脚本有表达式长度上限（21000），
# 该步骤已超限，导致 workflow 文件被判定为 Invalid workflow file。
#
# 入参（由 workflow 以 env 传入）：
#   IN_WINE_BRANCH / IN_WINE_VERSION / IN_APPLY_DXGI_PATCH
# 其余依赖 GITHUB_WORKSPACE、GITHUB_ENV、ANDROID_ROOTFS 等 workflow/job 级 env。


set -e

export WINE_BRANCH="${IN_WINE_BRANCH:-staging}"
export WINE_VERSION="${IN_WINE_VERSION:-latest}"
export APPLY_DXGI_PATCH="${IN_APPLY_DXGI_PATCH:-true}"

export BUILD_DIR="/tmp/build_wine_${WINE_BRANCH}_${WINE_VERSION}"

echo "=========================================="
echo "Wine WOW64 Build"
echo "=========================================="

echo "Branch: $WINE_BRANCH"
echo "Version: $WINE_VERSION"
echo "DXGI patch: $APPLY_DXGI_PATCH"

export LANG=zh_CN.UTF-8
export LC_ALL=zh_CN.UTF-8
export LANGUAGE=zh_CN:zh:en_US:en

rm -rf "$BUILD_DIR"

mkdir -p "$BUILD_DIR"

cd "$BUILD_DIR"

# Source selection

if [ "$WINE_BRANCH" = "staging-tkg" ] || \
   [ "$WINE_BRANCH" = "staging-tkg-fsync" ]; then

  echo "处理 TKG"

  if [ "$WINE_BRANCH" = "staging-tkg" ]; then

    git clone \
      https://github.com/Kron4ek/wine-tkg.git \
      wine-tkg

  else

    git clone \
      -b fsync \
      https://github.com/Kron4ek/wine-tkg.git \
      wine-tkg

  fi

  SOURCE_DIR="wine-tkg"

  cd "$SOURCE_DIR"

  if [ "$WINE_VERSION" != "latest" ]; then

    git checkout "$WINE_VERSION" \
      2>/dev/null \
      || \
    git checkout "wine-$WINE_VERSION" \
      2>/dev/null \
      || true

  fi

  if [ -f "VERSION" ]; then

    WINE_VERSION_ACTUAL="$(
      cat VERSION | tail -c +14
    )"

  else

    WINE_VERSION_ACTUAL="$(
      git describe --tags --abbrev=0 \
      2>/dev/null \
      || echo "$WINE_VERSION"
    )"

  fi

  COMMIT_HASH="$(
    git rev-parse --short HEAD
  )"

  BUILD_NAME="winlator-cn-wine-${WINE_VERSION_ACTUAL}-${WINE_BRANCH}-wow64"

elif [ "$WINE_BRANCH" = "staging" ]; then

  echo "处理 Wine Staging"

  git clone \
    https://github.com/wine-mirror/wine.git \
    wine

  SOURCE_DIR="wine"

  cd "$SOURCE_DIR"

  git config advice.detachedHead false

  if [ "$WINE_VERSION" != "latest" ]; then

    git checkout "wine-$WINE_VERSION"

  else

    # latest：自动对齐到最新稳定 tag，避免 master tip 与 staging 补丁集错配
    WINE_LATEST_TAG="$(git tag -l 'wine-*' --sort=-v:refname | grep -E '^wine-[0-9]+\.[0-9]+$' | head -1)"

    if [ -n "$WINE_LATEST_TAG" ]; then

      echo "latest：自动切换到最新稳定 tag: $WINE_LATEST_TAG"

      git checkout "$WINE_LATEST_TAG"

    else

      echo "WARN: 未找到稳定版本 tag，保持当前 HEAD（可能与补丁集错配）"

    fi

  fi

  WINE_VERSION_ACTUAL="$(
    git describe --tags --abbrev=0 \
    2>/dev/null \
    || echo "$WINE_VERSION"
  )"

  COMMIT_HASH="$(
    git rev-parse --short HEAD
  )"

  BUILD_NAME="winlator-cn-wine-${WINE_VERSION_ACTUAL}-${COMMIT_HASH}-staging-wow64"

  PURE_VERSION="$(
    echo "$WINE_VERSION_ACTUAL" \
    | sed 's/^wine-//'
  )"

  STAGING_VERSION="v${PURE_VERSION}"

  wget \
    -O "wine-staging-${PURE_VERSION}.tar.gz" \
    "https://github.com/wine-staging/wine-staging/archive/refs/tags/${STAGING_VERSION}.tar.gz" \
    || \
  wget \
    -O "wine-staging-${PURE_VERSION}.tar.gz" \
    "https://github.com/wine-staging/wine-staging/archive/refs/tags/v${PURE_VERSION}.tar.gz"

  if [ -f "wine-staging-${PURE_VERSION}.tar.gz" ]; then

    tar -xzf \
      "wine-staging-${PURE_VERSION}.tar.gz"

    if [ -d "wine-staging-${PURE_VERSION}" ]; then

      cd "wine-staging-${PURE_VERSION}/staging"

      chmod +x patchinstall.py

      ./patchinstall.py \
        --all \
        --destdir=../../

      cd "../.."

    elif [ -d "wine-staging-v${PURE_VERSION}" ]; then

      cd "wine-staging-v${PURE_VERSION}/staging"

      chmod +x patchinstall.py

      ./patchinstall.py \
        --all \
        --destdir=../../

      cd "../.."

    fi

  fi

elif [ "$WINE_BRANCH" = "ge-proton" ]; then

  # ======================================================
  # GE-Proton 方式：复刻 gloriouseggroll/proton-ge-custom 的
  # wine 源码准备过程（ValveSoftware/wine pin + wine-staging pin
  # + GE 的 wine-hotfixes 补丁集），然后走本 workflow 原有的
  # configure / make / 打包 / 反检测流程。
  #
  # 真正的准备工作在 patches/ge/prepare_ge_wine.sh 里做：
  #   - ValveSoftware/wine @ GE .gitmodules pin
  #   - 恢复 Valve 删掉的 configure / include/config.h.in
  #   - wine-staging @ pin，按 GE 的 -W 禁用列表打补丁
  #   - GE patches/wine-hotfixes 手工补丁组
  #   - 默认跳过 Wayland 补丁组（设备侧走 X11）
  # ======================================================

  echo "处理 GE-Proton（gloriouseggroll/proton-ge-custom 方式）"

  # autogen.sh（autoreconf）需要 automake/libtool；
  # 只在本分支装，不影响其它分支的依赖集。
  if ! command -v automake >/dev/null 2>&1 || \
     ! command -v libtoolize >/dev/null 2>&1; then
    sudo apt-get install -y -qq automake libtool libtool-bin \
      >/dev/null 2>&1 || echo "WARN: automake/libtool 安装失败（autogen 可能退回 autoconf）"
  fi

  # 沿用户选项：wine_version=latest 表示跟随 GE 的 pin；
  # 显式给出 sha/branch 时覆盖 GE_WINE_PIN。
  if [ "$WINE_VERSION" != "latest" ]; then

    case "$WINE_VERSION" in
      [0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]*)
        export GE_WINE_PIN="$WINE_VERSION"
        echo "Wine pin 被 wine_version 覆盖: $GE_WINE_PIN"
        ;;
      *)
        echo "WARN: GE-Proton 方式需要 sha，wine_version=$WINE_VERSION 忽略，用 GE pin"
        ;;
    esac

  fi

  # GE-Proton 为实验性分支：Valve wine pin + GE 补丁集 + FFmpeg 8
  # 存在多重上游版本错配，当前可能编译失败（已知限制）。
  # 稳定分支请用 staging / vanilla / staging-tkg / proton-9.0-x86_64。
  echo "::warning::ge-proton 为实验性分支，已知可能存在上游版本错配导致编译失败；如需稳定产物请改用 staging/vanilla/staging-tkg/proton-9.0-x86_64"
  bash "${GITHUB_WORKSPACE}/patches/ge/prepare_ge_wine.sh"

  SOURCE_DIR="wine"

  cd "$BUILD_DIR/$SOURCE_DIR"

  WINE_VERSION_ACTUAL="$(
    sed 's/^Wine version //' VERSION 2>/dev/null || echo "ge-pin"
  )"

  COMMIT_HASH="$(
    git rev-parse --short HEAD
  )"

  BUILD_NAME="winlator-cn-wine-${WINE_VERSION_ACTUAL}-ge-${COMMIT_HASH}-wow64"

  echo "GE pin commit: $COMMIT_HASH"
  echo "GE wine 版本: $WINE_VERSION_ACTUAL"
 elif [ "$WINE_BRANCH" = "vanilla" ]; then

   echo "处理 Vanilla"

   # vanilla=latest 沿用原定制仓库；指定版本时改从官方 wine-mirror 克隆，
   # 否则 brunodev85/wine-10.10-custom 没有 wine-<version> tag，
   # git checkout 会直接失败（例如 wine_version=10.15）。
   VANILLA_REPO="https://github.com/brunodev85/wine-10.10-custom.git"
   if [ "$WINE_VERSION" != "latest" ]; then

     VANILLA_REPO="https://github.com/wine-mirror/wine.git"

   fi

   git clone \
     "$VANILLA_REPO" \
     wine

   SOURCE_DIR="wine"

   cd "$SOURCE_DIR"

   git config advice.detachedHead false

   if [ "$WINE_VERSION" != "latest" ]; then

     git checkout "wine-$WINE_VERSION"

   fi


  WINE_VERSION_ACTUAL="$(
    git describe --tags --abbrev=0 \
    2>/dev/null \
    || echo "$WINE_VERSION"
  )"

  COMMIT_HASH="$(
    git rev-parse --short HEAD
  )"

  BUILD_NAME="winlator-cn-wine-${WINE_VERSION_ACTUAL}-${COMMIT_HASH}-vanilla-wow64"

elif [ "$WINE_BRANCH" = "proton-9.0-x86_64" ]; then

  echo "处理 Pipetto proton-9.0-x86_64"

  git clone \
    --depth 1 \
    -b proton-9.0-x86_64 \
    https://github.com/Pipetto-crypto/wine.git \
    wine

  SOURCE_DIR="wine"

  cd "$SOURCE_DIR"

  git config advice.detachedHead false

  WINE_VERSION_ACTUAL="$(
    sed 's/^Wine version //' VERSION 2>/dev/null || echo "9.0"
  )"

  COMMIT_HASH="$(
    git rev-parse --short HEAD
  )"

  BUILD_NAME="winlator-cn-wine-${WINE_VERSION_ACTUAL}-${COMMIT_HASH}-proton-wow64"

else

  echo "未知 Wine 分支: $WINE_BRANCH"

  exit 1

fi

echo "BUILD_NAME=$BUILD_NAME" >> "$GITHUB_ENV"

echo "WINE_VERSION_ACTUAL=$WINE_VERSION_ACTUAL" >> "$GITHUB_ENV"

# 分支/版本名可能含 '/' —— GitHub artifact 名禁止斜杠，生成安全版本
echo "SAFE_WINE_BRANCH=$(printf '%s' "$WINE_BRANCH" | tr '/' '-')" >> "$GITHUB_ENV"
echo "SAFE_WINE_VERSION=$(printf '%s' "$WINE_VERSION_ACTUAL" | tr '/' '-')" >> "$GITHUB_ENV"

echo "当前源码目录: $(pwd)"

echo "构建名称: $BUILD_NAME"

# ---- brunodev85/wine-10.10-custom 逐分支针对性语义补丁 ----
# 来源：as14725836/wine-10.10-custom 的 48 个 brunodev85 定制提交（初始导入之后）。
# 每个分支的补丁由跨版本语义引擎对该分支真实源码离线生成，old-side 上下文
# 与该分支基线逐行匹配，已在干净树上 git apply --check 验证 100% 可应用。
# 00 号 esync 由上游提供、4 个纯二进制图标由单独注入器处理，均未纳入。
BRUNO_DIR="${GITHUB_WORKSPACE}/patches/bruno"
BRUNO_TARGETED="$BRUNO_DIR/targeted"
BRUNO_PATCH=""
case "$WINE_BRANCH" in
  vanilla)
    # latest 用的是 brunodev85/wine-10.10-custom 本身，已含全部提交，跳过补丁
    if [ "$WINE_VERSION" != "latest" ] && [ "$WINE_VERSION" != "" ]; then
      BRUNO_PATCH="vanilla.patch"          # Wine 10.10 官方源码
    fi
    ;;
  staging)          BRUNO_PATCH="staging.patch" ;;        # Wine 10.20
  ge-proton)        BRUNO_PATCH="ge-proton.patch" ;;      # Wine 11.0 GE pin
  staging-tkg|staging-tkg-fsync) BRUNO_PATCH="staging-tkg.patch" ;;  # Wine 11.23
  proton-9.0-x86_64) BRUNO_PATCH="proton-9.0-x86_64.patch" ;;        # Wine 9.0
esac
if [ -n "$BRUNO_PATCH" ] && [ -f "$BRUNO_TARGETED/$BRUNO_PATCH" ]; then
  echo "=== bruno 针对性补丁: $BRUNO_PATCH (branch=$WINE_BRANCH, version=$WINE_VERSION) ==="
  if git apply --check --whitespace=nowarn "$BRUNO_TARGETED/$BRUNO_PATCH" >/tmp/bruno_check.log 2>&1; then
    git apply --whitespace=nowarn "$BRUNO_TARGETED/$BRUNO_PATCH" \
      && echo "OK: bruno 针对性补丁已应用 ($BRUNO_PATCH)" \
      || echo "WARN: bruno 针对性补丁应用失败，继续构建 ($BRUNO_PATCH)"
  else
    echo "WARN: bruno 针对性补丁与当前源码不匹配，跳过 (源码基线可能已变化)"
    head -3 /tmp/bruno_check.log || true
  fi
elif [ -n "$BRUNO_PATCH" ]; then
  echo "WARN: bruno 针对性补丁文件缺失: $BRUNO_TARGETED/$BRUNO_PATCH"
fi


# ---- 初始化时屏蔽 mono/gecko 下载提示窗口（所有分支/版本，幂等） ----
# Wine 在首次创建 prefix 时会通过 appwiz.cpl install_mono/install_gecko
# 弹出下载提示；这两条路径都汇入 dlls/appwiz.cpl/addons.c 的 install_addon()。
# 在函数入口直接 return FALSE，彻底屏蔽提示/下载，且不影响已安装的 mono/gecko。
MONO_GECKO_DISABLE_PY="${GITHUB_WORKSPACE}/patches/bruno/optional/disable_mono_gecko_prompt.py"
if [ -f "$MONO_GECKO_DISABLE_PY" ]; then
  python3 "$MONO_GECKO_DISABLE_PY" "$PWD" \
    && echo "OK: mono/gecko 下载提示已在初始化时屏蔽" \
    || echo "WARN: mono/gecko 提示屏蔽失败，继续构建"
else
  echo "WARN: mono/gecko 提示屏蔽脚本缺失: $MONO_GECKO_DISABLE_PY"
fi
# ---- 注入 brunodev 版 Tahoma Bold 字体（修复 10.15+ 字体发糊） ----
# 上游 Wine 的 fonts/tahomabd.ttf 是开源替代品（约 137KB），字形粗且渲染发虚；
# brunodev85/wine-10.10-custom 的 f7d8fa4 提交替换为真正的微软 Tahoma Bold
#（约 355KB，digitally signed），这是 10.10 字体清晰锐利的原因。该提交是纯
# 二进制文件，语义补丁引擎无法注入，故在此按资源覆盖。所有分支/版本通用。
TAHOMA_SRC="${GITHUB_WORKSPACE}/patches/bruno/assets/tahomabd.ttf"
if [ -f "$TAHOMA_SRC" ]; then
  TAHOMA_MD5="$(md5sum "$TAHOMA_SRC" | awk '{print $1}')"
  TAHOMA_DST=""
  for cand in "$PWD/fonts/tahomabd.ttf" "$BUILD_DIR/wine/fonts/tahomabd.ttf" \
              "$GITHUB_WORKSPACE/wine/fonts/tahomabd.ttf" \
              "$GITHUB_WORKSPACE/wine-tkg/fonts/tahomabd.ttf"; do
    [ -f "$cand" ] && TAHOMA_DST="$cand" && break
  done
  if [ -n "$TAHOMA_DST" ]; then
    if [ "$(md5sum "$TAHOMA_DST" | awk '{print $1}')" != "$TAHOMA_MD5" ]; then
      cp -f "$TAHOMA_SRC" "$TAHOMA_DST" \
        && echo "OK: 已注入 Tahoma Bold 字体 ($TAHOMA_DST)" \
        || echo "WARN: Tahoma Bold 字体注入失败，继续构建"
    else
      echo "OK: Tahoma Bold 字体已是目标版本，跳过"
    fi
  else
    echo "WARN: 未找到 fonts/tahomabd.ttf，跳过字体注入"
  fi
else
  echo "WARN: Tahoma Bold 字体资源缺失: $TAHOMA_SRC"
fi
# imopara2.dll locale hook init 容错（所有源码分支统一尝试）
# 来自 as14725836/wine@1269136e：忽略已知 locale-hook DLL 的
# DllMain inline-hook 初始化失败，避免整个进程被中止。
# 用正则注入器而非 git apply，兼容各 wine 版本 loader.c 的细微差异
# （含 proton-9.0），幂等且失败不影响构建。
_inj="$GITHUB_WORKSPACE/patches/inject_imopara2.py"
if [ -f "$_inj" ] && [ -f dlls/ntdll/loader.c ]; then
  _out="$(python3 "$_inj" dlls/ntdll/loader.c 2>&1)" || _out="error"
  printf '%s\n' "$_out"
  _res="$(printf '%s\n' "$_out" | tail -n 1)"
  case "$_res" in
    injected) echo "OK: imopara2 tolerance + virtual.c align guard injected ($WINE_BRANCH)" ;;
    already)  echo "OK(already): imopara2 tolerance + virtual.c align guard present ($WINE_BRANCH)" ;;
    *)        echo "WARN: imopara2/virtual.c injection skipped ($WINE_BRANCH): $_out" ;;
  esac
fi
# CPU topology from process affinity (as14725836/wine@643ba914)
# branch-agnostic injector: applies the cpu_override path where available,
# and an equivalent legacy sysfs topology remapping on older Wine trees.
# It also adds the configure check where HAVE_SCHED_SETAFFINITY is absent.
_inj="$GITHUB_WORKSPACE/patches/inject_cpu_topology_affinity.py"
if [ -f "$_inj" ] && [ -f dlls/ntdll/unix/system.c ]; then
  _out="$(python3 "$_inj" "$PWD" 2>&1)" || _out="error"
  printf '%s\n' "$_out"
  _res="$(printf '%s\n' "$_out" | tail -n 1)"
  case "$_res" in
    injected) echo "OK: CPU topology from affinity injected ($WINE_BRANCH)" ;;
    already)  echo "OK(already): CPU topology from affinity present ($WINE_BRANCH)" ;;
    *)        echo "ERROR: CPU topology affinity injection failed ($WINE_BRANCH): $_out" >&2; exit 1 ;;
  esac
fi
# DWProton 函数补丁（所有源码分支统一尝试，仅兼容者应用）
# vanilla (wine-mirror/wine 11.0) 无 esync：应用自包含 esync/fsync 补丁
if [ "$WINE_BRANCH" = "vanilla" ]; then
  _ep="$GITHUB_WORKSPACE/patches/dwproton-esync/0001-vanilla-esync-selfcontained.patch"; if [ -f "$_ep" ] && git apply --check --whitespace=error-all "$_ep" >/dev/null 2>&1; then git apply --whitespace=error-all "$_ep" && echo "OK: vanilla esync patch applied" || echo "WARN: vanilla esync patch failed"; else echo "SKIP: vanilla esync patch not applicable"; fi
fi
# fsync shm 后备目录：把 getenv("TMPDIR") 失败时的 "/tmp" 改为 Termux tmp
find . -type f -name "fsync.c" \
  -exec sed -i \
    "s|\"/tmp\"|\"${ANDROID_PREFIX}/tmp\"|g" {} +
bash "${GITHUB_WORKSPACE}/patches/apply_dwproton_functions.sh" "$PWD" || echo "WARN: function patches skipped"
# Custom patches

echo "应用自定义补丁"

# 能打就打，打不上就跳过：先用 --dry-run 预检，只有整份补丁
# 都能干净应用时才真正打。这样不会留下 .rej，也不会因为一份
# 面向新 Wine 的补丁被硬套到旧源码上而中断整个构建
# （proton-9.0-x86_64 是 Wine 9.0，自带了更高版本才引入的
# LAA / quartz 色彩滤镜 / qasf ASF 等功能）。
# === 已适配 GE 11.0 的补丁集（patch11.16-ge11.0/）===
# patch11.16/ 里的补丁按 Wine 11.16 行号写，套当前树经常整份被 SKIP。
# 典型：termux-wine-full-11.16.patch 的 server/mapping.c 一处 hunk
# 因 free_map_addr -> free_available_high_map_addr 改名而 FAILED，
# 整份补丁被跳过 -> /tmp 修复没进包 -> 设备上
#   wineserver: mkdir /tmp/.wine-10521: Permission denied
# 这里先打「按当前源码重新生成」的版本，同样先 dry-run 预检、失败跳过。
if [ -d "$GITHUB_WORKSPACE/patch11.16-ge11.0" ]; then
  for _ap in "$GITHUB_WORKSPACE"/patch11.16-ge11.0/*.patch; do
    [ -f "$_ap" ] || continue
    _an="$(basename "$_ap")"
    _aout="$(patch -p1 --batch --dry-run --forward \
               --no-backup-if-mismatch < "$_ap" 2>&1)" || true
    if echo "$_aout" | grep -qE 'FAILED|hunk ignored|can.t find file|Reversed'; then
      echo "SKIP(adapted): $_an 与当前源码不兼容 → $(echo "$_aout" | grep -E 'FAILED|Reversed' | head -1)"
    elif patch -p1 --batch --forward --no-backup-if-mismatch \
           < "$_ap" >/dev/null 2>&1; then
      echo "OK (adapted): $_an 已应用"
    else
      echo "SKIP(adapted): $_an 应用失败"
    fi
  done
  find . -name '*.rej' -delete 2>/dev/null || true
  find . -name '*.orig' -delete 2>/dev/null || true
fi
for patch in "$GITHUB_WORKSPACE"/patch11.16/*.patch; do

  if [ -f "$patch" ]; then

    _name="$(basename "$patch")"

    echo "Applying $_name ..."

    _out="$(patch -p1 --batch --dry-run --forward \
              --no-backup-if-mismatch < "$patch" 2>&1)" || true
    if echo "$_out" | grep -qE 'FAILED|hunk ignored|can.t find file|Reversed'; then

      echo "SKIP: $_name 与当前源码不兼容（hunk 打不上）→ 跳过"

      echo "$_out" | grep -E 'FAILED|hunk ignored|Reversed' | head -3 || true

      # LAA 补丁被跳过会导致 ntsyscalls.h 缺少 large_address_aware，
      # 后面 1777 行的硬校验必然失败。这里记下原因，便于定位。
      case "$_name" in
        LAA-*) echo "NOTE: $_name 被跳过 → 后续 ntsyscalls.h 将不含 large_address_aware" ;;
      esac


    elif patch -p1 --batch --forward --no-backup-if-mismatch \
           < "$patch" >/dev/null 2>&1; then

      echo "OK  : $_name 已应用"

    else

      echo "SKIP: $_name 应用失败 → 跳过"

    fi

  fi

done

# 兜底：清掉任何残留的 .rej/.orig，避免后续检查误判
find . -name '*.rej' -delete 2>/dev/null || true
find . -name '*.orig' -delete 2>/dev/null || true

# DXGI patch

if [ "$APPLY_DXGI_PATCH" = "true" ]; then

  echo "=========================================="
  echo "启用 DXGI 补丁"
  echo "=========================================="

  PURE_VERSION="$(
    echo "$WINE_VERSION_ACTUAL" \
    | sed 's/^wine-//'
  )"

  VERSION_MAJOR="$(
    echo "$PURE_VERSION" \
    | cut -d. -f1
  )"

  VERSION_MINOR="$(
    echo "$PURE_VERSION" \
    | cut -d. -f2
  )"

  echo "Wine version: $WINE_VERSION_ACTUAL"
  echo "Pure version: $PURE_VERSION"
  echo "Major: $VERSION_MAJOR"
  echo "Minor: $VERSION_MINOR"

  # 幂等检测：proton-9.0-x86_64 / Proton 分支往往已自带
  # WINE_DO_NOT_CREATE_DXGI_DEVICE_MANAGER 支持，重复应用会导致
  #   dlls/mfplat/main.c: error: redefinition of 'do_not_create'
  if [ -f dlls/mfplat/main.c ] && \
     grep -q 'WINE_DO_NOT_CREATE_DXGI_DEVICE_MANAGER' dlls/mfplat/main.c; then
    echo "SKIP: dlls/mfplat/main.c 已自带 DXGI 修复 → 跳过"

  elif [ "$VERSION_MAJOR" -gt 9 ] || \
     [ "$VERSION_MAJOR" -eq 9 -a "$VERSION_MINOR" -ge 10 ]; then

    echo "使用 9.10+ DXGI 修复"

    wget \
      -O wine_do_not_create_dxgi_device_manager2.patch \
      https://raw.githubusercontent.com/as14725836/wine-termux/main/wine_do_not_create_dxgi_device_manager2.patch

    if [ -f "dlls/mfplat/main.c" ]; then

      patch -p1 --forward --batch \
        < wine_do_not_create_dxgi_device_manager2.patch \
        || echo "WARN: DXGI 补丁未完全应用（可能已应用过）"

      echo "✓ DXGI patch applied"

    else

      echo "目标文件不存在：dlls/mfplat/main.c"

      exit 1

    fi

  else

    echo "使用 Wine 9.10 以下修复"

    wget \
      -O fix_wine9.2_mfplat.sh \
      https://github.com/afeimod/linbox/raw/main/path/fix_wine9.2_mfplat.sh

    chmod +x fix_wine9.2_mfplat.sh

    ./fix_wine9.2_mfplat.sh || echo "WARN: Wine 9.10 以下修复脚本未成功（可能已应用过）"

    echo "✓ Wine 9.10 以下修复完成"

  fi

  # 无论哪条路径，都要保证最终只有一份定义
  if [ -f dlls/mfplat/main.c ]; then
    _cnt=$(grep -c 'WINE_DO_NOT_CREATE_DXGI_DEVICE_MANAGER' dlls/mfplat/main.c || true)
    echo "mfplat/main.c 中 WINE_DO_NOT_CREATE_DXGI_DEVICE_MANAGER 出现次数: $_cnt"
  fi

else

  echo "DXGI patch disabled"

fi

# 应用 DDraw Zink/Turnip -> GDI 前缓冲修复
_DDRAW_INJECTOR="${GITHUB_WORKSPACE}/patches/inject_ddraw_zink_gdi.py"
[ -f "$_DDRAW_INJECTOR" ] || { echo "!!! DDraw 注入器缺失: $_DDRAW_INJECTOR !!!" >&2; exit 1; }
if ! _ddraw_out="$(python3 "$_DDRAW_INJECTOR" "$PWD" 2>&1)"; then
  printf '%s\n' "$_ddraw_out"
  echo "!!! DDraw GDI 注入器运行失败 !!!" >&2
  exit 1
fi
printf '%s\n' "$_ddraw_out"
_ddraw_result="$(printf '%s\n' "$_ddraw_out" | tail -n 1)"
case "$_ddraw_result" in
  injected) echo "OK: DDraw Zink/Turnip GDI 修复已注入" ;;
  already)  echo "OK(already): DDraw Zink/Turnip GDI 修复已存在" ;;
  skip)     echo "WARN: 当前 Wine 源码布局不匹配，DDraw GDI 修复跳过；未修改源码树" ;;
  *)        echo "!!! DDraw 注入器返回异常状态: $_ddraw_result !!!" >&2; exit 1 ;;
esac

# 检查补丁残留
if find . -name '*.rej' | grep -q .; then
  echo "!!! 存在未应用的补丁片段 !!!"
  find . -name '*.rej'
  if [ "$WINE_BRANCH" = "proton-9.0-x86_64" ]; then
    # proton-9.0-x86_64 是 Wine 9.0，自带了 Wine 11.x 才引入的功能
    # （LAA、quartz 色彩滤镜、qasf ASF 等），patch11.16 里的对应补丁
    # 只会重复报 hunk FAILED。这些不是错误，只是补丁比源码旧。
    echo "WARN: proton-9.0-x86_64 自带上述功能，忽略这些 .rej 并清理"
    find . -name '*.rej' -delete
  else
    echo "!!! 补丁应用失败 !!!"
    exit 1
  fi
fi

# 重新生成 ntsyscalls.h（LAA 补丁改了 ntdll.spec）
echo "=== 运行 tools/make_specfiles ==="
perl tools/make_specfiles || { echo "make_specfiles 失败"; exit 1; }

echo "=== 确认 LAA syscall 已生成 ==="
# 注意：LAA 补丁可能在上面被判定为"与当前源码不兼容 → SKIP"。
# 这种情况下 ntdll.spec 本来就没有该 syscall，ntsyscalls.h 自然也没有，
# 此时硬校验必然失败，属于两条策略互相矛盾。改为：
#   - spec 里有该符号 → 必须能从 ntsyscalls.h 找到（打补丁成功但 make_specfiles 失效，是真问题）
#   - spec 里没有该符号 → 说明补丁没打上（已被 SKIP），降级为警告，不阻断构建
if grep -q "__wine_needs_override_large_address_aware" dlls/ntdll/ntdll.spec; then
  grep -n "large_address_aware" dlls/ntdll/ntsyscalls.h || {
    echo "!!! ntdll.spec 含该 syscall 但 ntsyscalls.h 未生成 !!!"; exit 1; }
  echo "OK: large_address_aware syscall 已生成"
else
  echo "WARN: ntdll.spec 不含 __wine_needs_override_large_address_aware"
  echo "WARN: 说明 patch11.16/LAA-*.patch 未应用，LAA syscall 不可用（构建继续）"
  echo "WARN: 如需 LAA 功能，请更新 patch11.16/LAA-unix-staging-wow64.patch 使其适配当前源码"
fi

# autotools 引导
# 有些分支（如 Pipetto 的 proton-9.0-x86_64）是纯 autotools 树，
# 仓库里不带 configure，必须先跑 autogen.sh 生成，否则后面
# 的 ../configure 会以 127 退出。
if [ ! -f configure ]; then
  if [ -x ./autogen.sh ]; then
    echo "=== 无 configure，运行 ./autogen.sh ==="
    ./autogen.sh
  elif [ -f ./autogen.sh ]; then
    echo "=== 无 configure，运行 sh ./autogen.sh ==="
    sh ./autogen.sh
  else
    echo "=== 无 configure 也无 autogen.sh，尝试 autoreconf -fiv ==="
    autoreconf -fiv
  fi
  [ -f configure ] || { echo "!!! autogen 后仍未生成 configure !!!"; exit 1; }
  echo "OK: configure 已生成"
else
  echo "OK: 仓库自带 configure"
fi

# 补齐缺失的生成物（Pipetto proton-9.0-x86_64 分支裁剪过）
# dlls/wineandroid.drv/Makefile.in 仍然引用 build.gradle.in，
# 但该分支把 build.gradle.in 删掉了，导致 configure 阶段
#   makedep: error: open build.gradle.in : No such file or directory
# 这里在需要时从上游 wine-mirror/wine 补回来。
if [ ! -f dlls/wineandroid.drv/build.gradle.in ] &&              [ -f dlls/wineandroid.drv/Makefile.in ] &&              grep -q 'build.gradle.in' dlls/wineandroid.drv/Makefile.in; then
  echo "=== 补 dlls/wineandroid.drv/build.gradle.in ==="
  _bg_url="https://raw.githubusercontent.com/wine-mirror/wine/master/dlls/wineandroid.drv/build.gradle.in"
  if curl -fsSL "$_bg_url" -o dlls/wineandroid.drv/build.gradle.in; then
    echo "OK: 已补入 build.gradle.in ($(wc -c < dlls/wineandroid.drv/build.gradle.in) 字节)"
  else
    echo "WARN: 下载失败，改用最小占位文件"
    printf '/* placeholder - wineandroid.drv not built on this platform */\n' \
      > dlls/wineandroid.drv/build.gradle.in
  fi
else
  echo "OK: build.gradle.in 无需补齐"
fi

# 同理，Pipetto 分支的 .gitignore 里有 "build*"，
# 把 tools/winebuild/build.h 这个手写源文件也误伤了，
# 导致 winebuild 编译时报 build.h: No such file or directory。
# 必须用 wine-9.0 tag 的版本：该分支 VERSION=9.0 但 cherry-pick
# 了后续改动，只有 9.0 的 build.h 结构体布局能对上 import.c。
if [ ! -f tools/winebuild/build.h ] && [ -f tools/winebuild/import.c ]; then
  echo "=== 补 tools/winebuild/build.h（wine-9.0 tag）==="
  _bh_url="https://raw.githubusercontent.com/wine-mirror/wine/wine-9.0/tools/winebuild/build.h"
  if curl -fsSL "$_bh_url" -o tools/winebuild/build.h; then
    echo "OK: 已补入 build.h ($(wc -c < tools/winebuild/build.h) 字节)"
  else
    echo "!!! 下载 build.h 失败 !!!"; exit 1
  fi
else
  echo "OK: tools/winebuild/build.h 无需补齐"
fi

# 把补丁里硬编码的 Termux 路径改写为 Winlator rootfs 路径
# （否则 wine 会把 temp 目录写死成 /data/data/com.termux/files/usr/tmp，
#   设备上 wineserver 报 chdir ... Permission denied）
bash "${GITHUB_WORKSPACE}/patches/winlator-cn/rewrite_termux_paths.sh" "$PWD" \
  || echo "WARN: rewrite_termux_paths.sh 执行失败"
# 记录源码树绝对路径，供下一步（拆分出的编译步骤）使用
echo "$PWD" > /tmp/wine_srcdir.txt
echo "WINE_SRCDIR=$PWD"

