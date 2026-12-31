#!/usr/bin/env python3
"""补齐加壳程序会查询、但 Wine 未实现的 SYSTEM_INFORMATION_CLASS（正面修正）。

背景：某 Themida 加壳的游戏在启动阶段循环查询下面 7 个 class：

    7  SystemDeviceInformation
    18 SystemPageFileInformation
    33 SystemExceptionInformation
    42 SystemProcessorIdleInformation
    45 SystemLookasideInformation
    61 SystemProcessorPowerInformation
    80 SystemMemoryListInformation

Wine 的 dlls/ntdll/unix/system.c 中这些 class 全部落到 default 分支，返回
STATUS_INVALID_INFO_CLASS 且不写缓冲区；dlls/wow64/system.c 的
wow64_NtQuerySystemInformation 也把它们当 unsupported class 直接返回。
调用方按 Windows 语义假定必然成功、不检查返回码，于是直接使用缓冲区里
的未初始化数据，最终在随机地址崩溃（每次崩溃地址都不相同）。

本脚本做两件事：

  1) dlls/ntdll/unix/system.c：在 NtQuerySystemInformation 中补齐这 7 个
     class 的实现，按 Windows 语义填充合理数据；缓冲区不足时返回
     STATUS_INFO_LENGTH_MISMATCH 并回填所需的 len（与 Wine 其他 class 一致）。
  2) dlls/wow64/system.c：在 wow64_NtQuerySystemInformation 中接上这 7 个
     class：结构体只含定长整数的（7/33/42/45/61）直接透传；含指针或
     ULONG_PTR 的 18（UNICODE_STRING）与 80（SIZE_T 数组）做 32/64 位转换。

幂等：已注入输出 already；找不到源文件输出 skip:...（不阻断构建）。
"""
import os
import sys

MARK = "TERMUX_EXTRA_SYSINFO"

