# 29 · 最小单核 XNU 诊断启动载荷准备与离线复核

2026-12-29，基于主线 `cc3c1c8` 与已有 `UniXNULubanCat4` 链式 UEFI 固件（`189a9d3-unixnu` / `UniXNU 0.1.0`）。本轮全程未登录开发板、未打开串口、未写入任何物理介质、未下载 Apple 固件、未修改 `third_party/` 或 `experiments/r2/`/`experiments/r9/`。所有内核、生成 ADT、离线 FAT 镜像、U-Boot `.scr` 与报告仅保存在 Git 忽略目录 `output/diag-payload-20261229/`。

**结论**　【源码确认】现有 `uefi-launcher.img` 已内建 `UniXNU.efi`、`UniXNUDxe.efi`、`DarwinBoot.efi`，无需重编固件即可直接从 FAT 卷 `\EFI\UniXNU\unixnu.toml` 发现外部载荷。【主机验证】可替换内核打包脚本已对 `r2` 裸 `prelinked` 内核产出最小诊断载荷目录及 64 MiB 离线 FAT 镜像，并通过独立回读校验、上游 `DarwinBoot` 真实 C 解析器/ADT 窗口/`PlaceImage` 测试以及 4 份实机日志 15 块 `MEMMAP` 回放（候选窗口一致为 `[0x41004000, 0xc1004000)`）。【尚未确认】当前载荷仅使用 `prelinked` 裸内核验证打包与交接格式，**不具备完整运行时依赖**；实机 `AllocatePages`、`ExitBootServices` 与 XNU 原生执行均未发生。

## 1. UniXNU 启动介质发现与最小输入机制（P0-1）

以下结论全部来自锁定版本源码核对（`third_party/UniXNU`、`third_party/DarwinBoot`、`third_party/uefi-orangepi5`）：

