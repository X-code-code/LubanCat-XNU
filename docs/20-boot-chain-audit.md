# 20 · DarwinBoot → XNU 启动链逐段核对与离线产物检查

日期：2026-12-29  
范围：纯主机侧源码核对与离线产物检查；未连接开发板，未执行固件或内核。

## 1. 启动链全路径与职责

```text
LubanCat-4 U-Boot
  └─ boot.scr (legacy uImage + 8-byte size table + script text)
       load ${devtype} ${devnum}:${distro_bootpart} 0xa000000 uefi-launcher.img
       booti 0xa000000 - ${fdtcontroladdr}
  └─ uefi-launcher.img (ARM64 Linux Image header + embedded FV at file offset 0x2000)
       stub copies FV to 0x200000, clears variable store 0x7c0000..0x7f0000,
       arms DW watchdog 0xfeaf0000 (launcher build), puts U-Boot FDT in TPIDRRO_EL0,
       enters FV SEC module in EL2
  └─ EDK2 UEFI (UniXNUPlatformLib drops EL2 -> EL1 before DXE/BDS)
       UniXNUDxe registers UniXNU.efi as Boot####
       UniXNU.efi reads unixnu.toml / payload, prepares ADT/ramdisk, calls UnixNULoader.Boot()
       DarwinBoot.efi implements UnixNULoaderProtocol:
         ParseKernel(kernel.macho) -> read kernel.macho.adt + optional trustcache/addon/vroot
         -> validate ADT -> pick physical window from UEFI MemoryMap
         -> PlaceImage (16 KiB aligned layout), fill boot_args, apply memory properties
         -> ExitBootServices -> DarwinEnter(...) at EL1
  └─ XNU arm64 start.s: _start -> start_first_cpu(x0 = boot_args PA)
       reads boot_args: BA_VIRT_BASE (0x08), BA_PHYS_BASE (0x10), BA_MEM_SIZE (0x18),
       BA_BOOT_FLAGS (0x470); builds bootstrap page tables and branches to arm_init()
```

### 1.1 U-Boot `boot.scr`

- 【源码确认】`third_party/uefi-orangepi5/tools/board/make-bootscr.py` 定义格式：64 字节 legacy uImage 头（magic `0x27051956`、header CRC32、time 0、size、load/entry 0、data CRC32、OS linux=5、arch arm64=22、type script=6、compression none=0、32 字节 name），随后是 8 字节大端 size 表 `[script_length, table_end]`，再后是脚本文本。
- 【源码确认】`table_end` 默认 `0xffffffff`（RK3588 参考板 U-Boot 按 `0xffffffff` 结束脚本条目），`boot-std.scr` 使用标准 `mkimage` 的 `0x0`；两者正文相同，仅终止词和两个 CRC 不同。
- 【源码确认】`boot.cmd` 只执行 `load ... 0xa000000 uefi-launcher.img` 与 `booti 0xa000000 - ${fdtcontroladdr}`；不包含 `saveenv`/`mmc write`/`fatwrite` 等写盘或写环境命令。
- 【主机验证】对远端 `build/edk2-unixnu-lubancat4/launcher-DEBUG/` 实际检查：
  - `boot.scr`：`1,209` B，header CRC32 `27d1f71e`，data CRC32 `63e20efc`，script_length `1,137`，table_end `0xffffffff`，launcher_addr `0xa000000`；
  - `boot-std.scr`：`1,209` B，header CRC32 `a8852808`，data CRC32 `3e92c6c7`，table_end `0x0`；
  - 两个脚本均无写盘/网络命令，SHA-256 与 `SHA256SUMS.txt` 一致（`ba191cdc...`、`a3ec81ac...`）。

### 1.2 Launcher 镜像与 UEFI FV