NTDLL_SNIPPET = r'''    /* TERMUX_EXTRA_SYSINFO: 加壳程序会查询但 Wine 未实现的环境信息 class */
    case SystemDeviceInformation:  /* 7 */
    {
        struct
        {
            ULONG NumberOfDisks;
            ULONG NumberOfFloppyDisks;
            ULONG NumberOfCdRoms;
            ULONG NumberOfTapes;
            ULONG NumberOfSerialPorts;
            ULONG NumberOfParallelPorts;
        } sdi;

        len = sizeof(sdi);
        if (size < len)
        {
            ret = STATUS_INFO_LENGTH_MISMATCH;
            break;
        }
        if (!info)
        {
            ret = STATUS_ACCESS_VIOLATION;
            break;
        }
        sdi.NumberOfDisks         = 2;
        sdi.NumberOfFloppyDisks   = 0;
        sdi.NumberOfCdRoms        = 1;
        sdi.NumberOfTapes         = 0;
        sdi.NumberOfSerialPorts   = 2;
        sdi.NumberOfParallelPorts = 0;
        memcpy( info, &sdi, len );
        break;
    }
    case SystemPageFileInformation:  /* 18 */
    {
        static const WCHAR pagefile_nameW[] =
            {'\\','D','e','v','i','c','e','\\','H','a','r','d','d','i','s','k','V','o','l','u','m','e','1',
             '\\','p','a','g','e','f','i','l','e','.','s','y','s'};
        struct
        {
            ULONG NextEntryOffset;
            ULONG TotalSize;
            ULONG TotalInUse;
            ULONG PeakUsage;
            UNICODE_STRING PageFileName;
        } spi;
        ULONG name_len = sizeof(pagefile_nameW);
        ULONG64 total = (ULONG64)512 * 1024 * 1024, free_bytes = 0, in_use;

#ifdef linux
        {
            FILE *fp = fopen( "/proc/meminfo", "r" );
            if (fp)
            {
                unsigned long long value;
                char line[64];
                while (fgets( line, sizeof(line), fp ))
                {
                    if (sscanf( line, "SwapTotal: %llu kB", &value ) == 1) total = value * 1024;
                    else if (sscanf( line, "SwapFree: %llu kB", &value ) == 1) free_bytes = value * 1024;
                }
                fclose( fp );
            }
        }
#endif
        if (total < (ULONG64)16 * 1024 * 1024)
        {
            total = (ULONG64)512 * 1024 * 1024;
            free_bytes = total - (ULONG64)64 * 1024 * 1024;
        }
        if (free_bytes > total) free_bytes = 0;
        in_use = (total - free_bytes) / 4096;

        len = sizeof(spi) + name_len;
        if (size < len)
        {
            ret = STATUS_INFO_LENGTH_MISMATCH;
            break;
        }
        if (!info)
        {
            ret = STATUS_ACCESS_VIOLATION;
            break;
        }
        memset( &spi, 0, sizeof(spi) );
        spi.TotalSize  = total / 4096;
        spi.TotalInUse = in_use;
        spi.PeakUsage  = in_use + in_use / 4;
        spi.PageFileName.Buffer        = (WCHAR *)((char *)info + sizeof(spi));
        spi.PageFileName.Length        = name_len;
        spi.PageFileName.MaximumLength = name_len;
        memcpy( info, &spi, sizeof(spi) );
        memcpy( (char *)info + sizeof(spi), pagefile_nameW, name_len );
        break;
    }
    case SystemExceptionInformation:  /* 33 */
    {
        struct
        {
            ULONG AlignmentFixupCount;
            ULONG ExceptionDispatchCount;
            ULONG FloatingEmulationCount;
            ULONG ByteWordEmulationCount;
        } sei;

        len = sizeof(sei);
        if (size < len)
        {
            ret = STATUS_INFO_LENGTH_MISMATCH;
            break;
        }
        if (!info)
        {
            ret = STATUS_ACCESS_VIOLATION;
            break;
        }
        memset( &sei, 0, sizeof(sei) );
        memcpy( info, &sei, len );
        break;
    }
    case SystemProcessorIdleInformation:  /* 42 */
    {
        struct
        {
            ULONG IdleTime;
            ULONG C1Time;
            ULONG C2Time;
            ULONG C3Time;
            ULONG C1Transitions;
            ULONG C2Transitions;
            ULONG C3Transitions;
            ULONG Reserved;
        } *spii;
        unsigned int cpus = peb->NumberOfProcessors, i, count;

        if (!cpus) cpus = 1;
        if (size < sizeof(*spii))
        {
            len = cpus * sizeof(*spii);
            ret = STATUS_INFO_LENGTH_MISMATCH;
            break;
        }
        if (!info)
        {
            ret = STATUS_ACCESS_VIOLATION;
            break;
        }
        count = min( cpus, size / sizeof(*spii) );
        spii = info;
        for (i = 0; i < count; i++)
        {
            memset( &spii[i], 0, sizeof(spii[i]) );
            spii[i].IdleTime = 0x10000000 + i;
        }
        len = count * sizeof(*spii);
        break;
    }
    case SystemLookasideInformation:  /* 45 */
    {
        struct
        {
            USHORT CurrentDepth;
            USHORT MaximumDepth;
            ULONG TotalAllocates;
            ULONG AllocateMisses;
            ULONG TotalFrees;
            ULONG FreeMisses;
            ULONG Type;
            ULONG Tag;
        } sli;

        len = sizeof(sli);
        if (size < len)
        {
            ret = STATUS_INFO_LENGTH_MISMATCH;
            break;
        }
        if (!info)
        {
            ret = STATUS_ACCESS_VIOLATION;
            break;
        }
        memset( &sli, 0, sizeof(sli) );
        sli.MaximumDepth   = 4;
        sli.TotalAllocates = 512;
        sli.AllocateMisses = 4;
        sli.TotalFrees     = 512;
        sli.FreeMisses     = 4;
        memcpy( info, &sli, len );
        break;
    }
    case SystemProcessorPowerInformation:  /* 61 */
    {
        struct
        {
            ULONG Number;
            ULONG MaxMhz;
            ULONG CurrentMhz;
            ULONG MhzLimit;
            ULONG MaxIdleState;
            ULONG CurrentIdleState;
        } *ppinfo;
        unsigned int cpus = peb->NumberOfProcessors, i, count;
        ULONG mhz = 2400;

#ifdef linux
        {
            FILE *fp = fopen( "/proc/cpuinfo", "r" );
            if (fp)
            {
                double freq;
                char line[128];
                while (fgets( line, sizeof(line), fp ))
                {
                    if (sscanf( line, "cpu MHz : %lf", &freq ) == 1 && freq > 100.0)
                    {
                        mhz = (ULONG)freq;
                        break;
                    }
                }
                fclose( fp );
            }
        }
#endif
        if (!cpus) cpus = 1;
        if (size < sizeof(*ppinfo))
        {
            len = cpus * sizeof(*ppinfo);
            ret = STATUS_INFO_LENGTH_MISMATCH;
            break;
        }
        if (!info)
        {
            ret = STATUS_ACCESS_VIOLATION;
            break;
        }
        count = min( cpus, size / sizeof(*ppinfo) );
        ppinfo = info;
        for (i = 0; i < count; i++)
        {
            ppinfo[i].Number           = i;
            ppinfo[i].MaxMhz           = mhz;
            ppinfo[i].CurrentMhz       = mhz;
            ppinfo[i].MhzLimit         = mhz;
            ppinfo[i].MaxIdleState     = 1;
            ppinfo[i].CurrentIdleState = 0;
        }
        len = count * sizeof(*ppinfo);
        break;
    }
    case SystemMemoryListInformation:  /* 80 */
    {
        struct
        {
            ULONG_PTR ZeroPageCount;
            ULONG_PTR FreePageCount;
            ULONG_PTR ModifiedPageCount;
            ULONG_PTR ModifiedNoWritePageCount;
            ULONG_PTR BadPageCount;
            ULONG_PTR PageCountByPriority[8];
            ULONG_PTR RepurposedPagesByPriority[8];
            ULONG_PTR ModifiedPageCountPageFile;
        } smli;
        ULONG64 free_pages = 0;

#ifdef linux
        {
            FILE *fp = fopen( "/proc/meminfo", "r" );
            if (fp)
            {
                unsigned long long value;
                char line[64];
                while (fgets( line, sizeof(line), fp ))
                {
                    if (sscanf( line, "MemFree: %llu kB", &value ) == 1) free_pages = value * 1024 / 4096;
                }
                fclose( fp );
            }
        }
#endif
        len = sizeof(smli);
        if (size < len)
        {
            ret = STATUS_INFO_LENGTH_MISMATCH;
            break;
        }
        if (!info)
        {
            ret = STATUS_ACCESS_VIOLATION;
            break;
        }
        memset( &smli, 0, sizeof(smli) );
        smli.FreePageCount = free_pages;
        smli.PageCountByPriority[0] = free_pages;
        memcpy( info, &smli, len );
        break;
    }
'''

