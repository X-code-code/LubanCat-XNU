# 22 · eMMC 只读适配、GPT/分区与根窗口数据模型

日期：2026-12-29  
范围：纯主机侧源码核对与离线模型/回归测试；未连接开发板、未修改 `third_party/Rk3588Emmc`，未生成任何写盘、格式化或刷写命令。

## 1. 已有 Rk3588Emmc 只读/写入边界（源码确认）

- 【源码确认】`third_party/Rk3588Emmc/EmmcHost.h`：
  - DMA 地址寄存器与 ADMA2 描述符地址均为 32 位（`HOST_CONTROL2` 64-bit addressing 位保持清除），`DmaWindow` 必须是物理连续、`< 4 GiB`、可缓存映射的内存；超出 4 GiB 时 DMA 路径拒绝并回退 PIO；
  - 读路径为 CMD17/CMD18（PIO 或 ADMA2）；写路径 CMD25 只在 `setWriteRange()` 声明的块范围内、且 DMA 开启时允许（无 buffer-port 写路径），写请求超出范围或 DMA 未开启直接拒绝；
  - `readRunDma`/`writeRunDma` 还检查 `lba + count <= 0x100000000`（32 位块寻址）以及单次运行上限 `kMaxRun`。
- 【源码确认】`third_party/Rk3588Emmc/NativeEmmc.cpp`：`native_emmc_root_trusted(dev)` 只对 read-only root 且在 owner 请求（boot-arg `emmc-root-trust=1`）时生效；`native_emmc_dma` 必须先通过 DMA 与 PIO 读一致性自检；默认 `emmc-data-persist=0`（Data 卷在 RAM 而非卡上），写卡仅限 Data 窗口且需显式 boot-arg。
- 【源码确认】`Gpt.h` 以只读回调读 LBA1 GPT 主头、校验 header/entries CRC32、解析最多 128 个 128 字节分区项并格式化 GUID/UTF-16 名称；`RootManifest.h` 解析 `userdata` 分区前 4096 字节 `SHNGROOT` manifest：版本/窗口数、SHA-256 自校验、窗口 4 KiB 对齐与 512 字节扇区、`block_size=512`、`flags=ROOT_READ_ONLY(1)`、名称唯一、窗口不重叠。
- 【主机验证】LubanCat-4 实测容量来自既有只读勘测（`docs/14`）：eMMC 用户区 `62,545,461,248` B，逻辑/物理扇区 `512` B，HS400 Enhanced Strobe。本轮只读模型复算：`122,159,104` 个 512 B LBA，GPT 下首个可用 LBA `34`、最后可用 LBA `122,159,070`，可用数据区 `62,545,444,864` B（GPT 保留 `17,408` B）。
- 【源码确认/既有分析】参考板布局均不能直接照搬：Orange Pi 5 最低 `68,988,977,664` B 超过 64 GB 十进制容量；EVB10 最低 `62,537,056,768` B 会落在本板现有 Ubuntu 根分区内。因此本板 `board.toml` 仍不写 `[userdata]`，不生成分区/写盘命令。

## 2. 只读离线模型 `scripts/remote/emmc_gpt_model.py`

- `ReadOnlyImage` 仅以 `open(path, 'rb')` 打开镜像并对外暴露 `read_at()`；任何 `write_at()` 直接抛 `StorageError`。CLI 无 `--write`/格式化/刷写参数，报告固定包含 `"read_only": true` 与 `"write_commands": []`。
- GPT 解析 `parse_gpt_file/parse_gpt_bytes`：
  - 保护性 MBR：`0x55aa`、恰有一个 `0xEE` 分区项；
  - 主 GPT 头：`EFI PART`、Revision `0x00010000`、HeaderSize 92..512、头部 CRC32（CRC 字段置零）、CurrentLBA=1、BackupLBA=磁盘最后 LBA、First/LastUsable、磁盘 GUID、EntriesLBA、条目数 1..128、条目大小 128、条目数组 CRC32；
  - 备份 GPT 头与备份条目数组：头部 CRC32、与主头一致的可用范围/GUID/条目数/条目大小/条目 CRC，并逐项与主分区表一致；
  - 分区项：非零 Type GUID、First<=Last、位于 `FirstUsable..LastUsable`、按 LBA 排序后互不重叠；输出字节数、属性与名称；同时计算未分配空隙（gaps）。
- `capacity_report(bytes)`：只读容量/GPT 余量模型，拒绝 0 字节、非 512 扇区、非扇区对齐或小于 GPT 最小布局的输入。
- `parse_root_manifest(page, partition_bytes)` / `parse_root_manifest_file()`：`SHNGROOT` manifest SHA-256、版本/窗口数、窗口边界与 4 KiB/512 B 对齐、`block_size=512`、只读标志、名称唯一与不重叠检查；返回窗口表（只读）。
- `scripts/remote/test-storage.sh` 中原有 C++ 主机模型测试（`Rk3588Emmc/test-emmc-host`、`test-root-manifest` 及 NVMe）仍保留并由默认检查运行；本模型不修改驱动头文件。

## 3. 回归测试

`tests/test_emmc_gpt.py`（7 个测试）覆盖：

- 合法 GPT：主/备头与条目 CRC、两个分区名称/字节数、3 个空隙、`read_only`/`write_commands=[]`；
- 反例：MBR 签名错误、缺少保护性 `0xEE`、主/备头 CRC 错误、无 `EFI PART`、修订错误、错误 `EntriesLBA`、错误条目大小/数量、磁盘过小、分区重叠、分区超出可用范围、备份条目与主表不一致；
- 容量模型：实测 `62,545,461,248` B 的 LBA/可用字节精确值，以及非法容量/扇区大小拒绝；
- 只读文件：读取后文件字节不变；`ReadOnlyImage.write_at` 抛错；源码不含 `'wb'`/`'r+'`/`'ab'`/`rkdeveloptool`/`dd if=`；
- CLI：`--capacity-bytes` 输出 `write_commands: none`，`--help` 无 `--write`；运行前后 `board/lubancat4/board.toml` 逐字节不变（保持 `example=true`、`dram_size="0x0"`、无 `[userdata]`）；
- SHNGROOT：合法两窗口；digest 错误、magic/版本错误、未对齐偏移/大小、超出镜像、非只读 flags、非 512 块大小、重复名称、窗口重叠、空名称、窗口数超限、短页等反例。

运行结果：`Ran 7 tests ... OK`。

## 4. 结论与下一阶段边界

- 【主机验证】本轮只建立“只读分析/回归”模型，未把 `Rk3588Emmc` 加入 LubanCat-4 内核 archive 计划，未改变 `snapshots/`、`third_party/Rk3588Emmc` 或 `board/lubancat4/board.toml`；**没有任何写盘命令或分区写入建议**。
- 【尚未确认】本板真实 GPT/分区布局、ESP/根分区/Data 窗口 LBA 仍待后续用户授权与外部介质只读采集；在获得完整备份/恢复方案和显式确认前不得执行任何写盘。
- 【尚未确认】若后续启用 `Rk3588Emmc`，仍需完成内核 ABI 绑定审计、`< 4 GiB` DMA/bounce 验证以及只读根卷实机测试。