- 【源码确认】`third_party/uefi-orangepi5/tools/stub/launcher.S`：文件前 64 字节是 ARM64 Linux Image 头（`ARM\x64` magic、`text_offset=0xa000000`、`flags=0xa`：小端、4 KiB 页、可任意放置）；代码从 `load_addr + 0x2000` 取 FV 搬到 `0x200000`，把 `0x7c0000..0x7f0000` 的变量存储清零，可选先使能 `0xfeaf0000` 看门狗（约 89.5 秒），将 U-Boot 传入的 FDT 指针写入 `TPIDRRO_EL0`，最后按 BL33 约定进入 SEC。
- 【主机验证】实际产物：`uefi-launcher.img` `5,251,560` B（`0x5021e8`），`text_offset=0xa000000`，`image_size=0x5021e8`，`flags=0xa`；文件偏移 `0x2000` 起嵌入的 `0x500000` 字节与 `BL33_AP_UEFI-lubancat4-launcher.Fv` 逐字节相同；FV 头部 `_FVH`、Revision `2`、长度 `0x500000`、HeaderLength `0x48`、块映射 `[[0x500, 0x1000]]`、头部校验和有效。
- 【主机验证】产物目录中 5 个必需 EFI 模块（`DarwinBoot.efi` 56 KiB、`UniXNU.efi` 112 KiB、`UniXNUDxe.efi` 20 KiB、`UniXNUMemMapDxe.efi` 84 KiB、`UniXNUBootWdtDxe.efi` 24 KiB）均为 PE32+（`0x20b`）/AArch64（`0xaa64`）；`workspace/` 下 346 个 `.efi` 全部通过 PE32+ AArch64 检查，且无 `NorFlashDxe.efi`。

### 1.3 UEFI 应用 → DarwinBoot 协议

- 【源码确认】`third_party/UniXNU/package/UniXNUPkg/Driver/UniXNUDxe/UniXNUDxe.c` 找到 FV 中的 UniXNU 应用，写入 `Boot####`（可选数据 `unixnu:firmware`）并把 `BootOrder` 指向它。
- 【源码确认】`third_party/UniXNU/package/UniXNUPkg/Application/UniXNU/UniXNU.c` 调用 `UniXNURun()`；`Library/UniXNULib/Boot.c` 的 `RunXnu()` 要求固件已安装 `gUniXNULoaderProtocolGuid`，填写 `UNIXNU_LOADER_BOOT_REQUEST`（Volume、KernelPath、BootArgs、DeviceTree、Ramdisk、Kexts）并调用 `Loader->Boot()`。
- 【源码确认】`third_party/DarwinBoot/DarwinBootPkg/Driver/DarwinBoot.c` 的 `Boot()` 拒绝 `KextCount != 0`、`Request->DeviceTree != NULL`、`DeviceTreeSize != 0`，并要求 `DarwinCurrentEl() == 4`（`CurrentEL >> 2 == 1`，即 EL1）；否则返回 `EFI_UNSUPPORTED` 保留固件。因此本板必须在进入 BDS 前由 `UniXNUPlatformLib` 完成 EL2→EL1 降级。
- 【源码确认】`DarwinBoot` 通过 `SimpleFileSystem` 读取 `kernel.macho`（上限 `KERNEL_LIMIT = 256 MiB`）及同名 `.adt`（上限 16 MiB），随后可选读取 `.trustcache`（16 MiB）、`.gpuaddon`（64 MiB）、`.vroot`（128 MiB）；不存在的可选文件仅在 ADT 也不声明对应槽位时接受。

### 1.4 DarwinBoot 内核校验、内存窗口与 `boot_args`

- 【源码确认】`ParseKernelHeader` / `ParseKernel`（`DarwinBoot.c` 136–290）解析 Mach-O 64 位 `MH_EXECUTE`（或 `fileset` 中的 `com.apple.kernel`），要求：
  - 仅一个 entry 命令且 entry 落在可执行段内；
  - 所有段不重叠、基址页对齐、总大小不超过 `WINDOW_SIZE - 2 MiB`；
  - `ParseKernel` 对 fileset 要求每个被索引头在 advertised VA 加载，且子 kernel 的 entry 与主 entry 相同。
- 【源码确认】`WindowSize.h` 要求 `0x10000000 <= size <= 0x400000000` 且按 2 MiB 对齐；`DarwinBoot.c` 的 `BLOCK_SIZE = 32 MiB`，`WINDOW_SIZE = 256 MiB`，`KERNEL_LIMIT = 256 MiB`；`PlaceImage()` 把 boot_args/ADT/ramdisk/trustcache/addon/policy 依次按 16 KiB 对齐放在内核段之后，并校验 `Used <= WindowSize - 32 MiB`。
- 【源码确认】未带 `darwinboot-memory-excluded` 时，`AllocateWindow()` 从 UEFI 内存图选一个连续 `EfiConventionalMemory` 并按 `BLOCK_SIZE + (Kernel.Base & (BLOCK_SIZE-1))` 对齐分配；带 excluded/floor 时走 `MemoryWindow.h` 的 `DarwinWindowStart`/`AllocateSpan`/`DescribeWindow` 算法，允许窗口跨越多个空闲段并把不可用段写入 ADT 表，同时把 `MemorySizeActual = WindowSize - Excluded`。
- 【源码确认】`boot_args` 字段由 `DarwinBoot` 填写为 `Revision=2`、`Version=2`、`VirtualBase=Kernel.Base`、`PhysicalBase=Address`、`MemorySize=WindowSize`、`MemorySizeActual=WindowSize`（有 excluded 时改写）、`TopOfKernelData=Address+Used`、`Video[6]` 来自 GOP、`DeviceTree=Kernel.Base+TreeAddress-Address`（内核 VA）、`DeviceTreeLength=TreeSize`、`CommandLine` 来自请求参数；ADT 中的 ramdisk/trustcache/addon/policy 槽位被回填为物理地址与长度。
- 【源码确认】`BootArgs.h` 静态断言与 XNU `pexpert/pexpert/arm64/boot.h` 的 `boot_args` 布局逐字段一致（均为 `0x480` 字节）：

