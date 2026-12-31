#!/usr/bin/env python3
# mtrack 模式下：仅对位于 guest RWX 区间内的代码做 full（逐指令 CRC）校验。
# 依据：mtrack 页陷阱在“guest 自己 VirtualProtect(RWX) → 写 → 执行”的模式下永远无法武装，
# 于是该类页上的自修改代码检测不到；而 full 模式用逐指令 CRC，正确但极慢。
# 本补丁在 mtrack 下对 RWX 页走 full 校验，其它页保持 mtrack 页陷阱，兼顾正确性与速度。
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
    if old not in s:
        print("::error::%s 找不到锚点（%s）" % (desc, path))
        sys.exit(1)
    write(path, s.replace(old, new, 1))
    print("  %s 已应用（%s）" % (desc, path))


p = "FEXCore/Source/Interface/Core/Core.cpp"

old_decl = """      uint64_t BlockInstructionsLength {};
      for (size_t i = 0; i < InstsInBlock; ++i) {"""
new_decl = """      uint64_t BlockInstructionsLength {};
      // [Termux patch] mtrack 模式下只对 guest RWX 区间内的代码做 full 指令校验
      bool SMCWXCacheValid {};
      uint64_t SMCWXCachePage {};
      bool SMCWXCacheWritable {};
      for (size_t i = 0; i < InstsInBlock; ++i) {"""
patch_once(p, old_decl, new_decl, "SMC 混合模式：缓存变量声明")

old_cond = "        if (Config.SMCChecks == FEXCore::Config::CONFIG_SMC_FULL || Block.ForceFullSMCDetection) {"
new_cond = """        const bool FullSMCValidation = [&]() {
          if (Config.SMCChecks == FEXCore::Config::CONFIG_SMC_FULL || Block.ForceFullSMCDetection) {
            return true;
          }
          if (Config.SMCChecks != FEXCore::Config::CONFIG_SMC_MTRACK) {
            return false;
          }
          const uint64_t InstPage = InstAddress >> 12;
          if (!SMCWXCacheValid || SMCWXCachePage != InstPage) {
            SMCWXCacheValid = true;
            SMCWXCachePage = InstPage;
            SMCWXCacheWritable = SyscallHandler && SyscallHandler->QueryGuestExecutableRange(Thread, InstAddress).Writable;
          }
          return SMCWXCacheWritable;
        }();
        if (FullSMCValidation) {"""
patch_once(p, old_cond, new_cond, "SMC 混合模式：RWX 页触发 full 校验")
print("OK: smc-mtrack-rwx-full patch applied")