| 问题 | 结论与精确源码依据 |
|---|---|
| 外部启动项发现 | 【源码确认】`UniXNURun()`（`Main.c:85–87`）先调用 `UniXNUConnectAll()`，再由 `UniXNUConfigLoad()`（`Config.c:1540–1575`）先尝试自身 FV 句柄（无 `SimpleFileSystem` 返回 `FALSE`），随后枚举全部 `EFI_SIMPLE_FILE_SYSTEM_PROTOCOL` 句柄，按 UEFI 句柄顺序读取 `PcdUniXNUConfigPath`（`UniXNUPkg.dec:45` 默认 `L"\\EFI\\UniXNU\\unixnu.toml"`）。首个成功读取该文件的卷成为 `Config->Volume`。若解析出错（`Config->Error[0] != '\0'`），停止扫描并回落内置菜单并提示错误。 |
| 现有 FAT 分区可用性 | 【源码确认 / 实机验证】支持直接从现有 FAT 卷读取，无需专用分区或新建文件系统。此前实机 Shell `map -r` 显示 `FS0:` 为 eMMC 第 1 分区 FAT（`/boot/firmware`，剩余约 440 MiB），须确保仅在该卷放置一份 `\EFI\UniXNU\unixnu.toml`。 |
| 卷标/目录/文件名要求 | 【源码确认】**不校验卷标**（`Config.c` 无卷标过滤）。固定配置路径为 `\EFI\UniXNU\unixnu.toml`（FAT 大小写不敏感）；所有相对路径均相对 `\EFI\UniXNU\` 拼接（`Config.c:1165`），故 `path = "Payloads/kernel.macho"` 解析为 `\EFI\UniXNU\Payloads\kernel.macho`。 |
| `kernel.macho` 与 `.adt` 命名 | 【源码确认】`DarwinBoot.c:1076–1081` 在 `Request->KernelPath` 末尾直接追加 `L".adt"`，从 `Request->Volume` 读取 `\EFI\UniXNU\Payloads\kernel.macho.adt`。`type = "xnu"` **严禁设置 `dtb`**：`DarwinBoot.c:1033` 拒绝 `Request->DeviceTree != NULL`、`DeviceTreeSize != 0`、`KextCount != 0` 或 `CurrentEL != 1`（`DarwinCurrentEl() != 4`）。 |
| 内核启动参数位置 | 【源码确认】放在 `[[entry]]` 的 `args = "..."` 字段，经 `Boot.c:85` 传入 `DarwinBoot` 并复制至 `boot_args.CommandLine`（1024 B 缓冲，`DarwinBoot.c:1043–1050` 仅接受 `< 1024` 字节 ASCII；`payload.py:52` 上限 `1000` 字节）。 |
| 自动启动触发条件 | 【源码确认】`Menu.c:114–120`：`timeout > 0` 倒计时自动启动 `default`；`timeout == 0` 立即启动 `default`；`timeout < 0` 在有物理输入设备时无限等待（实机日志已证实 `input yes`），无输入设备时经 `fallback_timeout`（默认 10 s）启动 `default`。诊断配置同时设置 **`timeout = -1`** 与 **`default = "exit"`**，确保任何情况下都不会自动启动 XNU。 |
| 保留退出菜单与 UEFI Shell | 【源码确认】加载外部 `unixnu.toml` 会完全替换内置菜单（`Config.c:1576`）。显式保留 `action = "exit"`（`UniXNU.c:45–47` 返回 `EFI_ABORTED` 交回 BDS，随后进入 `Boot0002: UEFI Shell`）、`action = "reset"` 与 `action = "tools"`；参照 `uefi-orangepi5/tools/board/patch-payload-toml.py` 省略 `shutdown` 以防误触 `PSCI SYSTEM_OFF` 断电失联。 |
| 最小输入组合 | 【源码确认】`DarwinBoot.c:1102–1159` 显示 `.trustcache`、`.gpuaddon`、`.vroot` 遇 `EFI_NOT_FOUND` 均忽略，`Request->Ramdisk == NULL` 允许无 RAMDisk，**前提是 ADT `/chosen/memory-map` 中不得出现对应占位属性**。最小组合仅为 `unixnu.toml` + `kernel.macho` + `kernel.macho.adt`。 |
| `loader = "firmware"` 行为 | 【源码确认】`UniXNU/scripts/unixnu/payload.py:264`：当 `loader = "firmware"` 时省略 `[[driver]] path = "Payloads/DarwinBoot.efi"`，直接依赖固件卷内已注册 `gUniXNULoaderProtocolGuid`（revision 2）的 `DarwinBoot.efi`。 |
| 是否需额外 EFI 程序或重编 | 【源码确认】`board/lubancat4/uefi/UniXNULubanCat4/UniXNULubanCat4.Modules.fdf.inc` 已编入 `UniXNU.efi`、`UniXNUDxe.efi`、`DarwinBoot.efi`、`UniXNUBootWdtDxe.efi`、`UniXNUMemMapDxe.efi`，**无需额外 EFI 程序，也无需重编固件**。 |

`Toml.c:499–547` 源码确认支持负十进制整数（如 `timeout = -1`），不支持多行字符串、浮点与日期；`build_diag_payload.py` 内置严格 `Toml.c` 子集检查。

## 2. 独立诊断 ADT 与最小载荷（P0-2 / P0-3）

- 【主机验证】主线 `board/lubancat4/board.toml` 保持 `example = true`、`payload.dram_size = "0x0"`、无 `[userdata]`、无 `[payload.adt]`，正式 DTS `memory@0` 零范围占位未改动；打包脚本启动前强制校验这些不变量。
- 【主机验证】新增 [scripts/remote/build_diag_payload.py](../scripts/remote/build_diag_payload.py)，支持任意 `--kernel PATH`（不硬编码哈希或大小，后续可直接替换 OpenCode 产出的 `source` 内核），并在写出目录与可选离线 FAT 镜像后重新从磁盘独立回读 `unixnu.toml`、`kernel.macho`、`kernel.macho.adt` 与 `SHA256SUMS`。
- 【主机验证】当前主机验证使用既有 `r2` 裸 `prelinked` 内核（`14,390,864` B，SHA-256 `17cbdaee8e652521aee6b95f0afb50769adb05d7ed734cd280fb74fdb73d0310`；标记 `kernel_role = "prelinked-host-only"`、`runtime_ready = false`），启动参数为：
  `-v serial=3 debug=0x10014e -enable_kprintf_spam cpus=1 sheng-smp=0 startup_debug=1`（82 B，纯 ASCII，启用 `xnu-diag` 二次 `Enter` 确认）。
- 【主机验证】独立回读生成的 `kernel.macho.adt`（`12,844` B，`21` 节点，SHA-256 `d638d65cfd52f703de8df515997d4284e65bcda76929ebb281f7093c8f6edbf0`；随机种子 256 B 非零、166 个不同字节，报告与文档均不输出种子原值）：
  - `/device-tree/chosen`：`dram-base = 0x200000`、`dram-size = 0xefe00000`（末端不含 `0xf0000000`）、`darwinboot-memory-size = 0x80000000`（2 GiB）；不存在 `darwinboot-memory-excluded`、`darwinboot-memory-floor`、`darwinboot-memory-outside`、`darwinboot-loader-inputs`、`root-matching`。
  - `/device-tree/chosen/memory-map`：仅含 `name`，无 `RAMDisk`/`PackedRAMDisk`/`TrustCache`/`GpuAddon`/`RootPolicies`。
  - `/device-tree/arm-io/uart16550`：`0xfeb50000`（`0x100`），有效 `reg-shift = 2`、`reg-io-width = 4`（依赖 `pe_serial.c` 默认值，ADT 中未显式编码）。
  - `/device-tree/arm-io/intc`：`arm,gic-v3`，GICD `0xfe600000`（`0x10000`），GICR `0xfe680000`（`0x100000`），`redistributor-stride = 0x20000`。
  - `/device-tree/psci`：`method = "smc"`；`/device-tree/cpus`：8 个节点 `cpu0..cpu7`，affinity 顺序 `[0x400, 0x500, 0x600, 0x700, 0x0, 0x100, 0x200, 0x300]`，`timebase-frequency = 24000000` Hz（通过 `cpus=1 sheng-smp=0` 在参数层限制为单核）。
  - `/device-tree/defaults`：`sleep-disabled = 1`、`vmm-present = 1`；`/device-tree/options`：仅 `name`；`/device-tree/product`：`model = "embedfire,rk3588s-lubancat-4"`。

注：`build_diag_payload.py --fat-image` 仅通过项目内 `mtools` 生成普通离线文件（`diag-esp.fat.img`，64 MiB，`mdir` 校验包含 `EFI/UniXNU/unixnu.toml`、`EFI/UniXNU/Payloads/kernel.macho`、`kernel.macho.adt`），拒绝写入 `/dev/` 或非常规文件。

## 3. 真实 DarwinBoot C 解析器与 15 块 MEMMAP 复核（P0-4）

【主机验证】新增 [scripts/remote/verify_darwinboot_payload.py](../scripts/remote/verify_darwinboot_payload.py)，直接读取最终交付目录中的 `kernel.macho` 与 `kernel.macho.adt`（而非临时替代 ADT），调用上游 `DarwinBoot/Test/test-kernel-parser.py`、`test-adt-window.py`（预加载 `libubsan.so.1`）与 `PlaceImage`：

- `ParseKernel` 通过（普通 `arm64` `MH_EXECUTE`，10 个非空段，VA `[0xfffffff007004000, 0xfffffff007e90000)`，跨度 `0xe8c000`，入口 VA `0xfffffff0074145b8`，32 MiB 对齐偏移 `0x1004000`）。
- `AdtNode` / `AdtWindowConsistent` 与 29 项拒绝用例全部通过，`window_size = 0x80000000`，无 excluded/floor/inputs/outside 表。
- 回放 4 份实机 UEFI 日志（工作站仅接收去除了非 `MEMMAP:` 行与设备身份字段的行号保留摘录，用后即删；本机同时对 4 份未修改原始日志运行 `memmap_model.py` 交叉核对），**15/15 块 `MEMMAP` 均选中唯一候选 `[0x41004000, 0xc1004000)`**，整窗 `< 4 GiB`。
- 候选基址 `0x41004000` 下 `PlaceImage` 布局（全部 16 KiB 对齐，仅主机模型候选）：
  - `Kernel.Entry` 候选 PA：`0x414145b8`
  - `BootArgs` PA：`0x41e90000`（`Revision=2, Version=2, sizeof=0x480`）
  - `DeviceTree` PA / VA：`0x41e94000` / `0xfffffff007e94000`（长度 `12,844` B）
  - `TopOfKernelData` PA：`0x41e98000`（总占用 `0xe94000` = `15,286,272` B）
  - `MemorySize` / `MemorySizeActual`：`0x80000000` / `0x80000000`
  - `DarwinEnter` 交接寄存器：`x0=0x41e90000, x1=0x414145b8, x2=0x41004000, x3=0x80000000, x4/x5=运行时 GOP`，要求 `CurrentEL=1`。
- 限制说明：**主机模型不等于真实 UEFI `AllocatePages`、`ExitBootServices` 或 XNU 内核执行**；实机地址仍以 `DARWINBOOT: ARM64 ... pa=...` 实时输出为准。

## 4. U-Boot 2017.09 非持久化启动兼容方案（P1-1）

- 【实机验证】本板 U-Boot 2017.09 的 `fdtcontroladdr` 为空，此前单次 `bdinfo` 的 `fdt_blob` 为动态重定位地址，不得硬编码；且支持 `fdt`、`env exists`、`test`、`fatload`、`booti`、`exit`。
- 【主机验证】新增 [scripts/remote/uboot_diag_script.py](../scripts/remote/uboot_diag_script.py)，生成不修改原 `boot.scr`、无 `saveenv`/写盘/擦写/网络指令、不含历史动态 `fdt_blob` 的非持久化脚本：
  - 先检查人工临时变量 `cat_fdt_addr`，其次检查 `fdtcontroladdr`；缺失或 `fdt addr` 校验魔数失败时打印 `bdinfo` 操作指引并 `exit 1`，绝不盲目 `booti`。
  - 同时生成 `table_end=0x0`（U-Boot 2017.09 标准，`1,564` B，`hcrc=fa218f44`、`dcrc=f26171fb`）与 `table_end=0xffffffff`（bootstd 备用，`1,564` B，`hcrc=87476b1b`、`dcrc=3f8cfcd0`）两份离线脚本并通过 CRC32 与静态规则校验。
  - 若脚本方式在实机未通过测试，保留人工三行方式：执行 `bdinfo` 记录当次 `fdt_blob` → `fatload mmc 0:1 0x0a000000 uefi-launcher.img` → `booti 0x0a000000 - 0x<fdt_blob>`。

## 5. 首次启动操作手册与失败恢复方案

仅在用户明确批准部署、且 OpenCode 交付经审核的 `source` 内核（用 `build_diag_payload.py --kernel <source内核> --kernel-role source-diag` 重打包并复跑 `verify_darwinboot_payload.py`）后执行：

1. **前置确认**：保留 `D:\Catintosh-Backup\` 既有 `boot-firmware-20261229.tar.zst`（242 原文件）、`mmcblk0-head32M.img`、`mmcblk0boot0.img`、`mmcblk0boot1.img` 备份；确认目标卷仅存一份 `\EFI\UniXNU\`；不修改原 `boot.scr`、GPT、SPL、ATF、U-Boot 或 Ubuntu 根分区。
2. **文件放置**：仅向 `/boot/firmware` 新增 `EFI/UniXNU/unixnu.toml`、`EFI/UniXNU/Payloads/kernel.macho`、`EFI/UniXNU/Payloads/kernel.macho.adt`（沿用既有已校验 `uefi-launcher.img`），执行 `sync` 并复核全部原有 242 文件 SHA-256 不变及新增 3 文件匹配 `SHA256SUMS`。
3. **启动观察**：打开串口日志录制（`1500000 8N1`），正常重启后在 U-Boot 2 秒倒计时按 `Ctrl+C`；按第 4 节人工 `bdinfo` 或 `boot-diag.scr` 非持久化拉起 `uefi-launcher.img`。
4. **菜单操作**：确认串口出现 `UNIXNU: config: loaded \EFI\UniXNU\unixnu.toml` 与 `default 0 'exit', timeout -1 ms, input yes`；手动选择 `xnu-diag` 并按两次 `Enter` 确认启动。若需返回 UEFI Shell，选 `exit` 即可。
5. **失败恢复**：
   - 若停在菜单/Shell/UEFI 或 `DARWINBOOT: boot refused`：选 `reset` 或 `Return to firmware`，断电重启即自动回到原 Ubuntu（未动 `boot.scr` 与分区）。
   - 若交接后静默或约 89 s 看门狗自动复位：保存完整串口日志后让板子自动回到原 Ubuntu。
   - 撤除实验文件：在原 Ubuntu 下核对路径后仅移除新增的 `/boot/firmware/EFI/UniXNU/` 目录并复核原有 242 文件校验清单；如需整盘引导恢复，另行按 `D:\Catintosh-Backup\` 方案执行。

## 6. 分阶段串口诊断与故障定位表（P1-2）

新增离线诊断模块 [scripts/remote/diagnose_xnu_serial.py](../scripts/remote/diagnose_xnu_serial.py)（复用 `parse_serial_log.py`，不修改原有文件，不接触串口），识别 14 个阶段并严格区分 5 个里程碑：`entered_darwinboot`（区别于 DXE 安装）、`attempted_handoff`、`observed_native_xnu_execution`（**禁止由 `DARWINBOOT:` 推断**）、`entered_xnu_kernel_bootstrap`、`reached_xnu_userspace`（仅凭 `/sbin/launchd` 等用户态标记）。

| 编号 | 阶段 | 典型现象 | 常见原因 | 排查动作 |
|---|---|---|---|---|
| F01 | `uboot_boot` | 无有效 FDT 或 `fdtcontroladdr` 为空 | U-Boot 2017.09 未导出变量 | 执行 `bdinfo` 获取当次 `fdt_blob` 并临时 `setenv cat_fdt_addr` |
| F02 | `unixnu_menu` | `config: none found` 或 `unixnu.toml` 解析错 | 缺文件或含 `Toml.c` 不支持语法 | 核对路径、`SHA256SUMS`、纯 ASCII 与 LF 换行 |
| F03 | `darwinboot_validate` | `boot refused` / `unsupported inputs` | 内核格式/EL 级别不符或存在未匹配附件占位 | 核对 `predeploy-report.json`、`CurrentEL=1`、无多余 `dtb`/`initrd` |
| F04 | `darwinboot_memalloc` | `NO WINDOW` / `Out of Resources` | 实时 MEMMAP 无 32 MiB 对齐的连续 2 GiB | 保存完整 MEMMAP，用 `memmap_model.py` 复算 |
| F05 | `exit_boot_services` | `EBS FAIL(...)` | 交接前内存图变化或重试耗尽 | 检查 `status/attempt/map/cap`，排除额外驱动分配 |
| F06 | `handoff_to_kernel` | 止步 `hand-off to the kernel` 后静默 | 入口崩死、UART2 参数未生效或内核依赖异常 | 核对 `entry words`、`serial=3`、`debug=0x10014e`、`-enable_kprintf_spam` |
| F07 | `watchdog_reset` | 有交接及最后喂狗记录，重新出现 `DDR`/`SPL`/`BL31`，期间未见 panic、异常或重启提示 | 疑似看门狗超时，89 s 为预告窗口 | 对照时间戳及复位原因，另见 `details.post_handoff_resets` 中的 `mach_reboot_line` |
| F08 | `panic_or_exception` | `panic` / `Synchronous Exception` / `ESR` / `FAR` / `ELR` | 如 `trust_cache_runtime_init` 缺 Image4/AMFI 或加密初始化失败 | 留存完整寄存器与调用点，用未剥离符号版反查 |
| F09 | `secondary_cpu_online` | 后续多核阶段无从核上线 | PSCI/MPIDR、EL2→EL1 或 SGI/timer 异常 | 首轮固定 `cpus=1 sheng-smp=0`，不放开从核 |
| F10 | `root_mount` | `Waiting for root device` | 诊断载荷预期无存储驱动和无 RAMDisk | 已远超首次验收目标；后续再接入根盘方案 |

## 7. 验证与未决阻碍

- 【主机验证】本地与 Linux 工作站分别运行新增单元测试 `tests/test_diag_payload.py`、`tests/test_uboot_script.py`、`tests/test_xnu_serial_diag.py` 及 `tests/test_memmap_model.py` 全部通过（Linux 28 项：27 ok、1 因未上传含设备身份原始日志而按预期跳过；Windows 新测与相关既有测全部通过）。
- 【主机验证】`diagnose_xnu_serial.py` 回放已有真实日志 `uart-uefi-launch-20261229-145422-842.log` 正确判定 `highest='UniXNU menu'`、所有交接/XNU 里程碑均为 `False`、命中 `F02_UNIXNU_CONFIG_NOT_LOADED`（当时尚未放置 `unixnu.toml`）。
- 【当前受阻】**部署前需等待 OpenCode `source` 加密版内核与 Image4/AMFI `trust_cache_runtime_init` 核实**；现有 `r2` `prelinked` 裸内核仅供本轮格式与交接链路验证。**`UniXNUBootWdt` 89 秒看门狗**仍无内核侧喂狗接管。部署上板前须用户单独批准。
