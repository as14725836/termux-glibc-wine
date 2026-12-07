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
| `build_wine_wow64.sh` | 从 workflow 的「构建 Wine WOW64」步骤外置 | 该步骤 run 脚本原为 18128 字符（20892 字节），超出 GitHub 单 step 表达式长度上限 21000，导致 `Invalid workflow file`；外置后 step 仅剩一行调用，入参通过 `IN_WINE_BRANCH` / `IN_WINE_VERSION` / `IN_APPLY_DXGI_PATCH` 传入 |
## 路径改写（rewrite_termux_paths.sh）
面向 Termux 的补丁会把路径写死，例如 `patches/dwproton/03-tgmux-shm-path.patch`：

```c
#define WINE_TGMUX_PREFIX         "/data/data/com.termux/files/usr/glibc"
#define WINE_TGMUX_DEFAULT_TMPDIR "/data/data/com.termux/files/usr/tmp"
```

装到 Winlator 后 app 无权访问 `com.termux` 目录，wineserver 直接失败：

```
wine: chdir to /data/data/com.termux/files/usr/tmp/.wine-10698/server-fe34-279e1a : Permission denied
```

`rewrite_termux_paths.sh <源码目录>` 在**所有补丁打完之后**做一次全局改写：

| 原值 | 改写为 |
|---|---|
| `/data/data/com.termux/files/usr/glibc` | `$ANDROID_PREFIX`（`.../imagefs/usr`） |
| `/data/data/com.termux/files` | `$ANDROID_ROOTFS`（`.../imagefs`） |

调用点两处：`build_wine_wow64.sh` 末尾（Wine job）、`应用 Proton Wine 补丁` 步骤末尾（Proton job）。

## 打包格式（.whp）
Winlator-CN 只接受 `.whp` 组件包。依据其源码 `app/src/main/java/com/winlator/Contents/ContentsFragment.java`：
- 文件名必须以 `.whp` 结尾，且小写后包含 `wine` / `proton`（`FILE_TYPES` 匹配），否则拒绝安装；
- 内容**按文件头 magic 判断**压缩类型（XZ 或 ZSTD），与扩展名无关，因此 `.whp` 内部仍是 tar + xz 流；
- 解压目标为 `files/rootfs/opt/installed-wine/`（`imagefs` 是指向 `rootfs` 的符号链接，所以补丁里写的 imagefs 路径等价）。

包内结构（两件，并列在根）：

```
wine-<ver>/                      # 组件目录，名字必须合规，见下
container-pattern-<ver>.tzst     # 最小 wineprefix 模板（zstd）
```

**组件目录名有硬约束**。`core/WineInfo.java` 的正则是

```
^(wine|proton)-([0-9.]+)(?:-([0-9.]+))?(?:-(x86|x86_64|arm64ec|x86_64-))?(?:-)?$
```

不匹配就会 `fromIdentifier()` 回退成主版本 `wine-10.10`，容器实际指向不存在的路径。所以：

| 名字 | 结果 |
|---|---|
| `wine-10.4` | ✅ version=10.4 |
| `proton-11.0` | ✅ version=11.0 |
| `wine-10.4-x86_64` | ✅ version=10.4, arch=x86_64 |
| `wine-10.4-wow64` | ❌ 回退主版本 |
| `winlator-cn-wine-10.4-...` | ❌ 回退主版本 |

**必须带 `container-pattern-<fullVersion>.tzst`**：`ContainerManager.createContainer()` 会调用
`extractContainerPatternFile()`，非主版本时读取 `installed-wine/container-pattern-<fullVersion>.tzst`，
解压失败就直接删除容器目录并返回 null（创建容器失败）。

该 pattern **必须是真实可用的 wineprefix**，不能是空骨架：

- `WineUtils.isWineprefixWasUpdated()` 直接 `FileUtils.readString(容器/.wine/.update-timestamp)`，
  文件缺失时 `readString` 返回 null、`new String(null)` 直接抛
  `NullPointerException: Attempt to get length of null array`（实测 11.2.cn.04 崩溃点）；
- `setupWineSystemFiles()` 随后还会调 `changeServicesStatus()` / `WineThemeManager.apply()` /
  `verifyUserRegistry()`，都要读写 `.wine/system.reg`、`.wine/user.reg`。

prefix 骨架与 wine 版本无关，所以 workflow 里用 **runner 自带的 wineboot** 现场生成：

```bash
WINEPREFIX=/tmp/whp-pattern/.wine WINEARCH=win64 xvfb-run -a wineboot -u
wineserver -w
printf '0\n' > /tmp/whp-pattern/.wine/.update-timestamp   # 0 = 未初始化，触发首次 wineboot -u
```

容器首次启动时 `wineboot -u` 会按实际 wine 版本升级该 prefix，并把 `.update-timestamp` 写成 `disable`。


因此打包步骤为：把构建产物目录改名为 `wine-<ver>` / `proton-<ver>`，用 wineboot 生成完整 prefix，
再用 `tar -I 'xz -T0 -9e' -cf "$BUILD_NAME.whp"` 打成一个 `.whp`；artifact 与 Release 附件均为 `.whp`。
`.whp` 的**文件名**保留 `winlator-cn` 前缀，包内**目录名**必须是上面那种规范名，两者互不影响。

## 维护

上游脚本或补丁更新后，用同样的「复制 + 改默认路径」方式重新生成，不要直接改 Termux 版本。

`winlator-cn-wine.yml` 里所有路径注入都已指向本目录，**不再引用 `patches/wow64/` 或 `patches/termux-env/` 下的任何脚本**；
目标前缀仍由 workflow 输入 `android_rootfs` 派生，并以位置参数/环境变量显式传入，因此换包名时本目录脚本无需修改。