| 字段 | 偏移 | 字段 | 偏移 |
| --- | ---: | --- | ---: |
| `Revision` / `Version` | `0x00` / `0x02` | `VirtualBase` | `0x08` |
| `PhysicalBase` | `0x10` | `MemorySize` | `0x18` |
| `TopOfKernelData` | `0x20` | `Video[6]` | `0x28` |
| `MachineType` | `0x58` | `DeviceTree` | `0x60` |
| `DeviceTreeLength` | `0x68` | `CommandLine[1024]` | `0x6c` |
| `BootFlags` | `0x470` | `MemorySizeActual` | `0x478` |

- 【源码确认】`DarwinBoot.c` 末尾在 `ExitBootServices` 成功后调用 `DarwinEnter(ArgsAddress, Address + Kernel.Entry - Kernel.Base, Address, WindowSize或HeadSize, Video[0], Video[2]*Video[4])`；`Entry.S` 先关 DAIF、清/写回缓存、在帧缓冲右下角绘制 24×24 绿色方块、清 `SCTLR_EL1` 的 M/C/I 位、`tlbi vmalle1`、最后 `br x1` 跳入内核入口；寄存器约定为 x0=boot_args PA、x1=entry PA、x2=owned PA、x3=owned size、x4=frame buffer PA、x5=frame buffer size。
- 【源码确认】XNU `osfmk/arm64/start.s` 的 `_start` 最终进入 `start_first_cpu(x0)`，从 `[x20, BA_VIRT_BASE]`/`BA_PHYS_BASE`/`BA_MEM_SIZE`/`BA_BOOT_FLAGS` 读取同一 `boot_args`（偏移与上表一致），构造 bootstrap 页表并跳 `arm_init()`；`arm_init.c` 复制 `boot_args` 到内核常量区 `const_boot_args`。

## 2. 离线产物检查器

新增 `scripts/remote/check_boot_artifacts.py`，可直接检查远端构建目录（无需固件运行）：

```bash
python3 -B scripts/remote/check_boot_artifacts.py \
  --dir /path/to/launcher-DEBUG --json-out boot-artifacts-report.json
```

检查项覆盖：legacy image 头/数据 CRC32、脚本长度与终止词、launcher 地址与 `booti` 交接、禁止写盘/写环境命令、ARM64 Image 头、内嵌 FV 与 FV 文件逐字节一致、FV 头校验和/块映射、必需 PE32+ AArch64 模块与子系统、`NorFlashDxe.efi` 缺失、可选 `SHA256SUMS.txt` 核对。

反例测试：`tests/test_boot_artifacts.py`（5 个测试，合成 fixture）覆盖：数据/头部 CRC 损坏、地址/终止词/命令/指令削改、ARM64 header/内嵌 FV 不一致、FV 校验和/修订/块映射错误、PE 机器类型错误、缺模块、出现 `NorFlashDxe.efi`、`SHA256SUMS.txt` 失配、workspace 中坏 EFI。运行结果：`Ran 5 tests ... OK`。

## 3. 结论与边界

- 【主机验证】现有 LubanCat-4 launcher 构建产物满足离线格式/CRC/地址/嵌入 FV 与 PE 结构要求；这只证明“主机产物结构自洽”，**不等于实机 UEFI 已启动或 `boot.scr` 已被目标 U-Boot 接受**。
- 【尚未确认】LubanCat-4 现有 U-Boot 的 `boot_targets` 顺序、实际接受的 `boot.scr` 终止词（`0xffffffff` 或 `0x0`）以及 `fdtcontroladdr` 可用性仍需外部介质实机只读验证。
- 【尚未确认】内核 `kernel.macho` / `kernel.macho.adt` 尚未生成，因此 DarwinBoot 段校验与 `boot_args` 实机交接还未执行；相关内存窗口算法测试见第 4 轮 `docs/21`。
