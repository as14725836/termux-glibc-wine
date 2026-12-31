#!/usr/bin/env python3
# 磁盘缓存（DiskCache）在多块（FEX_MULTIBLOCK=1）+ 自修改代码（SMC）下的两处修正：
#
# 1) Lookup 命中路径登记“代码页”的范围原本只取被哈希的精确代码区间（GuestExtents），
#    区块内的 in-block data（DataMasks，被排除在哈希之外的立即数/跳转表等）以及
#    多重块之间的空洞所在的页都不在其中。LookupCache 的 CodePages 表是按页登记 block 的，
#    InvalidateRange 只会作废登记过的页上的 block。于是 guest 改写这些页时本 block
#    不会失效，恢复到宿主代码缓存里的旧代码继续拿着旧数据跑 -> 典型闪退
#    （实测：ikkon_Claude3.7sonnet.exe + FEX_DISKCACHE=1 + FEX_MULTIBLOCK=1
#    表现为 0xC0000005 执行非法地址；FEX_DISKCACHE=0 即正常）。
#    编译路径（Core.cpp）登记的是 decoder 的 BlockInfo->CodePages（所有被解码指令触碰
#    过的页），命中路径必须与之一致 -> 改成整段 [GuestRIP, GuestRIP + GuestSize) 的页。
#
# 2) Store 侧 extents 自检：多块 + 数据掩码交错时 CurStartExtent 可能越过 CurEndExtent，
#    CurEndExtent - CurStartExtent 会下溢成巨大的 uint32 长度，随后 Lookup 按该长度做
#    XXH3 读取直接越界；这类条目同时也会绕过“从磁盘读回时的边界校验”（那条只查
#    offset + length <= GuestSize，下溢后恰好能过）。这里在入索引前就拒掉。
#    另外从磁盘读回 extents 时补上“递增、不重叠”校验。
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

# ---- 1) 命中路径：代码页按整段 span 登记（SMC 区间覆盖）----
old_pages = """    fextl::vector<uint64_t> GuestPages;
    for (uint32_t i = 0; i < Entry.GuestExtents.size(); i += 2) {
      uint64_t FirstPage = (Entry.GuestExtents[i] + GuestRIP) & Utils::FEX_PAGE_MASK;
      uint64_t LastPage = (Entry.GuestExtents[i] + GuestRIP + Entry.GuestExtents[i + 1] - 1) & Utils::FEX_PAGE_MASK;
      for (uint64_t Page = FirstPage; Page <= LastPage; Page += Utils::FEX_PAGE_SIZE) {
        if (GuestPages.size() == 0 || Page != GuestPages.back()) {
          GuestPages.push_back(Page);
        }
      }
    }
"""
new_pages = """    // [Termux patch] SMC 区间：代码页必须覆盖整段 [GuestRIP, GuestRIP + GuestSize)
    // 只按被哈希的精确 extents 取页会漏掉 in-block data（DataMasks）与多重块空洞所在的页，
    // 这些页被 guest 改写时本 block 不会失效，缓存恢复出来的旧宿主代码会继续用旧数据，
    // 表现为 DISKCACHE=1 时的随机 0xC0000005 闪退。编译路径登记的是 BlockInfo->CodePages
    // （所有被解码指令触碰的页），命中路径必须与之一致。
    fextl::vector<uint64_t> GuestPages;
    if (Entry.GuestSize) {
      const uint64_t FirstPage = GuestRIP & Utils::FEX_PAGE_MASK;
      const uint64_t LastPage = (GuestRIP + Entry.GuestSize - 1) & Utils::FEX_PAGE_MASK;
      for (uint64_t Page = FirstPage; Page <= LastPage; Page += Utils::FEX_PAGE_SIZE) {
        GuestPages.push_back(Page);
      }
    }
"""
patch_once(p, old_pages, new_pages, "DiskCache 命中：代码页按整段 span 登记")

# ---- 2) Store 侧：extents 合法性自检（下溢/重叠/越界一律不落盘）----
old_store = """    if (ExactGuestCodeExtents.size() == 0) {
      ExactGuestCodeExtents.reserve(2);
      ExactGuestCodeExtents.push_back(0);
      ExactGuestCodeExtents.push_back(GuestCode.size());
    }
"""
new_store = old_store + """    // [Termux patch] 多重块 + 数据掩码交错时 CurStartExtent 可能越过 CurEndExtent，
    // CurEndExtent - CurStartExtent 会下溢成巨大的 uint32 长度（Lookup 按该长度做 XXH3 读
    // 直接越界，且能绕过磁盘读回时 offset + length <= GuestSize 的校验）。
    // 这里在入索引前就把不合法的 extents 拒掉，宁可这次不缓存。
    {
      uint64_t PrevEnd = 0;
      bool ExtentsValid = (ExactGuestCodeExtents.size() % 2) == 0;
      for (uint32_t i = 0; ExtentsValid && i + 1 < ExactGuestCodeExtents.size(); i += 2) {
        const uint64_t Offset = ExactGuestCodeExtents[i];
        const uint64_t Length = ExactGuestCodeExtents[i + 1];
        if (!Length || Offset + Length > GuestCode.size() || (i && Offset < PrevEnd)) {
          ExtentsValid = false;
          break;
        }
        PrevEnd = Offset + Length;
      }
      if (!ExtentsValid) {
        return false;
      }
    }
"""
patch_once(p, old_store, new_store, "DiskCache Store：extents 合法性自检")

# ---- 3) 磁盘读回：extents 递增/不重叠校验 ----
old_load = """        for (uint32_t i = 0; i < NewEntry.GuestExtents.size(); i += 2) {
          if ((uint64_t)NewEntry.GuestExtents[i] + NewEntry.GuestExtents[i + 1] > IndexBlobExtra->GuestSize) {
            ExtentsValid = false;
            break;
          }
        }
"""
new_load = """        for (uint32_t i = 0; i < NewEntry.GuestExtents.size(); i += 2) {
          if ((uint64_t)NewEntry.GuestExtents[i] + NewEntry.GuestExtents[i + 1] > IndexBlobExtra->GuestSize) {
            ExtentsValid = false;
            break;
          }
          // [Termux patch] extents 必须严格递增且不重叠，否则哈希会重复读同一段字节
          if (!NewEntry.GuestExtents[i + 1] ||
              (i && NewEntry.GuestExtents[i] < (uint64_t)NewEntry.GuestExtents[i - 2] + NewEntry.GuestExtents[i - 1])) {
            ExtentsValid = false;
            break;
          }
        }
"""
patch_once(p, old_load, new_load, "DiskCache 索引读回：extents 递增/不重叠校验")

print("OK: diskcache-smc-extents patch applied")
