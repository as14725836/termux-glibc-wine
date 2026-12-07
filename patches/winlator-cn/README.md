# Winlator-CN 专用补丁

本目录只服务 `.github/workflows/winlator-cn-wine.yml`。

**仓库里原有的 Termux 补丁与注入脚本一律不改动**，`termux-glibc-wine.yml` / `wine.yml` 的构建行为与以前完全一致；这里放的是同一套逻辑的 Winlator 变体。

## 路径约定

对齐 [hostei33/Wine-Builds](https://github.com/hostei33/Wine-Builds) 的 winlator 补丁环境（`.github/workflows/wine-Arm-winlator.yml`）：

| 用途 | 路径 |
|---|---|
| rootfs 前缀（原 Termux 的 `/data/data/com.termux/files`） | `/data/data/com.winlator/files/imagefs` |
| `$PREFIX`（原 Termux 的 `.../files/usr` 与 `.../files/usr/glibc`） | `/data/data/com.winlator/files/imagefs/usr` |
| 临时目录 | `/data/data/com.winlator/files/imagefs/usr/tmp` |

换包名（如 `com.winlator.cmod`）时，改 workflow 输入 `android_rootfs` 即可；本目录脚本也支持
`WINE_ANDROID_TMP` / `WINE_ANDROID_FILES` / `WINE_ANDROID_GLIBC` 覆盖默认值。

## 文件

| 文件 | 来源 | 差异 |
|---|---|---|
| `fix_winlator_paths.py` | `patches/wow64/fix_termux_wine_tmp.py` | 默认前缀改为 imagefs；`Z:` 映射改为「任意现有目标 → 目标前缀」（Winlator 树里原值是 `files/rootfs`，原版只匹配 `symlink( "/" ...)` 会 miss）；日志前缀 `[winlator-path]` |
| `winlator_env_tweaks.py` | `patches/termux-env/termux_env_tweaks.py` | 默认盘符映射前缀改为 imagefs |
| `inject_winlator_uffd_shm.py` | `patches/wow64/inject_termux_uffd_shm.py` | shm 兜底目录默认改为 imagefs/usr/tmp（注入标记保持 `termux_shm_open` 以保证幂等） |
| `fix_winlator_machine_id.py` | `patches/wow64/fix_termux_machine_id.py` | 默认目标 → `imagefs/usr/etc/machine-id`；环境变量改为 `WINE_ANDROID_MACHINE_ID` |
| `fix_winlator_zoneinfo.py` | `patches/wow64/fix_termux_zoneinfo.py` | 默认 → `imagefs/usr/share/zoneinfo`；环境变量改为 `WINE_ANDROID_ZONEINFO` / `WINE_ANDROID_LOCALTIME` |
| `dns-fix-winlator.patch` | `patches/adapted-11.18/termux-dns-fix.patch` | 仅把 `resolv.conf` 候选路径改为 imagefs，hunk 结构与原补丁一致 |

## 维护

上游脚本或补丁更新后，用同样的「复制 + 改默认路径」方式重新生成，不要直接改 Termux 版本。

`winlator-cn-wine.yml` 里所有路径注入都已指向本目录，**不再引用 `patches/wow64/` 或 `patches/termux-env/` 下的任何脚本**；
目标前缀仍由 workflow 输入 `android_rootfs` 派生，并以位置参数/环境变量显式传入，因此换包名时本目录脚本无需修改。
