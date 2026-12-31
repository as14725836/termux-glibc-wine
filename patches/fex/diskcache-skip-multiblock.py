#!/usr/bin/env python3
# DiskCache：不再把“多重块（FEX_MULTIBLOCK=1）”编译单元落盘 / 入索引。
#
# 实测（ikkon_Claude3.7sonnet.exe，自解密 + 自修改代码的 32 位 PE）：
#   FEX_DISKCACHE=1 + FEX_MULTIBLOCK=0 -> 正常
#   FEX_DISKCACHE=1 + FEX_MULTIBLOCK=1 -> 每次都在同一处 guest 0x409E7A 取 NULL/非法地址，0xC0000005
#   （补上“整段 span 登记代码页 + extents 自检”后仍然复现）
# 说明问题出在多块编译单元的缓存往返本身：磁盘条目只保存编好的宿主代码 +
# entrypoint 列表，CpuStateFrame/块间状态、子块之间的状态以及 JITCodeTail 都是
# 编译期写死的，重新加载后与“现场编译出来的多块”并不等价。
#
# 修法：Store 里遇到 Blocks.size() > 1 直接不缓存（返回 false，等价于编译完成后不登记），
# 命中路径于是永远只会拿到单块条目 —— 单块条目的行为与 MULTIBLOCK=0 时完全一致，已实测正常。
# 同时把 DiskCache 的 FormatVersion +1，让旧库里已经存在的多块条目随
# MachineBucketHash 变化被 PruneStaleEntries 自动清掉（否则旧库条目仍会被命中）。
import io
import os
import sys
ROOT = sys.argv[1] if len(sys.argv) > 1 else "/opt/fex-src"
def read(path):
    return io.open(os.path.join(ROOT, path), encoding="utf-8", errors="replace").read()
def write(path, text):
    io.open(os.path.join(ROOT, path), "w", encoding="utf-8", newline="").write(text)
def patch_once(path, old, new, desc):
    s = read(path)
    if new in s:
        print("  %s 已应用" % desc)
        return
    if s.count(old) != 1:
        print("::error::%s 找不到唯一锚点（%s，命中 %d 次）" % (desc, path, s.count(old)))
        sys.exit(1)
    write(path, s.replace(old, new, 1))
    print("  %s 已应用（%s）" % (desc, path))

p = "FEXCore/Source/Interface/Core/DiskCache.cpp"
old_store = """    if (!DecodedBlockInfo) {
      return false;
    }
"""
new_store = """    if (!DecodedBlockInfo) {
      return false;
    }
    // [Termux patch] 多重块编译单元不落盘：磁盘条目只存宿主代码与 entrypoint，
    // 重新加载后与现场编译的多块并不等价（FEX_DISKCACHE=1 + FEX_MULTIBLOCK=1 时实测定点闪退）。
    // 单块条目行为与 FEX_MULTIBLOCK=0 一致，已实测正常，因此只放行单块。
    if (DecodedBlockInfo->Blocks.size() > 1) {
      return false;
    }
"""
patch_once(p, old_store, new_store, "DiskCache Store：多重块条目不缓存")

h = "FEXCore/Source/Interface/Core/DiskCache.h"
old_ver = "  static constexpr uint16_t FormatVersion = 52;"
new_ver = "  // [Termux patch] 52 -> 53: 旧库里已存在的多重块条目必须作废（MachineBucketHash 变化 -> 自动清理）\n  static constexpr uint16_t FormatVersion = 53;"
patch_once(h, old_ver, new_ver, "DiskCache FormatVersion 52->53")

print("OK: diskcache-skip-multiblock patch applied")