WOW64_SNIPPET = r'''    /* TERMUX_EXTRA_SYSINFO: 32 位进程查询的环境信息 class */
    case SystemDeviceInformation:  /* 7 */
    case SystemExceptionInformation:  /* 33 */
    case SystemProcessorIdleInformation:  /* 42 */
    case SystemLookasideInformation:  /* 45 */
    case SystemProcessorPowerInformation:  /* 61 */
        /* 这些结构体只含定长整数成员，32/64 位布局相同，直接透传 */
        return NtQuerySystemInformation( class, ptr, len, retlen );

    case SystemPageFileInformation:  /* 18 */
    {
        struct info64
        {
            ULONG NextEntryOffset;
            ULONG TotalSize;
            ULONG TotalInUse;
            ULONG PeakUsage;
            UNICODE_STRING PageFileName;
        };
        struct info32
        {
            ULONG NextEntryOffset;
            ULONG TotalSize;
            ULONG TotalInUse;
            ULONG PeakUsage;
            UNICODE_STRING32 PageFileName;
        };
        struct info64 *in;
        struct info32 *out;
        char *buf;
        ULONG buf_size, ret_size, str_off;

        if (!(buf = Wow64AllocateTemp( buf_size = len + sizeof(struct info64) + 160 )))
            return STATUS_NO_MEMORY;
        status = NtQuerySystemInformation( class, buf, buf_size, &ret_size );
        if (status == STATUS_INFO_LENGTH_MISMATCH)
        {
            if (retlen)
                *retlen = ret_size > (sizeof(UNICODE_STRING) - sizeof(UNICODE_STRING32))
                          ? ret_size - (sizeof(UNICODE_STRING) - sizeof(UNICODE_STRING32)) : ret_size;
            return status;
        }
        if (status) return status;

        in = (struct info64 *)buf;
        if (len < sizeof(struct info32) + in->PageFileName.MaximumLength)
        {
            if (retlen) *retlen = sizeof(struct info32) + in->PageFileName.MaximumLength;
            return STATUS_INFO_LENGTH_MISMATCH;
        }
        if (!ptr) return STATUS_ACCESS_VIOLATION;

        out = ptr;
        out->NextEntryOffset = 0;
        out->TotalSize       = in->TotalSize;
        out->TotalInUse      = in->TotalInUse;
        out->PeakUsage       = in->PeakUsage;
        out->PageFileName.Length        = in->PageFileName.Length;
        out->PageFileName.MaximumLength = in->PageFileName.MaximumLength;
        if (in->PageFileName.Buffer)
        {
            str_off = (const char *)in->PageFileName.Buffer - (const char *)in;
            str_off -= sizeof(struct info64) - sizeof(struct info32);
        }
        else str_off = sizeof(struct info32);
        out->PageFileName.Buffer = PtrToUlong( (char *)out + str_off );
        if (in->PageFileName.Buffer && in->PageFileName.MaximumLength)
            memcpy( (char *)out + str_off, (const char *)in->PageFileName.Buffer,
                    in->PageFileName.MaximumLength );
        if (retlen) *retlen = sizeof(struct info32) + in->PageFileName.MaximumLength;
        return STATUS_SUCCESS;
    }

    case SystemMemoryListInformation:  /* 80 */
    {
        struct memlist64
        {
            ULONG_PTR ZeroPageCount;
            ULONG_PTR FreePageCount;
            ULONG_PTR ModifiedPageCount;
            ULONG_PTR ModifiedNoWritePageCount;
            ULONG_PTR BadPageCount;
            ULONG_PTR PageCountByPriority[8];
            ULONG_PTR RepurposedPagesByPriority[8];
            ULONG_PTR ModifiedPageCountPageFile;
        };
        struct memlist32
        {
            ULONG ZeroPageCount;
            ULONG FreePageCount;
            ULONG ModifiedPageCount;
            ULONG ModifiedNoWritePageCount;
            ULONG BadPageCount;
            ULONG PageCountByPriority[8];
            ULONG RepurposedPagesByPriority[8];
            ULONG ModifiedPageCountPageFile;
        };
        struct memlist64 info64;
        struct memlist32 *info32 = ptr;
        unsigned int i;

        if (len < sizeof(*info32))
        {
            if (retlen) *retlen = sizeof(*info32);
            return STATUS_INFO_LENGTH_MISMATCH;
        }
        if ((status = NtQuerySystemInformation( class, &info64, sizeof(info64), NULL )))
            return status;
        info32->ZeroPageCount             = info64.ZeroPageCount;
        info32->FreePageCount             = info64.FreePageCount;
        info32->ModifiedPageCount         = info64.ModifiedPageCount;
        info32->ModifiedNoWritePageCount  = info64.ModifiedNoWritePageCount;
        info32->BadPageCount              = info64.BadPageCount;
        for (i = 0; i < 8; i++)
        {
            info32->PageCountByPriority[i]       = info64.PageCountByPriority[i];
            info32->RepurposedPagesByPriority[i] = info64.RepurposedPagesByPriority[i];
        }
        info32->ModifiedPageCountPageFile = info64.ModifiedPageCountPageFile;
        if (retlen) *retlen = sizeof(*info32);
        return STATUS_SUCCESS;
    }

'''


