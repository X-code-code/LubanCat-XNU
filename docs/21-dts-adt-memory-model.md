# 21 · DTS/ADT、内存窗口与 DMA 模型及离线 MEMMAP 解析

日期：2026-12-29  
范围：纯主机侧源码核对、离线模型与合成日志回归测试；未连接开发板、未改 `board/lubancat4/board.toml`。

## 1. LubanCat-4 DTS/ADT 当前状态

- 【主机验证】`board/lubancat4/board.toml` 保持草稿不变量：`example = true`、无 `[userdata]`、`payload.dram_size = "0x0"`；`board/lubancat4/dts/lubancat4.dts` 的 `memory@0` 为 `reg = <0 0 0 0>` 零范围占位。本轮未写入任何真实内存/分区数字。
- 【主机验证】现有 `board/lubancat4/scripts/check-board.py` 的 DTS 检查确认：
  - `uart@feb50000` 为 `okay` 且 ADT 名 `uart16550`、`reg-shift=2`、`reg-io-width=4`；`gic`、`psci`、`emmc@fe2e0000` 存在；
  - `gpu@fb000000`、`mmc@fe2c0000`、`vop@fdd90000`、`hdmi@fde80000` 均为 `disabled`；
  - CPU 节点顺序为大核 `cpu@400..700` 在前、小核 `cpu@0..300` 在后（供 `rk3588-boot-cpu-mpidr` 选择启动核）；
  - `UniXNU` 离线 `defconfig/status` 解析仍为 `arm64`/4096/`ipados-17.7.11-21H461`/71 项补丁。
- 【源码确认】`third_party/UniXNU/scripts/unixnu/devicetree.py` 的 ADT 导出规则：
  - 只导出带 `unixnu,adt-name` 且 `status != "disabled"` 的节点；`/arm-io` 的 `ranges` 覆盖所有导出节点 `reg`，因此位于 `> 4 GiB` 的高地址节点不能导出（本板 `sdmmc/pcie` 等保持 disabled 或不用 ADT 窗口）；
  - `memory@*` 必须且只能有一个连续 DRAM 范围，`payload.dram_size` 必须严格等于其字节数；当前两者均为 `0x0` 占位，ADT 仅供离线结构检查，不能作为启动载荷；
  - `payload.adt.owned_memory_size` 允许 `256 MiB..16 GiB` 且按 2 MiB 对齐；`owned_memory_floor` 要求同时设置窗口大小与 `owned_memory_excluded_ranges`（表项 1..4096，每项 16 字节 `(base,size)`）；`loader_inputs` 为 64 字节空表；`owned_memory_outside_ranges` 为 1..64 项空表；`kernel_args` 受 DarwinBoot 1024 字节缓冲限制（payload 侧按 1000 字节校验）。
- 【源码确认】当前 LubanCat-4 板级 `board.toml`/DTS 未启用 `owned_memory_size`、`owned_memory_excluded_ranges`、`owned_memory_floor` 或 outside 表；在取得本板 UEFI `MEMMAP:` 前保持占位是正确状态。

## 2. UEFI `MEMMAP:` 日志格式与离线解析

- 【源码确认】`third_party/uefi-orangepi5/UniXNUOrangePi5/MemMap/UniXNUMemMapDxe.c` 每块输出：
  - 头部：`MEMMAP: <why>, <n> descriptors, <free> MiB conventional, largest run <MiB> MiB at 0x<start>`
  - 明细：`MEMMAP:   0x<start>-0x<end>  <MiB> MiB  <type>`
  - 相邻且同类型的描述符合并为一行；类型名来自 `TypeName()`（`reserved`、`loader code`、`loader data`、`boot services code`、`boot services data`、`runtime code`、`runtime data`、`free`、`unusable`、`acpi reclaim`、`acpi nvs`、`mmio`、`mmio port`、`pal`、`persistent`、`other`）。
  - 定时器打印 `changed`（去重）以及 `ExitBootServices` 前打印一次；完整日志可有多个块。
- 【主机验证】新增 `scripts/remote/memmap_model.py`，离线解析日志中的全部 MEMMAP 块并逐块校验：
  - 描述符数量不得少于合并后的行数；
  - `free` MiB 必须等于所有 `free` 区间字节和右移 20；
  - `largest run` MiB 与起始地址必须等于按基址合并后最大连续 `free` 段；
  - 区间必须 4 KiB 对齐、非空、互不重叠、类型名合法、MiB 列与区间长度一致。
- 回归测试：`tests/test_memmap_model.py::MemmapParsing` 覆盖正常单块/多块、汇总不一致、最大段地址错误、区间重叠、未知类型、行格式错误、无头明细行、无 MEMMAP 日志等反例，全部按预期抛出 `MemmapError` 或通过。

## 3. DarwinBoot 内存窗口算法模型

【源码确认 / 主机验证】实机日志回放后的修订见 [docs/28](28-native-handoff-review.md)。无排除表时采用 `DarwinBoot.c` 的 `AllocateWindow`，按固件顺序寻找完整的连续空闲窗口。带表才采用 `AllocateSpan` 和下面的候选排名。用 `--kernel-base` 指定最低非空段虚拟地址，默认仅模拟零偏移。`--no-window-auto` 对应 `window-auto=0`。跨越 4 GiB 的窗口即使起点低也不能判为全窗可直接 DMA。