def find_source(src, *parts):
    path = os.path.join(src, *parts)
    if os.path.isfile(path):
        return path
    return None


def insert_before(path, anchor, snippet):
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        text = f.read()
    if MARK in text:
        return "already", text
    if anchor not in text:
        return "skip:anchor not found in " + path, text
    text = text.replace(anchor, snippet + anchor, 1)
    with open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(text)
    return "injected", text


def main():
    if len(sys.argv) < 2:
        print("usage: inject_wow64_query_system_info.py <wine-src>")
        return 2
    src = sys.argv[1]

    ntdll = find_source(src, "dlls", "ntdll", "unix", "system.c")
    wow64 = find_source(src, "dlls", "wow64", "system.c")
    if not ntdll or not wow64:
        missing = []
        if not ntdll:
            missing.append("dlls/ntdll/unix/system.c")
        if not wow64:
            missing.append("dlls/wow64/system.c")
        print("skip:" + ",".join(missing) + " not found")
        return 0

    nl_in_c = "\\" + "n"
    anchor_nt = ('    default:' + "\n" + "\t"
                 + 'FIXME( "(0x%08x,%p,0x%08x,%p) stub' + nl_in_c
                 + '", class, info, size, ret_size );' + "\n")
    anchor_wow64 = ('    case SystemNativeBasicInformation:' + "\n"
                    + '        return STATUS_INVALID_INFO_CLASS;' + "\n"
                    + "\n" + '    default:' + "\n")

    res_nt, _ = insert_before(ntdll, anchor_nt, NTDLL_SNIPPET)
    res_wow64, _ = insert_before(wow64, anchor_wow64, WOW64_SNIPPET)
    print("ntdll=%s wow64=%s" % (res_nt, res_wow64))

    if res_nt.startswith("skip:") or res_wow64.startswith("skip:"):
        print("skip:" + res_nt + "|" + res_wow64)
        return 0
    if res_nt == "injected" or res_wow64 == "injected":
        print("injected")
    else:
        print("already")
    return 0


if __name__ == "__main__":
    sys.exit(main())