`scripts/remote/memmap_model.py` 按 `third_party/DarwinBoot/DarwinBootPkg/Driver/MemoryWindow.h` 移植以下函数（仅主机模型，不执行 UEFI 分配）：

- 可用/可释放类型：`DarwinMemoryUsable` 只含 `free`、`loader code`、`loader data`；`DarwinMemoryOutsideReleasable` 另含 `boot services code/data`，且排除带 `EFI_MEMORY_RUNTIME` 的项。
- `DarwinRunEnd` / `DarwinUsableNext` / `DarwinWindowUsable`：窗口内可用字节计算，处理乱序相邻段合并。
- `DarwinWindowStart`：以 `BLOCK_SIZE=32 MiB` 对齐内核基址，要求头部 `Head` 为单个连续空闲段，在 `[Floor, ...)` 之后按“窗口内可用字节最多，其次地址最低”选择；跳过 `(SkipUsable, SkipAddress)` 以支持二次分配；窗口大小须满足 `WindowSize.h` 的 `256 MiB..16 GiB` 且按 2 MiB 对齐。
- `DarwinWindowExclusions`：把窗口内不可用范围写成 `(base,size)` 表；当排除段超过表容量时，把相邻间隔中可用字节最少的两个合并，保证不遗漏任何不可用字节；未用槽清零。
- `DarwinDynamicHighWindowSize`：当 ADT 带 excluded 表时，扫描 `>= 4 GiB` 的可用内存，若总量 `>= 1 GiB`，按 32 MiB（调用方传入 `BLOCK_SIZE`）对齐并截断到 16 GiB，返回动态窗口大小；否则回退配置大小（说明：函数注释写 2 MiB，实际调用传入 32 MiB，本模型按调用值）。
- `PlaceImage` 布局与 `DARWIN_WINDOW_RESERVE(size)=max(size/64, 32 MiB)`：头部空间为 `layout.used + reserve` 按 16 KiB 对齐；引导参数/ADT/ramdisk/trustcache/addon/policy 依次 16 KiB 对齐。
- 回归测试 `tests/test_memmap_model.py::WindowModel` 覆盖：可用字节/运行末端/下一可用段、32 MiB 对齐与 offset、floor、头部必须连续、按可用字节排序、excluded 表与容量合并、动态高内存窗口、DMA 报告及 CLI 不改写 `board.toml`。

## 4. Rk3588Emmc ADMA2 32-bit DMA 模型

- 【源码确认】`third_party/Rk3588Emmc/EmmcHost.h` 注释与寄存器定义明确：
  - 控制器 DMA 地址寄存器/ADMA2 描述符地址均为 32 位（`HOST_CONTROL2` 的 64-bit addressing 位保持清除，ADMA2 描述符为 8 字节、32 位地址）；
  - `DmaWindow` 要求物理连续、位于 `< 4 GiB`、内核可缓存映射；`readRunDma`/`writeRunDma` 在地址超出 4 GiB 或窗口不满足时拒绝 DMA 并回退 PIO；
  - `NativeEmmc.cpp` 在 `native_emmc_dma` 通过自检后使用 `< 4 GiB` 的 64 KiB bounce window，并只在声明的写范围内写 Data 窗口；README 说明本板只读阶段尚未绑定该驱动。
- 【源码确认】`board/lubancat4/dts/lubancat4.dts` 与 `board.toml` 注释均要求：若未来启用 `Rk3588Emmc`，ADMA2 只支持 32-bit 物理地址（前 4 GiB），窗口或 bounce buffer 必须落在 `< 4 GiB`。
- 【主机验证】`memmap_model.py` 的 `dma_report` 输出：`free_bytes_below_limit`、`usable_bytes_below_limit`、`free_runs_below_limit`、`largest_free_run_below_limit`、`window_fully_below_limit`、`window_part_below_limit`、`bounce_buffer_possible`（最大连续空闲段 `>= 64 KiB`）。对合成 8 GiB 两段内存图（3 GiB free `<4 GiB` + 512 MiB reserved + 3.5 GiB free `>=4 GiB`）：
  - 默认 256 MiB 窗口模型选择 `0x40000000`（`<4 GiB`，窗口完全低于 4 GiB，DMA 安全）；
  - 带 4 槽 excluded 表时触发动态高窗口 `0xE0000000`，窗口起始 `0x120000000` 位于 4 GiB 以上，但 `free_bytes_below_limit=3 GiB` 且 `bounce_buffer_possible=true`，即 Rk3588Emmc 仍必须依赖 `<4 GiB` bounce buffer 或后续把窗口/内存窗口配置约束到 4 GiB 以下。
- 以上为合成输入示例。本板实测内存图见 [docs/27](27-first-real-uefi-and-probe.md)，尚未验证 XNU 的实际 DMA。

## 5. 复现与边界

```bash
python3 -B -m unittest tests.test_memmap_model -v
python3 -B scripts/remote/memmap_model.py --log /path/to/serial.log \
  --json-out /tmp/memmap-report.json [--excluded-slots 4] [--floor 0x...]
```

- 所有测试只读仓库已有文件并用临时目录；`test_cli_and_board_invariants` 断言运行前后 `board/lubancat4/board.toml` 字节完全相同、`example=true`、`dram_size="0x0"`。
- 【尚未确认】真实加载时的分配和最终内存图。首次候选为无排除表的 2 GiB 窗口，暂不启用 `Rk3588Emmc`。
